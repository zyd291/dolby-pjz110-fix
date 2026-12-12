# port/ —— 把杜比模块移植到别的机型

本目录是"换机型"实际走过的流程和脚本。当前目标机是一加 15（`PLK110`，Android 17，
安全补丁 2026-11-01），模块出自一加 13（`PJZ110`）的版本。

工具脚本（`scan.py` / `port.py` / `collect*.sh` / `make_overlay.py`）依赖目标库的 `.dynsym`、
`.rela.plt` 与 Android 压缩重定位，能按符号把补丁点重新算出来；`build.py` 用 `DEVICE`
参数选择机型，不再手抄 SHA 和偏移。

## 先说结论：这台机器的原厂没有杜比音频栈

一加 15 原厂（卸载所有模块后）的情况是：

- **没有** `/system_ext/lib64/dolbyaidl/` 目录，也没有 `libswdapaidl.so`、`libdmshal_dolby.so`、
  `libcodec2_soft_ac4dec_dolby.so`、`libdlbdsservice_dolby.so`；
- 没有 `/vendor/lib64/vendor.dolby.hardware.dms@2.0*.so`、没有 `/vendor/lib64/soundfx/libswdap.so`、
  没有 `/vendor/etc/media_codecs_c2_audio.xml`、没有 `/odm/etc/dolby/dax-default.xml`；
- 只有杜比视界相关的库（`libdolbyclstc.so` 等）和空间音频的 `liboplusaudiospatializer*.so`。

也就是说整套杜比 AIDL 栈是**模块带进来的**（模块的 `system/` 里就放着这些库），
而模块在原厂上要挂载的三份配置，是跟着原厂文件走的。三份配置的校验值是：

| 文件 | 原厂 SHA-256 | 模块挂载的版本 |
|---|---|---|
| `/system_ext/etc/vintf/manifest.xml` | `9e43a7c6…` | 与源包 `early/vintf/…/manifest.xml` 相同（`7e90836a…`） |
| `/vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml` | `61d13865…` | 原厂 + 3 条 HAL（`overlay/plk110/clearkey.xml`） |
| `/odm/etc/audio_effects_config.xml` | `52118a78…` | 原厂 + `libswdapaidl.so` + `dap` 效果（`overlay/plk110/audio_effects_config.xml`） |

两个播放器库在原厂上就在，SHA 与仓库里的 `PLAYER_SHA`/`NUPLAYER_SHA` 一致：
`liboplusmediaplayerservice.so` = `a5ecaec1…`、`libmediaplayerservice.so` = `d451f370…`。

## 流程

```bash
# 1. 从手机抓原厂文件（要 root；只读）
./port/collect_ssh.sh            # ssh 通道，写入 port/target；adb 版见 collect.sh
# 2. 体检：地址是否可自动重定位，配置是否需要合并
python3 port/scan.py --target port/target --out port/out/plk110
# 3. 由原厂配置生成模块要挂载的三份配置
python3 port/make_overlay.py --device PLK110 --stock stock/plk110 --out overlay/plk110
# 4. 打包（DEVICE 决定机型校验值、overlay、module.prop 文案）
DEVICE=PLK110 python3 build.py   # -> dist/dolby_pjz110_fix-1.1.1.zip
```

`stock/plk110/` 里放原厂文件：三份配置 + 两个播放器库。`build.py` 只拿它们做校验，
不会打进包里；真正挂载的是 `overlay/plk110/`。

### 为什么配置要"合并"而不是整份替换

原厂 `audio_effects_config.xml` 是 2.0 版、带 Qualcomm/OPlus 的一堆库和效果；源包里那份是
一加 13 的同名文件。直接替换会把一加 15 自己的效果器弄丢。`make_overlay.py` 的做法是：
保留原厂文件，只在 `</libraries>` 前补一行库、在 `</effects>` 前补一条 `dap` 效果；
clearkey 同理，只在 `</manifest>` 前补三条 HAL。补完的内容与原模块实际挂载的版本
语义完全一致（已用脚本核对：库、效果、HAL 列表逐项相同）。

## scan.py 的报告怎么读

`port/out/plk110/report.md` 每行一项，`结论` 列：

| 结论 | 意思 | 要做什么 |
|---|---|---|
| `一致` | 目标机/目标配置与仓库里的值一样 | 不用管 |
| `已自动定位` | 值不同，但按符号/特征唯一找到了 | 不用管 |
| `需合并` | 配置里缺模块要加的那几项 | 跑 `make_overlay.py` |
| `需人工` | 定位不到或有多个候选 | 按"说明"列人工确认，别硬打补丁 |
| `缺文件` | 目标机没有这个文件 | 先确认这个机型是不是本来就不需要 |

## 工具脚本

- `scan.py --target DIR --out DIR`：逐项比对，输出 `report.md` + `plan.json`。
  `--self-test` 会从底包解出原版库再扫，应全部"一致"，用来确认工具本身没跑偏。
- `port.py --target DIR [--rebuild] [--apply]`：按目标库重新生成 `patch/*.ld` 里的常量、
  重编 `hook*.bin`、把三个库打上补丁，输出到 `port/out/patched/`。
  它和 `build.py` 是两条独立路径：`build.py` 用仓库里已验证过的常量直接打包；
  `port.py` 用于"对方库版本变了、偏移要重算"的情况。
- `collect.sh`（adb）/ `collect_ssh.sh`（ssh）：抓文件。抓不到的不报错，只提示。
- `make_overlay.py`：见上。

## 验证与安装

1. 打包前会断言：底包 SHA、三个待补丁库的 SHA、播放器库 SHA、patch 代码命中过的 SHA。
   任何一项不符都会直接报错，不会打出半成品。
2. 补丁代码语义（不连手机）：

   ```bash
   NDK_BIN=/usr/lib/llvm-19/bin python3 patch/run_hook_ac4.py dist/你的包.zip
   ```

   本仓库这条用例共 1524 条检查；重编过的 `hook_ac4.bin` 也全部通过。
3. 实机：KernelSU 里刷入 → 重启 → `logcat -s DolbyFix` 看挂载日志，杜比 App 里看是否出现
   7.1.4 / 12 声道。`patch/run_hook_dms.py`、`tests/` 下还有几个不依赖手机的用例。

## 通知显示音频信息：dumpsys 格式差异（一加 15 / ColorOS 17）

App 里的 `AudioDump` 用正则解析 `dumpsys media.audio_flinger` 的音轨表，要求
`SRate ST Usg CT` 是四个连续整数；ColorOS 17 把 `Usg` 列印成字母（`e`=媒体、`d`=提示音），
正则匹配不到，于是「当前音频信息」一直不出现。

模块的修法（不需要重编 App）：

- `audioinfo` 二进制里写死的 `/system/bin/dumpsys` 被改成 `/data/adb/dolbyds`（`build.py` 打包时替换，等长、不改文件大小）；
- `/data/adb/dolbyds` 是 `module/dolbyds`：调用真正的 `dumpsys`，再用 `sed` 把音轨表的 `e`→`1`、`d`→`5`；
- `customize.sh`（安装时）和 `post-fs-data.sh`（每次开机）负责把脚本放到 `/data/adb/dolbyds`；
  `uninstall.sh` 删除它。

一加 15 上验证：放歌时通知出现「E-AC3 JOC · 2 声道 · 48kHz / 手机扬声器 · 1179 kbps · 输出 24bit」。

## 已知限制

- 地址推导依赖 `.dynsym`。库被 strip 到没有 `.dynsym` 时 `scan.py` 会大面积报"需人工"。
- `hook_ac4.bin` 的字节随 clang 版本变化（本机 clang 19 编出 6128B，仓库里是 6132B，
  多 4 字节），所以重编后 `AC4_HOOK_SHA` 必须更新，**不能用"字节一致"当正确性判据**，
  要用 `run_hook_ac4.py` 的仿真结果。
- 播放器库的两处补丁（`PLAYER_FIX`、`NUPLAYER_*`）不做自动重定位：地址依赖具体 ROM，
  `scan.py` 只做结构体检，确认位置上的原字节没问题后，靠 `build.py` 的常量打补丁。
- 一加 15 的 `/system/lib64/libmediaplayerservice.so` 与原厂 PJZ110 不是同一份
  （`2a011098…` / 1,640,048 字节 vs `d451f370…` / 1,635,944 字节）。上游 1.5.5 已把
  `17.0.2.300`（`2a011098…`）收进 `build.py` 的 `NUPLAYER` 多版本表（同一份
  `patch/out/nuplayer.bin`，代码段起点 `0x7c000`、注入区 `0x17f760`、调用点 `0xd74b0`），
  所以移植分支直接复用上游机制；本机只需把该库放到
  `stock/plk110/libmediaplayerservice-17.0.2.300.so`（`build.py` 的 `stock_file()` 会先查
  `stock/<机型>/`）。PLT 桩要用 GOT 槽反解，**不要**用 `.rela.plt` 顺序猜。
