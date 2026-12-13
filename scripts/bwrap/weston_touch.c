/* Debian Weston 10 的 X11 后端提供指针。为它现有的 seat 添加单点触屏。 */
#include <libweston/libweston.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

/* Weston 10 的后端输入接口。开发包只在公共头文件中导出对象类型。 */
int weston_seat_init_touch(struct weston_seat *);
void weston_seat_release_touch(struct weston_seat *);
struct weston_touch_device_ops;
struct weston_touch_device *weston_touch_create_touch_device(
    struct weston_touch *, const char *, void *, const struct weston_touch_device_ops *);
void weston_touch_device_destroy(struct weston_touch_device *);
struct weston_point2d_device_normalized;
void notify_touch_normalized(struct weston_touch_device *, const struct timespec *,
                             int, double, double, const struct weston_point2d_device_normalized *, int);
void notify_touch_frame(struct weston_touch_device *);

struct panel {
    struct weston_seat *seat;
    struct weston_touch_device *device;
    struct wl_event_source *source;
    struct wl_listener destroy;
    bool pressed;
    int fd;
};

static int receive_touch(int fd, uint32_t mask, void *data)
{
    struct panel *panel = data;
    int32_t event[3];
    struct timespec now;
    if (!(mask & WL_EVENT_READABLE) || recv(fd, event, sizeof(event), 0) != sizeof(event))
        return 0;
    bool down = event[2] != 0;
    if (!down && !panel->pressed)
        return 0;
    int type = down ? (panel->pressed ? WL_TOUCH_MOTION : WL_TOUCH_DOWN) : WL_TOUCH_UP;
    clock_gettime(CLOCK_MONOTONIC, &now);
    notify_touch_normalized(panel->device, &now, 0, event[0], event[1], NULL, type);
    notify_touch_frame(panel->device);
    panel->pressed = down;
    return 0;
}

static void destroy_panel(struct wl_listener *listener, void *data)
{
    struct panel *panel = wl_container_of(listener, panel, destroy);
    wl_list_remove(&listener->link);
    if (panel->source) wl_event_source_remove(panel->source);
    if (panel->device) weston_touch_device_destroy(panel->device);
    weston_seat_release_touch(panel->seat);
    close(panel->fd);
    free(panel);
}

WL_EXPORT int wet_module_init(struct weston_compositor *ec, int *argc, char *argv[])
{
    const char *fd = getenv("DICTPEN_TOUCH_FD");
    if (!fd || wl_list_empty(&ec->seat_list)) return -1;
    struct panel *panel = calloc(1, sizeof(*panel));
    if (!panel) return -1;
    panel->fd = atoi(fd);
    panel->seat = wl_container_of(ec->seat_list.next, panel->seat, link);
    if (weston_seat_init_touch(panel->seat) < 0) {
        free(panel);
        return -1;
    }
    panel->destroy.notify = destroy_panel;
    wl_signal_add(&ec->destroy_signal, &panel->destroy);
    panel->device = weston_touch_create_touch_device(panel->seat->touch_state,
                                                     "dictpen-panel", NULL, NULL);
    if (panel->device)
        panel->source = wl_event_loop_add_fd(wl_display_get_event_loop(ec->wl_display),
                                             panel->fd, WL_EVENT_READABLE, receive_touch, panel);
    if (!panel->source) {
        destroy_panel(&panel->destroy, NULL);
        return -1;
    }
    return 0;
}
