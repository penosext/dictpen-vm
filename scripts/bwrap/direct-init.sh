#!/bin/sh
export PATH=/sbin:/usr/sbin:/bin:/usr/bin
panic() { echo "BWRAP_INIT_FAILED $*" >/dev/console; sync; poweroff -f; }
mkdir -p /dev /sys /proc /newroot
mount -t devtmpfs devtmpfs /dev || :
mount -t sysfs sysfs /sys || panic sys
mount -t proc proc /proc || panic proc
echo BWRAP_EARLY_INIT >/dev/console
for m in virtio_pci virtio_blk ext4; do modprobe "$m" || panic "$m"; done
i=0; while [ ! -b /dev/vda1 ]; do sleep .1; i=$((i+1)); [ "$i" -lt 150 ] || panic disk; done
mount -t ext4 /dev/vda1 /newroot || panic root
mount -t tmpfs tmpfs /newroot/run || panic run
cat >/newroot/run/direct-init <<'INNER'
#!/bin/bash
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export HOME=/root LANG=C
finish() { echo "BWRAP_SHUTDOWN rc=$?"; sync; exec /sbin/poweroff --force --force; }
trap finish EXIT
set -eu
mkdir -p /dev/pts
mount -t devpts devpts /dev/pts
mkdir -p /dev/shm /dev/disk/by-id
mount -t tmpfs tmpfs /dev/shm
mount -t tmpfs tmpfs /tmp
for d in /sys/block/vd*; do
    serial=$(cat "$d/serial")
    ln -sf "/dev/${d##*/}" "/dev/disk/by-id/virtio-$serial"
done
modprobe evdev
modprobe uinput
modprobe binfmt_misc
mount -t binfmt_misc binfmt_misc /proc/sys/fs/binfmt_misc
/usr/lib/systemd/systemd-binfmt || true
mkdir -p /tmp/dictpen-launch
cd /tmp/dictpen-launch
tar xf /dev/disk/by-id/virtio-pen-code
# 只有 --reuse 才带这个模块。精简启动不运行网络服务，使用 QEMU
# 用户网络的固定地址接收本机转发，不设默认路由，也不用等待 DHCP。
if [ -f bwrap_reuse.py ]; then
    modprobe virtio_net
    ip link set lo up
    ip link set eth0 up
    ip addr add 10.0.2.15/24 dev eth0
fi
bash boot.sh
INNER
mount -o move /proc /newroot/proc || panic moveproc
mount -o move /sys /newroot/sys || panic movesys
mount -o move /dev /newroot/dev || panic movedev
exec run-init /newroot /bin/bash /run/direct-init </newroot/dev/ttyS0 >/newroot/dev/ttyS0 2>&1
