// Exercise callback order directly so the result cannot depend on how TLS
// splits a burst over LL work steps. No private symbol is exported for tests.
#include "../lib/native/edge.c"
#include <assert.h>

int main(void) {
    assert(IoTHub_Init() == 0);
    Client *c = calloc(1, sizeof(*c) + sizeof(Event));
    assert(c);
    c->options = (Settings){.max_pending = 1, .max_events = 1, .max_bytes = 128};
    Event *result = reserve(c, DELIVERY, 1);
    assert(result);
    unsigned char sample[] = {0, 255};
    IOTHUB_MESSAGE_HANDLE message = IoTHubMessage_CreateFromByteArray(sample, sizeof(sample));
    assert(message);
    assert(input(message, c) == IOTHUBMESSAGE_ACCEPTED);
    assert(input(message, c) == IOTHUBMESSAGE_ABANDONED);
    // A reserved send result survives a full receive queue.
    delivered(IOTHUB_CLIENT_CONFIRMATION_OK, result);

    Header h;
    biot_peek(c, &h);
    unsigned char body[sizeof(sample)], metadata[128];
    assert(h.kind == INPUT && h.size == sizeof(body) && h.meta <= sizeof(metadata));
    assert(!biot_pop(c, body, sizeof(body), metadata, h.meta));
    assert(!memcmp(sample, body, sizeof(body)));
    // Freeing the admitted input creates room, but must never re-enable ACKs.
    assert(!c->count && !c->bytes);
    assert(input(message, c) == IOTHUBMESSAGE_ABANDONED);
    biot_peek(c, &h);
    assert(h.kind == DELIVERY && h.id == 1 && h.status == 0);
    assert(!biot_pop(c, NULL, 0, NULL, 0));
    biot_peek(c, &h);
    assert(h.kind == OVERFLOW);
    assert(!biot_pop(c, NULL, 0, NULL, 0));
    biot_peek(c, &h);
    assert(!h.kind && biot_work(c) == 1 && !reserve(c, DELIVERY, 2));
    IoTHubMessage_Destroy(message);
    biot_close(c);
    return 0;
}
