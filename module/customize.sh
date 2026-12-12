#!/system/bin/sh
tab=$(printf '\t')
M="$MODPATH"
. "$MODPATH/common.sh"

[ "$KSU" = true ] || abort '只支持 KernelSU'
/data/adb/ksud initrc --help >/dev/null 2>&1 || abort '这个 KernelSU 不支持 initrc'
[ -x "$BB" ] || abort '缺少 KernelSU busybox'
WANT_MODEL=$(sed -n 's/^MODEL=//p' "$M/device.env" 2>/dev/null)
WANT_SDK=$(sed -n 's/^SDK=//p' "$M/device.env" 2>/dev/null)
[ -n "$WANT_MODEL" ] || abort '安装包里缺少 device.env（构建时没写机型）'
[ "$(getprop ro.product.model)" = "$WANT_MODEL" ] || abort "只支持 $WANT_MODEL（本机是 $(getprop ro.product.model)）"
[ "$(getprop ro.build.version.sdk)" = "${WANT_SDK:-37}" ] || abort "只支持 Android ${WANT_SDK:-37}" 
[ ! -d "/data/adb/modules/$OLD_ID" ] || abort '请先卸载原来的杜比模块并重启'
[ ! -d "/data/adb/modules/$TEST_ID" ] || abort '请先卸载之前的测试版（dolby_pjz110_nm）并重启'
problem=$(nomount_problem)
[ -z "$problem" ] || abort "NoMount 不可用：$problem"
[ -d /metadata ] || abort '没有 /metadata 分区'

sha() { set -- $(sha256sum "$1" 2>/dev/null); echo "$1"; }
# 解码器的库直接放进 /system_ext/lib64，系统里不能已有同名文件（本模块自己放的除外）
rules=$("$NM_DIR/bin/nm" rule list 2>/dev/null)
while IFS="$tab" read -r source target size label; do
    case "$target" in /system_ext/lib64/*/*) continue ;; /system_ext/lib64/*) ;; *) continue ;; esac
    [ -e "$target" ] || continue
    echo "$rules" | grep -qF "$target -> /data/adb/modules/$ID/" || abort "系统里已有同名库：$target"
done < "$MODPATH/files.tsv"
# 已装本模块时读到的是替换后的内容，也算正常
while IFS="$tab" read -r source target stock ours label; do
    now=$(sha "$target")
    [ "$now" = "$stock" ] || [ "$now" = "$ours" ] || abort "系统清单与适配版本不同：$target"
    [ "$(sha "$MODPATH/early/$source")" = "$ours" ] || abort "安装包损坏：$source"
done < "$MODPATH/early/vintf.tsv"
. "$MODPATH/stock.conf"
# 装着本模块时读到的是它替换的内容：本版的，或以前版本的（从旧版直接更新），都算正常
now=$(sha /odm/etc/audio_effects_config.xml)
known=
for s in "$EFFECTS_STOCK" "$EFFECTS_OURS" $EFFECTS_OLD; do [ "$now" != "$s" ] || known=1; done
[ -n "$known" ] || abort '系统音效配置与适配版本不同'

set_perm_recursive "$MODPATH" 0 0 0755 0644
while IFS="$tab" read -r source mode label; do
    set_perm "$MODPATH/$source" 0 0 "$mode" "$label"
done < "$MODPATH/labels.tsv"
for f in "$MODPATH"/*.sh "$MODPATH"/early/*.sh "$MODPATH/audioinfo" "$MODPATH/atmosprobe"; do set_perm "$f" 0 0 0755; done
set_perm "$MODPATH/dolbyds" 0 0 0755
cp -f "$MODPATH/dolbyds" /data/adb/dolbyds && chmod 0755 /data/adb/dolbyds

P=$(pick_preinit_dir)
[ ! -L "$P" ] || abort '早期目录是链接，已停止'
mkdir -p "$P" || abort '无法创建早期目录'
rm -f "$P/blocked" "$P/boot_try" "$P/rebooted" "$P/skip"
cp -R "$MODPATH/early/." "$P/" && cp "$MODPATH/files.tsv" "$P/files.tsv" || abort '复制早期文件失败'
{
    echo "WANT_MODEL='$(getprop ro.product.model)'"
    echo "WANT_SDK='$(getprop ro.build.version.sdk)'"
    echo "WANT_FINGERPRINT='$(getprop ro.build.fingerprint)'"
} > "$P/build.conf" || abort '无法记录系统版本'
chown -R 0:0 "$P"
chmod 0755 "$P" "$P"/*.sh
sync
while IFS="$tab" read -r source target stock ours label; do
    [ "$(sha "$P/$source")" = "$ours" ] || abort "早期文件写入不完整：$source"
done < "$P/vintf.tsv"
for f in early.sh gate.sh; do cmp -s "$MODPATH/early/$f" "$P/$f" || abort "早期文件写入不完整：$f"; done
cmp -s "$MODPATH/files.tsv" "$P/files.tsv" || abort '早期文件写入不完整：files.tsv'
echo "$P" > "$MODPATH/preinit-path"
sed -i "s|@PREINIT@|$P|g" "$MODPATH/initrc/dolby.rc" || abort '写入启动配置失败'
if grep -q '@PREINIT@' "$MODPATH/initrc/dolby.rc"; then abort '启动配置不完整'; fi

# 更新模块时保留原来的设置
for k in FREEZE_OPLUS FIX_AC3 FIX_SPAT AC4_MC AC4_IMS AUDIO_INFO SAVE_LOG; do
    old=$(sed -n "s/^$k=\([01]\).*/\1/p" "/data/adb/modules/$ID/config.conf" 2>/dev/null | tail -n 1)
    [ -z "$old" ] || sed -i "s/^$k=.*/$k=$old/" "$MODPATH/config.conf"
done
old=$(sed -n 's/^AC4_TUNE=\([0-3]\).*/\1/p' "/data/adb/modules/$ID/config.conf" 2>/dev/null | tail -n 1)
[ -z "$old" ] || sed -i "s/^AC4_TUNE=.*/AC4_TUNE=$old/" "$MODPATH/config.conf"
old=$(sed -n 's/^ATMOS_GAME=\([0-3]\).*/\1/p' "/data/adb/modules/$ID/config.conf" 2>/dev/null | tail -n 1)
[ -z "$old" ] || sed -i "s/^ATMOS_GAME=.*/ATMOS_GAME=$old/" "$MODPATH/config.conf"
old=$(sed -n 's/^HRIR=\([0-3]\).*/\1/p' "/data/adb/modules/$ID/config.conf" 2>/dev/null | tail -n 1)
[ -z "$old" ] || sed -i "s/^HRIR=.*/HRIR=$old/" "$MODPATH/config.conf"

# 默认不加载；开机检查通过后由 post-fs-data.sh 打开
touch "$MODPATH/skip_mount"
[ ! -d "/data/adb/modules/$ID/.runtime" ] || cp -a "/data/adb/modules/$ID/.runtime" "$MODPATH/"
rm -f "$MODPATH/.runtime/player.off"

ui_print "- 已适配 $WANT_MODEL 当前系统和 NoMount"
ui_print '- 开机失败一次，下次会自动停用'
ui_print '- 系统更新后会自动停用，重新安装即可'
ui_print '- 重启后约 2 分钟，可点“操作”查看状态'
ui_print '- 杜比 App 会在开机并确认稳定后安装'
if [ "$(sha /system_ext/lib64/liboplusmediaplayerservice.so)" = "$PLAYER_STOCK" ]; then
    ui_print '- 系统播放器可放 AC3 / E-AC3，可在 config.conf 里关'
else
    ui_print '- 系统播放器和适配的版本不同，不修 AC3，其他功能照常'
fi
# 认得的版本见 stock.conf 的 NUPLAYER_STOCK（校验值:代码段位置:系统版本）
nu=$(sha /system/lib64/libmediaplayerservice.so)
case " $NUPLAYER_STOCK" in *" ${nu:-none}:"*) nu_ok=1 ;; *) nu_ok= ;; esac
if [ -n "$nu_ok" ]; then
    ui_print '- 配合手机自带的空间音频，可在 config.conf 里关'
    ui_print '- AC4 在耳机空间音频开着时输出 7.1.4，转头有效，可在 config.conf 里关'
else
    ui_print '- 系统播放器和适配的版本不同，空间音频不给 12 声道，其他功能照常'
fi
ui_print '- 耳机空间音频默认用 SADIE II D2 头部模型，转头更平滑；可在杜比 App → 高级里换回原厂'
# 已装本模块时读到的是改好的副本，也算正常；档位 3（官方路线）还要 AudioFlinger 是认得的版本
game=$(sed -n 's/^ATMOS_GAME=\([0-3]\).*/\1/p' "$MODPATH/config.conf" | tail -n 1)
if ! grep -qE "^(STOCK_SHA|OUT_SHA1|OUT_SHA2|OUT_SHA3)=$(sha /system/lib64/libwilhelm.so) " "$MODPATH/atmosgame.sh"; then
    ui_print '- 系统 OpenSL ES 库和适配的版本不同，游戏杜比全景声不改，其他功能照常'
elif [ "$game" = 3 ] && ! grep -qE "^AF_(STOCK|OUT)_[0-9]+=$(sha /system/lib64/libaudioflinger.so) " "$MODPATH/atmosgame.sh"; then
    ui_print '- 系统 AudioFlinger 库和适配的版本不同，游戏杜比全景声不改，其他功能照常'
else
    ui_print '- 游戏（如三角洲行动）可开杜比全景声，由杜比游戏音效渲染（和原生杜比机一样），可在 config.conf 里改'
    ui_print '  （别在 NoMount 里排除游戏、也别给游戏开“卸载模块”，否则游戏看不到本模块）'
fi
ui_print '- 想在通知栏看当前音频信息：杜比 App → 高级 → 打开“通知显示音频信息”'
ui_print "- 出错时自动存档到 $LOGS，可在 config.conf 里关"
ui_print '- 默认不停用 OPLUS 音效中心，可在 config.conf 里改'
