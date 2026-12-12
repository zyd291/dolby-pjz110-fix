#!/system/bin/sh
# 在 NoMount 加载模块文件之前运行，决定本次开机要不要加载。
M=${0%/*}
. "$M/common.sh"
R="$M/.runtime"
mkdir -p "$R"
exec > "$R/post-fs-data.log" 2>&1
rm -f "$R/refuse" "$R/refuse.boot"
P=$(preinit_dir)
if ! is_active; then
    touch "$M/skip_mount"
    echo "SKIP $(cat "$P/skip" 2>/dev/null)"
    exit 0
fi
problem=$(nomount_problem)
if [ -n "$problem" ]; then
    touch "$M/skip_mount"
    echo "$problem" > "$R/refuse"
    boot_id > "$R/refuse.boot"
    echo "REFUSE $problem"
    exit 0
fi
cp -f "$M/dolbyds" /data/adb/dolbyds && chmod 0755 /data/adb/dolbyds
# 文件标签决定杜比进程能否读取，每次加载前重设一遍
tab=$(printf '\t')
bad=0
while IFS="$tab" read -r source target size label; do
    chcon "$label" "$M/$source" || bad=$((bad+1))
done < "$M/files.tsv"
rm -f "$M/skip_mount"
echo "LOAD label_failures=$bad"
# 游戏杜比全景声：系统 OpenSL ES 库要在 zygote 启动前换好（见 atmosgame.sh）
/system/bin/sh "$M/atmosgame.sh" | tail -n 1
