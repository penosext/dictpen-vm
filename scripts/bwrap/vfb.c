/*
 * vfb.c — 给 qemu-user 沙箱用的虚拟 fbdev（armhf LD_PRELOAD shim）
 *
 * 只依赖 libc（不碰 libdl/libpthread），因为 LD_PRELOAD 会被 miniapp 派生的
 * `sh -c ...` 子进程继承，busybox sh 不链接 libdl/libpthread。
 *
 * 环境变量：
 *   VFB_PATH   像素缓冲文件（默认 /vfb/vfb0）
 *   VFB_META   元信息文件（默认 VFB_PATH + ".meta"）
 *   VFB_W/H    逻辑分辨率（默认 640x260）
 *   VFB_BPP    位深（默认 32）
 *   VFB_DBUF   1 = 报 yres_virtual = 2*yres（默认 1）
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <unistd.h>
#include <linux/fb.h>
#include <linux/stat.h>
#define VFB_USE_STATX
#include "touch_fifo.h"

#ifndef SYS_openat
#define SYS_openat __NR_openat
#endif

static char g_path[256] = "/vfb/vfb0";
static char g_meta[300] = "/vfb/vfb0.meta";
static int  g_w = 640, g_h = 260, g_bpp = 32, g_dbuf = 1;
static int  g_stride, g_size;
static int  g_ready;
static struct fb_var_screeninfo g_var;
static struct fb_fix_screeninfo g_fix;
static int  g_seq;
static int  g_fds[32];
static int  g_nfds;

static long sc(long n, long a, long b, long c, long d)
{
    return syscall(n, a, b, c, d);
}

static int raw_open(const char *p, int flags, int mode)
{
    return (int)sc(SYS_openat, AT_FDCWD, (long)p, flags, mode);
}

static void vfb_log(const char *msg)
{
    int fd = raw_open("/vfb/vfb.log", O_WRONLY | O_CREAT | O_APPEND, 0666);
    if (fd >= 0) {
        size_t n = strlen(msg);
        sc(SYS_write, fd, (long)msg, n, 0);
        sc(SYS_close, fd, 0, 0, 0);
    }
}

static void meta_write(int initial)
{
    char buf[256];
    int n, fd;
    n = snprintf(buf, sizeof(buf),
                 "w=%d\nh=%d\nbpp=%d\nstride=%d\nsize=%d\nyoffset=%d\nxoffset=%d\nseq=%d\n",
                 g_var.xres, g_var.yres, g_var.bits_per_pixel, g_stride, g_size,
                 g_var.yoffset, g_var.xoffset, g_seq);
    /* 另一个进程加载本库时不能重置正在显示的页和翻页序号。 */
    fd = raw_open(g_meta, O_WRONLY | O_CREAT | (initial ? O_EXCL : O_TRUNC), 0666);
    if (fd < 0) return;
    if (n > 0) sc(SYS_write, fd, (long)buf, n, 0);
    sc(SYS_close, fd, 0, 0, 0);
}

static void init_geom(void)
{
    const char *e;
    int yvirt;
    if ((e = getenv("VFB_PATH")) && *e) snprintf(g_path, sizeof(g_path), "%s", e);
    if ((e = getenv("VFB_META")) && *e) snprintf(g_meta, sizeof(g_meta), "%s", e);
    else snprintf(g_meta, sizeof(g_meta), "%s.meta", g_path);
    if ((e = getenv("VFB_W")) && *e) g_w = atoi(e);
    if ((e = getenv("VFB_H")) && *e) g_h = atoi(e);
    if ((e = getenv("VFB_BPP")) && *e) g_bpp = atoi(e);
    if ((e = getenv("VFB_DBUF")) && *e) g_dbuf = atoi(e);
    if (g_w <= 0 || g_w > 4096) g_w = 640;
    if (g_h <= 0 || g_h > 4096) g_h = 260;
    if (g_bpp != 16 && g_bpp != 32) g_bpp = 32;
    g_dbuf = (g_dbuf != 0);
    g_stride = g_w * (g_bpp / 8);
    yvirt = g_dbuf ? g_h * 2 : g_h;
    g_size = g_stride * yvirt;

    memset(&g_var, 0, sizeof(g_var));
    g_var.xres = g_w; g_var.yres = g_h;
    g_var.xres_virtual = g_w; g_var.yres_virtual = yvirt;
    g_var.bits_per_pixel = g_bpp;
    g_var.red.offset = 16; g_var.red.length = 8;
    g_var.green.offset = 8; g_var.green.length = 8;
    g_var.blue.offset = 0; g_var.blue.length = 8;
    g_var.transp.offset = 24; g_var.transp.length = 8;
    g_var.activate = FB_ACTIVATE_NOW;
    g_var.width = g_w; g_var.height = g_h;
    g_var.vmode = FB_VMODE_NONINTERLACED;

    memset(&g_fix, 0, sizeof(g_fix));
    snprintf(g_fix.id, sizeof(g_fix.id), "vfbqemu");
    g_fix.smem_len = g_size;
    g_fix.type = FB_TYPE_PACKED_PIXELS;
    g_fix.visual = FB_VISUAL_TRUECOLOR;
    g_fix.ypanstep = 1;
    g_fix.line_length = g_stride;
    g_fix.accel = FB_ACCEL_NONE;
}

static void vfb_init(void)
{
    int fd;
    if (g_ready) return;
    init_geom();
    fd = raw_open(g_path, O_RDWR | O_CREAT, 0666);
    if (fd < 0) { vfb_log("vfb: cannot create pixel file"); return; }
    /* 只在尺寸不对时扩容，避免子进程把父进程的画面清掉 */
    if ((int)sc(SYS_lseek, fd, 0, SEEK_END, 0) != g_size) {
        char z = 0;
        sc(SYS_lseek, fd, (long)(g_size - 1), SEEK_SET, 0);
        sc(SYS_write, fd, (long)&z, 1, 0);
    }
    sc(SYS_close, fd, 0, 0, 0);
    meta_write(1);
    g_ready = 1;
    vfb_log("vfb: init ok");
}

static int is_fb_name(const char *p)
{
    if (!p) return 0;
    return !strcmp(p, "/dev/fb0") || !strcmp(p, "/dev/fb") ||
           !strcmp(p, "/dev/fb/0") || !strcmp(p, "/dev/graphics/fb0");
}

static int fd_track(int fd)
{
    if (fd < 0) return fd;
    if (g_nfds < (int)(sizeof(g_fds) / sizeof(g_fds[0]))) g_fds[g_nfds++] = fd;
    return fd;
}

static int fd_is_ours(int fd)
{
    int i;
    for (i = 0; i < g_nfds; i++) if (g_fds[i] == fd) return 1;
    return 0;
}

static int open_fb(int flags)
{
    int fd;
    vfb_init();
    if (!g_ready) { errno = ENODEV; return -1; }
    fd = raw_open(g_path, (flags & ~O_TRUNC) | O_RDWR, 0666);
    return fd_track(fd);
}

int open(const char *path, int flags, ...)
{
    int mode = 0;
    va_list ap;
    if (flags & (O_CREAT | O_TMPFILE)) {
        va_start(ap, flags); mode = va_arg(ap, int); va_end(ap);
    }
    if (is_fb_name(path)) return open_fb(flags);
    return raw_open(path, flags, mode);
}

int open64(const char *path, int flags, ...)
{
    int mode = 0;
    va_list ap;
    if (flags & (O_CREAT | O_TMPFILE)) {
        va_start(ap, flags); mode = va_arg(ap, int); va_end(ap);
    }
    if (is_fb_name(path)) return open_fb(flags);
    return raw_open(path, flags, mode);
}

int openat(int dirfd, const char *path, int flags, ...)
{
    int mode = 0;
    va_list ap;
    if (flags & (O_CREAT | O_TMPFILE)) {
        va_start(ap, flags); mode = va_arg(ap, int); va_end(ap);
    }
    if (is_fb_name(path)) return open_fb(flags);
    return (int)sc(SYS_openat, dirfd, (long)path, flags, mode);
}

int openat64(int dirfd, const char *path, int flags, ...)
{
    int mode = 0;
    va_list ap;
    if (flags & (O_CREAT | O_TMPFILE)) {
        va_start(ap, flags); mode = va_arg(ap, int); va_end(ap);
    }
    if (is_fb_name(path)) return open_fb(flags);
    return (int)sc(SYS_openat, dirfd, (long)path, flags, mode);
}

int close(int fd)
{
    int i;
    for (i = 0; i < g_nfds; i++) {
        if (g_fds[i] == fd) { g_fds[i] = g_fds[--g_nfds]; break; }
    }
    return (int)sc(SYS_close, fd, 0, 0, 0);
}

int ioctl(int fd, unsigned long req, ...)
{
    void *arg;
    va_list ap;
    va_start(ap, req); arg = va_arg(ap, void *); va_end(ap);

    if (_IOC_TYPE(req) == 'E' && is_touch_fifo(fd)) return touch_ioctl(req, arg);
    if (fd_is_ours(fd)) {
        switch (req) {
        case FBIOGET_VSCREENINFO:
            if (!arg) { errno = EFAULT; return -1; }
            memcpy(arg, &g_var, sizeof(g_var));
            return 0;
        case FBIOPUT_VSCREENINFO: {
            struct fb_var_screeninfo *v = arg;
            if (!v) { errno = EFAULT; return -1; }
            if (v->yoffset >= (unsigned)g_var.yres_virtual) v->yoffset = 0;
            g_var.yoffset = v->yoffset;
            g_var.xoffset = v->xoffset;
            g_var.activate = v->activate;
            meta_write(0);
            memcpy(v, &g_var, sizeof(g_var));
            return 0;
        }
        case FBIOGET_FSCREENINFO:
            if (!arg) { errno = EFAULT; return -1; }
            memcpy(arg, &g_fix, sizeof(g_fix));
            return 0;
        case FBIOPAN_DISPLAY: {
            struct fb_var_screeninfo *v = arg;
            if (v) {
                g_var.yoffset = v->yoffset;
                g_var.xoffset = v->xoffset;
                g_seq++;
                meta_write(0);
            }
            return 0;
        }
        case FBIOBLANK:
        case FBIOGETCMAP:
        case FBIOPUTCMAP:
        case FBIOGET_CON2FBMAP:
            return 0;
        default:
            errno = EINVAL;
            return -1;
        }
    }
    return (int)sc(SYS_ioctl, fd, req, (long)arg, 0);
}

__attribute__((constructor)) static void vfb_ctor(void)
{
    vfb_init();
}
