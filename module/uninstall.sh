#!/system/bin/sh
# 卸载：恢复音效中心，卸掉由本模块装的杜比 App，删掉早期文件。
# 出错存档一起删；杜比自己的数据 /data/vendor/dolby 不删。
M=${0%/*}
. "$M/common.sh"
R="$M/.runtime"
rm -f /data/adb/dolbyds
CENTER=com.oplus.audio.effectcenter
restore_center=0
remove_app=0
[ "$(cat "$R/audioeffectcenter-disabled-by-module" 2>/dev/null)" != "$CENTER" ] || restore_center=1
[ ! -e "$R/app-installed-by-module" ] || remove_app=1

# 卸载脚本在开机早期运行，这时还不能操作应用，所以放到后台等开机完成
if [ "$restore_center$remove_app" != 00 ]; then
    (
        run_pm() { "$BB" timeout -s TERM -k 2 "$@"; }
        n=0
        while [ "$(getprop sys.boot_completed)" != 1 ] && [ "$n" -lt 120 ]; do n=$((n+1)); sleep 2; done
        sleep 10
        n=0
        while [ "$n" -lt 3 ] && [ "$restore_center$remove_app" != 00 ]; do
            n=$((n+1))
            if [ "$restore_center" = 1 ]; then
                run_pm 10 pm enable --user 0 "$CENTER" && restore_center=0
            fi
            if [ "$remove_app" = 1 ]; then
                # 只卸 /data/app 里的；已经没有了就算完成
                case "$(run_pm 10 pm path --user 0 "$DOLBY_APP")" in
                    package:/data/app/*) run_pm 20 pm uninstall --user 0 "$DOLBY_APP" && remove_app=0 ;;
                    '') [ -z "$(run_pm 10 pm path android)" ] || remove_app=0 ;;
                    *) remove_app=0 ;;
                esac
            fi
            sleep 5
        done
    ) </dev/null >/dev/null 2>&1 &
fi
for p in /metadata/vold/ksu/$ID /metadata/watchdog/ksu/$ID /metadata/ksu/$ID; do
    if [ -d "$p" ] && [ ! -L "$p" ] && [ "$(readlink -f "$p")" = "$p" ]; then rm -rf "$p"; fi
done
[ -L "${LOGS%/*}" ] || rm -rf "${LOGS%/*}"
