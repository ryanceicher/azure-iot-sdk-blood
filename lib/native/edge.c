// Only this translation unit depends on the Azure C SDK. All callbacks run
// synchronously inside the LL owner. No pointer into Blood survives a call.
#define _POSIX_C_SOURCE 200809L
#define USE_EDGE_MODULES
#define USE_PROV_MODULE
#define NO_LOGGING
#include "invoke.h"
#include <azureiot/iothub.h>
#include <azureiot/iothub_client_options.h>
#include <azureiot/iothub_client_version.h>
#include <azureiot/iothub_client_core_ll.h>
#include <azureiot/iothubtransportmqtt.h>
#include <azureiot/iothub_transport_ll_private.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { INPUT = 1, CONNECTED, DISCONNECTED, DELIVERY, FULL, PATCH, REPORTED, OVERFLOW, METHOD, INVOCATION };
enum {
    MAX_METHOD = 128 * 1024, MAX_MESSAGE = 256 * 1024, MAX_TWIN = 128 * 1024,
    MAX_META = 16384, MAX_PROPERTIES = 64
};

typedef struct {
    uint64_t max_pending, max_events, max_bytes, retry_seconds;
    uint32_t retry, inputs, watch_twin, connect_seconds, method_seconds;
} Settings;

typedef struct {
    uint64_t id, size, meta;
    int32_t kind, status;
} Header;

typedef struct Client Client;
typedef struct Event {
    Header info;
    struct Event *next;
    Client *owner;
    unsigned char *data;
} Event;

// The pinned core LL extended callback transfers an opaque MQTT method handle.
// Its response operation consumes the handle even when publishing fails.
typedef struct Method {
    METHOD_HANDLE handle;
    uint64_t token, deadline;
    struct Method *next;
} Method;

struct Client {
    IOTHUB_CLIENT_CORE_LL_HANDLE ll;
    Settings options;
    Invoker *invoker;
    Event *head, *tail;
    Method *methods;
    size_t method_count;
    size_t count, bytes;
    uint64_t next_connect_step_ns;
    bool connected, rearm_methods;
    // Once we withhold a PUBACK, never ACK a later input on this session.
    bool overflow, notified, closing;
    // One reserved result slot per accepted operation, outside the RX budget.
    Event slots[];
};

// The C SDK's platform and HSM initialization are process-global.
static atomic_flag active = ATOMIC_FLAG_INIT;

uint32_t biot_abi(void) { return strcmp(IoTHubClient_GetVersionString(), "1.15.0") == 0 ? 3 : 0; }

static void enqueue(Event *event) {
    Client *c = event->owner;
    if (c->tail)
        c->tail->next = event;
    else
        c->head = event;
    c->tail = event;
}

static Event *incoming(Client *c, int kind, size_t size, size_t meta) {
    if (c->closing || c->overflow)
        return NULL;
    if (c->count >= c->options.max_events || size + meta > c->options.max_bytes - c->bytes)
        goto fail;
    Event *event = calloc(1, sizeof(*event));
    if (!event)
        goto fail;
    if (size + meta && !(event->data = malloc(size + meta))) {
        free(event);
        goto fail;
    }
    event->owner = c;
    event->info = (Header){0, size, meta, kind, 0};
    c->count++;
    c->bytes += size + meta;
    return event;
fail:
    c->overflow = true;
    return NULL;
}

// NUL-delimited text only. The body is always a separate counted byte slice.
// Input, source device/module, IDs, media type/encoding, then key/value pairs.
static IOTHUBMESSAGE_DISPOSITION_RESULT input(IOTHUB_MESSAGE_HANDLE message, void *context) {
    Client *c = context;
    const unsigned char *data;
    const char *const *keys, *const *values;
    size_t size, count;
    if (c->closing || c->overflow)
        return IOTHUBMESSAGE_ABANDONED;
    if (IoTHubMessage_GetByteArray(message, &data, &size) != IOTHUB_MESSAGE_OK ||
        size > MAX_MESSAGE || (size && !data) ||
        Map_GetInternals(IoTHubMessage_Properties(message), &keys, &values, &count) != MAP_OK ||
        count > MAX_PROPERTIES)
        goto fail;

    const char *fields[7 + 2 * MAX_PROPERTIES] = {
        IoTHubMessage_GetInputName(message),
        IoTHubMessage_GetConnectionDeviceId(message),
        IoTHubMessage_GetConnectionModuleId(message),
        IoTHubMessage_GetMessageId(message),
        IoTHubMessage_GetCorrelationId(message),
        IoTHubMessage_GetContentTypeSystemProperty(message),
        IoTHubMessage_GetContentEncodingSystemProperty(message),
    };
    for (size_t i = 0; i < count; ++i) {
        fields[7 + 2 * i] = keys[i];
        fields[8 + 2 * i] = values[i];
    }
    size_t meta = 0;
    for (size_t i = 0; i < 7 + 2 * count; ++i) {
        if (!fields[i])
            fields[i] = "";
        size_t length = strnlen(fields[i], MAX_META);
        if (length + 1 > MAX_META - meta)
            goto fail;
        for (size_t j = 0; j < length; ++j)
            if (fields[i][j] < ' ' || fields[i][j] > '~')
                goto fail;
        meta += length + 1;
    }

    Event *event = incoming(c, INPUT, size, meta);
    if (!event)
        goto fail;
    if (size)
        memcpy(event->data, data, size);
    unsigned char *out = event->data + size;
    for (size_t i = 0; i < 7 + 2 * count; ++i) {
        size_t length = strlen(fields[i]) + 1;
        memcpy(out, fields[i], length);
        out += length;
    }
    enqueue(event);
    return IOTHUBMESSAGE_ACCEPTED;
fail:
    c->overflow = true;
    return IOTHUBMESSAGE_ABANDONED;
}

static uint64_t now_ns(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now))
        return 0;
    return (uint64_t)now.tv_sec * 1000000000 + (uint64_t)now.tv_nsec;
}

static Method **find_method(Client *c, uint64_t token) {
    Method **p = &c->methods;
    while (*p && (*p)->token != token)
        p = &(*p)->next;
    return p;
}

static METHOD_HANDLE take_method(Client *c, Method **p) {
    Method *m = *p;
    METHOD_HANDLE handle = m->handle;
    *p = m->next;
    c->method_count--;
    free(m);
    return handle;
}

static int reject_method(Client *c, METHOD_HANDLE handle, int status) {
    return IoTHubClientCore_LL_DeviceMethodResponse(c->ll, handle, (const unsigned char *)"{}",
                                                   2, status);
}

static void end_methods(Client *c, bool all) {
    if (!c->methods)
        return;
    uint64_t now = now_ns();
    Method **p = &c->methods;
    while (*p) {
        if (all || !now || now >= (*p)->deadline) {
            // Best effort only. Always release before destroying the transport.
            reject_method(c, take_method(c, p), all ? 503 : 504);
            // Publishing may itself report disconnection and clear the list.
            p = &c->methods;
        } else {
            p = &(*p)->next;
        }
    }
}

// The broker may resume a method subscription even after a crash. The core
// leaks the opaque handle if it receives a method without any callback. Keep
// the callback installed on opted-out clients, but never request that topic.
static int skip_method_subscription(IOTHUB_DEVICE_HANDLE handle) {
    (void)handle;
    return 0;
}

static const TRANSPORT_PROVIDER *without_methods(void) {
    static TRANSPORT_PROVIDER provider; // Only accessed under the active owner guard.
    provider = *MQTT_Protocol();
    provider.IoTHubTransport_Subscribe_DeviceMethod = skip_method_subscription;
    return &provider;
}

static int method(const char *name, const unsigned char *data, size_t size,
                  METHOD_HANDLE handle, void *context) {
    // One active owner, never reuse a token even after closing and reopening.
    static uint64_t next_token = 1;
    Client *c = context;
    uint64_t now = now_ns();
    if (c->closing || c->overflow || !c->connected || !now || !next_token)
        return reject_method(c, handle, 503);
    if (!c->options.method_seconds)
        return reject_method(c, handle, 404);
    size_t length = name ? strnlen(name, 129) : 0;
    if (!length || length > 128 || (size && !data))
        return reject_method(c, handle, 400);
    if (size > MAX_METHOD)
        return reject_method(c, handle, 413);
    // A method has its own rejection path. Do not latch input overflow.
    if (c->method_count >= c->options.max_events || c->count >= c->options.max_events ||
        size + length > c->options.max_bytes - c->bytes)
        return reject_method(c, handle, 429);
    Method *m = malloc(sizeof(*m));
    if (!m)
        return reject_method(c, handle, 503);
    Event *event = incoming(c, METHOD, size, length);
    if (!event) {
        free(m);
        return reject_method(c, handle, 503);
    }
    if (size)
        memcpy(event->data, data, size);
    memcpy(event->data + size, name, length);
    *m = (Method){handle, next_token++, now + c->options.method_seconds * 1000000000ULL,
                  c->methods};
    event->info.id = m->token;
    c->methods = m;
    c->method_count++;
    enqueue(event);
    return 0;
}

int32_t biot_respond(Client *c, uint64_t token, int32_t status, const unsigned char *data,
                     size_t size) {
    end_methods(c, false);
    Method **p = find_method(c, token);
    if (!*p)
        return 2;
    if (status < 0 || !data || !size || size > MAX_METHOD)
        return 1;
    METHOD_HANDLE handle = take_method(c, p);
    return IoTHubClientCore_LL_DeviceMethodResponse(c->ll, handle, data, size, status) !=
           IOTHUB_CLIENT_OK;
}

static void free_incoming(Client *c, Event *event) {
    c->count--;
    c->bytes -= event->info.size + event->info.meta;
    free(event->data);
    free(event);
}

// A whole batch can arrive in the same work step as a disconnect. Reclaim
// those stale calls before the disconnect competes for an incoming slot.
static void discard_queued_methods(Client *c) {
    Event **link = &c->head;
    c->tail = NULL;
    while (*link) {
        Event *event = *link;
        if (event->info.kind == METHOD) {
            *link = event->next;
            free_incoming(c, event);
        } else {
            c->tail = event;
            link = &event->next;
        }
    }
}

static void changed(IOTHUB_CLIENT_CONNECTION_STATUS state,
                    IOTHUB_CLIENT_CONNECTION_STATUS_REASON reason, void *context) {
    Client *c = context;
    bool connected = state == IOTHUB_CLIENT_CONNECTION_AUTHENTICATED;
    if (connected != c->connected)
        c->next_connect_step_ns = 0;
    c->connected = connected;
    if (!connected) {
        discard_queued_methods(c);
        end_methods(c, true);
    }
    Event *event = incoming(c, connected ? CONNECTED : DISCONNECTED, 0, 0);
    if (event) {
        event->info.status = (int32_t)reason;
        enqueue(event);
    }
}

static void twin(DEVICE_TWIN_UPDATE_STATE state, const unsigned char *data, size_t size,
                 void *context) {
    Client *c = context;
    if (size > MAX_TWIN || (size && !data)) {
        c->overflow = true;
        return;
    }
    Event *event = incoming(c, state == DEVICE_TWIN_UPDATE_COMPLETE ? FULL : PATCH, size, 0);
    if (event) {
        if (size)
            memcpy(event->data, data, size);
        enqueue(event);
    }
}

static void got_twin(DEVICE_TWIN_UPDATE_STATE state, const unsigned char *data, size_t size,
                     void *context) {
    Event *event = context;
    if (event->owner->closing)
        return;
    if (state == DEVICE_TWIN_UPDATE_COMPLETE && size && size <= MAX_TWIN && data &&
        (event->data = malloc(size))) {
        memcpy(event->data, data, size);
        event->info.size = size;
    }
    // Empty result denotes a failed GET, still correlated with its operation.
    enqueue(event);
}

static void delivered(IOTHUB_CLIENT_CONFIRMATION_RESULT result, void *context) {
    Event *event = context;
    if (event->owner->closing)
        return;
    if (result == IOTHUB_CLIENT_CONFIRMATION_MESSAGE_TIMEOUT && event->owner->options.method_seconds)
        event->owner->rearm_methods = true;
    event->info.status = result == IOTHUB_CLIENT_CONFIRMATION_OK                ? 0
                         : result == IOTHUB_CLIENT_CONFIRMATION_MESSAGE_TIMEOUT ? 1
                                                                                : 2;
    enqueue(event);
}

static void reported(int status, void *context) {
    Event *event = context;
    if (!event->owner->closing) {
        event->info.status = status;
        enqueue(event);
    }
}

static void release_front(Client *c) {
    Event *event = c->head;
    c->head = event->next;
    if (!c->head)
        c->tail = NULL;
    if (event->info.id && event->info.kind != METHOD) {
        free(event->data);
        *event = (Event){0};
    } else {
        free_incoming(c, event);
    }
}

void biot_close(Client *c) {
    // Destroy may synchronously invoke every outstanding callback. Keep the
    // slots alive and distinguish teardown from actual peer responses.
    c->closing = true;
    invoker_destroy(c->invoker);
    end_methods(c, true);
    if (c->ll) {
        if (c->connected && c->options.method_seconds)
            IoTHubClientCore_LL_SetDeviceMethodCallback_Ex(c->ll, NULL, NULL);
        IoTHubClientCore_LL_Destroy(c->ll);
    }
    while (c->head)
        release_front(c);
    IoTHub_Deinit();
    free(c);
    atomic_flag_clear(&active);
}

// The LL constructor reads libc's environment directly. Ensure it sees exactly
// what Blood validated, even when the caller supplies a custom Env layer.
static bool same_environment(const unsigned char *data, size_t size, const char **fields) {
    const char *names[] = {"IOTEDGE_IOTHUBHOSTNAME",     "IOTEDGE_GATEWAYHOSTNAME",
                           "IOTEDGE_DEVICEID",           "IOTEDGE_MODULEID",
                           "IOTEDGE_MODULEGENERATIONID", "IOTEDGE_AUTHSCHEME",
                           "IOTEDGE_WORKLOADURI"};
    if (getenv("EdgeHubConnectionString") || getenv("IotHubConnectionString"))
        return false;
    for (size_t i = 0; i < sizeof(names) / sizeof(*names); ++i) {
        const char *value = getenv(names[i]);
        if (!value)
            return false;
        size_t n = strlen(value) + 1;
        if (n > size || memcmp(value, data, n))
            return false;
        fields[i] = (const char *)data;
        data += n;
        size -= n;
    }
    return size == 0;
}

Client *biot_open(const Settings *options, const unsigned char *env, size_t length,
                  int32_t *error) {
    *error = 1;
    const char *fields[7];
    if (!same_environment(env, length, fields))
        return NULL;
    *error = 2;
    if (atomic_flag_test_and_set(&active))
        return NULL;
    *error = 3;
    Client *c = calloc(1, sizeof(*c) + options->max_pending * sizeof(Event));
    if (!c || IoTHub_Init() != 0) {
        free(c);
        atomic_flag_clear(&active);
        return NULL;
    }
    c->options = *options;
    // Snapshot the same validated names as MQTT, stripping only the unix:// scheme.
    c->invoker = invoker_create(fields[0], fields[1], fields[2], fields[3], fields[4],
                                fields[6] + strlen("unix://"));
    if (!c->invoker) {
        biot_close(c);
        return NULL;
    }
    c->ll = IoTHubClientCore_LL_CreateFromEnvironment(
        options->method_seconds ? MQTT_Protocol : without_methods);
    if (!c->ll) {
        *error = 4;
        biot_close(c);
        return NULL;
    }
    bool encode = true;
    int timeout = (int)options->connect_seconds;
    IOTHUB_CLIENT_RETRY_POLICY retry = options->retry
                                           ? IOTHUB_CLIENT_RETRY_EXPONENTIAL_BACKOFF_WITH_JITTER
                                           : IOTHUB_CLIENT_RETRY_NONE;
    if (IoTHubClientCore_LL_SetOption(c->ll, OPTION_AUTO_URL_ENCODE_DECODE, &encode) ||
        IoTHubClientCore_LL_SetOption(c->ll, OPTION_CONNECTION_TIMEOUT, &timeout) ||
        IoTHubClientCore_LL_SetRetryPolicy(c->ll, retry, options->retry_seconds) ||
        IoTHubClientCore_LL_SetConnectionStatusCallback(c->ll, changed, c) ||
        IoTHubClientCore_LL_SetDeviceMethodCallback_Ex(c->ll, method, c) ||
        (options->inputs && IoTHubClientCore_LL_SetInputMessageCallback(c->ll, NULL, input, c)) ||
        (options->watch_twin && IoTHubClientCore_LL_SetDeviceTwinCallback(c->ll, twin, c))) {
        biot_close(c);
        return NULL;
    }
    return c;
}

int32_t biot_work(Client *c) {
    if (c->overflow)
        return 1;
    invoker_work(c->invoker);
    // A failed sign happens before the LL retry policy starts. Without a
    // floor every poll can make another synchronous workload request.
    if (!c->connected) {
        uint64_t ns = now_ns();
        if (!ns)
            return 2;
        if (ns < c->next_connect_step_ns)
            return 0;
        c->next_connect_step_ns = ns + 100000000; // 100 ms, no sleep
    }
    IoTHubClientCore_LL_DoWork(c->ll);
    // The pinned transport reconnects after a PUBACK timeout without
    // restoring its topic flags. Reset the registration after CONNACK,
    // outside the callback, so a fresh session gets a real SUBSCRIBE.
    if (c->rearm_methods && c->connected) {
        if (IoTHubClientCore_LL_SetDeviceMethodCallback_Ex(c->ll, NULL, NULL) ||
            IoTHubClientCore_LL_SetDeviceMethodCallback_Ex(c->ll, method, c))
            return 2;
        c->rearm_methods = false;
    }
    return c->overflow ? 1 : 0;
}

void biot_peek(Client *c, Header *out) {
    end_methods(c, false);
    // Expiry or a disconnect can invalidate a request before it reaches Blood.
    while (c->head && c->head->info.kind == METHOD &&
           !*find_method(c, c->head->info.id))
        release_front(c);
    *out = c->head ? c->head->info : (Header){0};
    if (!c->head && c->overflow && !c->notified)
        out->kind = OVERFLOW;
}

int32_t biot_pop(Client *c, unsigned char *body, size_t size, unsigned char *meta, size_t length) {
    Event *event = c->head;
    if (!event && c->overflow && !c->notified) {
        c->notified = true;
        return 0;
    }
    if (!event || size != event->info.size || length != event->info.meta)
        return 1;
    if (size)
        memcpy(body, event->data, size);
    if (length)
        memcpy(meta, event->data + size, length);
    release_front(c);
    return 0;
}

static Event *reserve(Client *c, int kind, uint64_t id) {
    if (c->overflow || !id)
        return NULL;
    for (size_t i = 0; i < c->options.max_pending; ++i) {
        Event *slot = &c->slots[i];
        if (!slot->info.id) {
            slot->owner = c;
            slot->info.id = id;
            slot->info.kind = kind;
            return slot;
        }
    }
    return NULL;
}

static int32_t submitted(Event *slot, IOTHUB_CLIENT_RESULT result) {
    if (result == IOTHUB_CLIENT_OK)
        return 0;
    *slot = (Event){0};
    return 1;
}

static void invoked(void *context, int status, unsigned char *data, size_t size) {
    Event *slot = context;
    slot->info.status = status;
    slot->info.size = size;
    slot->data = data;
    enqueue(slot);
}

int32_t biot_invoke(Client *c, uint64_t id, const unsigned char *path, size_t length,
                    const unsigned char *body, size_t size, uint32_t port, uint32_t seconds) {
    Event *slot = reserve(c, INVOCATION, id);
    if (!slot)
        return 2;
    if (invoker_start(c->invoker, path, length, body, size, port, seconds, invoked, slot)) {
        *slot = (Event){0};
        return 1;
    }
    return 0;
}

int32_t biot_get_twin(Client *c, uint64_t id) {
    Event *slot = reserve(c, FULL, id);
    if (!slot)
        return 2;
    return submitted(slot, IoTHubClientCore_LL_GetTwinAsync(c->ll, got_twin, slot));
}

int32_t biot_report(Client *c, uint64_t id, const unsigned char *data, size_t size) {
    Event *slot = reserve(c, REPORTED, id);
    if (!slot)
        return 2;
    return submitted(slot,
                     IoTHubClientCore_LL_SendReportedState(c->ll, data, size, reported, slot));
}

static const char *field(const unsigned char **cursor, const unsigned char *end) {
    const unsigned char *start = *cursor;
    if (start >= end)
        return NULL;
    const unsigned char *nul = memchr(start, 0, (size_t)(end - start));
    if (!nul)
        return NULL;
    *cursor = nul + 1;
    return (const char *)start;
}

static bool set_fields(IOTHUB_MESSAGE_HANDLE message, const unsigned char *data,
                       const unsigned char *end) {
    const char *mid = field(&data, end);
    const char *cid = field(&data, end);
    const char *type = field(&data, end);
    const char *encoding = field(&data, end);
    if (!mid || !cid || !type || !encoding || (*mid && IoTHubMessage_SetMessageId(message, mid)) ||
        (*cid && IoTHubMessage_SetCorrelationId(message, cid)) ||
        (*type && IoTHubMessage_SetContentTypeSystemProperty(message, type)) ||
        (*encoding && IoTHubMessage_SetContentEncodingSystemProperty(message, encoding)))
        return false;
    while (data < end) {
        const char *key = field(&data, end);
        const char *value = field(&data, end);
        if (!key || !value || IoTHubMessage_SetProperty(message, key, value))
            return false;
    }
    return true;
}

int32_t biot_send(Client *c, uint64_t id, const unsigned char *body, size_t size,
                  const unsigned char *meta, size_t length) {
    static const unsigned char empty = 0;
    if (!length || length > MAX_META || size > MAX_MESSAGE)
        return 1;
    const unsigned char *end = meta + length;
    const char *output = field(&meta, end);
    IOTHUB_MESSAGE_HANDLE message = IoTHubMessage_CreateFromByteArray(size ? body : &empty, size);
    if (!message)
        return 1;
    int32_t result = 1;
    if (output && set_fields(message, meta, end)) {
        Event *slot = reserve(c, DELIVERY, id);
        if (!slot)
            result = 2;
        else if (*output)
            result = submitted(slot, IoTHubClientCore_LL_SendEventToOutputAsync(
                                         c->ll, message, output, delivered, slot));
        else
            result = submitted(
                slot, IoTHubClientCore_LL_SendEventAsync(c->ll, message, delivered, slot));
    }
    IoTHubMessage_Destroy(message);
    return result;
}
