#!/usr/bin/env bash
# 从连着的手机上把移植要用的文件抓到 port/target/。
# 用法：./port/collect.sh            （手机已开 USB 调试、adb devices 能看到、su 可用）
#       ./port/collect.sh --dir 别的目录
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
DST="$HERE/target"
[ "${1:-}" = "--dir" ] && DST="$2"
ADB=${ADB:-adb}

say() { printf '%s\n' "$*"; }
die() { printf '✗ %s\n' "$*" >&2; exit 1; }

command -v "$ADB" >/dev/null || die "找不到 adb，装 platform-tools 或设 ADB=/path/to/adb"
N=$("$ADB" devices | awk 'NR>1 && $2=="device"' | wc -l)
[ "$N" -ge 1 ] || die "没有已授权的设备（adb devices 里要有 device 那行；先解锁手机点\"允许调试\"）"

mkdir -p "$DST"

# 目标机上的路径 → 本地文件名（port/scan.py 按这个文件名找）
FILES="
/vendor/lib64/soundfx/libswdapaidl.so                         libswdapaidl.so
/system_ext/lib64/dolbyaidl/libdmshal_dolby.so                libdmshal_dolby.so
/system_ext/lib64/dolbyaidl/libcodec2_soft_ac4dec_dolby.so    libcodec2_soft_ac4dec_dolby.so
/system_ext/lib64/dolbyaidl/libdlbdsservice_dolby.so          libdlbdsservice_dolby.so
/system/lib64/libmediaplayerservice.so                        libmediaplayerservice.so
/system_ext/lib64/libmediaplayerservice.so                    liboplusmediaplayerservice.so
"
CONFIGS="
/vendor/etc/vintf/manifest.xml                                       manifest.xml
/vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml drm-service.clearkey.xml
/odm/etc/audio_effects_config.xml                                    audio_effects_config.xml
"

grab() {   # grab 手机路径 本地文件名
  local src=$1 name=$2 tmp="$DST/.$2.tmp"
  if "$ADB" exec-out su -c "cat '$src'" >"$tmp" 2>/dev/null && [ -s "$tmp" ]; then
    mv "$tmp" "$DST/$name"
    say "✓ $(du -h "$DST/$name" | cut -f1)  $name"
  else
    rm -f "$tmp"
    say "· 拿不到 $src（这个机型可能没有，或路径不同）"
  fi
}

say "== 手机信息 =="
"$ADB" shell getprop ro.product.model 2>/dev/null | sed 's/^/  型号: /'
"$ADB" shell getprop ro.build.version.release 2>/dev/null | sed 's/^/  Android: /'
"$ADB" shell getprop ro.build.display.id 2>/dev/null | sed 's/^/  版本: /'
"$ADB" shell getprop ro.build.version.security_patch 2>/dev/null | sed 's/^/  补丁: /'
"$ADB" shell getprop ro.system_ext.build.fingerprint 2>/dev/null | sed 's/^/  system_ext: /'

say "== 库文件 =="
printf '%s\n' "$FILES" | while read -r src name; do
  [ -z "${src:-}" ] && continue
  grab "$src" "$name"
done

say "== 配置文件 =="
printf '%s\n' "$CONFIGS" | while read -r src name; do
  [ -z "${src:-}" ] && continue
  grab "$src" "$name"
done

# 有的 ROM 把解码器库放在别处，顺手找一下
say "== 兜底搜索（只报路径，不复制）=="
for f in libcodec2_soft_ac4dec_dolby.so libswdapaidl.so libdmshal_dolby.so libdlbdsservice_dolby.so; do
  hit=$("$ADB" shell "su -c \"find /system/lib64 /system_ext/lib64 /vendor/lib64 /odm/lib64 -name $f 2>/dev/null\"" 2>/dev/null | tr -d '\r' | head -3)
  [ -n "$hit" ] && printf '  %s:\n%s\n' "$f" "$(printf '%s' "$hit" | sed 's/^/    /')"
done

say ""
say "抓到的文件在 $DST"
say "下一步：python3 port/scan.py --target $DST   看报告 port/out/report.md"
