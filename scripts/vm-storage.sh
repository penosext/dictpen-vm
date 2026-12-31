#!/bin/sh
# /init 在 switch_root 前加载。两项调整由包独立选择。
# 临时绑定脚本副本，保留只读固件和状态盘上原有的脚本。匹配不到就沿用原版。
(
    # 在 initramfs 中使用自带的 BusyBox，固件本身可能没有 fallocate。
    # 只为已绑定到状态盘的 /userdisk 创建缺失的文件。由固件执行
    # mkswap 和 swapon，无法激活未写入的 extent 时仍能走原重建分支。
    prepare_swap() (
        [ "${STATE_OK:-0}" = 1 ] && [ "${DICTPEN_STATE_TRIM:-1}" != 0 ] &&
            [ "${DICTPEN_STATE_SWAPFILE:-auto}" = auto ] || return 0
        disk="$TARGET/userdisk"
        [ -d "$disk" ] && [ ! -L "$disk" ] && [ ! -L /state/userdisk ] &&
            [ "$disk" -ef /state/userdisk ] || return 0
        dir="$disk/swap"
        file="$dir/swap.file"
        [ ! -L "$dir" ] && [ ! -e "$file" ] && [ ! -L "$file" ] || return 0
        [ ! -d "$dir" ] || [ "$dir" -ef /state/userdisk/swap ] || return 0
        # 只有已同时适配两处激活与重试的脚本才能用预分配。
        awk '
            $1 == "SWAP_PARTITION=/userdisk/swap/" && NF == 1 { path++ }
            $1 == "mkswap" && /&& swapon .* && swap_state=/ { pairs++ }
            /if \[ -n "\$swap_state" \]; then/ { retry++ }
            END { exit !(path == 1 && pairs == 2 && retry == 1) }
        ' "$1" || return 0
        # 留出 64 MiB 供固件启动。空间不足时继续使用原有的回收和创建流程。
        free_kb=$(df -Pk "$disk" 2>/dev/null | awk 'NR==2 {print $4}')
        [ "${free_kb:-0}" -ge "$(((swap_mib + 64) * 1024))" ] 2>/dev/null || return 0
        [ -d "$dir" ] || mkdir "$dir" || return 0
        (umask 077; set -C; : > "$file") 2>/dev/null || return 0
        bytes=$((swap_mib * 1048576))
        if /bin/busybox fallocate -l "$bytes" "$file" 2>/dev/null &&
           info=$(stat -c '%s %b' "$file") &&
           [ "${info% *}" = "$bytes" ] &&
           [ "${info#* }" -ge "$((bytes / 512))" ] 2>/dev/null; then
            echo "vm-storage: preallocated $swap_mib MiB swapfile"
        else
            rm -f "$file"
            echo "vm-storage: falling back to swapfile writes" >&2
        fi
    )

    # 两个启动服务都可能调用 en_swap.sh。锁位于本次启动的 devtmpfs，
    # 避免状态盘断电后留下旧锁。已经激活的文件不能再格式化或删除。
    render_script() {
        if [ "$1" = usr/bin/en_swap.sh ] &&
           grep -q '^[[:space:]]*SWAP_PARTITION=/userdisk/swap/[[:space:]]*$' "$dst"; then
            cat <<'SWAP_GUARD' || return 1
#!/bin/sh
file=/userdisk/swap/swap.file
if [ -L /userdisk ] || [ -L /userdisk/swap ] || [ -L "$file" ] ||
   { [ -e "$file" ] && [ ! -f "$file" ]; }; then
    echo "vm-storage: refusing redirected swap path" >&2
    exit 1
fi
swap_state=
if ! mkdir /dev/.vm-swap-busy 2>/dev/null; then
    [ -d /dev/.vm-swap-busy ] || exit 1
    echo "vm-storage: swap setup already running"
    exit 0
fi
trap 'rmdir /dev/.vm-swap-busy' EXIT
if [ -r /proc/swaps ]; then
    while read -r active rest; do
        if [ "$active" -ef /userdisk/swap/swap.file ]; then
            echo "vm-storage: swap already active"
            exit 0
        fi
    done < /proc/swaps
fi
SWAP_GUARD
        fi
        sed "$2" "$dst"
    }

    adapt_script() {
        dst="$TARGET/$1"
        [ -f "$dst" ] && [ ! -L "$dst" ] || return 0
        # 只有已知启动器在固件标记前单独运行这一条命令。其他版本沿用原脚本。
        if [ "$1" = usr/bin/runDictPen ]; then
            awk '
                NR == 1 && $0 != "#!/bin/sh" { exit 1 }
                /switchPartition/ { calls++ }
                $0 == "/usr/bin/switchPartition > /dev/null 2>&1" { call = NR }
                $0 == "echo \"before miniapp\" >/dev/kmsg" { mark = NR }
                END { if (calls != 1 || !call || mark != call + 1) exit 1 }
            ' "$dst" || return 0
        fi
        if [ -n "${3:-}" ] && ! grep -q "$3" "$dst"; then
            return 0
        fi
        tmp=$(mktemp /tmp/vm-storage.XXXXXX) || return 0
        if render_script "$1" "$2" > "$tmp" && [ -s "$tmp" ] && ! cmp -s "$tmp" "$dst"; then
            if sh -n "$tmp" && chmod 755 "$tmp" && mount --bind "$tmp" "$dst"; then
                echo "vm-storage: temporary boot adjustment for /$1"
                if [ "$1" = usr/bin/en_swap.sh ]; then
                    prepare_swap "$tmp"
                fi
            else
                echo "vm-storage: keeping original /$1" >&2
            fi
        fi
        rm -f "$tmp"
    }

    # 整机只挂载一个系统镜像，没有供 switchPartition 查询的实体 A/B 分区。
    if [ "${DICTPEN_SINGLE_SLOT:-1}" = 1 ] && [ -z "${SLOT:-}" ]; then
        slot_rule='s@^[[:space:]]*/usr/bin/switchPartition > /dev/null 2>&1[[:space:]]*$@    : # single system image@'
        case "${ADAPT_SINGLE_SLOT:-0}" in
            1) adapt_script etc/init.d/S01systeminit "$slot_rule" ;;
            launcher)
                adapt_script usr/bin/runDictPen "$slot_rule"
                ;;
        esac
    fi
    # 大块写失败时用原命令从头写；格式化或启用失败时，通知原脚本走已有的
    # 重建分支。按返回码判定，避免成功提示引发重建。第二次失败直接返回非零，
    # 防止末尾设置 swappiness 的成功状态掩盖错误。
    if [ "${ADAPT_FAST_SWAP:-0}" = 1 ]; then
        case "${ADAPT_SWAP_MIB:-256}" in
            256|512) swap_mib=${ADAPT_SWAP_MIB:-256} ;;
            *) exit 0 ;;
        esac
        create='^\([[:space:]]*dd if=/dev/zero of=\$SWAP_PARTITION/swap\.file \)bs=1024 count='"$((swap_mib * 1024))"'[[:space:]]*$'
        # 两次写入都失败时释放残文件，不把短文件交给 mkswap。
        # 仅适用于由启动脚本作为独立命令执行的 en_swap.sh。
        adapt_script usr/bin/en_swap.sh "s@$create"'@\1bs=1048576 count='"$swap_mib"' || {\
            echo "vm-storage: retrying dd with 1 KiB blocks" >\&2\
            & || {\
                echo "vm-storage: swap allocation failed" >\&2\
                rm -f "$SWAP_PARTITION/swap.file"\
                exit 1\
            }\
        }@
            /^[[:space:]]*mkswap \$SWAP_PARTITION\/swap\.file[[:space:]]*$/ {
                N
                s@^\(.*\)\n[[:space:]]*swap_state=`\(swapon \$SWAP_PARTITION/swap\.file\)`[[:space:]]*$@\1 \&\& \2 \&\& swap_state= || {\
                    echo "vm-storage: swap activation failed" >\&2\
                    [ "$swap_state" != failed ] || exit 1\
                    swap_state=failed\
                }@
            }
            s@^\([[:space:]]*\)if \[ "" != \$swap_state \];then[[:space:]]*$@\1if [ -n "$swap_state" ]; then@' "$create"
    fi
)
