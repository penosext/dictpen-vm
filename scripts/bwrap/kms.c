/* Minimal KMS scanout for the firmware's single connector, CRTC and plane.
 * All buffers live in a regular file so guest mmap works under linux-user.
 * No libc DT_NEEDED: the ARM build must also load with vendor uClibc. */
#include <drm.h>
#include <drm_mode.h>
#include <stdint.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <sys/syscall.h>
#include <sys/ioctl.h>
#include <linux/input.h>
#include <sys/stat.h>

static unsigned width, height, count;
static unsigned handles[32];
static unsigned align_page(unsigned n) { return (n + 4095) & ~4095u; }
static unsigned stride(void) { return align_page(width * height * 4); }
static void id(uint64_t ptr, unsigned capacity, unsigned value) {
    if (ptr && capacity) *(uint32_t *)(uintptr_t)ptr = value;
}
static void mode(struct drm_mode_modeinfo *m) {
    memset(m, 0, sizeof(*m));
    m->hdisplay=width; m->vdisplay=height; m->htotal=width+32; m->vtotal=height+8;
    m->clock=m->htotal*m->vtotal*60/1000; m->vrefresh=60;
    m->type=DRM_MODE_TYPE_DRIVER | DRM_MODE_TYPE_PREFERRED;
    memcpy(m->name,"panel",6);
}
static int present(unsigned fb) {
    if (fb && fb < 32 && handles[fb]) {
        int fd=open("/vfb/scanout",O_WRONLY|O_CREAT,0644);
        if (fd>=0) {
            uint32_t offset=handles[fb]*stride();
            write(fd,&offset,sizeof(offset)); close(fd);
        }
    }
    return 0;
}
static int kms(unsigned long req, void *arg) {
    if (!width) { width=atoi(getenv("VFB_W")); height=atoi(getenv("VFB_H")); }
    switch (req) {
    case DRM_IOCTL_GET_CAP: {
        struct drm_get_cap *a=arg;
        a->value=a->capability==DRM_CAP_DUMB_BUFFER; return 0;
    }
    case DRM_IOCTL_SET_CLIENT_CAP: case DRM_IOCTL_SET_MASTER: case DRM_IOCTL_DROP_MASTER:
    case DRM_IOCTL_MODE_DESTROY_DUMB: case DRM_IOCTL_MODE_RMFB: return 0;
    case DRM_IOCTL_MODE_GETRESOURCES: {
        struct drm_mode_card_res *a=arg;
        id(a->crtc_id_ptr,a->count_crtcs,1); id(a->encoder_id_ptr,a->count_encoders,2);
        id(a->connector_id_ptr,a->count_connectors,3);
        a->count_crtcs=a->count_encoders=a->count_connectors=1; a->count_fbs=0;
        a->min_width=a->min_height=1; a->max_width=width; a->max_height=height; return 0;
    }
    case DRM_IOCTL_MODE_GETCONNECTOR: {
        struct drm_mode_get_connector *a=arg;
        id(a->encoders_ptr,a->count_encoders,2);
        if(a->modes_ptr && a->count_modes) mode((void *)(uintptr_t)a->modes_ptr);
        a->count_modes=a->count_encoders=1; a->count_props=0; a->encoder_id=2;
        a->connection=1; a->connector_type=7; a->connector_type_id=1; return 0;
    }
    case DRM_IOCTL_MODE_GETENCODER: {
        struct drm_mode_get_encoder *a=arg; a->crtc_id=1; a->possible_crtcs=1; return 0;
    }
    case DRM_IOCTL_MODE_GETCRTC: {
        struct drm_mode_crtc *a=arg; mode(&a->mode); a->mode_valid=1; return 0;
    }
    case DRM_IOCTL_MODE_GETPLANERESOURCES: {
        struct drm_mode_get_plane_res *a=arg; id(a->plane_id_ptr,a->count_planes,4);
        a->count_planes=1; return 0;
    }
    case DRM_IOCTL_MODE_GETPLANE: {
        struct drm_mode_get_plane *a=arg; id(a->format_type_ptr,a->count_format_types,0x34325258);
        a->count_format_types=1; a->possible_crtcs=1; a->crtc_id=1; return 0;
    }
    case DRM_IOCTL_MODE_CREATE_DUMB: {
        struct drm_mode_create_dumb *a=arg;
        if (a->width>width || a->height>height || a->bpp!=32 || count>=31) break;
        a->pitch=a->width*4; a->size=align_page(a->pitch*a->height); a->handle=++count;
        return 0;
    }
    case DRM_IOCTL_MODE_MAP_DUMB: {
        struct drm_mode_map_dumb *a=arg; a->offset=a->handle*stride(); return 0;
    }
    case DRM_IOCTL_MODE_ADDFB2: {
        struct drm_mode_fb_cmd2 *a=arg; if (a->handles[0]>=32) break;
        a->fb_id=a->handles[0]; handles[a->fb_id]=a->fb_id; return 0;
    }
    case DRM_IOCTL_MODE_ADDFB: {
        struct drm_mode_fb_cmd *a=arg; if (a->handle>=32) break;
        a->fb_id=a->handle; handles[a->fb_id]=a->handle; return 0;
    }
    case DRM_IOCTL_MODE_SETPLANE: return present(((struct drm_mode_set_plane *)arg)->fb_id);
    case DRM_IOCTL_MODE_SETCRTC: return present(((struct drm_mode_crtc *)arg)->fb_id);
    case DRM_IOCTL_MODE_PAGE_FLIP: return present(((struct drm_mode_crtc_page_flip *)arg)->fb_id);
    default: break;
    }
    errno=EINVAL; return -1;
}
/* libdrm builds can bind their internal ioctl calls locally. Route the
 * public libdrm entry points through the same virtual display implementation. */
int drmGetCap(int fd, uint64_t capability, uint64_t *value) {
    (void)fd;
    struct drm_get_cap cap = { .capability = capability };
    int result = kms(DRM_IOCTL_GET_CAP, &cap);
    if (!result) *value = cap.value;
    return result;
}
int drmIoctl(int fd, unsigned long req, void *arg) {
    if (_IOC_TYPE(req)=='d') return kms(req,arg);
    return syscall(SYS_ioctl,fd,req,arg);
}

/* qemu-arm 不转译这组 evdev ioctl。只为显式启用的触摸 FIFO 描述其实际事件。 */
static int is_touch_fifo(int fd) {
    const char *path = getenv("VM_TOUCH_FIFO");
    struct stat target, opened;
    return path && stat(path, &target) == 0 && fstat(fd, &opened) == 0 &&
           S_ISFIFO(opened.st_mode) && opened.st_dev == target.st_dev && opened.st_ino == target.st_ino;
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

int ioctl(int fd, unsigned long req, ...) {
    va_list ap; va_start(ap,req); void *arg=va_arg(ap,void *); va_end(ap);
    if (_IOC_TYPE(req)=='d') return kms(req,arg);
    if (_IOC_TYPE(req)=='E' && is_touch_fifo(fd)) return touch_ioctl(req,arg);
    return syscall(SYS_ioctl,fd,req,arg);
}
