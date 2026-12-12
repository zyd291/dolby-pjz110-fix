#!/system/bin/sh
# 在手机上的 root 终端里跑这一个文件就行（Termux + su、MT 管理器终端、KSU 的 adb shell su 都可以）。
#
#   sh harvest.sh              # 结果在 /sdcard/dolby-port.tgz
#   sh harvest.sh /sdcard/x.tgz
#
# 只读：不写 /system、不装东西，只把要用的库和配置复制到 /data/local/tmp 打个包。
set -u
OUT=/data/local/tmp/dolby-port
TAR="${1:-/sdcard/dolby-port.tgz}"

say() { printf '%s\n' "$*"; }
[ "$(id -u 2>/dev/null)" = 0 ] || say "！当前不是 root，系统库多半读不到（先 su）"

rm -rf "$OUT"
mkdir -p "$OUT" 2>/dev/null || { say "建不了 $OUT"; exit 1; }

# ---------- 机型/系统信息 ----------
{
  for p in ro.product.model ro.product.device ro.product.name ro.product.brand \
           ro.build.version.release ro.build.version.sdk ro.build.display.id \
           ro.build.fingerprint ro.system_ext.build.fingerprint ro.vendor.build.fingerprint \
           ro.build.version.security_patch ro.boot.verifiedbootstate ro.debuggable; do
    printf '%s=%s\n' "$p" "$(getprop "$p" 2>/dev/null)"
  done
} >"$OUT/props.txt" 2>/dev/null

# ---------- 要分析的库 ----------
copy() {   # copy 手机路径 包内文件名
  if [ -f "$1" ]; then
    if cp -f "$1" "$OUT/$2" 2>/dev/null; then say "  ✓ $2  $(wc -c <"$OUT/$2" 2>/dev/null) 字节"; return 0; fi
    say "  ✗ 复制失败（权限？）$1"
  else
    say "  · 没有 $1"
  fi
  return 1
}

say "== 库 =="
copy /vendor/lib64/soundfx/libswdapaidl.so                    libswdapaidl.so
copy /system_ext/lib64/dolbyaidl/libdmshal_dolby.so           libdmshal_dolby.so
copy /system_ext/lib64/dolbyaidl/libcodec2_soft_ac4dec_dolby.so libcodec2_soft_ac4dec_dolby.so
copy /system_ext/lib64/dolbyaidl/libdlbdsservice_dolby.so     libdlbdsservice_dolby.so
copy /system/lib64/libmediaplayerservice.so                   libmediaplayerservice.so
copy /system_ext/lib64/libmediaplayerservice.so               liboplusmediaplayerservice.so

# 有的 ROM 路径不一样，兜底搜一遍（只记录路径）
say "== 兜底搜索 =="
for f in libswdapaidl.so libdmshal_dolby.so libcodec2_soft_ac4dec_dolby.so \
         libdlbdsservice_dolby.so liboplusmediaplayerservice.so libmediaplayerservice.so; do
  hit=$(find /system/lib64 /system_ext/lib64 /vendor/lib64 /odm/lib64 -name "$f" 2>/dev/null | head -5)
  [ -n "$hit" ] && { say "  $f:"; printf '%s\n' "$hit" | sed 's/^/    /'; }
done | tee "$OUT/find.txt"

# ---------- 配置 ----------
say "== 配置 =="
copy /system_ext/etc/vintf/manifest.xml                                  manifest.xml
copy /vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml clearkey.xml
copy /vendor/etc/audio_effects_config.xml                                audio_effects_config.xml
copy /odm/etc/audio_effects_config.xml                                   odm_audio_effects_config.xml
copy /odm/etc/dolby/dax-default.xml                                      dax-default.xml

# 目录清单：看有没有同名库冲突、有没有已经装过杜比模块
{
  ls -l /system_ext/lib64 2>/dev/null | sed -n '/dolby/Ip'
  ls -l /vendor/lib64/soundfx 2>/dev/null | sed -n '/dap/Ip'
  for d in /data/adb/modules/*; do
    [ -d "$d" ] || continue
    printf '%s  %s\n' "$(basename "$d")" "$(grep -m1 '^description=' "$d/module.prop" 2>/dev/null)"
  done
} >"$OUT/info.txt" 2>&1

# ---------- 打包 ----------
cd /data/local/tmp || exit 1
tar -czf "$TAR" dolby-port 2>/dev/null || { say "打包失败：$TAR"; exit 1; }
say ""
say "好了：$TAR  （$(wc -c <"$TAR") 字节）"
command -v sha256sum >/dev/null && sha256sum "$TAR"
say "把这个文件发给我，或者用 adb pull 出来。"
