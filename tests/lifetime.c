// Instrument only this test archive. The public Blood module uses its normal
// ABI. Observe the pinned core's opaque method handles on both sides of it.
#define _POSIX_C_SOURCE 200809L
#define USE_EDGE_MODULES
#define USE_PROV_MODULE
#define NO_LOGGING
#include <azureiot/iothub_client_core_ll.h>
#include <dirent.h>
#include <sanitizer/allocator_interface.h>
#include <stdio.h>
#include <stdlib.h>

static IOTHUB_CLIENT_INBOUND_DEVICE_METHOD_CALLBACK callback;
static METHOD_HANDLE live[8];
static size_t acquired, consumed, owners;

static int counted(const char *name, const unsigned char *body, size_t size,
                   METHOD_HANDLE id, void *user) {
    size_t slot = 8;
    for (size_t i = 0; i < 8; i++) {
        if (live[i] == id)
            abort();
        if (!live[i])
            slot = i;
    }
    if (slot == 8)
        abort();
    live[slot] = id;
    acquired++;
    return callback(name, body, size, id, user);
}

static IOTHUB_CLIENT_RESULT subscribe(IOTHUB_CLIENT_CORE_LL_HANDLE owner,
                                      IOTHUB_CLIENT_INBOUND_DEVICE_METHOD_CALLBACK handler,
                                      void *user) {
    callback = handler;
    return IoTHubClientCore_LL_SetDeviceMethodCallback_Ex(owner, handler ? counted : NULL, user);
}

static IOTHUB_CLIENT_RESULT answer(IOTHUB_CLIENT_CORE_LL_HANDLE owner, METHOD_HANDLE id,
                                   const unsigned char *body, size_t size, int status) {
    for (size_t i = 0; i < 8; i++) {
        if (id && live[i] == id) {
            live[i] = NULL;
            consumed++;
            return IoTHubClientCore_LL_DeviceMethodResponse(owner, id, body, size, status);
        }
    }
    abort();
}

#define IoTHubClientCore_LL_SetDeviceMethodCallback_Ex subscribe
#define IoTHubClientCore_LL_DeviceMethodResponse answer
#define biot_open adapter_open
#define biot_close adapter_close
#include "../lib/native/edge.c"
#undef biot_open
#undef biot_close

Client *biot_open(const Settings *options, const unsigned char *env, size_t length,
                  int32_t *error) {
    Client *client = adapter_open(options, env, length, error);
    if (client && ++owners != 1)
        abort();
    return client;
}

void biot_close(Client *client) {
    adapter_close(client);
    if (--owners || acquired != consumed)
        abort();
    DIR *dir = opendir("/proc/self/fd");
    if (!dir)
        abort();
    size_t descriptors = 0;
    struct dirent *entry;
    while ((entry = readdir(dir)) != NULL)
        if (entry->d_name[0] != '.' && atoi(entry->d_name) != dirfd(dir))
            descriptors++;
    if (closedir(dir))
        abort();
    printf("%zu %zu %zu %zu %zu\n", owners, acquired, consumed, descriptors,
           __sanitizer_get_current_allocated_bytes());
    fflush(stdout);
    acquired = consumed = 0;
}
