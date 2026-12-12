#!/usr/bin/env python3
"""从目标机原厂配置生成模块要挂载的三份配置（overlay/<机型>/）。

做法：保留原厂文件的全部内容，只在缺的位置补上杜比需要的那几项——
  clearkey.xml  补 3 条 HAL 声明（杜比 HIDL / 杜比 AIDL / 额外的 c2 组件仓库）
  audio_effects_config.xml  补 1 个库 libswdapaidl.so 和 1 个效果 dap
  manifest.xml  与原厂等价，直接沿用源包里的那份（它本身只声明 framework 的 HAL）

用法：
  python3 port/make_overlay.py --device PLK110 --stock stock/plk110 --out overlay/plk110
"""
import argparse
import os
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, '一加13官方c17103杜比全景+解码器_KSU_1.zip')
MANIFEST_IN_ZIP = 'early/vintf/system_ext/etc/vintf/manifest.xml'

CLEARKEY_HALS = """    <hal format="hidl">
        <name>vendor.dolby.hardware.dms</name>
        <transport>hwbinder</transport>
        <fqname>@2.0::IDms/default</fqname>
    </hal>
    <hal format="aidl">
        <name>vendor.dolby.dms</name>
        <version>1</version>
        <fqname>IDms/default</fqname>
    </hal>
    <hal format="aidl">
        <name>android.hardware.media.c2</name>
        <version>1</version>
        <fqname>IComponentStore/default9</fqname>
    </hal>
"""

DAP_LIB = '        <library name="dolby_dap_lab" path="libswdapaidl.so"/>\n'
# 注意：library 与 type 两个属性都不能少。缺 library 时 HAL 不会加载 libswdapaidl.so；
# 缺 type 时 loadEffectLibs 会打印 "can not find type UUID ... skipping" 并丢弃该效果。
DAP_EFFECT = ('        <effect name="dap" library="dolby_dap_lab" '
              'uuid="9d4921da-8225-4f29-aefa-39537a04bcaa" '
              'type="46d279d9-9be7-453d-9d7c-ef937f675587"/>\n')


def insert_before(text, marker, block, guard):
    """在 marker 前插入 block；已经有 guard 就不重复加"""
    if guard in text:
        return text
    i = text.rindex(marker)
    j = text.rindex('\n', 0, i) + 1          # marker 所在行的行首
    return text[:j] + block + text[j:]


def merge_clearkey(text):
    return insert_before(text, '</manifest>', CLEARKEY_HALS, 'vendor.dolby.hardware.dms')


def merge_effects(text):
    text = insert_before(text, '</libraries>', DAP_LIB, 'libswdapaidl.so')
    return insert_before(text, '</effects>', DAP_EFFECT, 'name="dap"')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--device', default='PLK110', help='机型，对应 build.py 的 DEVICE')
    ap.add_argument('--stock', default=os.path.join(ROOT, 'stock', 'plk110'), help='原厂配置目录')
    ap.add_argument('--out', default=os.path.join(ROOT, 'overlay', 'plk110'), help='输出目录')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    with zipfile.ZipFile(SRC) as z:
        man = z.read(MANIFEST_IN_ZIP)
    open(os.path.join(a.out, 'manifest.xml'), 'wb').write(man)

    for name, fn in (('clearkey.xml', merge_clearkey),
                     ('audio_effects_config.xml', merge_effects)):
        raw = open(os.path.join(a.stock, name), 'rb').read().decode('utf-8')
        new = fn(raw).encode('utf-8')
        open(os.path.join(a.out, name), 'wb').write(new)
        print('%s  %6d 字节  %s' % (name, len(new), __import__('hashlib').sha256(new).hexdigest()[:16]))
    print('输出目录', a.out)


if __name__ == '__main__':
    main()
