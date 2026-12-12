# 一个很小的 AArch64 解释器：把补丁代码反汇编后一条条执行，用来在电脑上检查成品里的机器码。
# 只实现补丁代码用到的普通整数指令；遇到没实现的指令就停下报错，不会悄悄跳过。
import glob, os, re, subprocess, tempfile


def _find_ndk_bin():
    if os.environ.get('NDK_BIN'):
        return os.environ['NDK_BIN']
    for env in ('ANDROID_NDK_HOME', 'ANDROID_NDK_ROOT'):
        if os.environ.get(env):
            found = sorted(glob.glob(os.path.join(os.environ[env], 'toolchains', 'llvm', 'prebuilt', '*', 'bin')))
            if found:
                return found[0]
    return 'F:/sdk/android/ndk/29.0.14206865/toolchains/llvm/prebuilt/windows-x86_64/bin'


BIN = _find_ndk_bin()
EXE = '.exe' if os.path.exists(os.path.join(BIN, 'llvm-objdump.exe')) else ''
M64 = (1 << 64) - 1
RET = 0xEEEE


def load(raw_bytes, start):
    """反汇编一段字节（代码在节之外，所以先单独取出来），返回 {地址: (指令, 参数)}"""
    code = {}
    with tempfile.TemporaryDirectory() as t:
        raw, elf = os.path.join(t, 'a.bin'), os.path.join(t, 'a.o')
        open(raw, 'wb').write(raw_bytes)
        subprocess.run([os.path.join(BIN, 'llvm-objcopy' + EXE), '-I', 'binary', '-O', 'elf64-littleaarch64',
                        '--rename-section=.data=.text,code', raw, elf], check=True)
        txt = subprocess.run([os.path.join(BIN, 'llvm-objdump' + EXE), '-d', '--no-show-raw-insn', '-M', 'no-aliases',
                              elf], capture_output=True, text=True, check=True).stdout
    for l in txt.splitlines():
        m = re.match(r'^\s+([0-9a-f]+):\s+(\S+)\s*(.*?)(?:\s*//.*)?$', l)
        if m:
            op, ar = m[2], re.sub(r'\s*<.*?>', '', m[3]).strip()
            if op in ('b', 'bl', 'cbz', 'cbnz', 'tbz', 'tbnz', 'adr', 'adrp') or op.startswith('b.'):
                *h, t = ar.split(', ')
                if op == 'adrp':   # 按 0 地址反汇编时页基址是 off 所在页；真正的页要按 start+off 算（start 不一定页对齐）
                    pc0 = int(m[1], 16)
                    tgt = int(t, 16) - (pc0 & ~0xfff) + ((start + pc0) & ~0xfff)
                else:
                    tgt = int(t, 16) + start
                ar = ', '.join(h + [hex(tgt & M64)])
            off = int(m[1], 16)
            w = int.from_bytes(raw_bytes[off:off + 4], 'little')
            if (w & 0x3b200c00) == 0x38200800 and not (w >> 12 & 1):  # NDK llvm-objdump -M no-aliases 会把 S=0 印成 lsl #size
                ar = re.sub(r'(lsl|uxtw|sxtw) #\d+', r'\1 #0', ar)
            code[start + off] = (op, ar)
    assert sorted(code) == list(range(start, start + len(raw_bytes), 4)), '有没认出来的指令'
    return code


def s64(v):
    return v - (1 << 64) if v >> 63 else v


def imm(t):
    return int(t.lstrip('#'), 0)


def split(ar):
    return [t.strip() for t in re.split(r',\s*(?![^\[]*\])', ar)] if ar else []


class Cpu:
    """stubs：{地址: 函数(cpu) -> 返回值或 None}，代表库里原有的函数；其余地址按代码执行"""

    def __init__(s, code, stubs):
        s.code, s.stubs = code, stubs
        s.x = [0xdead0000 + i for i in range(31)]
        s.sp = 0x7fff0000
        s.mem = {}
        s.steps = 0
        s.N = s.Z = s.V = s.C = 0
        s.seen = set()

    # ---- 内存和寄存器 ----
    def rd(s, a, n):
        return int.from_bytes(bytes(s.mem.get(a + i, 0) for i in range(n)), 'little')

    def wr(s, a, v, n):
        for i, b in enumerate((v & ((1 << 8 * n) - 1)).to_bytes(n, 'little')):
            s.mem[a + i] = b

    def put(s, a, data):
        for i, b in enumerate(data):
            s.mem[a + i] = b

    def cstr(s, a):
        out = bytearray()
        while s.mem.get(a, 0):
            out.append(s.mem[a]); a += 1
        return out.decode('latin1')

    def g(s, r):
        if r in ('xzr', 'wzr'):
            return 0
        if r in ('sp', 'wsp'):
            return s.sp
        v = s.x[int(r[1:])]
        return v if r[0] == 'x' else v & 0xffffffff

    def p(s, r, v):
        if r in ('xzr', 'wzr'):
            return
        if r == 'sp':
            s.sp = v & M64
        else:
            s.x[int(r[1:])] = v & (M64 if r[0] == 'x' else 0xffffffff)

    def width(s, r):
        return 64 if r[0] == 'x' or r == 'sp' else 32

    # ---- 寻址：返回 (地址, 执行后基址寄存器要写回的值或 None) ----
    def addr(s, t, post=None):
        m = re.match(r'\[(\w+)(?:, (#-?\w+|[xw]\d+)(?:, (lsl|uxtw|sxtw) #(\d+))?)?\](!?)$', t)
        assert m, t
        base = s.g(m[1])
        off = 0
        if m[2]:
            if m[2][0] == '#':
                off = imm(m[2])
            else:
                v = s.g(m[2])
                if m[3] == 'sxtw':
                    v = s64(v << 32) >> 32
                off = v << int(m[4] or 0)
        if post is not None:
            return base & M64, (m[1], base + imm(post))
        a = (base + off) & M64
        return a, ((m[1], a) if m[5] else None)

    def setflags(s, a, b, r, w, sub):
        mask = (1 << w) - 1
        r &= mask
        s.N = r >> (w - 1)
        s.Z = int(r == 0)
        if sub:
            s.C = int((a & mask) >= (b & mask))
            s.V = (((a ^ b) & (a ^ r)) >> (w - 1)) & 1
        else:
            s.C = int((a & mask) + (b & mask) > mask)
            s.V = ((~(a ^ b) & (a ^ r)) >> (w - 1)) & 1

    def cond(s, c):
        t = {'eq': s.Z, 'ne': not s.Z, 'hs': s.C, 'cs': s.C, 'lo': not s.C, 'cc': not s.C, 'mi': s.N, 'pl': not s.N,
             'hi': s.C and not s.Z, 'ls': not s.C or s.Z, 'ge': s.N == s.V, 'lt': s.N != s.V,
             'gt': not s.Z and s.N == s.V, 'le': s.Z or s.N != s.V, 'al': True}
        return bool(t[c])

    def operand2(s, a, i, w):
        """第 i 个操作数（立即数或寄存器，可带移位）"""
        if a[i][0] == '#':
            v = imm(a[i])
            if len(a) > i + 1:
                k, n = a[i + 1].split()
                assert k == 'lsl'
                v <<= imm(n)
            return v
        v = s.g(a[i])
        if len(a) > i + 1:
            k, *n = a[i + 1].split()      # 扩展可以不带移位量，例如 uxtb
            n = imm(n[0]) if n else 0
            mask = (1 << w) - 1
            if k == 'lsl':
                v = (v << n) & mask
            elif k == 'lsr':
                v >>= n
            elif k == 'asr':
                v = (s64(v << (64 - w)) >> (64 - w + n)) & mask
            elif k == 'uxtw':
                v = (v & 0xffffffff) << n
            elif k == 'uxtb':
                v = (v & 0xff) << n
            elif k == 'uxth':
                v = (v & 0xffff) << n
            elif k == 'sxtw':
                v = (s64((v & 0xffffffff) << 32) >> 32) << n
            else:
                raise SystemExit('没实现的移位 ' + k)
        return v

    def call(s, target, ret):
        if target in s.stubs:
            assert s.sp % 16 == 0, '调用时栈没对齐'
            r = s.stubs[target](s)
            for i in range(0, 19):     # 被调函数会弄脏这些寄存器
                s.x[i] = 0xbad00000 + i
            s.x[0] = (r & M64) if r is not None else 0xbad1
            s.N, s.Z, s.C, s.V = 1, 0, 1, 1
            return ret
        s.x[30] = ret
        return target

    def run(s, start):
        s.x[30] = RET
        pc = start
        while pc != RET:
            s.steps += 1
            assert s.steps < 200000, '跑太久'
            if pc in s.stubs:          # 直接跳（尾调用）到库里原有的函数
                r = s.stubs[pc](s)
                for i in range(0, 19):
                    s.x[i] = 0xbad00000 + i
                s.x[0] = (r & M64) if r is not None else 0xbad1
                pc = s.x[30]
                continue
            assert pc in s.code, '跑到了代码外面 %x' % pc
            s.seen.add(pc)
            op, ar = s.code[pc]
            a = split(ar)
            nx = pc + 4
            w = s.width(a[0]) if a and re.match(r'^(x|w)(\d+|zr)$|^w?sp$', a[0]) else 64
            mask = (1 << w) - 1
            if op in ('add', 'sub', 'adds', 'subs'):
                x, v = s.g(a[1]), s.operand2(a, 2, w)
                r = x + v if op.startswith('add') else x - v
                if op.endswith('s'):
                    s.setflags(x, v, r, w, op.startswith('sub'))
                s.p(a[0], r & mask)
            elif op in ('orr', 'and', 'eor', 'ands', 'bic', 'bics'):
                x, v = s.g(a[1]), s.operand2(a, 2, w)
                r = {'orr': x | v, 'and': x & v, 'ands': x & v, 'eor': x ^ v, 'bic': x & (~v & mask), 'bics': x & (~v & mask)}[op] & mask
                if op in ('ands', 'bics'):
                    s.N, s.Z, s.C, s.V = r >> (w - 1), int(r == 0), 0, 0
                s.p(a[0], r)
            elif op == 'mov':
                s.p(a[0], (imm(a[1]) if a[1][0] == '#' else s.g(a[1])) & mask)
            elif op in ('movz', 'movn'):
                v = s.operand2(a, 1, w)
                s.p(a[0], (~v if op == 'movn' else v) & mask)
            elif op == 'movk':
                k = imm(a[2].split()[1]) if len(a) > 2 else 0
                s.p(a[0], s.g(a[0]) & ~(0xffff << k) | imm(a[1]) << k)
            elif op in ('lsl', 'lslv', 'lsr', 'lsrv', 'asr', 'asrv'):
                n = (imm(a[2]) if a[2][0] == '#' else s.g(a[2])) % w
                val = s.g(a[1])
                if op.startswith('lsl'):
                    r = val << n
                elif op.startswith('lsr'):
                    r = val >> n
                else:
                    r = (s64(val << (64 - w)) >> (64 - w + n))
                s.p(a[0], r & mask)
            elif op == 'ubfx':
                lsb, width = imm(a[2]), imm(a[3])
                s.p(a[0], (s.g(a[1]) >> lsb) & ((1 << width) - 1))
            elif op == 'ubfiz':
                lsb, width = imm(a[2]), imm(a[3])
                s.p(a[0], ((s.g(a[1]) & ((1 << width) - 1)) << lsb) & mask)
            elif op == 'madd':
                s.p(a[0], (s.g(a[3]) + s.g(a[1]) * s.g(a[2])) & mask)
            elif op in ('smaddl', 'umaddl'):
                x1, x2 = s.g(a[1]) & 0xffffffff, s.g(a[2]) & 0xffffffff
                if op == 'smaddl':
                    x1 = s64(x1 << 32) >> 32
                    x2 = s64(x2 << 32) >> 32
                s.p(a[0], (s.g(a[3]) + x1 * x2) & M64)
            elif op in ('sdiv', 'udiv'):
                dn = s.g(a[2])
                nm = s.g(a[1])
                if op == 'sdiv':
                    dn = s64(dn << (64 - w)) >> (64 - w)
                    nm = s64(nm << (64 - w)) >> (64 - w)
                q = int(nm / dn) if dn else 0
                s.p(a[0], q & mask)
            elif op == 'rev':
                v = s.g(a[1])
                nb = w // 8
                s.p(a[0], int.from_bytes(v.to_bytes(nb, 'little')[::-1], 'little'))
            elif op == 'rev16':
                v = s.g(a[1])
                r = 0
                for sh in range(0, w, 16):
                    hw = (v >> sh) & 0xffff
                    r |= (((hw & 0xff) << 8) | (hw >> 8)) << sh
                s.p(a[0], r & mask)
            elif op in ('ubfiz', 'ubfx', 'sbfiz', 'sbfx'):   # ubfm/sbfm 的别名，objdump 会直接这么写
                x, p1, p2 = s.g(a[1]), imm(a[2]), imm(a[3])

                def sext(v, bits):
                    v &= (1 << bits) - 1
                    return v - (1 << bits) if v >> (bits - 1) else v
                if op == 'ubfiz':
                    v = (x & ((1 << p2) - 1)) << p1
                elif op == 'ubfx':
                    v = (x >> p1) & ((1 << p2) - 1)
                elif op == 'sbfiz':
                    v = sext(x & ((1 << p2) - 1), p2) << p1
                else:
                    v = sext((x >> p1) & ((1 << p2) - 1), p2)
                s.p(a[0], v & mask)
            elif op == 'ubfm':
                x, r_, s_ = s.g(a[1]), imm(a[2]), imm(a[3])
                if s_ >= r_:
                    v = (x >> r_) & ((1 << (s_ - r_ + 1)) - 1)
                else:
                    v = (x & ((1 << (s_ + 1)) - 1)) << (w - r_)
                s.p(a[0], v & mask)
            elif op in ('bfi', 'bfxil', 'bfm'):   # 位段插入：其余位不动
                x, d = s.g(a[1]), s.g(a[0])
                if op == 'bfm':
                    r_, s_ = imm(a[2]), imm(a[3])
                    op, p1, p2 = ('bfxil', r_, s_ - r_ + 1) if s_ >= r_ else ('bfi', (w - r_) % w, s_ + 1)
                else:
                    p1, p2 = imm(a[2]), imm(a[3])
                f = (1 << p2) - 1
                if op == 'bfi':        # 低 p2 位放到第 p1 位起
                    v = d & ~(f << p1) | (x & f) << p1
                else:                  # 第 p1 位起的 p2 位放到最低位
                    v = d & ~f | (x >> p1) & f
                s.p(a[0], v & mask)
            elif op == 'extr':
                hi, lo, n = s.g(a[1]), s.g(a[2]), imm(a[3])
                s.p(a[0], ((hi << w | lo) >> n) & mask)
            elif op in ('csel', 'csinc', 'csinv', 'csneg'):
                if s.cond(a[3]):
                    v = s.g(a[1])
                else:
                    v = s.g(a[2])
                    v = {'csel': v, 'csinc': v + 1, 'csinv': ~v, 'csneg': -v}[op]
                s.p(a[0], v & mask)
            elif op in ('ccmp', 'ccmn'):
                if s.cond(a[3]):
                    x, v = s.g(a[0]), s.operand2(a[:2], 1, w)   # 后两个是标志位和条件，不是移位
                    s.setflags(x, v, x - v if op == 'ccmp' else x + v, w, op == 'ccmp')
                else:
                    f = imm(a[2])
                    s.N, s.Z, s.C, s.V = f >> 3 & 1, f >> 2 & 1, f >> 1 & 1, f & 1
            elif op in ('ldr', 'ldrb', 'ldrh', 'ldrsb', 'ldrsh', 'ldrsw', 'ldur', 'ldurb', 'ldurh', 'str', 'strb', 'strh', 'stur', 'sturb', 'sturh'):
                n = {'b': 1, 'h': 2}.get(op[-1], 4 if op == 'ldrsw' else (8 if a[0][0] == 'x' else 4))
                ad, wb = s.addr(a[1], a[2] if len(a) > 2 else None)
                if op.startswith('ld'):
                    v = s.rd(ad, n)
                    if op in ('ldrsb', 'ldrsh', 'ldrsw'):
                        sh = 64 - 8 * n
                        v = s64(v << sh) >> sh
                    s.p(a[0], v & mask)
                else:
                    s.wr(ad, s.g(a[0]), n)
                if wb:
                    s.p(wb[0], wb[1])
            elif op in ('stp', 'ldp', 'ldpsw'):
                n = 4 if op == 'ldpsw' else (8 if a[0][0] == 'x' else 4)
                ad, wb = s.addr(a[2], a[3] if len(a) > 3 else None)
                for i in (0, 1):
                    if op == 'stp':
                        s.wr(ad + i * n, s.g(a[i]), n)
                    else:
                        v = s.rd(ad + i * n, n)
                        if op == 'ldpsw':
                            v = s64(v << 32) >> 32
                        s.p(a[i], v)
                if wb:
                    s.p(wb[0], wb[1])
            elif op in ('adr', 'adrp'):
                s.p(a[0], imm(a[1]))
            elif op == 'b':
                nx = imm(a[0])
            elif op.startswith('b.'):
                if s.cond(op[2:]):
                    nx = imm(a[0])
            elif op in ('cbz', 'cbnz'):
                if (s.g(a[0]) == 0) == (op == 'cbz'):
                    nx = imm(a[1])
            elif op in ('tbz', 'tbnz'):
                if (s.g(a[0]) >> imm(a[1]) & 1 == 0) == (op == 'tbz'):
                    nx = imm(a[2])
            elif op == 'bl':
                nx = s.call(imm(a[0]), nx)
            elif op == 'blr':
                nx = s.call(s.g(a[0]), nx)
            elif op == 'ret':
                nx = s.g(a[0]) if a else s.x[30]
            elif op in ('nop', 'hint'):
                pass
            else:
                raise SystemExit('没实现的指令 %x: %s %s' % (pc, op, ar))
            pc = nx
