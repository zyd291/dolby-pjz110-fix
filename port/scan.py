#!/usr/bin/env python3
# 目标机移植扫描器：读目标机提取出来的文件，算出这个仓库里所有硬编码偏移/地址在新的
# 库上应该是多少，并给出“能自动定位 / 要人工看 / 和基线一样”的结论。
#
# 用法：
#   python3 port/scan.py                 # 扫描 port/target（缺文件就报缺）
#   python3 port/scan.py --target DIR
#   python3 port/scan.py --self-test      # 用仓库自带基线自检，应与 build.py 里的常量一致
#
# 只读，不改任何目标文件，也不生成压缩包。结果写到 port/out/report.md 与 port/out/plan.json。
import argparse, hashlib, json, os, re, struct, sys, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(ROOT, 'patch'))
import patch_libs as P

SRC = os.path.join(ROOT, '一加13官方c17103杜比全景+解码器_KSU_1.zip')
sha = lambda b: hashlib.sha256(b).hexdigest()
align = lambda v, a: (v + a - 1) // a * a


# ---------------------------------------------------------------- ELF
class Elf:
    def __init__(self, b, name=''):
        self.b, self.name = b, name
        self.ph = P.phdrs(b)
        self.sh = self._sections()
        self.dyn = {}
        for o, t, v in P.dynamic(b):
            self.dyn.setdefault(t, (o, v))
        self._dynsym = None
        self._rel = None

    def _sections(self):
        shoff, = struct.unpack_from('<Q', self.b, 0x28)
        shentsize, shnum, shstrndx = struct.unpack_from('<HHH', self.b, 0x3a)
        raw = []
        for i in range(shnum):
            o = shoff + i * shentsize
            name, typ, flags, addr, off, size, link = struct.unpack_from('<IIQQQQI', self.b, o)
            raw.append(dict(at=o, name=name, type=typ, flags=flags, addr=addr,
                            off=off, size=size, link=link))
        st = raw[shstrndx]
        for s in raw:
            e = self.b.index(b'\0', st['off'] + s['name'])
            s['n'] = self.b[st['off'] + s['name']:e].decode()
        return raw

    def sec(self, n):
        return next((s for s in self.sh if s['n'] == n), None)

    def va2off(self, va):
        return P.va2off(self.b, va)

    def segs(self, typ=1):
        return [p for p in self.ph if p['type'] == typ]

    def rx(self):
        return self.segs()[0] if self.segs()[0]['flags'] & 1 else \
            [p for p in self.segs() if p['flags'] & 1][0]

    # ---- 动态符号表
    def syms(self):
        if self._dynsym is not None:
            return self._dynsym
        ds = self.sec('.dynsym')
        st = self.sh[ds['link']]
        out = {}
        for i in range(ds['size'] // 24):
            o = ds['off'] + i * 24
            nm, info, other, shndx, val, size = struct.unpack_from('<IBBHQQ', self.b, o)
            if nm == 0:
                continue
            e = self.b.index(b'\0', st['off'] + nm)
            n = self.b[st['off'] + nm:e].decode('utf-8', 'replace')
            out[n] = dict(value=val, size=size, shndx=shndx, info=info)
        self._dynsym = out
        return out

    def sym(self, n):
        s = self.syms().get(n)
        return dict(s, name=n) if s else None

    def need(self, n):
        s = self.sym(n)
        if not s:
            raise KeyError('目标库里没有符号 %s（可能被裁掉了）' % n)
        return s

    # ---- 重定位（Android 压缩表 APS2 / 普通 .rela.dyn）
    def relocs(self):
        """{偏移: (info, addend)}"""
        if self._rel is not None:
            return self._rel
        rel = {}
        if 0x60000011 in self.dyn:
            va, sz = self.dyn[0x60000011][1], self.dyn[0x60000012][1]
            ent, used = P.aps2_dec(self.b[self.va2off(va):self.va2off(va) + sz])
            assert used <= sz, (used, sz, self.name)
            for off, info, add in ent:
                rel[off] = (info, add)
        else:
            s = self.sec('.rela.dyn')
            for i in range(s['size'] // 24):
                off, info, add = struct.unpack_from('<QQq', self.b, s['off'] + i * 24)
                rel[off] = (info, add)
        self._rel = rel
        return rel

    def word64(self, va):
        return struct.unpack_from('<Q', self.b, self.va2off(va))[0]

    def in_load(self, va):
        return any(p['va'] <= va < p['va'] + p['fsz'] for p in self.segs())

    def slot_target(self, va):
        """虚表槽/指针字解析成目标地址。
        - ABS64 重定位 -> 符号 st_value（导出的）
        - RELATIVE 重定位 -> addend
        - 没有重定位（RELR 相对重定位，加数就存在原位）-> 原值
        返回 dict(kind, va, name) 或 None"""
        e = self.relocs().get(va)
        if e:
            info, add = e
            if info & 0xffffffff == 0x101:            # R_AARCH64_ABS64
                idx = info >> 32
                name, val = self.sym_name(idx)
                return dict(kind='sym', va=val, name=name)
            if info & 0xffffffff == 0x403:            # R_AARCH64_RELATIVE
                return dict(kind='rel', va=add, name='')
            return None
        raw = self.word64(va)
        if raw and self.in_load(raw):
            return dict(kind='raw', va=raw, name='')
        return None

    def sym_name(self, idx):
        ds = self.sec('.dynsym')
        st = self.sh[ds['link']]
        o = ds['off'] + idx * 24
        nm, _i, _o, _s, val, _sz = struct.unpack_from('<IBBHQQ', self.b, o)
        e = self.b.index(b'\0', st['off'] + nm)
        return self.b[st['off'] + nm:e].decode('utf-8', 'replace'), val

    def rela_at(self, va):
        """该地址上一条 ABS64 重定位指向哪个符号（返回符号名与 st_value）"""
        e = self.relocs().get(va)
        if not e:
            return None
        info, add = e
        if info & 0xffffffff != 0x101:      # R_AARCH64_ABS64, sym+0
            return None
        idx = info >> 32
        ds = self.sec('.dynsym')
        st = self.sh[ds['link']]
        o = ds['off'] + idx * 24
        nm, _i, _o, _s, val, _sz = struct.unpack_from('<IBBHQQ', self.b, o)
        e2 = self.b.index(b'\0', st['off'] + nm)
        return self.b[st['off'] + nm:e2].decode('utf-8', 'replace'), val

    # ---- PLT 表：第 i 条对 .rela.plt 第 i 个符号
    def plt(self):
        pl = self.sec('.plt')
        rp = self.sec('.rela.plt')
        out = []
        if not pl or not rp:
            return out
        for i in range(rp['size'] // 24):
            off, info, add = struct.unpack_from('<QQq', self.b, rp['off'] + i * 24)
            idx = info >> 32
            ds = self.sec('.dynsym')
            st = self.sh[ds['link']]
            o = ds['off'] + idx * 24
            nm, _i, _o, _s, val, _sz = struct.unpack_from('<IBBHQQ', self.b, o)
            e = self.b.index(b'\0', st['off'] + nm)
            out.append(dict(va=pl['addr'] + 0x20 + 16 * i,
                            name=self.b[st['off'] + nm:e].decode('utf-8', 'replace'),
                            thumb=val))
        return out

    def plt_of(self, name):
        hits = [p['va'] for p in self.plt() if p['name'] == name]
        assert len(hits) <= 1, (name, hits, self.name)
        return hits[0] if hits else None

    def text(self):
        return [(x['addr'], x['addr'] + x['size']) for x in self.sh
                if x['type'] == 1 and x['flags'] & 0x4 and x['size']]

    # ---- 代码段末尾空白
    def free_tail(self):
        rx = [p for p in self.segs() if p['flags'] & 1][0]
        end = rx['va'] + rx['fsz']
        nxt = min(p['va'] for p in self.segs() if p['va'] > rx['va'])
        zero = not any(self.b[end:min(nxt, len(self.b))])
        return end, nxt, zero

    def word(self, va):
        o = self.va2off(va)
        return struct.unpack_from('<I', self.b, o)[0]


# ---------------------------------------------------------------- 工具
def find_word(e, fn, w, near=None, span=0x200):
    """在函数里找一条指令，返回全部地址；给了 near 就按距离排序"""
    lo, hi = fn['value'], fn['value'] + fn['size']
    hits = []
    for va in range(lo, hi, 4):
        if struct.unpack_from('<I', e.b, e.va2off(va))[0] == w:
            hits.append(va)
    if near is not None:
        hits.sort(key=lambda v: abs(v - near))
    return hits


def bl_target(e, va):
    """该地址若是 bl，返回跳转目标，否则 None"""
    w = e.word(va)
    if w >> 26 != 0x25:
        return None
    imm = w & 0x3ffffff
    if imm & 0x2000000:
        imm -= 0x4000000
    return (va + imm * 4) & 0xffffffffffffffff


def bl_sites(e, fn, target_va):
    lo, hi = fn['value'], fn['value'] + fn['size']
    return [va for va in range(lo, hi, 4) if bl_target(e, va) == target_va]


def containing(e, va):
    """地址落在哪个函数里（按 dynsym 的 FUNC 范围）"""
    best = None
    for n, s in e.syms().items():
        if s['size'] and s['value'] <= va < s['value'] + s['size'] and \
                (s['info'] & 0xf) == 2:      # STT_FUNC
            if best is None or s['value'] >= best['value']:
                best = dict(name=n, **s)
    return best


class Res:
    """一条移植结论"""
    def __init__(self, what, repo, target, status, note=''):
        self.what, self.repo, self.target, self.status, self.note = what, repo, target, status, note

    def as_dict(self):
        return dict(what=self.what, repo=self.repo, target=self.target,
                    status=self.status, note=self.note)


def cmp(repo, target, auto_ok=True):
    """状态：一致 / 已自动重新定位 / 需人工"""
    if target is None:
        return '缺文件'
    if repo == target:
        return '一致'
    return '已自动定位' if auto_ok else '需人工'


# ---------------------------------------------------------------- 各库
AIDL_CLS = '_ZTVN4aidl7android8hardware5audio6effect15DolbyDapContextE'
AIDL_BASE = ('_ZN4aidl7android8hardware5audio6effect13EffectContext15setOutputDevice'
             'ERKNSt3__16vectorINS0_5media5audio6common22AudioDeviceDescription'
             'ENS5_9allocatorISA_EEEE')

DMS_CLS = '_ZTVN5dolby10DmsHalAidlE'
DMS_FN = ('_ZN5dolby10DmsHalAidl12getIntParamsERKNSt3__16vectorIiNS1_9allocatorIiEEEE'
          'PNS2_IlNS3_IlEEEE')


def vtable_slot(e, cls_sym, old_sym):
    """在虚表里找“指向 old_sym”的那一格：返回 (虚表基址, 槽地址, 槽序号0起, 总槽数)"""
    vt = e.need(cls_sym)
    old = e.need(old_sym)
    n = (vt['size'] - 16) // 8
    for i in range(n):
        va = vt['value'] + 16 + 8 * i
        r = e.slot_target(va)
        if r and r['va'] == old['value']:
            return vt['value'], va, i, n
    return None, None, None, None


# ---- AArch64 小工具：只为算出 “q0 从哪个 rodata 常量来”
def _sext(v, bits):
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


def dec_adrp(w, pc):
    if w & 0x9f000000 != 0x90000000:
        return None
    imm = ((w >> 5) & 0x7ffff) << 2 | ((w >> 29) & 3)
    return ((pc & ~0xfff) + (_sext(imm, 21) << 12)) & 0xffffffffffffffff, w & 31


def dec_ldr_q(w):
    """ldr qN, [xM, #imm]  -> (N, M, imm)"""
    if w & 0xffc00000 != 0x3dc00000:
        return None
    return w & 31, (w >> 5) & 31, ((w >> 10) & 0xfff) * 16


def dec_stur_q(w):
    """stur qN, [xM, #imm9] -> (N, M, imm)"""
    if w & 0xffe00c00 != 0x3c800000:
        return None
    return w & 31, (w >> 5) & 31, _sext((w >> 12) & 0x1ff, 9)


def q0_const(e, stur_va, back=10):
    """从 stur q0 往回找 ldr q0 + adrp，算出 q0 指向的 rodata 地址"""
    for k in range(1, back + 1):
        va = stur_va - 4 * k
        if va < 0:
            return None
        w = e.word(va)
        d = dec_ldr_q(w)
        if not d:
            continue
        n, m, imm = d
        for j in range(1, back + 1):
            v2 = va - 4 * j
            if v2 < 0:
                break
            a = dec_adrp(e.word(v2), v2)
            if a and a[1] == m:
                return (a[0] + imm) & 0xffffffffffffffff
    return None


def scan_aidl(e, repo):
    out = []
    vt, slot, idx, nslots = vtable_slot(e, AIDL_CLS, AIDL_BASE)
    if slot is None:
        out.append(Res('libswdapaidl.so 虚表槽（setOutputDevice）', hex(repo['AIDL_SLOT']), None, '需人工',
                       '在 %s 的虚表里没找到指向 %s 的槽' % (AIDL_CLS, AIDL_BASE)))
        return out, None
    end, nxt, zero = e.free_tail()
    hook = open(os.path.join(ROOT, 'patch', 'out', 'hook.bin'), 'rb').read()
    at = repo['AIDL_HOOK_AT'] if 0 <= repo['AIDL_HOOK_AT'] - end and \
        repo['AIDL_HOOK_AT'] + len(hook) <= nxt else align(end, 16)
    out += [
        Res('libswdapaidl.so 虚表基址 _ZTV…DolbyDapContext', hex(repo['AIDL_VT']), hex(vt), '一致' if hex(repo['AIDL_VT']) == hex(vt) else '已自动定位'),
        Res('libswdapaidl.so 槽序号（=setOutputDevice 在 EffectContext 虚表里的位置，'
            '“第几个虚函数”按 1 起数）', str(repo['AIDL_IDX']), '%d（1 起）/ %d（0 起，共 %d 槽）' % (idx + 1, idx, nslots),
            '一致' if repo['AIDL_IDX'] in (idx, idx + 1) else '已自动定位'),
        Res('libswdapaidl.so 槽地址 SLOT', hex(repo['AIDL_SLOT']), hex(slot), cmp(hex(repo['AIDL_SLOT']), hex(slot))),
        Res('libswdapaidl.so 原函数 OLD_TARGET', hex(repo['AIDL_OLD']), hex(e.need(AIDL_BASE)['value']),
            cmp(hex(repo['AIDL_OLD']), hex(e.need(AIDL_BASE)['value']))),
        Res('libswdapaidl.so 补丁代码放置地址 HOOK_AT', hex(repo['AIDL_HOOK_AT']), hex(at),
            cmp(hex(repo['AIDL_HOOK_AT']), hex(at)),
            '代码段空白 0x%x..0x%x，可放 %d 字节；hook.bin %d 字节%s' %
            (end, nxt, nxt - end, len(hook), '' if zero else '，但空白区不全为 0')),
    ]
    return out, dict(slot=slot, old=e.need(AIDL_BASE)['value'], vtable=vt, idx=idx, idx1=idx + 1,
                     hook_at=at, free=[end, nxt], fits=at + len(hook) <= nxt and zero)


def scan_dms(e, repo):
    out = []
    vt, slot, idx, nslots = vtable_slot(e, DMS_CLS, DMS_FN)
    if slot is None:
        out.append(Res('libdmshal_dolby.so 虚表槽（getIntParams）', hex(repo['DMS_SLOT']), None, '需人工',
                       '在 %s 的虚表里没找到指向 %s 的槽' % (DMS_CLS, DMS_FN)))
        return out, None
    end, nxt, zero = e.free_tail()
    hook = open(os.path.join(ROOT, 'patch', 'out', 'hook_dms.bin'), 'rb').read()
    at = repo['DMS_HOOK_AT'] if 0 <= repo['DMS_HOOK_AT'] - end and \
        repo['DMS_HOOK_AT'] + len(hook) <= nxt else align(end, 16)
    # BSS：变量区末尾加 16 字节（g_hidl / g_skip）
    bss = [p for p in e.segs() if p['type'] == 1 and p['fsz'] == 0]
    bss = bss[0] if bss else None
    out += [
        Res('libdmshal_dolby.so 虚表基址 _ZTV…DmsHalAidl', hex(repo['DMS_VT']), hex(vt), cmp(hex(repo['DMS_VT']), hex(vt))),
        Res('libdmshal_dolby.so 槽序号（“第几个虚函数”按 0 起数）', str(repo['DMS_IDX']),
            '%d（0 起）/ %d（1 起，共 %d 槽）' % (idx, idx + 1, nslots),
            '一致' if repo['DMS_IDX'] in (idx, idx + 1) else '已自动定位'),
        Res('libdmshal_dolby.so 槽地址 DMS_SLOT', hex(repo['DMS_SLOT']), hex(slot), cmp(hex(repo['DMS_SLOT']), hex(slot))),
        Res('libdmshal_dolby.so 原函数 DMS_OLD', hex(repo['DMS_OLD']), hex(e.need(DMS_FN)['value']),
            cmp(hex(repo['DMS_OLD']), hex(e.need(DMS_FN)['value']))),
        Res('libdmshal_dolby.so 补丁代码放置地址 DMS_HOOK_AT', hex(repo['DMS_HOOK_AT']), hex(at),
            cmp(hex(repo['DMS_HOOK_AT']), hex(at)),
            '代码段空白 0x%x..0x%x，可放 %d 字节；hook_dms.bin %d 字节' % (end, nxt, nxt - end, len(hook))),
        Res('libdmshal_dolby.so 变量区 .bss', '0x%x+0x%x' % (repo['DMS_BSS'], repo['DMS_BSS_SZ']),
            None if not bss else '0x%x+0x%x' % (bss['va'], bss['msz']),
            '需人工' if not bss else cmp('0x%x+0x%x' % (repo['DMS_BSS'], repo['DMS_BSS_SZ']),
                                         '0x%x+0x%x' % (bss['va'], bss['msz']))),
    ]
    return out, dict(slot=slot, old=e.need(DMS_FN)['value'], vtable=vt, idx=idx, idx1=idx + 1,
                     hook_at=at, hook_sz=len(hook), free=[end, nxt],
                     fits=at + len(hook) <= nxt and zero,
                     bss=None if not bss else [bss['va'], bss['msz']])


AC4_OPEN = '_ZN5dolby12Ac4DecClient11ac4dec_openEP19tAc4DecoderExternal'
AC4_PROC = '_ZN7android12C2SoftAc4Dec7processERKNSt3__110unique_ptrI6C2WorkNS1_14default_deleteIS3_EEEERKNS1_10shared_ptrI11C2BlockPoolEE'
AC4_PCOUT = '_ZN5dolby12Ac4DecClient16processac4outputEP7AC4EXECPv'
AC4_CLIENT_PROC = '_ZN5dolby12Ac4DecClient14ac4dec_processEP19tAc4DecoderExternalPv'
LIMIT_TO = '_ZN25C2ParamFieldValuesBuilderIjE7limitToERK16C2SupportedRangeIjE'
AC4_WQ = 'ac4dec_wrapper_query_memory'
AC4_WO = 'ac4dec_wrapper_open'
AC4_WD = 'ac4dec_wrapper_decode'


def scan_ac4(e, repo):
    """返回 (结论列表, 派生常量)；任何一项定位不到都给 None，由调用方标“需人工”"""
    out, d = [], {}
    P_ = e.plt

    def site_in(fn_name, plt_name):
        fn = e.need(fn_name)
        pv = e.plt_of(plt_name)
        if pv is None:
            return None
        hits = bl_sites(e, fn, pv)
        return hits[0] if len(hits) == 1 else None

    # 1) AC4 调 E-AC3 同名函数（initexecparams / displaybanner）
    for label, nm, rep in (('initexecparams', 'initexecparams', repo['AC4DEC_FIX'][0]),
                           ('displaybanner', 'displaybanner', repo['AC4DEC_FIX'][1])):
        fn = e.need(AC4_OPEN)
        pv = e.plt_of(nm)
        hits = [] if pv is None else bl_sites(e, fn, pv)
        at = hits[0] if len(hits) == 1 else None
        to = e.need(nm)['value'] if e.sym(nm) else None
        ok = at is not None and to is not None
        d[label] = dict(at=at, old_bytes=None if at is None else e.b[e.va2off(at):e.va2off(at) + 4].hex(),
                        to=to)
        out.append(Res('AC4DEC_FIX %s 调用点' % label, hex(rep[0]), None if at is None else hex(at),
                       '需人工' if not ok else cmp(hex(rep[0]), hex(at)),
                       '原字节 %s → 改为直接 bl 到本库 0x%x' %
                       ('?' if at is None else e.b[e.va2off(at):e.va2off(at) + 4].hex(), to or 0)))

    # 2) 8 处入口表跳转
    mc = repo['AC4_MC']
    # 0/1: wrapper 里对 query_mem 的 bl
    for slot, fn_name, rep in ((0, AC4_WQ, mc[0]), (1, AC4_WO, mc[1])):
        at = site_in(fn_name, 'dlb_ac4dec_v2_query_mem')
        d['mc%d' % slot] = dict(at=at, old_bytes=None if at is None else e.b[e.va2off(at):e.va2off(at) + 4].hex())
        out.append(Res('AC4_MC[%d] %s → bl query_mem' % (slot, fn_name), hex(rep[0]),
                       None if at is None else hex(at), '需人工' if at is None else cmp(hex(rep[0]), hex(at)),
                       '在 %s 里找到 %s 处 bl' % (fn_name, '1' if at is not None else '0/多')))

    # 5: wrapper_decode 里对 decode 的 bl
    at = site_in(AC4_WD, 'dlb_ac4dec_v2_decode')
    d['mc5'] = dict(at=at, old_bytes=None if at is None else e.b[e.va2off(at):e.va2off(at) + 4].hex())
    out.append(Res('AC4_MC[5] ac4dec_wrapper_decode → bl decode', hex(mc[5][0]),
                   None if at is None else hex(at), '需人工' if at is None else cmp(hex(mc[5][0]), hex(at)),
                   '在 %s 里找到 %d 处 bl' % (AC4_WD, 0 if at is None else 1)))

    # 6: ac4dec_process 里对 processac4output 的 bl
    at = site_in(AC4_CLIENT_PROC, 'processac4output') or site_in(AC4_CLIENT_PROC, '_ZN5dolby12Ac4DecClient16processac4outputEP7AC4EXECPv')
    d['mc6'] = dict(at=at, old_bytes=None if at is None else e.b[e.va2off(at):e.va2off(at) + 4].hex())
    out.append(Res('AC4_MC[6] ac4dec_process → bl processac4output', hex(mc[6][0]),
                   None if at is None else hex(at), '需人工' if at is None else cmp(hex(mc[6][0]), hex(at)),
                   '在 %s 里找到 %s 处 bl' % (AC4_CLIENT_PROC, '1' if at is not None else '0/多')))

    # 4: C2SoftAc4Dec::process 里 blr x8（虚表 0x98），前面是 ldr x8,[x20]; mov x0,x20; ldr x8,[x8,#0x98]
    fn = e.need(AC4_PROC)
    pat = [0xf9400288, 0xaa1403e0, 0xf9404d08, 0xd63f0100]
    sites = [va for va in range(fn['value'], fn['value'] + fn['size'] - 12, 4)
             if [e.word(va + 4 * k) for k in range(4)] == pat]
    at = sites[0] + 12 if len(sites) == 1 else None
    d['mc4'] = dict(at=at, old_bytes=None if at is None else e.b[e.va2off(at):e.va2off(at) + 4].hex(),
                    ctx=sites[0] if len(sites) == 1 else None)
    out.append(Res('AC4_MC[4] C2SoftAc4Dec::process 虚表 0x98 调用', hex(mc[4][0]),
                   None if at is None else hex(at), '需人工' if at is None else cmp(hex(mc[4][0]), hex(at)),
                   '找到 %d 处 ldr x8,[x20]/mov x0,x20/ldr x8,[x8,#0x98]/blr x8' % len(sites)))

    # 3: Ac4DynamicConfig 虚表里指向“mov w0,#2”那段的槽（仓库注释里的 0x78 是相对第一个虚函数）
    vt = e.sym('_ZTVN5dolby16Ac4DynamicConfigE')
    orig3 = bytes.fromhex(mc[3][1])
    cands3 = []
    if vt:
        for i in range((vt['size'] - 16) // 8):
            r = e.slot_target(vt['value'] + 16 + 8 * i)
            if not r or not r['va']:
                continue
            for skip in (0, 4):                    # 有些桩前面多一条 bti
                o = e.va2off(r['va'] + skip)
                if e.b[o:o + 4] == orig3:
                    cands3.append((i, r['va'], skip))
    at3 = None
    if len(cands3) == 1:
        at3 = cands3[0][1] + cands3[0][2]
    d['mc3'] = dict(at=at3, old_bytes=mc[3][1], vtable=vt['value'] if vt else None,
                    cands=[(i, hex(v)) for i, v, _ in cands3])
    out.append(Res('AC4_MC[3] Ac4DynamicConfig 虚表里回答声道数的槽', hex(mc[3][0]),
                   None if at3 is None else hex(at3),
                   '需人工' if at3 is None else cmp(hex(mc[3][0]), hex(at3)),
                   '虚表 0x%x 共 %s 个槽，命中 %d 个' %
                   (vt['value'] if vt else 0, (vt['size'] - 16) // 8 if vt else 0, len(cands3))))

    # 2: wrapper_decode 里 ldr w3,[x9,x8,lsl #2]
    w2 = int.from_bytes(bytes.fromhex(mc[2][1]), 'little')
    hits = find_word(e, e.need(AC4_WD), w2)
    at = hits[0] if len(hits) == 1 else None
    d['mc2'] = dict(at=at, old_bytes=mc[2][1])
    out.append(Res('AC4_MC[2] wrapper_decode 里按环绕模式查表', hex(mc[2][0]),
                   None if at is None else hex(at), '需人工' if at is None else cmp(hex(mc[2][0]), hex(at)),
                   '在函数里找到 %d 处同一条指令' % len(hits)))

    # 7: IntfImpl 构造里把 channel-count 上限写进 C2SupportedRange 的那条 stur q0
    #    特征：stur q0,[x29,#-imm] 紧跟 bl limitTo，且 q0 常量来自 rodata（min,max,step）
    lim = e.plt_of(LIMIT_TO)
    cand7 = []
    if lim:
        for lo, hi in e.text():
            for va in range(lo + 4, hi, 4):
                if bl_target(e, va) != lim:
                    continue
                dd = dec_stur_q(e.word(va - 4))
                if not dd or dd[0] != 0:          # 必须是 stur q0
                    continue
                c = q0_const(e, va - 4)
                if c is None:
                    continue
                try:
                    vals = struct.unpack_from('<4I', e.b, e.va2off(c))
                except Exception:
                    continue
                cand7.append((va - 4, c, vals[:3]))
    pref = [x for x in cand7 if x[2][1] in (6, 8, 12)] or cand7
    at7 = pref[0][0] if len(pref) == 1 else None
    mx = pref[0][2][1] if len(pref) == 1 else None
    d['mc7'] = dict(at=at7, old_bytes=mc[7][1], rodata=None if len(pref) != 1 else pref[0][1],
                    max_ch=mx, cands=[(hex(a), hex(c), v) for a, c, v in cand7])
    out.append(Res('AC4_MC[7] IntfImpl 里 channel-count 上限（C2SupportedRange.max）', hex(mc[7][0]),
                   None if at7 is None else hex(at7),
                   '需人工' if at7 is None else cmp(hex(mc[7][0]), hex(at7)),
                   '候选 %d 个；原库上限=%s，常量在 rodata %s' %
                   (len(cand7), mx, hex(pref[0][1]) if len(pref) == 1 else '-')))

    # 房间常量与客户端容量修正（整条指令替换，按原指令在所属函数里找）
    fn = e.need(AC4_PROC)
    w = int.from_bytes(bytes.fromhex(repo['AC4_ROOM'][1]), 'little')
    hits = find_word(e, fn, w)
    d['room'] = dict(at=hits[0] if len(hits) == 1 else None)
    out.append(Res('AC4_ROOM 输出缓冲余量', hex(repo['AC4_ROOM'][0]),
                   None if len(hits) != 1 else hex(hits[0]),
                   '需人工' if len(hits) != 1 else cmp(hex(repo['AC4_ROOM'][0]), hex(hits[0])),
                   '在 process 里找到 %d 处同一条指令' % len(hits)))

    loc = {
        0: ('calloc 大小 16→128', AC4_OPEN),
        1: ('processac4output 栈帧 -0x60→-0xa0', AC4_PCOUT),
        2: ('processac4output 恢复栈帧 +0x60→+0xa0', AC4_PCOUT),
        3: ('指针表基址 add x13,sp,#8→#0x60', AC4_PCOUT),
        4: ('指针表清零 stp [sp,#8]→[sp,#0x60]', AC4_PCOUT),
        5: ('指针表基址 add x10,sp,#8→#0x60', AC4_PCOUT),
        6: ('指针表基址 add x12,sp,#8→#0x60', AC4_PCOUT),
    }
    for i, rep in enumerate(repo['AC4_CLIENT_FIX']):
        label, fn_name = loc[i]
        w = int.from_bytes(bytes.fromhex(rep[1]), 'little')
        hits = find_word(e, e.need(fn_name), w)
        at = hits[0] if len(hits) == 1 else None
        d['cf%d' % i] = dict(at=at, old=rep[1], new=rep[2])
        out.append(Res('AC4_CLIENT_FIX[%d] %s' % (i, label), hex(rep[0]),
                       None if at is None else hex(at), '需人工' if at is None else cmp(hex(rep[0]), hex(at)),
                       '在 %s 里找到 %d 处同一条指令' % (fn_name, len(hits))))

    # 补丁代码放不放得下
    end, nxt, zero = e.free_tail()
    hook = open(os.path.join(ROOT, 'patch', 'out', 'hook_ac4.bin'), 'rb').read()
    at = repo['AC4_HOOK_AT'] if end <= repo['AC4_HOOK_AT'] and repo['AC4_HOOK_AT'] + len(hook) <= nxt else align(end, 16)
    out.append(Res('AC4_HOOK_AT 补丁代码放置地址', hex(repo['AC4_HOOK_AT']), hex(at),
                   cmp(hex(repo['AC4_HOOK_AT']), hex(at)) if at + len(hook) <= nxt and zero else '需人工',
                   '代码段空白 0x%x..0x%x，可放 %d 字节；hook_ac4.bin %d 字节%s' %
                   (end, nxt, nxt - end, len(hook), '' if zero else '，空白区不全为 0')))
    d['hook'] = dict(at=at, free=[end, nxt], fits=at + len(hook) <= nxt and zero, size=len(hook))
    return out, d


def scan_player(lib, e, repo, which):
    out = []
    end, nxt, zero = e.free_tail()
    if which == 'nuplayer':
        code = open(os.path.join(ROOT, 'patch', 'out', 'nuplayer.bin'), 'rb').read()
        at = repo['NUPLAYER_AT'] if end <= repo['NUPLAYER_AT'] and repo['NUPLAYER_AT'] + len(code) <= nxt else align(end, 16)
        old, = struct.unpack('<I', bytes.fromhex('68074939'))
        hits = [va for va in range(0x0, len(e.b) - 3) if e.b[va:va + 4] == bytes.fromhex('68074939')]
        out.append(Res('libmediaplayerservice.so 补丁代码放置地址', hex(repo['NUPLAYER_AT']), hex(at),
                       cmp(hex(repo['NUPLAYER_AT']), hex(at)),
                       '代码段空白 0x%x..0x%x，nuplayer.bin %d 字节' % (end, nxt, len(code))))
        out.append(Res('libmediaplayerservice.so 调用点 ldrb w8,[x27,#0x241]', hex(repo['NUPLAYER_CALL']),
                       None if len(hits) != 1 else hex(hits[0]),
                       '需人工' if len(hits) != 1 else cmp(hex(repo['NUPLAYER_CALL']), hex(hits[0])),
                       '全文找到 %d 处（含数据段误命中也算），1 处才算自动' % len(hits)))
        return out, dict(at=at, call=hits[0] if len(hits) == 1 else None, free=[end, nxt], fits=True)
    # liboplusmediaplayerservice.so：两处 cbz 只能靠上下文，这里只做结构体检
    hits = [va for va in range(0, len(e.b) - 3)
            if e.b[va:va + 4] in (bytes.fromhex('00030034'), bytes.fromhex('e0040034'))]
    out.append(Res('liboplusmediaplayerservice.so 两处 cbz', '0x1b454 / 0x1bdfc', None, '需人工',
                   '按“相等才跳”改成“一定跳”；换了版本要在 AC3 解码器创建处重新定位，参考 build.py PLAYER_FIX 注释'))
    return out, dict(cbz=hits, free=list(e.free_tail())[:2])


# ---------------------------------------------------------------- 地址表（给 emit.py 生成 .ld 用）
def addr_tables(e, lib, plan):
    """把 .ld 里那一串符号地址按目标库重新算一遍"""
    t = {}
    if lib == 'libswdapaidl.so':
        t['orig_set_output_device'] = e.need(AIDL_BASE)['value']
        t['dap_ctx_vtable'] = e.need(AIDL_CLS)['value'] + 0x10
    elif lib == 'libdmshal_dolby.so':
        t['orig_get_int_params'] = e.need(DMS_FN)['value']
        t['hidl_connect'] = e.need('_ZN5dolby10DmsHalHidl14connectServiceEv')['value']
        t['hidl_get_int_param'] = e.need('_ZN5dolby10DmsHalHidl11getIntParamEiPl')['value']
        t['sys_prop_get'] = e.plt_of('__system_property_get')
        b = [p for p in e.segs() if p['type'] == 1 and p['fsz'] == 0][0]
        t['g_hidl'] = b['va'] + b['msz']
        t['g_skip'] = t['g_hidl'] + 8
        t['bss_va'], t['bss_msz'] = b['va'], b['msz']
    elif lib == 'libcodec2_soft_ac4dec_dolby.so':
        for k, nm in (('orig_query_mem', 'dlb_ac4dec_v2_query_mem'),
                      ('orig_decode', 'dlb_ac4dec_v2_decode'),
                      ('memcpy', 'memcpy'), ('memset', 'memset'),
                      ('log_print', '__android_log_print'),
                      ('sys_prop_get', '__system_property_get')):
            t[k] = e.plt_of(nm)
        t['orig_get_oamd'] = e.need('dlb_ac4dec_v2_dec_get_oamd_data')['value']
        t['orig_processac4output'] = e.need(AC4_PCOUT)['value']
        t['client_open'] = e.need(AC4_OPEN)['value']
        t['client_close'] = e.need('_ZN5dolby12Ac4DecClient12ac4dec_closeEP19tAc4DecoderExternalPv')['value']
    elif lib == 'libmediaplayerservice.so':
        t['property_get_int32'] = e.plt_of('__android_property_get_int32') or \
            e.plt_of('_Z24android_property_get_int32PKc')
    st = ''
    if plan:
        for k, v in t.items():
            if isinstance(v, int):
                st += '%s = 0x%x;\n' % (k, v)
    return t, st


# ---------------------------------------------------------------- 配置文件
def _facts(b):
    t = b.decode('utf-8', 'replace')
    return dict(txt=t,
                ndk=re.findall(r'<version>(\d+)</version>', t),
                names=re.findall(r'<name>([^<]+)</name>', t))


def scan_xml(kind, target, stock_sha, module_b, label):
    """kind: manifest（framework manifest，比 vendor-ndk 与 hal 条目）
             dolby（比杜比标记是否齐全）"""
    p = os.path.join(target, label)
    if not os.path.exists(p):
        return Res(label, '0x' + stock_sha[:12] + '…', None, '缺文件',
                   '目标机没有这个文件，或 collect.sh 没提取到')
    b = open(p, 'rb').read()
    h = sha(b)
    if h == stock_sha:
        return Res(label, '0x' + stock_sha[:12] + '…', '0x' + h[:16] + '…', '一致',
                   '就是 PJZ110 基线原文件，模块里的版本可直接用')
    mine, theirs = _facts(module_b), _facts(b)
    if kind == 'manifest':
        lost_ndk = [v for v in mine['ndk'] if v not in theirs['ndk']]
        lost_hal = [n for n in mine['names'] if n not in theirs['names']]
        ok = not lost_ndk and not lost_hal
        note = '模块会整体替换 framework manifest；'
        note += 'vendor-ndk 版本与 hal 条目都对得上' if ok else \
                '缺 vendor-ndk %s、hal %s' % (lost_ndk or '无', lost_hal or '无')
        return Res(label, '0x' + stock_sha[:12] + '…', '0x' + h[:16] + '…',
                   '一致' if ok else '需合并', note)
    markers = {'drm': ['vendor.dolby.dms', 'vendor.dolby.hardware.dms'],
               'effects': ['libswdapaidl.so', 'name="dap"'],
               'blob': ['dolby']}[kind]
    lost = [m for m in markers if m not in theirs['txt']]
    note = '已有 %d/%d 个杜比标记' % (len(markers) - len(lost), len(markers))
    if lost:
        note += '，缺：%s；把模块版本里的杜比条目并进来' % '、'.join(lost)
    return Res(label, '0x' + stock_sha[:12] + '…', '0x' + h[:16] + '…',
               '一致' if not lost else '需合并', note)


# ---------------------------------------------------------------- 主流程
AC4DEC_FIX_BYTES = {'initexecparams': '89340094', 'displaybanner': '50340094'}

REPO = dict(
    AIDL_VT=0x48008, AIDL_SLOT=0x48030, AIDL_IDX=4, AIDL_OLD=0x1f3a0, AIDL_HOOK_AT=0x45240,
    DMS_VT=0x10008, DMS_SLOT=0x10060, DMS_IDX=9, DMS_OLD=0x9250, DMS_HOOK_AT=0xf280,
    DMS_BSS=0x14000, DMS_BSS_SZ=0xb0,
    AC4_HOOK_AT=0x2e25c0,
    AC4DEC_FIX=[(0x2cf3cc, '89340094', 0x2d1470), (0x2cf4f0, '50340094', 0x2d1400)],
    AC4_MC=[(0x2d017c, '51310094', 'bl', 0), (0x2d04e0, '78300094', 'bl', 4),
            (0x2d0af8, '237968b8', 'bl', 8), (0x2cf234, '40008052', 'b', 12),
            (0x2d2514, '00013fd6', 'bl', 16), (0x2d0dd8, '562e0094', 'bl', 20),
            (0x2cfeec, 'b1310094', 'bl', 24), (0x2d4578, 'a003993c', 'bl', 28)],
    AC4_ROOM=(0x2d24f8, '095b8492', '09229a92'),
    AC4_CLIENT_FIX=[(0x2cf548, '01028052', '01108052'), (0x2cf684, 'ff8301d1', 'ff8302d1'),
                    (0x2cfa08, 'ff830191', 'ff830291'), (0x2cf728, 'ed230091', 'ed830191'),
                    (0x2cf72c, 'ffff00a9', 'ff7f06a9'), (0x2cf738, 'ea230091', 'ea830191'),
                    (0x2cf7b4, 'ec230091', 'ec830191')],
    NUPLAYER_AT=0x17e580, NUPLAYER_CALL=0xd62d8,
)

FILES = [
    ('libswdapaidl.so', 'system/vendor/lib64/soundfx/libswdapaidl.so'),
    ('libdmshal_dolby.so', 'system/system_ext/lib64/dolbyaidl/libdmshal_dolby.so'),
    ('libcodec2_soft_ac4dec_dolby.so', 'system/system_ext/lib64/dolbyaidl/libcodec2_soft_ac4dec_dolby.so'),
    ('libdlbdsservice_dolby.so', 'system/system_ext/lib64/dolbyaidl/libdlbdsservice_dolby.so'),
    ('liboplusmediaplayerservice.so', None),
    ('libmediaplayerservice.so', None),
]


def load_zip():
    if not os.path.exists(SRC):
        return None
    return zipfile.ZipFile(SRC)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--target', default=os.path.join(HERE, 'target'))
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('--out', default=os.path.join(HERE, 'out'))
    a = ap.parse_args()
    target = a.target
    if a.self_test:
        target = os.path.join(HERE, 'target_selftest')
        os.makedirs(target, exist_ok=True)
        z = load_zip()
        for flat, zp in FILES:
            if zp:
                open(os.path.join(target, flat), 'wb').write(z.read(zp))
        for name, zp in (('manifest.xml', 'early/vintf/system_ext/etc/vintf/manifest.xml'),
                         ('android.hardware.drm-service.clearkey.xml',
                          'early/vintf/vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml'),
                         ('audio_effects_config.xml', 'system/odm/etc/audio_effects_config.xml')):
            open(os.path.join(target, name), 'wb').write(z.read(zp))
    os.makedirs(a.out, exist_ok=True)
    z = load_zip()
    res, plan = [], {}
    for flat, zp in FILES:
        p = os.path.join(target, flat)
        if not os.path.exists(p):
            res.append(Res(flat, '-', None, '缺文件', 'port/target 里没有 %s（%s）' % (flat, zp or '需从目标机提取')))
            continue
        b = open(p, 'rb').read()
        base = z.read(zp) if (z and zp) else None
        same = base is not None and sha(base) == sha(b)
        res.append(Res(flat + ' 是否与 PJZ110 基线相同', '0x' + (sha(base)[:12] if base else '?') + '…',
                       '0x' + sha(b)[:12] + '…', '一致' if same else ('已自动定位' if base else '需人工'),
                       '同一个库版本，偏移可直接用' if same else ('版本不同，下面按符号重新定位' if base else '没有基线可比，只做结构检查')))
        e = Elf(b, flat)
        try:
            if flat == 'libswdapaidl.so':
                r, d = scan_aidl(e, REPO); plan['aidl'] = d
            elif flat == 'libdmshal_dolby.so':
                r, d = scan_dms(e, REPO); plan['dms'] = d
            elif flat == 'libcodec2_soft_ac4dec_dolby.so':
                r, d = scan_ac4(e, REPO); plan['ac4'] = d
            elif flat == 'libmediaplayerservice.so':
                r, d = scan_player(flat, e, REPO, 'nuplayer'); plan['nuplayer'] = d
            elif flat == 'liboplusmediaplayerservice.so':
                r, d = scan_player(flat, e, REPO, 'player'); plan['player'] = d
            else:
                r, d = [], {}
            res += r
        except Exception as ex:                      # 单个库失败不影响别的库
            res.append(Res(flat + ' 解析', '-', None, '需人工', '解析失败：%r' % (ex,)))
        try:
            t, ld = addr_tables(e, flat, True)
            plan.setdefault('addr', {})[flat] = {k: (hex(v) if isinstance(v, int) else v)
                                                 for k, v in t.items()}
            plan.setdefault('ld', {})[flat] = ld
        except Exception as ex:
            res.append(Res(flat + ' 地址表', '-', None, '需人工', '算不出 .ld：%r' % (ex,)))
    # 配置文件
    early = 'early/vintf/'
    mods = {}
    if z:
        for n, zp in (('manifest.xml', 'early/vintf/system_ext/etc/vintf/manifest.xml'),
                      ('android.hardware.drm-service.clearkey.xml',
                       'early/vintf/vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml'),
                      ('audio_effects_config.xml', 'system/odm/etc/audio_effects_config.xml')):
            try:
                mods[n] = z.read(zp)
            except KeyError:
                pass
    res.append(scan_xml('manifest', target,
                        '9e43a7c680edb0fb0da3fbe18ae72ccc77ecf7b189e319bb777fe339ba40d9ee',
                        mods.get('manifest.xml', b''), 'manifest.xml'))
    res.append(scan_xml('drm', target,
                        '287c7bb198db160e2f2f43f2ad8e252e45994232b9e49defeb7f435de00592e0',
                        mods.get('android.hardware.drm-service.clearkey.xml', b''),
                        'android.hardware.drm-service.clearkey.xml'))
    res.append(scan_xml('effects', target,
                        'f80ad6eff3f9ea5de7e7500ba8159df2d02052b37d031d8f35e1475603664eea',
                        mods.get('audio_effects_config.xml', b''), 'audio_effects_config.xml'))

    # 报告
    cnt = {}
    for r in res:
        cnt[r.status] = cnt.get(r.status, 0) + 1
    lines = ['# 移植扫描报告', '',
             '目标目录：`%s`' % target, '',
             '结论汇总：' + '，'.join('%s %d 项' % (k, v) for k, v in sorted(cnt.items())), '',
             '| 项目 | 仓库现值 | 目标机 | 结论 | 说明 |', '|---|---|---|---|---|']
    for r in res:
        lines.append('| %s | %s | %s | %s | %s |' % (r.what, r.repo, r.target if r.target else '-',
                                                     r.status, r.note.replace('|', '/')))
    lines += ['', '## 怎么用', '',
              '1. `✅一致`：目标机就是这套库/配置，仓库现值可直接用。',
              '2. `已自动定位`：偏移变了但能按符号唯一确定，下一步用 `port/emit.py` 生成新常量并重编补丁代码。',
              '3. `需人工`：目标版本结构变了（或找不到唯一位置），要在真机库上人工核对，参考 `port/README.md`。', '']
    open(os.path.join(a.out, 'report.md'), 'w').write('\n'.join(lines))
    json.dump(plan, open(os.path.join(a.out, 'plan.json'), 'w'), ensure_ascii=False, indent=1, default=str)
    print('\n'.join(lines[:12]))
    print('...')
    print('报告：%s' % os.path.join(a.out, 'report.md'))
    print('派生常量：%s' % os.path.join(a.out, 'plan.json'))
    bad = [r for r in res if r.status in ('需人工', '缺文件')]
    return 1 if bad and not a.self_test else 0


if __name__ == '__main__':
    sys.exit(main())
