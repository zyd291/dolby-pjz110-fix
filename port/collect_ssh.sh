#!/usr/bin/env bash
# 通过 ssh 从目标机把移植要用的文件抓到 port/target/（只读，不改目标机）。
# 用法：./port/collect_ssh.sh
#       ./port/collect_ssh.sh --dir 别的目录
# 依赖：/root/.config/dolby-port/dssh（内含密码文件路径），或设 SSH="ssh -p 2222 root@host"。
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
DST="$HERE/target"
[ "${1:-}" = "--dir" ] && DST="$2"
SSH=${SSH:-/root/.config/dolby-port/dssh}

say() { printf '%s\n' "$*"; }
die() { printf '✗ %s\n' "$*" >&2; exit 1; }

[ -x "$SSH" ] || command -v "$SSH" >/dev/null || die "找不到 ssh 通道：$SSH"
mkdir -p "$DST"

# 目标机路径 → 本地平铺文件名（port/scan.py 按这个文件名找）
PAIRS='
/vendor/lib64/soundfx/libswdapaidl.so|libswdapaidl.so
/system_ext/lib64/dolbyaidl/libdmshal_dolby.so|libdmshal_dolby.so
/system_ext/lib64/dolbyaidl/libcodec2_soft_ac4dec_dolby.so|libcodec2_soft_ac4dec_dolby.so
/system_ext/lib64/dolbyaidl/libdlbdsservice_dolby.so|libdlbdsservice_dolby.so
/system/lib64/libmediaplayerservice.so|libmediaplayerservice.so
/system_ext/lib64/liboplusmediaplayerservice.so|liboplusmediaplayerservice.so
/system_ext/lib64/libmediaplayerservice.so|libmediaplayerservice.so
/system_ext/etc/vintf/manifest.xml|manifest.xml
/vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml|drm-service.clearkey.xml
/odm/etc/audio_effects_config.xml|audio_effects_config.xml
'

# 额外留档（不进 scan，只用于比对模块里别的补丁点）
EXTRA='
/vendor/etc/vintf/manifest.xml|vendor-manifest.xml
/odm/etc/dolby/dax-default.xml|dax-default.xml
/vendor/lib64/libdlbdsservice.so|libdlbdsservice.so
/system_ext/bin/hw/dolbycodecservice|dolbycodecservice
/system_ext/bin/hw/vendor.dolby.dms.service|vendor.dolby.dms.service
/system_ext/etc/permissions/privapp-permissions-dolby.xml|privapp-permissions-dolby.xml
/my_product/build.prop|my_product-build.prop
/odm/etc/build.prop|odm-build.prop
'

grab() {   # grab 远端路径 本地文件名
  local src=$1 name=$2 tmp="$DST/.$2.tmp"
  if "$SSH" "cat '$src'" </dev/null >"$tmp" 2>/dev/null && [ -s "$tmp" ]; then
    mv "$tmp" "$DST/$name"
    say "✓ $(du -h "$DST/$name" | cut -f1)  $name  ← $src"
  else
    rm -f "$tmp"
    say "✗ 缺  $src"
  fi
}

while IFS='|' read -r src name; do
  [ -n "$src" ] || continue
  [ -e "$DST/$name" ] && [ -s "$DST/$name" ] && { say "· 已有 $name"; continue; }
  grab "$src" "$name"
done <<EOF
$PAIRS
EOF

while IFS='|' read -r src name; do
  [ -n "$src" ] || continue
  [ -e "$DST/$name" ] && [ -s "$DST/$name" ] || grab "$src" "$name"
done <<EOF
$EXTRA
EOF

chmod 644 "$DST"/*.so "$DST"/*.xml "$DST"/*.prop 2>/dev/null
say ""
say "完成：$DST"
