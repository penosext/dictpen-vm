#pragma once
#include <linux/input.h>
#include <sys/stat.h>

/* qemu-arm 不转译这组 evdev ioctl。只为显式启用的触摸 FIFO 描述其实际事件。 */
static int is_touch_fifo(int fd) {
    const char *path = getenv("VM_TOUCH_FIFO");
#ifdef VFB_USE_STATX
    /* 避免新版 glibc 的 stat/fstat 引入 S6 Pro 固件没有的 GLIBC_2.33。 */
    struct statx target, opened;
    return path && syscall(SYS_statx, AT_FDCWD, path, 0, STATX_BASIC_STATS, &target) == 0 &&
           syscall(SYS_statx, fd, "", AT_EMPTY_PATH, STATX_BASIC_STATS, &opened) == 0 &&
           S_ISFIFO(opened.stx_mode) && opened.stx_dev_major == target.stx_dev_major &&
           opened.stx_dev_minor == target.stx_dev_minor && opened.stx_ino == target.stx_ino;
#else
    struct stat target, opened;
    return path && stat(path, &target) == 0 && fstat(fd, &opened) == 0 &&
           S_ISFIFO(opened.st_mode) && opened.st_dev == target.st_dev && opened.st_ino == target.st_ino;
#endif
}

static void set_bit(unsigned char *bits, unsigned size, unsigned bit) {
    if (bit / 8 < size) bits[bit / 8] |= 1u << (bit % 8);
}

static int touch_ioctl(unsigned long req, void *arg) {
    unsigned nr = _IOC_NR(req), size = _IOC_SIZE(req);
    if (!arg) { errno = EFAULT; return -1; }
    if (req == EVIOCGVERSION) { *(int *)arg = EV_VERSION; return 0; }
    if (req == EVIOCGID) {
        struct input_id *id = arg;
        *id = (struct input_id){ .bustype = BUS_VIRTUAL, .version = 1 };
        return 0;
    }
    if (nr == _IOC_NR(EVIOCGPROP(0)) ||
        (nr >= _IOC_NR(EVIOCGBIT(0,0)) && nr <= _IOC_NR(EVIOCGBIT(EV_MAX,0)))) {
        memset(arg, 0, size);
        if (nr == _IOC_NR(EVIOCGPROP(0))) set_bit(arg, size, INPUT_PROP_DIRECT);
        if (nr == _IOC_NR(EVIOCGBIT(0,0))) {
            set_bit(arg, size, EV_SYN); set_bit(arg, size, EV_KEY); set_bit(arg, size, EV_ABS);
        }
        if (nr == _IOC_NR(EVIOCGBIT(EV_KEY,0))) set_bit(arg, size, BTN_TOUCH);
        if (nr == _IOC_NR(EVIOCGBIT(EV_ABS,0))) {
            set_bit(arg, size, ABS_X); set_bit(arg, size, ABS_Y);
        }
        return (int)size;
    }
    if (req == EVIOCGABS(ABS_X) || req == EVIOCGABS(ABS_Y)) {
        struct input_absinfo *axis = arg;
        memset(axis, 0, sizeof(*axis));
        axis->maximum = atoi(getenv(req == EVIOCGABS(ABS_X) ? "VFB_W" : "VFB_H")) - 1;
        return 0;
    }
    errno = ENOTTY; return -1;
}
