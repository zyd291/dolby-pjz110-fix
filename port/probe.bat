@echo off
chcp 65001 >nul
rem Windows 用：手机连好、adb devices 里能看到设备后，双击这个文件或 cmd 里运行。
rem 整段输出贴回来即可（只读，不动手机，不需要 root）。
where adb >nul 2>nul || (echo 找不到 adb，先把 platform-tools 加到 PATH & pause & exit /b 1)
adb devices | findstr /r "device$" >nul || (echo 没有已授权设备：解锁手机，点"允许USB调试" & pause & exit /b 1)

adb shell "echo '== 机型 =='; echo model=$(getprop ro.product.model); echo market=$(getprop ro.product.marketname); echo android=$(getprop ro.build.version.release) sdk=$(getprop ro.build.version.sdk); echo build=$(getprop ro.build.display.id); echo increment=$(getprop ro.build.version.incremental); echo oplusrom=$(getprop ro.build.version.oplusrom); echo '== 杜比库 =='; for f in /vendor/lib64/soundfx/libswdapaidl.so /system_ext/lib64/dolbyaidl/libdmshal_dolby.so /system_ext/lib64/dolbyaidl/libcodec2_soft_ac4dec_dolby.so /system_ext/lib64/dolbyaidl/libdlbdsservice_dolby.so /system_ext/lib64/libcodec2_soft_ac4dec_dolby.so /system/lib64/libmediaplayerservice.so /system_ext/lib64/libmediaplayerservice.so; do if [ -e $f ]; then echo '[有] '$f; ls -l $f | cut -d' ' -f5-; sha256sum $f; else echo '[无] '$f; fi; done; echo '== dolbyaidl 目录 =='; ls -l /system_ext/lib64/dolbyaidl/ 2>/dev/null; echo '== 配置 =='; for f in /odm/etc/dolby /vendor/etc/dolby /odm/etc/audio_effects_config.xml /vendor/etc/vintf/manifest.xml /vendor/etc/vintf/manifest/android.hardware.drm-service.clearkey.xml; do if [ -e $f ]; then echo '[有] '$f; else echo '[无] '$f; fi; done; grep -o -e libswdapaidl.so -e 'name=.dap.' /odm/etc/audio_effects_config.xml /vendor/etc/audio_effects_config.xml 2>/dev/null; echo '== 杜比包 =='; pm list packages 2>/dev/null | grep -i dolby; echo '== 其他 dolby 库 =='; find /system/lib64 /system_ext/lib64 /vendor/lib64 -maxdepth 2 -iname '*dolby*' 2>/dev/null; echo '== 结束 =='"
pause
