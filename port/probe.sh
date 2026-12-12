#!/usr/bin/env bash
# 只读体检：不动手机、不需要 root，只用 adb 的 shell 读文件。
# 用法：./port/probe.sh          （手机已连、adb devices 里有 device）
# 把输出整段贴回来即可。
set -u
ADB=${ADB:-adb}
command -v "$ADB" >/dev/null || { echo "找不到 adb"; exit 1; }
[ "$("$ADB" devices | awk 'NR>1 && $2=="device"' | wc -l)" -ge 1 ] || {
  echo "没有已授权设备"; exit 1; }

p() { "$ADB" shell getprop "$1" 2>/dev/null | tr -d '\r'; }
echo "== 机型 =="
echo "  model        : $(p ro.product.model)"
echo "  brand        : $(p ro.product.brand)  ($(p ro.product.marketname))"
echo "  android      : $(p ro.build.version.release)  sdk $(p ro.build.version.sdk)"
echo "  build        : $(p ro.build.display.id)  ($(p ro.build.version.incremental))"
echo "  system_ext   : $(p ro.system_ext.build.fingerprint)"
echo "  ColorOS/OS   : $(p ro.build.version.oplusrom) $(p ro.oplus.version)"

echo ""
echo "== 杜比库在不在 =="
for f in \
  /vendor/lib64/soundfx/libswdapaidl.so \
  /system_ext/lib64/dolbyaidl/libdmshal_dolby.so \
  /system_ext/lib64/dolbyaidl/libcodec2_soft_ac4dec_dolby.so \
  /system_ext/lib64/dolbyaidl/libdlbdsservice_dolby.so \
  /system_ext/lib64/libcodec2_soft_ac4dec_dolby.so \
  /system/lib64/libmediaplayerservice.so \
  /system_ext/lib64/libmediaplayerservice.so ; do
  line=$("$ADB" shell "ls -l $f 2>/dev/null" | tr -d '\r')
  if [ -n "$line" ]; then
    sha=$("$ADB" shell "sha256sum $f 2>/dev/null" | tr -d '\r' | cut -d' ' -f1)
    echo "  [有] $f"
    echo "       $line"
    echo "       sha256 $sha"
  else
    echo "  [无] $f"
  fi
done

echo ""
echo "== dolbyaidl 目录 =="
"$ADB" shell "ls -l /system_ext/lib64/dolbyaidl/ 2>/dev/null" | tr -d '\r' | sed 's/^/  /' | head -40

echo ""
echo "== 相关配置 =="
for f in /odm/etc/dolby /vendor/etc/dolby /vendor/etc/vintf/manifest.xml \
         /vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml \
         /odm/etc/audio_effects_config.xml ; do
  if "$ADB" shell "ls -d $f 2>/dev/null" | tr -d '\r' | grep -q .; then
    echo "  [有] $f"
  else
    echo "  [无] $f"
  fi
done
echo "  audio_effects_config 里有 dap/libswdapaidl 吗："
"$ADB" shell "grep -o -e 'libswdapaidl.so' -e 'name=\"dap\"' /odm/etc/audio_effects_config.xml /vendor/etc/audio_effects_config.xml 2>/dev/null" | tr -d '\r' | sed 's/^/    /' 

echo ""
echo "== 杜比相关包 / 其他库 =="
"$ADB" shell "pm list packages 2>/dev/null | grep -i -e dolby -e oplus.dolby" | tr -d '\r' | sed 's/^/  /'
"$ADB" shell "find /system/lib64 /system_ext/lib64 /vendor/lib64 -maxdepth 2 -iname '*dolby*' 2>/dev/null" | tr -d '\r' | sed 's/^/  /' | head -30
echo ""
echo "== 结束 =="
