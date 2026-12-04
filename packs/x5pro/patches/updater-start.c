/* X5 Pro starts its updater thread before constructing the queue mutex.
 * Hold the worker until the vendor constructor has returned. */
#include <dlfcn.h>
#include <pthread.h>
#include <stdlib.h>

#define CTOR "_ZN6JQuick7Updater16AppUpdateManagerC1Ev"
#define RUNNER "_ZN6JQuick7Updater16AppUpdateManager10taskRunnerEv"

static pthread_mutex_t initializing = PTHREAD_MUTEX_INITIALIZER;
typedef void (*method)(void *);

static method original(const char *symbol) {
    method fn = (method)dlsym(RTLD_NEXT, symbol);
    if (!fn) abort();
    return fn;
}

void construct(void *self) __asm__(CTOR);
void construct(void *self) {
    method ctor = original(CTOR);
    pthread_mutex_lock(&initializing);
    ctor(self);
    pthread_mutex_unlock(&initializing);
}

void run(void *self) __asm__(RUNNER);
void run(void *self) {
    pthread_mutex_lock(&initializing);
    pthread_mutex_unlock(&initializing);
    original(RUNNER)(self);
}
