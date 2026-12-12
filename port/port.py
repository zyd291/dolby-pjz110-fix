#!/usr/bin/env python3
# 按 port/scan.py 算出来的新地址，给目标机的库打补丁。
#
#   python3 port/port.py                  # 只出方案：写 port/out/ld/*.ld 和 consts.json
#   python3 port/port.py --rebuild        # 再用 clang/ld.lld 重编补丁代码（口径见 patch/build_hook.sh）
#   python3 port/port.py --apply          # 真的给 port/target 里的库打补丁，结果在 port/out/patched
#
# 不给 --rebuild 就用 patch/out 里现成的 hook*.bin（地址和库对不上时会报错，不会悄悄打错）。
import argparse, hashlib, json, os, shutil, struct, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, 'patch'))
import scan as S
import patch_libs as P

sha = lambda b: hashlib.sha256(b).hexdigest()
OUT = os.path.join(HERE, 'out')

LD_HEAD = {  # 每个库的链接脚本头（. = 补丁代码放置地址）
    'libswdapaidl.so': ('ENTRY(hook_set_output_device)\nSECTIONS\n{\n    . = %s;\n'
                        '    .text : { *(.text.hook_set_output_device) *(.text .text.*) *(.rodata .rodata.*) }\n'
                        '    /DISCARD/ : { *(.comment) *(.note .note.*) *(.eh_frame .eh_frame_hdr) *(.data .data.* .bss .bss.*) }\n}\n'),
    'libdmshal_dolby.so': ('ENTRY(hook_get_int_params)\nSECTIONS\n{\n    . = %s;\n'
                           '    .text : { *(.text.hook_get_int_params) *(.text .text.*) *(.rodata .rodata.*) . = ALIGN(4); }\n'
                           '    /DISCARD/ : { *(.comment) *(.note .note.*) *(.eh_frame .eh_frame_hdr) *(.data .data.* .bss .bss.*) }\n}\n'),
    'libcodec2_soft_ac4dec_dolby.so': ('ENTRY(hook_entry)\nSECTIONS\n{\n    . = %s;\n'
                                       '    .text : { *(.text.entry) *(.text .text.*) . = ALIGN(4); *(.rodata.str*) *(.rodata .rodata.*) . = ALIGN(4); }\n'
                                       '    /DISCARD/ : { *(.comment) *(.note .note.*) *(.eh_frame .eh_frame_hdr) *(.data .data.* .bss .bss.*) }\n}\n'),
}
SRC_OF = {'libswdapaidl.so': 'hook.c', 'libdmshal_dolby.so': 'hook_dms.c',
          'libcodec2_soft_ac4dec_dolby.so': 'hook_ac4.c'}
BIN_OF = {'libswdapaidl.so': 'hook.bin', 'libdmshal_dolby.so': 'hook_dms.bin',
          'libcodec2_soft_ac4dec_dolby.so': 'hook_ac4.bin'}
LIB_PATH = {  # 目标机上的位置（collect.sh 按这个抓）
    'libswdapaidl.so': '/vendor/lib64/soundfx/libswdapaidl.so',
    'libdmshal_dolby.so': '/system_ext/lib64/dolbyaidl/libdmshal_dolby.so',
    'libcodec2_soft_ac4dec_dolby.so': '/system_ext/lib64/dolbyaidl/libcodec2_soft_ac4dec_dolby.so',
}


def load_plan(target):
    """跑一遍 scan，拿到新地址表"""
    plan = {}
    res = []
    for flat, zp in S.FILES:
        p = os.path.join(target, flat)
        if not os.path.exists(p):
            continue
        b = open(p, 'rb').read()
        e = S.Elf(b, flat)
        try:
            if flat == 'libswdapaidl.so':
                r, d = S.scan_aidl(e, S.REPO)
                plan['aidl_slot'], plan['aidl_old'] = d['slot'], d['old']
                plan['aidl_hook_at'] = d['hook_at']
            elif flat == 'libdmshal_dolby.so':
                r, d = S.scan_dms(e, S.REPO)
                plan['dms_slot'], plan['dms_old'] = d['slot'], d['old']
                plan['dms_hook_at'] = d['hook_at']
            elif flat == 'libcodec2_soft_ac4dec_dolby.so':
                r, d = S.scan_ac4(e, S.REPO)
                plan['ac4'] = d
                plan['ac4_hook_at'] = d['hook']['at']
            res.append((flat, e, r))
        except Exception as ex:
            print('扫描 %s 失败：%r' % (flat, ex))
    plan['addr'], plan['ld'] = {}, {}
    for flat, e, r in res:
        try:
            plan['addr'][flat], plan['ld'][flat] = S.addr_tables(e, flat, True)
        except Exception as ex:
            print('算 %s 的 .ld 失败：%r' % (flat, ex))
    plan['libs'] = {flat: e for flat, e, _ in res}
    return plan, res


def emit(plan):
    os.makedirs(os.path.join(OUT, 'ld'), exist_ok=True)
    for flat, head in LD_HEAD.items():
        if flat not in plan['addr']:
            print('跳过 %s（port/target 里没有）' % flat)
            continue
        at = {'libswdapaidl.so': plan.get('aidl_hook_at'),
              'libdmshal_dolby.so': plan.get('dms_hook_at'),
              'libcodec2_soft_ac4dec_dolby.so': plan.get('ac4_hook_at')}[flat]
        txt = head % hex(at) + plan['ld'][flat]
        name = {'libswdapaidl.so': 'hook.ld', 'libdmshal_dolby.so': 'hook_dms.ld',
                'libcodec2_soft_ac4dec_dolby.so': 'hook_ac4.ld'}[flat]
        open(os.path.join(OUT, 'ld', name), 'w').write(txt)
        print('写出 port/out/ld/%s（. = %s）' % (name, hex(at)))
    json.dump({k: v for k, v in plan.items() if k != 'libs'},
              open(os.path.join(OUT, 'consts.json'), 'w'), ensure_ascii=False, indent=1, default=str)


def toolchain():
    for name in ('clang', 'ld.lld', 'llvm-objcopy'):
        for cand in (name, name + '-19', name.replace('ld.lld', 'ld.lld-19')):
            p = shutil.which(cand)
            if p:
                yield name, p
                break
        else:
            raise SystemExit('找不到 %s：装 clang/llvm 或设 PATH（NDK 里也有）' % name)


def rebuild(plan):
    """按 port/out/ld 重编补丁代码；口径照 patch/build_hook.sh"""
    tc = dict(toolchain())
    os.makedirs(os.path.join(OUT, 'bin'), exist_ok=True)
    for flat, src in SRC_OF.items():
        if flat not in plan['addr']:
            continue
        ld = os.path.join(OUT, 'ld', {'libswdapaidl.so': 'hook.ld',
                                      'libdmshal_dolby.so': 'hook_dms.ld',
                                      'libcodec2_soft_ac4dec_dolby.so': 'hook_ac4.ld'}[flat])
        obj = os.path.join(OUT, 'bin', src.replace('.c', '.o'))
        elf = os.path.join(OUT, 'bin', src.replace('.c', '.elf'))
        extra = [] if src == 'hook.c' else ['-mgeneral-regs-only']
        opt = '-Oz' if src == 'hook_ac4.c' else '-O2'
        subprocess.run([tc['clang'], '--target=aarch64-linux-android30', opt, '-fPIC', '-ffreestanding',
                        '-fno-builtin', '-fno-stack-protector', '-fno-jump-tables',
                        '-mbranch-protection=none', '-mno-outline-atomics',
                        '-fno-asynchronous-unwind-tables', '-fno-unwind-tables',
                        '-ffunction-sections', '-Wall', '-Wextra', '-Werror'] + extra +
                       ['-c', os.path.join(ROOT, 'patch', src), '-o', obj], check=True)
        subprocess.run([tc['ld.lld'], '-T', ld, '-nostdlib', '-static', '--no-dynamic-linker',
                        obj, '-o', elf], check=True)
        subprocess.run([tc['llvm-objcopy'], '-O', 'binary', '--only-section=.text', elf,
                        os.path.join(OUT, 'bin', BIN_OF[flat])], check=True)
        b = open(os.path.join(OUT, 'bin', BIN_OF[flat]), 'rb').read()
        print('重编 %-32s %5d 字节  sha256 %s' % (BIN_OF[flat], len(b), sha(b)[:16] + '…'))


def hook_of(flat, use_rebuilt):
    base = os.path.join(OUT, 'bin') if use_rebuilt else os.path.join(ROOT, 'patch', 'out')
    p = os.path.join(base, BIN_OF[flat])
    if not os.path.exists(p):
        raise SystemExit('缺补丁代码 %s（先 --rebuild，或让 patch/build_hook.sh 跑一遍）' % p)
    return open(p, 'rb').read()


def bl(at, to, link=True):
    return ((0x94000000 if link else 0x14000000) | (((to - at) // 4) & 0x3ffffff)).to_bytes(4, 'little')


def apply_aidl(b, plan, hook):
    nb = bytearray(b)
    info = P.swap_slot(nb, plan['aidl_slot'], plan['aidl_old'], plan['aidl_hook_at'])
    P.put_code(nb, plan['aidl_hook_at'], hook)
    return bytes(nb), info


def apply_dms(b, plan, hook):
    nb = bytearray(b)
    info = P.swap_slot(nb, plan['dms_slot'], plan['dms_old'], plan['dms_hook_at'])
    P.put_code(nb, plan['dms_hook_at'], hook)
    bss = plan['addr']['libdmshal_dolby.so']
    need = bss['g_skip'] + 8 - bss['bss_va']
    if need > bss['bss_msz']:
        seg = [p for p in P.phdrs(nb) if p['type'] == 1 and p['va'] == bss['bss_va']]
        assert len(seg) == 1 and seg[0]['fsz'] == 0 and seg[0]['msz'] == bss['bss_msz']
        struct.pack_into('<Q', nb, seg[0]['at'] + 0x28, need)
        sec = [s for s in P.sections(nb) if s['n'] == '.bss']
        assert len(sec) == 1 and sec[0]['addr'] == bss['bss_va'] and sec[0]['size'] == bss['bss_msz']
        struct.pack_into('<Q', nb, sec[0]['at'] + 0x20, need)
        info['bss'] = '0x%x -> 0x%x' % (bss['bss_msz'], need)
    return bytes(nb), info


def apply_ac4(b, plan, hook):
    """照 build.py 的 fix_ac4dec，但地址全用扫描结果"""
    d = plan['ac4']
    nb = bytearray(b)
    e = plan['libs']['libcodec2_soft_ac4dec_dolby.so']
    off = lambda va: e.va2off(va)
    todo = []
    # 1) 两个同名函数：直接 bl 到本库自己的
    for label, fn, slot in (('initexecparams', 'initexecparams', None),
                            ('displaybanner', 'displaybanner', None)):
        at = d[label]['at']
        o = off(at)
        assert bytes(nb[o:o + 4]) == bytes.fromhex(S.AC4DEC_FIX_BYTES[label]), (label, hex(at))
        nb[o:o + 4] = bl(at, e.need(fn)['value'])
        todo.append(label)
    # 2) 8 条入口表跳转
    for i, (at, old, kind, slot) in enumerate(S.REPO['AC4_MC']):
        site = d['mc%d' % i]['at']
        o = off(site)
        assert bytes(nb[o:o + 4]).hex() == old, (i, hex(site), bytes(nb[o:o + 4]).hex())
        nb[o:o + 4] = bl(site, plan['ac4_hook_at'] + slot, link=(kind == 'bl'))
        todo.append('MC[%d]' % i)
    # 3) 常量型改动
    for at, old, new in [S.REPO['AC4_ROOM']] + S.REPO['AC4_CLIENT_FIX']:
        o = off(at)
        assert bytes(nb[o:o + 4]).hex() == old, (hex(at), bytes(nb[o:o + 4]).hex())
        nb[o:o + 4] = bytes.fromhex(new)
    P.put_code(nb, plan['ac4_hook_at'], hook)
    return bytes(nb), dict(todo=todo)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--target', default=os.path.join(HERE, 'target'))
    ap.add_argument('--rebuild', action='store_true')
    ap.add_argument('--apply', action='store_true')
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    plan, res = load_plan(a.target)
    emit(plan)
    if a.rebuild:
        rebuild(plan)
    if not a.apply:
        print('\n没加 --apply，只写了方案。确认 port/out/ld 与 consts.json 后再加 --apply。')
        return 0
    dst = os.path.join(OUT, 'patched')
    os.makedirs(dst, exist_ok=True)
    for flat, fn, hookbin in (('libswdapaidl.so', apply_aidl, 'hook.bin'),
                              ('libdmshal_dolby.so', apply_dms, 'hook_dms.bin'),
                              ('libcodec2_soft_ac4dec_dolby.so', apply_ac4, 'hook_ac4.bin')):
        p = os.path.join(a.target, flat)
        if not os.path.exists(p):
            print('跳过 %s（没有目标文件）' % flat)
            continue
        b = open(p, 'rb').read()
        hook = hook_of(flat, a.rebuild)
        try:
            nb, info = fn(b, plan, hook)
        except Exception as ex:
            print('打补丁失败 %s：%r' % (flat, ex))
            continue
        open(os.path.join(dst, flat), 'wb').write(nb)
        print('打好 %-32s %d -> %d 字节  sha256 %s  %s' % (flat, len(b), len(nb), sha(nb)[:16] + '…',
                                                          info if not isinstance(info, dict) else
                                                          {k: v for k, v in info.items() if k != 'todo'}))
    print('\n补丁后的库在', dst, '——把它们放回 module 的对应路径再打包（见 port/README.md）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
