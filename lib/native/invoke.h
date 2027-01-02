// Owned by the LL client. Only the polling thread advances HTTP requests.
#ifndef BIOT_INVOKE_H
#define BIOT_INVOKE_H

#include <stddef.h>
#include <stdint.h>

typedef struct Invoker Invoker;

// Positive results are HTTP statuses. Only 200 carries a method response.
enum { INVOKE_WORKLOAD = -1, INVOKE_TRANSPORT = -2, INVOKE_TIMEOUT = -3, INVOKE_INVALID = -4 };
typedef void (*InvokeDone)(void *context, int status, unsigned char *data, size_t size);

Invoker *invoker_create(const char *hub, const char *gateway, const char *device,
                        const char *module, const char *generation, const char *workload);
void invoker_destroy(Invoker *owner);
int invoker_start(Invoker *owner, const unsigned char *path, size_t length,
                  const unsigned char *body, size_t size, uint32_t port, uint32_t timeout,
                  InvokeDone done, void *context);
void invoker_work(Invoker *owner);

#endif
