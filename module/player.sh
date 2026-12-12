#!/system/bin/sh
# 改系统播放器，共两件事，各自可以在 config.conf 里关：
# 1. 让它能放 AC3 和 E-AC3。它看到音效类型不是 dolby，就不给这两种格式解码，这里跳过这个判断。
# 2. 耳机空间音频开着时，放多声道 E-AC3 就要 12 声道，让头部追踪能转动每个声道。
#    原来它要等安卓通知“空间音频已打开”，但手机用 OPPO 的空间音频时，安卓不发这个通知。
# 只改它的进程内存，不改任何文件，不影响别的应用；重启手机就没了。
# 系统播放器每次启动时，由 init 运行一次，不常驻。
M=${0%/*}
. "$M/common.sh"
R="$M/.runtime"
tab=$(printf '\t')
mkdir -p "$R"
boot=$(boot_id)
now=$(cut -d. -f1 /proc/uptime)
set -- $(cat "$R/player.state" 2>/dev/null)
last=
quick=0
[ "$1" != "$boot" ] || { last=$2; quick=${3:-0}; }
if [ "$(cat "$R/player.boot" 2>/dev/null)" = "$boot" ]; then
    exec >> "$R/player.log" 2>&1
else
    echo "$boot" > "$R/player.boot"
    exec > "$R/player.log" 2>&1
fi
name=
say() { echo "${now}s $name$*"; }
bad() { say "$*"; note "系统播放器 ${name:-AC3：}$*"; }
sha() { set -- $(sha256sum "$1" 2>/dev/null); echo "$1"; }

ac3=1
spat=1
if [ "$(conf FIX_AC3)" = 0 ]; then ac3=0; rm -f "$R/player.off"; say 'OFF 设置为不修'; fi
[ "$(conf FIX_SPAT)" != 0 ] || spat=0
[ "$ac3$spat" != 00 ] || exit 0
[ ! -e "$R/player.off" ] || { say "OFF $(cat "$R/player.off")"; exit 0; }
[ ! -e "$M/disable" ] && [ ! -e "$M/remove" ] || { say 'SKIP 模块已停用'; exit 0; }
P=$(preinit_dir)
is_active && [ ! -e "$P/blocked" ] || { say 'SKIP 本次开机没有启用模块'; exit 0; }

# 改完 2 分钟内又重启，算一次可疑；连续 3 次就不再改
[ -z "$last" ] || { if [ $((now - last)) -lt 120 ]; then quick=$((quick+1)); else quick=0; fi; }
if [ "$quick" -ge 3 ]; then
    echo '系统播放器反复重启，已停止修改' > "$R/player.off"
    bad "OFF $(cat "$R/player.off")"
    exit 0
fi

. "$M/stock.conf"

# 手机 shell 只有 32 位整数，地址用 busybox 算；以 4 字节为单位
spot() { "$BB" sh -c "echo \$(( (0x$start - 0x$text + 0x$1) / 4 ))"; }
peek() { dd if="/proc/$pid/mem" bs=4 skip="$1" count=1 2>/dev/null | od -An -tx1 | tr -d ' \n'; }
# maps 里段偏移是 8 位零填充，stock.conf 里没填充，统一去前导 0 再比
norm() { s=$(printf '%s' "$1" | tr 'A-F' 'a-f'); s=${s#"${s%%[!0]*}"}; printf '%s' "${s:-0}"; }

fix() { # 库 代码段在文件里的位置 应有的校验值 指令表
    lib=$1
    text=$2
    table=$4
    [ "$(sha "$lib")" = "$3" ] || { bad 'SKIP 系统播放器和适配的版本不同'; return; }
    # 等系统播放器把这个库加载进来
    n=0
    start=
    while [ "$n" -lt 30 ]; do
        pid=$(getprop init.svc_debug_pid.media)
        case "$pid" in
            ''|*[!0-9]*) ;;
            *)
                while read -r range perm off dev ino path; do
                    [ "$perm" = "r-xp" ] && [ "$path" = "$lib" ] \
                        && [ "$(norm "$off")" = "$(norm "$text")" ] || continue
                    start=${range%%-*}
                    break
                done < "/proc/$pid/maps"
                ;;
        esac
        [ -z "$start" ] || break
        n=$((n+1))
        sleep 1
    done
    [ -n "$start" ] || { bad 'SKIP 系统播放器没有加载这个库'; return; }
    # 先全部核对，有一处不对就都不改
    n=0
    while IFS="$tab" read -r offset old new octal; do
        have=$(peek "$(spot "$offset")")
        [ "$have" = "$old" ] || [ "$have" = "$new" ] || { bad "SKIP 内容和预期不同：$offset"; return; }
        n=$((n+1))
    done < "$table"
    [ "$n" -gt 0 ] || { say 'SKIP 没有要改的内容'; return; }
    # 写之前先记账，写完就崩也能数到
    echo "$boot $now $quick" > "$R/player.state"
    while IFS="$tab" read -r offset old new octal; do
        at=$(spot "$offset")
        [ "$(peek "$at")" = "$new" ] || printf "$octal" | dd of="/proc/$pid/mem" bs=4 seek="$at" count=1 conv=notrunc 2>/dev/null
        [ "$(peek "$at")" = "$new" ] || { bad "FAIL 没有写进去：$offset"; return; }
    done < "$table"
    say "OK 已修改 $n 处，pid=$pid"
}

[ "$ac3" = 0 ] || fix /system_ext/lib64/liboplusmediaplayerservice.so 0000e000 "$PLAYER_STOCK" "$M/player.tsv"
[ "$spat" = 1 ] || exit 0
name='空间音频：'
# 各系统版本的这个库都认：stock.conf 里每项是“校验值:代码段位置:系统版本”，指令表是 nuplayer-<系统版本>.tsv
NU=/system/lib64/libmediaplayerservice.so
nu=$(sha "$NU")
for v in $NUPLAYER_STOCK; do
    [ "${v%%:*}" = "$nu" ] || continue
    v=${v#*:}
    fix "$NU" "${v%%:*}" "$nu" "$M/nuplayer-${v#*:}.tsv"
    exit 0
done
bad 'SKIP 系统播放器和适配的版本不同'
