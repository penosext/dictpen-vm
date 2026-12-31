#!/bin/bash
set -euo pipefail
cd /tmp/dictpen-launch
if [ -f weston9.tar ]; then
    # Only grow the Debian appliance partition. Firmware and state drives are read-only.
    rootdev=$(findmnt -n -o SOURCE /)
    parent=$(lsblk -ndo PKNAME "$rootdev")
    part=$(cat "/sys/class/block/${rootdev##*/}/partition")
    if (( $(blockdev --getsize64 "/dev/$parent") - $(blockdev --getsize64 "$rootdev") > 1073741824 )); then
        if command -v growpart >/dev/null; then
            growpart "/dev/$parent" "$part"
        else
            if ! command -v sfdisk >/dev/null; then
                mkdir -p /run/dictpen-fdisk
                mount -t tmpfs -o size=4m,exec tmpfs /run/dictpen-fdisk
                (cd /run/dictpen-fdisk && apt-get download fdisk && dpkg-deb -x fdisk_*.deb unpack)
                export PATH="/run/dictpen-fdisk/unpack/sbin:/run/dictpen-fdisk/unpack/usr/sbin:$PATH"
            fi
            echo ',+' | sfdisk --force --no-reread -N "$part" "/dev/$parent"
            partx --update --nr "$part" "/dev/$parent"
        fi
        resize2fs "$rootdev"
    fi
fi
if ! command -v qemu-arm >/dev/null || ! command -v bwrap >/dev/null || ! command -v arm-linux-gnueabihf-gcc >/dev/null; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y --no-install-recommends qemu-user bubblewrap gcc-arm-linux-gnueabihf libc6-dev-armhf-cross
fi
# Firmware uses popen()/execve() for board detection and other helpers. The
# initial qemu invocation alone does not register the guest's /bin/sh for exec.
arch=$(python3 -c 'import json; print(json.load(open("config.json")).get("arch", "arm"))')
if python3 -c 'import json,sys; c=json.load(open("config.json")); sys.exit(not (c.get("exec_helpers") or c.get("amr_boot_notify")))' && [ ! -f "/proc/sys/fs/binfmt_misc/qemu-$arch" ]; then
    if [ ! -x "/usr/bin/qemu-$arch-static" ]; then
        apt-get update -qq
        apt-get install -y --no-install-recommends qemu-user-static
    fi
    systemctl restart systemd-binfmt
    test -f "/proc/sys/fs/binfmt_misc/qemu-$arch"
fi
key=$(cat vfb.c touch_fifo.h | sha256sum | cut -d' ' -f1)
shim=/var/cache/dictpen-vfb-$key.so
if [ ! -s "$shim" ]; then
    arm-linux-gnueabihf-gcc -shared -fPIC -O2 vfb.c -o "$shim.tmp"
    mv "$shim.tmp" "$shim"
fi
mkdir -p rom state tmp root
mount -o ro /dev/disk/by-id/virtio-pen-rom rom
mount -o ro,noload /dev/disk/by-id/virtio-pen-state state
mount -t tmpfs tmpfs tmp
mkdir tmp/up tmp/work
mount -t overlay overlay -o "lowerdir=$PWD/state/upper:$PWD/rom,upperdir=$PWD/tmp/up,workdir=$PWD/tmp/work" root
for d in data userdata userdisk; do
    if [ -d "state/$d" ] && [ ! -L "root/$d" ]; then
        mkdir -p "tmp/u-$d" "tmp/w-$d" "root/$d"
        mount -t overlay overlay -o "lowerdir=$PWD/state/$d,upperdir=$PWD/tmp/u-$d,workdir=$PWD/tmp/w-$d" "root/$d"
    fi
done
mkdir -p root/{vfb,tmp,run/dbus,run/user/1000,var/run,userdata/applog} input/by-path disk/by-uuid
# A bwrap session has a temporary upper layer. Give its services a shared,
# empty crash directory too. Replaying old whole-VM dumps through the serial
# log can take longer than launching the app. The state drive stays read-only.
if [ -d root/userdisk/corefile ] && [ ! -L root/userdisk ] && [ ! -L root/userdisk/corefile ]; then
    mkdir tmp/session-corefile
    mount --bind tmp/session-corefile root/userdisk/corefile
fi
# Match the reference runtime's UUID directory using the mounted state disk.
state_uuid=$(blkid -s UUID -o value /dev/disk/by-id/virtio-pen-state)
if [ -n "$state_uuid" ]; then
    touch "disk/by-uuid/$state_uuid"
fi
chmod 700 root/run/user/1000
rm -f root/var/run/miniapp-dbg.socket root/run/dbus/pid root/run/messagebus.pid root/run/user/1000/bus
if [ -e /dev/disk/by-id/virtio-pen-resource ]; then
    mkdir -p root/uresource
    mount -t ext4 -o ro,noload /dev/disk/by-id/virtio-pen-resource root/uresource
fi
if python3 -c 'import json,sys; sys.exit(json.load(open("config.json"))["display"] != "wayland")'; then
    if ! command -v Xvfb >/dev/null || ! command -v weston >/dev/null; then
        apt-get update -qq
        apt-get install -y --no-install-recommends xvfb weston
    fi
fi
if [ -f weston_touch.c ]; then
    # 模块运行在辅助机原生的 Weston 10 内，使用该版本的头文件与库。
    if ! command -v gcc >/dev/null || ! pkg-config --exists libweston-10 wayland-server; then
        apt-get update -qq
        apt-get install -y --no-install-recommends gcc libc6-dev pkg-config libweston-10-dev libwayland-dev
    fi
    export DICTPEN_WESTON_TOUCH="/var/cache/dictpen-weston-touch-$(pkg-config --modversion libweston-10)-$(sha256sum weston_touch.c | cut -d' ' -f1).so"
    if [ ! -s "$DICTPEN_WESTON_TOUCH" ]; then
        gcc -shared -fPIC -O2 weston_touch.c -o "$DICTPEN_WESTON_TOUCH.tmp" $(pkg-config --cflags --libs libweston-10 wayland-server)
        mv "$DICTPEN_WESTON_TOUCH.tmp" "$DICTPEN_WESTON_TOUCH"
    fi
fi
if [ -f weston9.tar ]; then
    # The pack's DRM build omits Pango, which the nested Wayland backend
    # loads for window decorations. Keep this library tree compositor-only.
    if [ ! -e /usr/lib/aarch64-linux-gnu/libpangocairo-1.0.so.0 ] || [ ! -e /usr/lib/aarch64-linux-gnu/libwebp.so.6 ]; then
        dpkg --add-architecture arm64
        cat > /etc/apt/sources.list.d/dictpen-arm64.list <<'SOURCES'
deb [arch=arm64] https://deb.debian.org/debian bookworm main
deb [arch=arm64] https://deb.debian.org/debian bookworm-updates main
deb [arch=arm64] https://deb.debian.org/debian-security bookworm-security main
SOURCES
        apt-get update -qq
        apt-get install -y --no-install-recommends libpangocairo-1.0-0:arm64 libjpeg62-turbo:arm64 libwayland-cursor0:arm64 libwayland-egl1:arm64
        # Weston 9 links against the Bullseye libwebp6 ABI.
        echo 'deb [arch=arm64] https://deb.debian.org/debian bullseye main' > weston9.list
        repo=(-o "Dir::Etc::sourcelist=$PWD/weston9.list" -o "Dir::Etc::sourceparts=-" -o APT::Get::List-Cleanup=0)
        apt-get "${repo[@]}" update -qq
        apt-get "${repo[@]}" download libwebp6:arm64
        dpkg -i ./libwebp6_*_arm64.deb
    fi
    for pair in "weston debweston" "weston9 debweston9"; do
        read -r archive directory <<< "$pair"
        mkdir -p "root/userdata/$directory"
        tar xf "$archive.tar" -C "root/userdata/$directory"
    done
    chmod +x root/userdata/debweston9/usr/bin/weston root/userdata/debweston/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1
fi
if [ -f app.amr ]; then
    install -m 0644 app.amr root/vfb/app.amr
fi
mkfifo input/mouse0 input/by-path/axs_ts
if python3 -c 'import json,sys; sys.exit(json.load(open("config.json")).get("display") != "drm")'; then
    compiler=arm-linux-gnueabihf-gcc
    if python3 -c 'import json,sys; sys.exit(json.load(open("config.json")).get("arch") != "aarch64")'; then
        compiler=aarch64-linux-gnu-gcc
    fi
    if ! command -v "$compiler" >/dev/null || [ ! -f /usr/include/libdrm/drm_mode.h ]; then
        packages=(libdrm-dev)
        if [ "$compiler" = aarch64-linux-gnu-gcc ]; then
            packages+=(gcc-aarch64-linux-gnu libc6-dev-arm64-cross)
        fi
        apt-get update -qq
        apt-get install -y --no-install-recommends "${packages[@]}"
    fi
    export DICTPEN_KMS_SHIM="/var/cache/dictpen-kms-$compiler-$(cat kms.c touch_fifo.h | sha256sum | cut -d' ' -f1).so"
    if [ ! -s "$DICTPEN_KMS_SHIM" ]; then
        "$compiler" -shared -nostdlib -fPIC -O2 -I/usr/include/libdrm kms.c -o "$DICTPEN_KMS_SHIM.tmp"
        mv "$DICTPEN_KMS_SHIM.tmp" "$DICTPEN_KMS_SHIM"
    fi
fi
if [ -f armhf-preload.c ]; then
    export DICTPEN_MODEL_SHIM="/var/cache/dictpen-armhf-$(sha256sum armhf-preload.c | cut -d' ' -f1).so"
    if [ ! -s "$DICTPEN_MODEL_SHIM" ]; then
        arm-linux-gnueabihf-gcc -shared -nostdlib -fPIC -O2 armhf-preload.c -o "$DICTPEN_MODEL_SHIM.tmp"
        mv "$DICTPEN_MODEL_SHIM.tmp" "$DICTPEN_MODEL_SHIM"
    fi
fi
# 内核与 initramfs 来自本次启动的 Debian。只写专用临时盘，导出
# 失败时仍允许本次普通启动，宿主会校验两个长度和 SHA-256。
out=/dev/disk/by-id/virtio-pen-boot
if [ -b "$out" ]; then
    export_boot() {
        local kernel="/boot/vmlinuz-$(uname -r)" initrd="/boot/initrd.img-$(uname -r)"
        local lengths hashes
        lengths=$(stat -Lc %s "$kernel" "$initrd" | paste -sd ' ') || return 1
        hashes=$(sha256sum "$kernel" "$initrd" | cut -d' ' -f1 | paste -sd ' ') || return 1
        { printf '%s %s\n' "$lengths" "$hashes"; cat "$kernel" "$initrd"; } |
            dd of="$out" bs=1M conv=fsync status=none
    }
    export_boot || echo "BWRAP_BOOT_EXPORT_FAILED"
fi
export DICTPEN_VFB_SHIM="$shim"
if [ -f app.amr ]; then
    python3 guest.py || {
        printf F | dd of=/dev/disk/by-id/virtio-pen-frame bs=1 seek=8 conv=notrunc status=none
        exit 1
    }
else
    exec python3 guest.py
fi
