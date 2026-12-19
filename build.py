# 从原模块压缩包生成 PJZ110 / NoMount 版。用法：python build.py
import hashlib, os, re, shutil, struct, sys, zipfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'patch'))
sys.dont_write_bytecode = True
import patch_libs
SRC = os.path.join(HERE, '一加13官方c17103杜比全景+解码器_KSU_1.zip')
SRC_SHA = '6a3af66bb7e6a013d1feb50f9495186587e403e641ee98c4b7daa06c6b6eb86d'
MOD = os.path.join(HERE, 'module')
DIST = os.path.join(HERE, 'dist')
DEVICE = os.environ.get('DEVICE', 'PJZ110')   # PJZ110=一加 13，PLK110=一加 15
STOCKDIR = os.path.join(HERE, 'stock', DEVICE.lower())   # 本机原文件（播放器库 + 三份配置）
STOCK_TABLE = {  # 各机型原文件校验值；换机型时把本机 getprop 机型加进来并填对新值
    'PJZ110': {  # 2026-12-02 从 PJZ110_17.0.1.202(CN01) 读到
        '/system_ext/etc/vintf/manifest.xml': '9e43a7c680edb0fb0da3fbe18ae72ccc77ecf7b189e319bb777fe339ba40d9ee',
        '/vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml': '287c7bb198db160e2f2f43f2ad8e252e45994232b9e49defeb7f435de00592e0',
        '/odm/etc/audio_effects_config.xml': 'f80ad6eff3f9ea5de7e7500ba8159df2d02052b37d031d8f35e1475603664eea',
    },
    'PLK110': {  # 2026-12-06 从 PLK110（一加 15，Android 17，2026-11-01 补丁）原厂状态读到
        '/system_ext/etc/vintf/manifest.xml': '9e43a7c680edb0fb0da3fbe18ae72ccc77ecf7b189e319bb777fe339ba40d9ee',
        '/vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml': '61d138658fc2deed1ae0913b20ddb94414a60101ce0bbbbd2e63ab994fe9983a',
        '/odm/etc/audio_effects_config.xml': '52118a780a5cec614e1d806d6305d7fbceb6d45d723b14971437ad755251c290',
    },
}
STOCK = STOCK_TABLE[DEVICE]
VINTF = [
    ('vintf/system_ext.xml', 'early/vintf/system_ext/etc/vintf/manifest.xml', '/system_ext/etc/vintf/manifest.xml', 'u:object_r:system_file:s0'),
    ('vintf/clearkey.xml', 'early/vintf/vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml', '/vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml', 'u:object_r:vendor_configs_file:s0'),
]
def stock_file(name, want=None):
    """本机原文件：优先 stock/<机型>/，其次 stock/，再次 stock/<其他机型>/；只用来核对，不进包。
    给定 want 时只接受哈希匹配的那份（同一个文件名在不同机型目录里可能内容不同）。"""
    root = os.path.join(HERE, 'stock')
    cands = [os.path.join(STOCKDIR, name), os.path.join(root, name)]
    for d in sorted(os.listdir(root)):
        cands.append(os.path.join(root, d, name))
    for p in cands:
        if not os.path.exists(p):
            continue
        if want is None or sha(open(p, 'rb').read()) == want:
            return p
    return cands[0]
PLAYER = stock_file('liboplusmediaplayerservice.so')  # 手机原文件，只用来核对，不进包
PLAYER_SHA = 'a5ecaec1d3215f08ed62989806ba81c3562b504f6b359fb8d82ee31a0f67ac1c'
PLAYER_FIX = [  # 位置、原指令、跳到哪里：把“相等才跳”改成“一定跳”
    (0x1b454, '00030034', 0x1b4b4),  # 创建解码器前的判断
    (0x1bdfc, 'e0040034', 0x1be98),  # 通知应用“不支持 AC3”前的判断
]
# 系统播放器 /system/lib64/libmediaplayerservice.so：每个系统版本一份手机原文件（只用来核对，不进包）、一张指令表。
# 补丁代码只有一份（nuplayer.S）：各版都放在代码段末尾空白处，那里到 property_get_int32 的距离各版相同，
# 编出来的字节也就相同。nuplayer_rows 逐版核对：空白处全 0、bl 正好落在该版的 property_get_int32、
# 调用处在 NuPlayer::instantiateDecoder 里且正是下面这条指令。
NUPLAYER_CODE = os.path.join(HERE, 'patch', 'out', 'nuplayer.bin')   # 由 patch/build_hook.sh 编译
NUPLAYER_CODE_SHA = '6e8221188b8ad4213540aa121120a9f838e6bf9c708d6333fffd22a6b17a5533'
NUPLAYER = [  # 系统版本、stock/ 里的文件、校验值、代码段位置、补丁放哪（第一版与 nuplayer.ld 一致）、调用处
    ('17.0.1.202', 'libmediaplayerservice.so', 'd451f3702175cbc4ca218b00e54042cedbacaf7860437900fbc2ca7659d3bcc0', 0x7b000, 0x17e580, 0xd62d8),
    ('17.0.2.300', 'libmediaplayerservice-17.0.2.300.so', '2a011098a45b08ef2a9781275e736b436b6535d2d125fc7c64db5da7ee5a0b98', 0x7c000, 0x17f760, 0xd74b0),
]
NUPLAYER_OLD = '68074939'   # ldrb w8, [x27, #0x241]：读“空间音频已打开”，改成调用上面那段
NUPLAYER_FUNC = '_ZN7android8NuPlayer18instantiateDecoderEbPNS_2spINS0_11DecoderBaseEEEb'
HOOK = os.path.join(HERE, 'patch', 'out', 'hook.bin')  # 这两个由 patch/build_hook.sh 编译
HOOK_DMS = os.path.join(HERE, 'patch', 'out', 'hook_dms.bin')
AC4DEC = 'system/system_ext/lib64/dolbyaidl/libcodec2_soft_ac4dec_dolby.so'
AC4DEC_SHA = '356ed05e5352d1af9c134ccfa88d6c6b19e3a1a75a1ebb50535d4b2ba96f65dc'
# AC4 解码器里两个函数和 E-AC3 解码器同名，服务先加载 E-AC3，AC4 就调到了 E-AC3 的那个：
# E-AC3 的初始化按大得多的结构写，越界写坏旁边的参数表，解码服务随后崩溃。改成直接调自己的。
AC4DEC_FIX = [  # 位置、原指令（bl 到外部调用表）、改成直接 bl 到本库里的函数
    (0x2cf3cc, '89340094', 0x2d1470),  # initexecparams
    (0x2cf4f0, '50340094', 0x2d1400),  # displaybanner
]
# AC4 输出多声道 / 7.1.4（patch/hook_ac4.c），config.conf 的 AC4_MC 控制；属性 debug.mio.dolby.ac4mc 没设时和原来完全一样。
AC4_HOOK = os.path.join(HERE, 'patch', 'out', 'hook_ac4.bin')
AC4_HOOK_SHA = 'b4596d154b99027c561294fb2b24041cce22e704b3534abfe64f2cba67a92b38'
AC4_HOOK_AT = 0x2e25c0     # 代码段末尾空白处（与 hook_ac4.ld 一致），开头是 8 条跳转的入口表
AC4_QUERY_MEM = 0x2dc6c0   # dlb_ac4dec_v2_query_mem 的外部调用表
AC4_MC = [  # 位置、原指令、改成 b/bl 到入口表第几条
    (0x2d017c, '51310094', 'bl', 0),   # ac4dec_wrapper_query_memory：bl dlb_ac4dec_v2_query_mem
    (0x2d04e0, '78300094', 'bl', 4),   # ac4dec_wrapper_open：bl dlb_ac4dec_v2_query_mem
    (0x2d0af8, '237968b8', 'bl', 8),   # ac4dec_wrapper_decode：ldr w3, [x9, x8, lsl #2]（按环绕模式查输出方式）
    (0x2cf234, '40008052', 'b', 12),   # Ac4DynamicConfig 虚表 0x78：mov w0, #2
    (0x2d2514, '00013fd6', 'bl', 16),  # C2SoftAc4Dec::process 每解一帧前：blr x8（虚表 0x98 setPCMOutConfig）；播放中换声道
    (0x2d0dd8, '562e0094', 'bl', 20),  # ac4dec_wrapper_decode：bl dlb_ac4dec_v2_decode@plt（12 声道对象渲染）
    (0x2cfeec, 'b1310094', 'bl', 24),  # Ac4DecClient::ac4dec_process：bl processac4output@plt（12 声道直出与淡入）
    (0x2d4578, 'a003993c', 'bl', 28),  # C2SoftAc4Dec::IntfImpl：stur q0, [x29, #-0x70]（放宽声道上限到 12）
]
AC4_PC_CTX = (0x2d2508, '880240f9e00314aa084d40f9')   # 前面三条：ldr x8, [x20]；mov x0, x20；ldr x8, [x8, #0x98]
# 输出缓冲 64 KB：原来剩不到 8921 字节就停（双声道一帧），改成剩不到 53521 字节就停（12 声道 2230 个采样）
AC4_ROOM = (0x2d24f8, '095b8492', '09229a92')   # mov x9, #-0x22d9 -> mov x9, #-0xd111
# 原库的客户端只按 2 声道留了地方，多声道时会写坏内存（实测 8 声道时解码服务因“栈被破坏”崩溃）：
#   ac4dec_open 给“每个声道一个指针”的表只分配 16 字节（2 个），包装层会按声道数写满 -> 改成 128 字节（16 个，够 12 声道）；
#   processac4output 在栈上也只留 2 个指针的位置 -> 栈帧加大 0x40，指针表挪到新加的地方。双声道时只是多占一点内存。
AC4_CLIENT_FIX = [  # 位置、原指令、新指令
    (0x2cf548, '01028052', '01108052'),   # mov w1, #0x10 -> #0x80（calloc 的大小）
    (0x2cf684, 'ff8301d1', 'ff8302d1'),   # sub sp, sp, #0x60 -> #0xa0
    (0x2cfa08, 'ff830191', 'ff830291'),   # add sp, sp, #0x60 -> #0xa0
    (0x2cf728, 'ed230091', 'ed830191'),   # add x13, sp, #0x8 -> #0x60
    (0x2cf72c, 'ffff00a9', 'ff7f06a9'),   # stp xzr, xzr, [sp, #0x8] -> [sp, #0x60]
    (0x2cf738, 'ea230091', 'ea830191'),   # add x10, sp, #0x8 -> #0x60
    (0x2cf7b4, 'ec230091', 'ec830191'),   # add x12, sp, #0x8 -> #0x60
]
# 外层每解完一帧都会问核心“这路输入节目是哪一种”（dlb_ac4dec_v2_get_input_presentation_channel_config）：
#   0 = 对象内容（A-JOC），8 = IMS，10 = 带全景声内容的 IMS，其它 = 普通声道。
# 原来只把它记成“是不是 IMS/对象”（是 1、不是 0，初值 1），变了才打一行 "channel_config(0x%x) in dlb_ac4dec_v2_decode"，
# 所以 IMS 和 A-JOC 一开始不打、互相切换也不打。改成记“种类 + 2”（2 / 10 / 12，普通声道仍是 0）：
# 每个解码器的第一帧、以及中途换了种类，都会打这一行，后台小程序据此认 AC4 IMS / A-JOC（不用读文件头）。
# 这个值后面只按“零 / 非零”用（决定要不要关 IEQ），含义不变；多出来的只是 IMS/对象内容在第 2 帧把同样的设置再设一遍
# （普通声道内容原来就是这样），tests/ac4core 在真机上逐样本比对过，解码结果一字节不差。
AC4_KIND_LOG = (0x2d0e30, '35008052', '75080011')   # mov w21, #1 -> add w21, w3, #2
PATCHED = {  # 打完补丁后应有的校验值，见 patch/patch_libs.py
    patch_libs.AIDL: '4ea073f978f64c61e6cc0fad5ae16111c1eb905812cd291599a5c4a177dca5e9',    # 换设备时转告杜比音效核心
    patch_libs.DMSHAL: '53b86a55f9a43dd7fdf0cdf4441db5746d7e7102a2bba1e1b97f74fe8b320e04',  # 解码器问设备时，答案从 HIDL 管理服务取；空间音频在处理双声道时不加环绕
    AC4DEC: '2b22e8c322b8c7994571e97ab1b842e4e8555d47ab79bc6b77742ebd6ddee072',  # AC4 调自己的初始化函数；支持 5.1 及 7.1.4（12 声道对象渲染）；AC4_IMS 开关；仅对 IMS 生效的实时 Q28 Biquad 调音（debug.mio.dolby.ac4tune=1..3）；每个解码器第一帧和换种类时打出核心报告的节目类型（见 AC4_KIND_LOG）
}
# NoMount 给新建的目录不会更新上级目录的链接数，检测软件能据此看出 /system_ext/lib64 和 /vendor/etc 被改过。
# 所以不再新建目录：解码器的库直接放进 /system_ext/lib64（PJZ110 上没有同名文件），
# /vendor/etc/dolby 不再放，改读 /odm/etc/dolby 里同一份配置（原系统就有这个目录）。
# 杜比 App 同理：不再新建 LunarisDolby 目录，APK 直接放进 /system_ext/priv-app。
# 用 build_app.py 生成的版本（加了“通知显示音频信息”），签名是 app/sign 里的。
APP = os.path.join(HERE, 'app', 'out')
APK_OLD, APK_NEW = 'system/system_ext/priv-app/LunarisDolby/LunarisDolby.apk', 'system/system_ext/priv-app/LunarisDolby.apk'
HELPER = ('audioinfo', 'atmosprobe', 'quiet.dex')
LIBDIR_OLD, LIBDIR_NEW = 'system/system_ext/lib64/dolbyaidl/', 'system/system_ext/lib64/'
VENDOR_DAX, ODM_DAX = 'system/vendor/etc/dolby/dax-default.xml', 'system/odm/etc/dolby/dax-default.xml'
RUNPATH_OLD, RUNPATH_NEW = b'$ORIGIN/../../lib64/dolbyaidl', b'$ORIGIN/../../lib64'
DAX_OLD, DAX_NEW = b'/vendor/etc/dolby', b'/odm/etc////dolby'  # 长度相同；多个斜杠等于一个
TEXT_FIX = {  # 包内原路径：(改哪种, 应有几处, 改完的校验值)
    'system/system_ext/bin/hw/dolbycodecservice': ('runpath', 1, 'f0751347b8a7c6dcf7d17ea7bfc2b4e1759b9c1c02ac47dd9ee0dda32d264343'),
    'system/system_ext/bin/hw/vendor.dolby.dms.service': ('runpath', 1, '1f8d6f4f90c820327a87a906c4d2b86448a05a5daa9a14be404c502f901df931'),
    'system/system_ext/lib64/dolbyaidl/libdlbdsservice_dolby.so': ('dax', 3, 'd3df0fa32836b6ef17b3cf9c819a32cb42ac7a2510cb3b0edfa046b681a3a707'),
    'system/vendor/lib64/libdlbdsservice.so': ('dax', 1, '20c76ccedaf27a1e5a3b44d9f031c32158999742aef09ffd4ee09abe238b0e69'),
}
DROP = ('system/vendor/lib64/dolbyaidl/', 'system/vendor/etc/audio/', VENDOR_DAX)
CODECS = 'system/vendor/etc/media_codecs_c2_audio.xml'
sha = lambda b: hashlib.sha256(b).hexdigest()

# 游戏杜比（GameDAP，官方路线，见 module/atmosgame.sh 档位 3）：
# 一加 11 这类官方杜比机上，游戏的 5.1.2 由 AudioFlinger 交给杜比的“游戏音效”（DAP_game）渲染成双声道。
# 需要三个原厂文件（不在原压缩包里，放在 stock/gamedap/，不进 git）：
GAMEDAP = os.path.join(HERE, 'stock', 'gamedap')
GAMEDAP_IN = {  # 文件名：(校验值, 包内位置或 None, 标签)
    # 杜比游戏音效核心，来自 hardware_dolby_OP13/proprietary/vendor/lib64/soundfx/libswgamedap.so
    'libswgamedap.so': ('fc13739ce7a61e811d64e7f3c600456605e42e3cebfab64d5a4ab8679cb34302', 'system/vendor/lib64/soundfx/libswgdp.so', 'u:object_r:vendor_file:s0'),
    # 上面那个库要用的参数库，同一来源（vendor/lib64/）；本机 /vendor/lib64 没有同名文件
    'libspatializerparamstorage.so': ('6b839d1793930fed6da6a36c163be1f0e1b24322105af7ae73526c508c4d9b88', 'system/vendor/lib64/libspatializerparamstorage.so', 'u:object_r:vendor_file:s0'),
    # 一加 11（PHB110）/system_ext/lib64/libgameextimpl.so：判断支不支持、在 AudioFlinger 里建游戏音效。
    # 只在档位 3 由 atmosgame.sh 挂上，所以放在 atmosgame/ 里
    'libgameextimpl.so': ('31a368f979d6b36df3241ada2acb27f74bf3a8926910250a948eb34db175754c', 'atmosgame/libgameextimpl.so', None),
}
# 三个原厂库缺任意一个就跳过游戏杜比（移植到没有这些文件的机型时用）
HAVE_GAMEDAP = all(os.path.exists(os.path.join(GAMEDAP, f)) for f in GAMEDAP_IN)
# 游戏音效的 AIDL 外壳：拿原压缩包里杜比音效的外壳（libswdapaidl.so，没打过补丁的）改出一份
GDP_AIDL = 'system/vendor/lib64/soundfx/libswgdpaidl.so'
EFFECTS = 'system/odm/etc/audio_effects_config.xml'
# 以前各版本放进去的音效配置（装着旧版时系统读到的就是它），从旧版直接更新时也要认
EFFECTS_OLD = [
    'ea3a9a77edf3601a02fe5ee1643f27924ed856f565ae95468ce3695a6d02e783',  # 1.0.0 测试版 – 1.4.0：还没登记游戏音效
]
GDP_STR = [  # 位置、原字节、新字节（长度相同）
    (0xdcdf, b'/vendor/lib64/soundfx/libswdap.so\0', b'/vendor/lib64/soundfx/libswgdp.so\0'),   # 加载的核心库
    (0x116b0, b'9d4921da-8225-4f29-aefa-39537a04bcaa\0', b'3783c334-d3a0-4d13-874f-0032e5fb80e2\0'),   # 实现 uuid（DAP_game）
    (0x54cf2, b'libswdapaidl.so\0', b'libswgdpaidl.so\0'),   # 自己的库名
]
GDP_HOOK = os.path.join(HERE, 'patch', 'out', 'hook_gdp.bin')   # 8 进 2 出，由 patch/build_hook.sh 编译
GDP_HOOK_SHA = 'ccfcbb7848ced19e6131f7602d69c4af31f5794e6e017d788ce84ada13aae796'
GDP_AT = 0x45240        # 代码段末尾空白处（与 hook_gdp.ld 一致）
GDP_CALLS = [  # 位置、原指令、跳到补丁里哪里（相对 GDP_AT）、是否 bl
    (0x1b5ec, 0xd10183ff, 0x000, False),   # DolbyDapEffect::effectProcessImpl 开头：整个换掉
    (0x196fc, 0x52800089, 0x1d4, True),    # DolbyDapContext::applyConfig：mov w9,#4 前填好输入、输出声道
    (0x2d8d4, 0xd342fc08, 0x208, True),    # EffectImpl::process：lsr x8,x0,#2（输出能写多少）按声道比换算
]
GDP_SHA = '95fd566caf9fdb8280d1d611e180d7cf50367d2a4a4cc5260642064b2f6611f5'
GDP_EFFECTS = [  # 加进音效配置：(插在哪一行后面的前缀, 新行)
    ('        <library name="dolby_dap_lab" ', '        <library name="dolby_gamedap" path="libswgdpaidl.so" />\n'),
    ('        <effect name="dap" ', '        <effect name="gamedap" library="dolby_gamedap" uuid="3783c334-d3a0-4d13-874f-0032e5fb80e2" type="12ea851f-0e12-4bde-a5e5-71f5651e9f96" />\n'),
]

def gamedap_aidl(lib):
    assert sha(lib) == patch_libs.AIDL_SHA
    b = bytearray(lib)
    for at, old, new in GDP_STR:
        assert len(old) == len(new) and b[at:at + len(old)] == old, hex(at)
        b[at:at + len(new)] = new
    hook = open(GDP_HOOK, 'rb').read()
    assert sha(hook) == GDP_HOOK_SHA, '补丁代码和审过的版本不同'
    patch_libs.put_code(b, GDP_AT, hook)
    for at, old, to, link in GDP_CALLS:
        assert struct.unpack_from('<I', b, at)[0] == old, hex(at)
        struct.pack_into('<I', b, at, (0x94000000 if link else 0x14000000) | (((GDP_AT + to - at) >> 2) & 0x3ffffff))
    b = bytes(b)
    assert sha(b) == GDP_SHA and len(b) == len(lib), sha(b)
    return b

def gamedap_effects(xml):
    lines = xml.splitlines(True)
    for prefix, new in reversed(GDP_EFFECTS):
        at = [i for i, l in enumerate(lines) if l.startswith(prefix)]
        assert len(at) == 1, prefix
        lines.insert(at[0] + 1, new)
    return ''.join(lines)

def slim_codecs(xml):
    blocks = re.findall(r'[ \t]*<MediaCodec name="c2\.dolby\..*?</MediaCodec>\n', xml, re.S)
    assert len(blocks) == 2, blocks
    return "<?xml version='1.0' encoding='utf-8'?>\n<Included>\n    <Decoders>\n" + ''.join(blocks) + '    </Decoders>\n</Included>\n'

def player_rows():
    lib = open(PLAYER, 'rb').read()
    assert sha(lib) == PLAYER_SHA, '系统播放器原文件不对'
    t = ''
    for at, old, to in PLAYER_FIX:
        old = bytes.fromhex(old)
        assert lib[at:at + 4] == old, hex(at)
        word = int.from_bytes(old, 'little')  # 必须是 cbz w0，并且跳到同一个地方
        assert word & 0xff00001f == 0x34000000 and at + ((word >> 5) & 0x7ffff) * 4 == to, hex(at)
        new = (0x14000000 | (to - at) // 4).to_bytes(4, 'little')
        t += '%x\t%s\t%s\t%s\n' % (at, old.hex(), new.hex(), ''.join('\\%03o' % b for b in new))
    return t.encode()

def dynsyms(lib):
    """动态符号表：[(名字, 地址, 大小)]，下标就是重定位里的符号号"""
    tags = {t: v for _, t, v in patch_libs.dynamic(lib)}
    strtab = patch_libs.va2off(lib, tags[5])
    sec = next(s for s in patch_libs.sections(lib) if s['n'] == '.dynsym')
    assert sec['addr'] == tags[6]
    out = []
    for o in range(sec['off'], sec['off'] + sec['size'], 24):
        name, _, _, _, value, size = struct.unpack_from('<IBBHQQ', lib, o)
        out.append((lib[strtab + name:lib.index(b'\0', strtab + name)].decode(), value, size))
    return out

def plt_of(lib, name):
    """name 的 PLT 入口地址：按 JUMP_SLOT 重定位找到它的 GOT 格，再找读这一格的 PLT 入口（adrp x16 + ldr x17）"""
    tags = {t: v for _, t, v in patch_libs.dynamic(lib)}
    syms = dynsyms(lib)
    rel = patch_libs.va2off(lib, tags[23])
    got = [r_off for i in range(0, tags[2], 24)
           for r_off, info, _ in [struct.unpack_from('<QQq', lib, rel + i)]
           if info & 0xffffffff == 1026 and syms[info >> 32][0] == name]
    assert len(got) == 1, name
    plt = next(s for s in patch_libs.sections(lib) if s['n'] == '.plt')
    hits = []
    for at in range(plt['addr'], plt['addr'] + plt['size'], 4):
        adrp, ldr = struct.unpack_from('<II', lib, plt['off'] + at - plt['addr'])
        if adrp & 0x9f00001f != 0x90000010 or ldr & 0xffc003ff != 0xf9400211: continue
        page = ((adrp >> 29 & 3 | (adrp >> 5 & 0x7ffff) << 2) << 12)
        page -= (1 << 33) if page & (1 << 32) else 0
        if (at & ~0xfff) + page + (ldr >> 10 & 0xfff) * 8 == got[0]: hits.append(at)
    assert len(hits) == 1, name
    return hits[0]

def nuplayer_rows(ver, f, want, text, put_at, call_at):
    p = stock_file(f, want)
    assert os.path.exists(p) and sha(open(p, 'rb').read()) == want, f'系统播放器原文件不对（{ver}）'
    lib = open(p, 'rb').read()
    code = open(NUPLAYER_CODE, 'rb').read()
    assert sha(code) == NUPLAYER_CODE_SHA and len(code) % 4 == 0, '补丁代码和审过的版本不同'
    rx = [p for p in patch_libs.phdrs(lib) if p['type'] == 1 and p['flags'] & 1][0]
    nxt = min(p['va'] for p in patch_libs.phdrs(lib) if p['type'] == 1 and p['va'] > rx['va'])
    assert rx['off'] == rx['va'] == text and rx['va'] + rx['fsz'] <= put_at and put_at + len(code) <= nxt, ver
    bl = [i for i in range(0, len(code), 4) if code[i + 3] >> 2 == 0x25]   # 补丁里唯一的 bl：property_get_int32
    assert len(bl) == 1, '补丁代码里应只有一条 bl'
    off = int.from_bytes(code[bl[0]:bl[0] + 4], 'little') & 0x3ffffff
    assert put_at + bl[0] + ((off - (1 << 26) if off >> 25 else off) << 2) == plt_of(lib, 'property_get_int32'), ver
    func = [(v, s) for n, v, s in dynsyms(lib) if n == NUPLAYER_FUNC]
    assert len(func) == 1 and func[0][0] <= call_at < func[0][0] + func[0][1], ver
    rows = [(put_at + i, bytes(4), code[i:i + 4]) for i in range(0, len(code), 4)]
    # 最后才改调用的地方，没写完也不会用到
    rows.append((call_at, bytes.fromhex(NUPLAYER_OLD), (0x94000000 | (put_at - call_at) // 4).to_bytes(4, 'little')))
    for at, old, new in rows:
        assert lib[at:at + 4] == old, (ver, hex(at))
    return ''.join('%x\t%s\t%s\t%s\n' % (a, o.hex(), n.hex(), ''.join('\\%03o' % b for b in n)) for a, o, n in rows if n != o).encode()

def runpath_at(lib):
    ph = patch_libs.phdrs(lib)
    off = lambda va: next(p['off'] + va - p['va'] for p in ph if p['type'] == 1 and p['va'] <= va < p['va'] + p['fsz'])
    d = next(p for p in ph if p['type'] == 2)
    tags = {}
    for i in range(0, d['fsz'], 16):
        tag, val = struct.unpack_from('<qQ', lib, d['off'] + i)
        tags.setdefault(tag, val)
    return off(tags[5]) + tags[29]  # DT_STRTAB + DT_RUNPATH

def fix_text(name, lib):
    kind, count, want = TEXT_FIX[name]
    old, new = (RUNPATH_OLD + b'\0', RUNPATH_NEW + b'\0' * (len(RUNPATH_OLD) - len(RUNPATH_NEW) + 1)) if kind == 'runpath' else (DAX_OLD, DAX_NEW)
    assert len(old) == len(new) and lib.count(old) == count, (name, lib.count(old))
    if kind == 'runpath':
        assert lib.index(old) == runpath_at(lib), name  # 改的正是运行时找库的目录
    new_lib = lib.replace(old, new)
    assert len(new_lib) == len(lib)
    assert sha(new_lib) == want, name
    return new_lib

def fix_ac4dec(lib):
    assert sha(lib) == AC4DEC_SHA, AC4DEC
    b = bytearray(lib)
    rx = [p for p in patch_libs.phdrs(lib) if p['type'] == 1 and p['flags'] & 1][0]
    off = lambda va: va - rx['va'] + rx['off']
    assert all(rx['va'] <= v < rx['va'] + rx['fsz'] for at, _, to in AC4DEC_FIX for v in (at, to))
    for at, old, to in AC4DEC_FIX:
        o = off(at)
        assert b[o:o + 4] == bytes.fromhex(old), hex(at)
        word = int.from_bytes(b[o:o + 4], 'little')
        assert word >> 26 == 0x25, hex(at)  # 原来是 bl
        assert b[off(to):off(to) + 4] == bytes.fromhex('5f2403d5'), hex(to)  # 目标是函数开头（bti c）
        b[o:o + 4] = (0x94000000 | ((to - at) // 4) & 0x3ffffff).to_bytes(4, 'little')
    hook = open(AC4_HOOK, 'rb').read()
    assert sha(hook) == AC4_HOOK_SHA, '补丁代码和审过的版本不同'
    at, old = AC4_PC_CTX
    assert b[off(at):off(at) + len(old) // 2] == bytes.fromhex(old), '0x2d2514 前面不是调虚表 0x98'
    for at, old, kind, slot in AC4_MC:
        o = off(at)
        assert b[o:o + 4] == bytes.fromhex(old), hex(at)
        word = int.from_bytes(b[o:o + 4], 'little')
        if kind == 'bl':
            assert word >> 26 == 0x25 and at + ((word & 0x3ffffff) << 2) == AC4_QUERY_MEM or at in (0x2d0af8, 0x2d2514, 0x2d0dd8, 0x2cfeec, 0x2d4578), hex(at)
        to = AC4_HOOK_AT + slot
        b[o:o + 4] = ((0x94000000 if kind == 'bl' else 0x14000000) | ((to - at) // 4) & 0x3ffffff).to_bytes(4, 'little')
    for at, old, new in [AC4_ROOM, AC4_KIND_LOG] + AC4_CLIENT_FIX:
        assert b[off(at):off(at) + 4] == bytes.fromhex(old), hex(at)
        b[off(at):off(at) + 4] = bytes.fromhex(new)
    patch_libs.put_code(b, AC4_HOOK_AT, hook)
    return bytes(b)

def patched(name, lib):
    if name == AC4DEC:
        new = fix_ac4dec(lib)
    elif name == patch_libs.AIDL:
        assert sha(lib) == patch_libs.AIDL_SHA, name
        hook = open(HOOK, 'rb').read()
        assert sha(hook) == patch_libs.HOOK_SHA, '补丁代码和审过的版本不同'
        new = patch_libs.patch_aidl(lib, hook)[0]
    else:
        assert sha(lib) == patch_libs.DMSHAL_SHA, name
        hook = open(HOOK_DMS, 'rb').read()
        assert sha(hook) == patch_libs.HOOK_DMS_SHA, '补丁代码和审过的版本不同'
        new = patch_libs.patch_dmshal(lib, hook)[0]
    assert sha(new) == PATCHED[name] and len(new) == len(lib), (name, sha(new))
    return new

# 换机型时，模块要挂载的这三份配置放在 overlay/<机型>/，由 port/make_overlay.py 从本机原厂文件生成
_OVERRIDE_NAMES = {
    'early/vintf/system_ext/etc/vintf/manifest.xml': 'manifest.xml',
    'early/vintf/vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml': 'clearkey.xml',
    'system/odm/etc/audio_effects_config.xml': 'audio_effects_config.xml',
}
OVERRIDE_DIR = os.path.join(HERE, 'overlay', DEVICE.lower())
OVERRIDE = {k: os.path.join(OVERRIDE_DIR, v) for k, v in _OVERRIDE_NAMES.items()
            if os.path.exists(os.path.join(OVERRIDE_DIR, v))}

def read_src(z, name):
    if name in OVERRIDE:
        return open(OVERRIDE[name], 'rb').read()
    return z.read(name)

def main():
    if DEVICE != 'PJZ110':
        miss = [v for v in ('clearkey.xml', 'audio_effects_config.xml')
                if not os.path.exists(os.path.join(OVERRIDE_DIR, v))]
        assert not miss, '缺少 overlay/%s: %s，先跑 python3 port/make_overlay.py --device %s' % (DEVICE.lower(), ', '.join(miss), DEVICE)
    raw = open(SRC, 'rb').read()
    assert sha(raw) == SRC_SHA, '原压缩包已变化'
    z = zipfile.ZipFile(SRC)
    out = {}
    for root, _, files in os.walk(MOD):
        for f in files:
            p = os.path.join(root, f)
            b = open(p, 'rb').read()
            assert b'\r' not in b or p.endswith('.hrir'), 'CRLF: ' + p   # .hrir 是二进制数据
            out[os.path.relpath(p, MOD).replace(os.sep, '/')] = b
    for f in ('install-app.sh', 'sepolicy.rule'):
        out[f] = z.read(f)
    if not HAVE_GAMEDAP and 'config.conf' in out:  # 没有游戏杜比库的机型，默认关掉游戏全景声自检
        out['config.conf'] = out['config.conf'].replace(b'ATMOS_GAME=3', b'ATMOS_GAME=0')
    want = dict(reversed(l.split()) for l in open(os.path.join(APP, 'sha256.txt')))
    app = {f: open(os.path.join(APP, f), 'rb').read() for f in ('LunarisDolby.apk',) + HELPER}
    assert all(sha(b) == want[f] for f, b in app.items()), 'app/out 和 build_app.py 生成的不同'
    for f in HELPER: out[f] = app[f]
    # 通知显示音频信息：ColorOS 17 的 dumpsys 音轨表把 Usg 列印成字母，App 的解析匹配不到，
    # 所以把 audioinfo 里的 dumpsys 路径改到 /data/adb/dolbyds（只做字母->数字的转换，见 module/dolbyds）。
    DUMP_OLD, DUMP_NEW = b'/system/bin/dumpsys\x00', b'/data/adb/dolbyds'
    assert out['audioinfo'].count(DUMP_OLD) == 1, 'audioinfo 里的 dumpsys 路径不止一处'
    out['audioinfo'] = out['audioinfo'].replace(DUMP_OLD, DUMP_NEW + b'\x00' * (len(DUMP_OLD) - len(DUMP_NEW)))
    assert len(out['audioinfo']) == len(app['audioinfo'])
    old, new = b'/system/system_ext/priv-app/LunarisDolby/LunarisDolby.apk', b'/system/system_ext/priv-app/LunarisDolby.apk'
    assert out['install-app.sh'].count(old) == 1
    out['install-app.sh'] = out['install-app.sh'].replace(old, new)
    labels = {}
    for l in z.read('labels.tsv').decode().splitlines():
        s, mode, label = l.split('\t'); labels[s] = (mode, label)
    rows = []
    done = set()
    for l in z.read('mounts.tsv').decode().splitlines():
        s, target, h = l.split('\t')
        b = read_src(z, s)
        assert s in OVERRIDE or sha(b) == h, s
        if s.startswith(DROP): continue
        if s == CODECS: b = slim_codecs(b.decode()).encode()
        if s == EFFECTS: b = (gamedap_effects(b.decode()) if HAVE_GAMEDAP else b.decode()).encode(); done.add(s)
        if s in PATCHED: b = patched(s, b); done.add(s)
        if s in TEXT_FIX: b = fix_text(s, b); done.add(s)
        mode, label = labels[s]
        if s.startswith(LIBDIR_OLD):
            assert target == '/' + s[len('system/'):] and '/' not in s[len(LIBDIR_OLD):]
            s = LIBDIR_NEW + s[len(LIBDIR_OLD):]; target = '/' + s[len('system/'):]
            assert s not in out, s
        if s == APK_OLD:
            s, target, b = APK_NEW, '/' + APK_NEW[len('system/'):], app['LunarisDolby.apk']; done.add(APK_OLD)
        out[s] = b
        rows.append((s, target, len(b), mode, label))
    assert done == set(PATCHED) | set(TEXT_FIX) | {APK_OLD, EFFECTS}, done
    if HAVE_GAMEDAP:
        for f, (h, s, label) in GAMEDAP_IN.items():   # 游戏杜比
            b = open(os.path.join(GAMEDAP, f), 'rb').read()
            assert sha(b) == h, f
            assert s not in out, s
            out[s] = b
            if label: rows.append((s, '/' + s[len('system/'):], len(b), '0644', label))
        b = gamedap_aidl(z.read(patch_libs.AIDL))
        assert GDP_AIDL not in out
        out[GDP_AIDL] = b
        rows.append((GDP_AIDL, '/' + GDP_AIDL[len('system/'):], len(b), '0644', 'u:object_r:vendor_file:s0'))
    assert sha(z.read(VENDOR_DAX)) == sha(out[ODM_DAX]), '两份杜比配置不同，不能只留 odm 那份'
    assert not any(t.startswith(('/system_ext/lib64/dolbyaidl', '/vendor/etc/dolby', '/system_ext/priv-app/LunarisDolby/')) for _, t, *_ in rows)
    out['files.tsv'] = ''.join(f'{s}\t{t}\t{n}\t{l}\n' for s, t, n, m, l in rows).encode()
    out['labels.tsv'] = ''.join(f'{s}\t{m}\t{l}\n' for s, t, n, m, l in rows).encode()
    v = ''
    for name, src, target, label in VINTF:
        b = read_src(z, src); out['early/' + name] = b
        v += f'{name}\t{target}\t{STOCK[target]}\t{sha(b)}\t{label}\n'
    out['early/vintf.tsv'] = v.encode()
    out['stock.conf'] = f"EFFECTS_STOCK={STOCK['/odm/etc/audio_effects_config.xml']}\nEFFECTS_OURS={sha(out['system/odm/etc/audio_effects_config.xml'])}\n".encode()
    assert sha(out[EFFECTS]) not in EFFECTS_OLD
    out['stock.conf'] += f'EFFECTS_OLD="{" ".join(EFFECTS_OLD)}"\n'.encode()
    out['stock.conf'] += f'PLAYER_STOCK={PLAYER_SHA}\n'.encode()
    # 认得的系统播放器版本：校验值:代码段位置:系统版本（指令表 nuplayer-<系统版本>.tsv）
    out['stock.conf'] += ('NUPLAYER_STOCK="%s"\n' % ' '.join(f'{h}:{t:08x}:{v}' for v, _, h, t, _, _ in NUPLAYER)).encode()
    out['player.tsv'] = player_rows()
    for v, *rest in NUPLAYER:
        out[f'nuplayer-{v}.tsv'] = nuplayer_rows(v, *rest)
    out['device.env'] = f'MODEL={DEVICE}\nSDK=37\n'.encode()
    dn = {'PJZ110': '一加 13', 'PLK110': '一加 15'}.get(DEVICE, DEVICE)
    out['module.prop'] = out['module.prop'].replace(
        '（PJZ110 / NoMount 版）'.encode(), f'（{DEVICE} / NoMount 版）'.encode())
    out['module.prop'] = out['module.prop'].replace(
        '只用于一加 13（PJZ110）'.encode(), f'只用于{dn}（{DEVICE}）'.encode())
    prop = dict(l.split('=', 1) for l in out['module.prop'].decode().splitlines())
    os.makedirs(DIST, exist_ok=True)
    dst = os.path.join(DIST, f"{prop['id']}-{prop['version']}.zip")
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as w:
        for name in sorted(out):
            i = zipfile.ZipInfo(name, (2026, 12, 2, 0, 0, 0))
            i.create_system = 3
            i.external_attr = (0o100755 if name.endswith('.sh') or '/bin/hw/' in name or name in ('audioinfo', 'atmosprobe') else 0o100644) << 16
            i.compress_type = zipfile.ZIP_DEFLATED
            w.writestr(i, out[name])
    print(dst); print('文件', len(rows), '条，压缩包', os.path.getsize(dst), '字节，sha256', sha(open(dst, 'rb').read()))
main()
