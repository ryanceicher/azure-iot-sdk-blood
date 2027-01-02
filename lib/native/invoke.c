// Edge Hub direct methods over HTTPS. The C SDK's blocking method helpers
// ignore the response timeout. Drive trust, signing and invocation through
// the same nonblocking libcurl multi loop instead.
#define _POSIX_C_SOURCE 200809L
#include "clock.h"
#include "invoke.h"
#include <curl/curl.h>
#include <openssl/err.h>
#include <openssl/evp.h>
#include <openssl/pem.h>
#include <parson.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { MAX_ENVELOPE = 128 * 1024 + 1024, MAX_TRUST = 256 * 1024 };
typedef enum { TRUST, SIGN, POST } Stage;

typedef struct Call {
    struct Call *next;
    Invoker *owner;
    InvokeDone done;
    void *context;
    uint64_t deadline_ms;
    Stage stage;
    CURL *easy;
    struct curl_slist *headers;
    char url[640], *request, *certificate;
    char *resource;
    long long expiry;
    unsigned char *buffer;
    size_t used, limit;
    int too_large;
} Call;

struct Invoker {
    CURLM *multi;
    Call *calls;
    char gateway[254], trust[80], signer[384], scope[544], actor[288];
#ifndef _WIN32
    char socket[108];
#endif
};

static uint64_t milliseconds(void) {
    return now_ns() / 1000000;
}

// Snapshot only the validated module identity, never a connection string.
Invoker *invoker_create(const char *hub, const char *gateway, const char *device,
                        const char *module, const char *generation, const char *workload) {
    Invoker *owner = calloc(1, sizeof(*owner));
    if (!owner)
        return NULL;
    snprintf(owner->gateway, sizeof(owner->gateway), "%s", gateway);
#ifdef _WIN32
    // Windows development accepts only http://127.0.0.1:<port>.
    const char *origin = workload;
#else
    const char *origin = "http://localhost";
    snprintf(owner->socket, sizeof(owner->socket), "%s", workload + strlen("unix://"));
#endif
    snprintf(owner->trust, sizeof(owner->trust), "%s/trust-bundle?api-version=2018-06-28", origin);
    snprintf(owner->signer, sizeof(owner->signer),
             "%s/modules/%s/genid/%s/sign?api-version=2018-06-28", origin, module, generation);
    snprintf(owner->scope, sizeof(owner->scope), "%s/devices/%s/modules/%s", hub, device, module);
    snprintf(owner->actor, sizeof(owner->actor), "x-ms-edge-moduleId: %s/%s", device, module);
    return owner;
}

static void clear_transfer(Call *call) {
    if (call->easy)
        curl_easy_cleanup(call->easy);
    call->easy = NULL;
    curl_slist_free_all(call->headers);
    call->headers = NULL;
}

static void dispose(Call *call) {
    clear_transfer(call);
    curl_free(call->resource);
    free(call->request);
    free(call->certificate);
    free(call->buffer);
    free(call);
}

static void cancel_all(Invoker *owner, int notify) {
    while (owner->calls) {
        Call *call = owner->calls;
        owner->calls = call->next;
        curl_multi_remove_handle(owner->multi, call->easy);
        if (notify)
            call->done(call->context, INVOKE_TRANSPORT, NULL, 0);
        dispose(call);
    }
    if (owner->multi) {
        curl_multi_cleanup(owner->multi);
        owner->multi = NULL;
        curl_global_cleanup();
    }
}

void invoker_destroy(Invoker *owner) {
    if (owner) {
        cancel_all(owner, 0);
        free(owner);
    }
}

static size_t receive(char *data, size_t size, size_t n, void *context) {
    Call *call = context;
    if (!size || n > (call->limit - call->used) / size) {
        call->too_large = 1;
        return 0;
    }
    size_t count = size * n;
    unsigned char *buffer = realloc(call->buffer, call->used + count + 1);
    if (!buffer)
        return 0;
    call->buffer = buffer;
    memcpy(buffer + call->used, data, count);
    call->used += count;
    buffer[call->used] = 0;
    return count;
}

static int header(Call *call, const char *text) {
    struct curl_slist *list = curl_slist_append(call->headers, text);
    if (!list)
        return 0;
    call->headers = list;
    return 1;
}

// Parson validates one value and ignores any suffix. Find the end of the
// outer object, respecting quoted braces and escapes, and reject extra data.
// Leave the actual JSON grammar and field decoding to Parson.
static int single_object(const char *text) {
    const char *space = " \t\r\n";
    text += strspn(text, space);
    if (*text != '{')
        return 0;
    size_t depth = 1;
    int quoted = 0;
    while (*++text) {
        if (quoted && *text == '\\') {
            if (!*++text)
                return 0;
        } else if (*text == '"') {
            quoted = !quoted;
        } else if (!quoted && *text == '{') {
            ++depth;
        } else if (!quoted && *text == '}' && --depth == 0) {
            ++text;
            return text[strspn(text, space)] == 0;
        }
    }
    return 0;
}

// Fail before requesting a signature or opening a gateway connection when
// the workload supplied no readable certificate. libcurl verifies the chain.
static int has_certificate(const char *bundle) {
    BIO *input = BIO_new_mem_buf(bundle, -1);
    if (!input)
        return 0;
    X509 *first = PEM_read_bio_X509(input, NULL, NULL, NULL);
    BIO_free(input);
    if (!first) {
        ERR_clear_error();
        return 0;
    }
    X509_free(first);
    return 1;
}

static char *copy_text(const void *data, size_t size) {
    char *copy = malloc(size + 1);
    if (copy) {
        memcpy(copy, data, size);
        copy[size] = 0;
    }
    return copy;
}

static char *workload_field(Call *call, const char *field) {
    if (!call->used || memchr(call->buffer, 0, call->used) ||
        !single_object((const char *)call->buffer))
        return NULL;
    JSON_Value *doc = json_parse_string((const char *)call->buffer);
    JSON_Object *obj = json_value_get_object(doc);
    const char *text = json_object_get_string(obj, field);
    char *copy = NULL;
    if (text && *text && strlen(text) == json_object_get_string_len(obj, field))
        copy = copy_text(text, strlen(text));
    json_value_free(doc);
    return copy;
}

static int sign_request(Call *call) {
    call->certificate = workload_field(call, "certificate");
    call->resource = curl_easy_escape(call->easy, call->owner->scope, 0);
    time_t now = time(NULL);
    if (!call->certificate || !has_certificate(call->certificate) || !call->resource || now < 0)
        return 0;
    call->expiry = (long long)now + 3600;
    char input[640], json[1024];
    unsigned char encoded[860];
    int n = snprintf(input, sizeof(input), "%s\n%lld", call->resource, call->expiry);
    if (n <= 0 || (size_t)n >= sizeof(input) ||
        EVP_EncodeBlock(encoded, (const unsigned char *)input, n) <= 0)
        return 0;
    n = snprintf(json, sizeof(json),
                 "{\"keyId\":\"primary\",\"algo\":\"HMACSHA256\",\"data\":\"%s\"}", encoded);
    return n > 0 && (size_t)n < sizeof(json) &&
           !curl_easy_setopt(call->easy, CURLOPT_COPYPOSTFIELDS, json);
}

static int authorize(Call *call) {
    char *digest = workload_field(call, "digest");
    // The workload signs with SHA-256 and returns a base64-encoded digest.
    if (!digest || strlen(digest) != 44 || digest[43] != '=' ||
        strspn(digest, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/") != 43) {
        free(digest);
        return 0;
    }
    char *escaped = curl_easy_escape(call->easy, digest, 0);
    free(digest);
    if (!escaped)
        return 0;
    const char *scheme = "SharedAccessSignature";
    char auth[1024];
    int n = snprintf(auth, sizeof(auth), "Authorization: %s sr=%s&sig=%s&se=%lld",
                     scheme, call->resource, escaped, call->expiry);
    curl_free(escaped);
    return n > 0 && (size_t)n < sizeof(auth) && header(call, auth) &&
           header(call, call->owner->actor);
}

static int begin(Call *call, Stage stage) {
    uint64_t now = milliseconds();
    if (!now || now >= call->deadline_ms)
        return INVOKE_TIMEOUT;
    call->stage = stage;
    long remaining = (long)(call->deadline_ms - now);
    CURL *easy = call->easy = curl_easy_init();
    if (!easy || curl_easy_setopt(easy, CURLOPT_NOSIGNAL, 1L) ||
        curl_easy_setopt(easy, CURLOPT_PROXY, "") ||
        curl_easy_setopt(easy, CURLOPT_TIMEOUT_MS, remaining) ||
        curl_easy_setopt(easy, CURLOPT_CONNECTTIMEOUT_MS, 5000L) ||
        curl_easy_setopt(easy, CURLOPT_WRITEFUNCTION, receive) ||
        curl_easy_setopt(easy, CURLOPT_WRITEDATA, call) ||
        !header(call, "Content-Type: application/json") || !header(call, "Expect:"))
        return INVOKE_TRANSPORT;
    if (stage == POST) {
        // Never forward credentials on a redirect, use a proxy or reuse a
        // TLS session authenticated against an older workload trust bundle.
        struct curl_blob roots = {call->certificate, strlen(call->certificate), CURL_BLOB_COPY};
        if (!authorize(call))
            return INVOKE_WORKLOAD;
        if (curl_easy_setopt(easy, CURLOPT_URL, call->url) ||
            curl_easy_setopt(easy, CURLOPT_FRESH_CONNECT, 1L) ||
            curl_easy_setopt(easy, CURLOPT_FORBID_REUSE, 1L) ||
            curl_easy_setopt(easy, CURLOPT_SSL_SESSIONID_CACHE, 0L) ||
            curl_easy_setopt(easy, CURLOPT_CAPATH, NULL) ||
            curl_easy_setopt(easy, CURLOPT_CAINFO_BLOB, &roots) ||
            curl_easy_setopt(easy, CURLOPT_POSTFIELDS, call->request))
            return INVOKE_TRANSPORT;
    } else {
        const char *url = stage == SIGN ? call->owner->signer : call->owner->trust;
#ifndef _WIN32
        if (curl_easy_setopt(easy, CURLOPT_UNIX_SOCKET_PATH, call->owner->socket))
            return INVOKE_WORKLOAD;
#endif
        if (curl_easy_setopt(easy, CURLOPT_URL, url) || (stage == SIGN && !sign_request(call)))
            return INVOKE_WORKLOAD;
    }
    free(call->buffer);
    call->buffer = NULL;
    call->used = 0;
    call->limit = stage == POST ? MAX_ENVELOPE : stage == TRUST ? MAX_TRUST : 4096;
    if (curl_easy_setopt(easy, CURLOPT_HTTPHEADER, call->headers) ||
        curl_multi_add_handle(call->owner->multi, easy))
        return INVOKE_TRANSPORT;
    return 0;
}

int invoker_start(Invoker *owner, const unsigned char *path, size_t length,
                  const unsigned char *body, size_t size, uint32_t port, uint32_t timeout,
                  InvokeDone done, void *context) {
    uint64_t now = milliseconds();
    if (!now || !length || length > 288 || !size || size > MAX_ENVELOPE ||
        !port || port > 65535 || !timeout || timeout > 660)
        return 1;
    if (!owner->multi) {
        if (curl_global_init(CURL_GLOBAL_DEFAULT))
            return 1;
        // A synchronous resolver can block the caller's MQTT polling loop.
        const curl_version_info_data *version = curl_version_info(CURLVERSION_NOW);
        if (!version || !(version->features & CURL_VERSION_ASYNCHDNS) ||
            !(owner->multi = curl_multi_init())) {
            curl_global_cleanup();
            return 1;
        }
    }
    Call *call = calloc(1, sizeof(*call));
    if (!call)
        return 1;
    call->deadline_ms = now + timeout * 1000ULL;
    call->owner = owner;
    call->done = done;
    call->context = context;
    int n = snprintf(call->url, sizeof(call->url),
                     "https://%s:%u/twins/%.*s/methods?api-version=2020-09-30",
                     owner->gateway, port, (int)length, (const char *)path);
    if (n <= 0 || (size_t)n >= sizeof(call->url) ||
        !(call->request = copy_text(body, size)) || begin(call, TRUST)) {
        dispose(call);
        return 1;
    }
    call->next = owner->calls;
    owner->calls = call;
    return 0;
}

static int advance(Call *call, CURLcode result) {
    long status = 0;
    curl_easy_getinfo(call->easy, CURLINFO_RESPONSE_CODE, &status);
    clear_transfer(call);
    uint64_t now = milliseconds();
    if (result == CURLE_OPERATION_TIMEDOUT || !now || now >= call->deadline_ms)
        return INVOKE_TIMEOUT;
    if (call->stage != POST) {
        if (result || status != 200)
            return INVOKE_WORKLOAD;
        return begin(call, call->stage == TRUST ? SIGN : POST);
    }
    if (result == CURLE_SSL_CACERT_BADFILE)
        return INVOKE_WORKLOAD;
    // An HTTP rejection stands on its own, even if the optional error body
    // exceeds our response budget. Never expose that body to the caller.
    if (status >= 300 && status <= 599)
        return (int)status;
    if (call->too_large)
        return INVOKE_INVALID;
    if (result || !status)
        return INVOKE_TRANSPORT;
    return (int)status;
}

void invoker_work(Invoker *owner) {
    if (!owner->calls)
        return;
    // A caller can stop polling between stages. Do not start or advance
    // an expired POST just because libcurl has not run its first timer yet.
    uint64_t now = milliseconds();
    Call **pending = &owner->calls;
    while (*pending) {
        Call *call = *pending;
        if (!now || now >= call->deadline_ms) {
            *pending = call->next;
            curl_multi_remove_handle(owner->multi, call->easy);
            call->done(call->context, INVOKE_TIMEOUT, NULL, 0);
            dispose(call);
        } else {
            pending = &call->next;
        }
    }
    if (!owner->calls)
        return;
    int running, left;
    if (curl_multi_perform(owner->multi, &running)) {
        cancel_all(owner, 1);
        return;
    }
    CURLMsg *msg;
    while ((msg = curl_multi_info_read(owner->multi, &left))) {
        if (msg->msg != CURLMSG_DONE)
            continue;
        // Resolve the transfer from the owner's list before detaching it.
        // Removing the easy handle also invalidates the completion message.
        Call **p = &owner->calls;
        while (*p && (*p)->easy != msg->easy_handle)
            p = &(*p)->next;
        CURLcode result = msg->data.result;
        if (!*p || curl_multi_remove_handle(owner->multi, msg->easy_handle)) {
            cancel_all(owner, 1);
            return;
        }
        Call *call = *p;
        int status = advance(call, result);
        if (!status)
            continue;
        *p = call->next;
        // A workload response (including the digest) never crosses the FFI.
        if (status == 200) {
            call->done(call->context, status, call->buffer, call->used);
            call->buffer = NULL;
        } else {
            call->done(call->context, status, NULL, 0);
        }
        dispose(call);
    }
}
