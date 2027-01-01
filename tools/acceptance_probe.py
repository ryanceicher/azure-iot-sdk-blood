"""Independent caller and downstream test device on the private gateway network."""

import base64
import hmac
import http.client
import json
import socket
import ssl
import struct
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, quote, urlencode

from acceptance_fixture import CONTROL, FIXTURE, keys
from edge_peer import Peer, remaining, require

GATEWAY = "gateway.test"
METHODS = "$iothub/methods/POST/"


def context():
    return ssl.create_default_context(cafile=str(FIXTURE / "ca.pem"))


def token(name):
    resource = "cloud.test/devices/" + name.replace("/", "/modules/")
    target = quote(resource, safe="")
    expiry = int(time.time()) + 300
    key = base64.b64decode(keys()[name])
    digest = hmac.digest(key, f"{target}\n{expiry}".encode(), "sha256")
    fields = dict(sr=resource, sig=base64.b64encode(digest), se=expiry)
    return "SharedAccessSignature " + urlencode(fields, quote_via=quote)


def field(text):
    data = text.encode()
    return struct.pack(">H", len(data)) + data


def connect(name, topic=None):
    raw = socket.create_connection((GATEWAY, 8883), timeout=12)
    sock = context().wrap_socket(raw, server_hostname=GATEWAY)
    try:
        peer = Peer(sock)
        user = f"cloud.test/{name}/?api-version=2020-09-30"
        body = field("MQTT") + b"\x04\xc2\x00\x78" + field(name) + field(user) + field(token(name))
        sock.sendall(b"\x10" + remaining(len(body)) + body)
        require(peer.packet() == (32, b"\x00\x00"), "gateway rejected client")
        if topic:
            body = b"\x00\x01" + field(topic) + b"\x01"
            sock.sendall(b"\x82" + remaining(len(body)) + body)
            require(peer.packet() == (144, b"\x00\x01\x01"), "subscription rejected")
        return peer
    except Exception:
        sock.close()
        raise


def invoke(target, name):
    client = http.client.HTTPSConnection(GATEWAY, context=context(), timeout=14)
    body = dict(methodName=name, payload={}, connectTimeoutInSeconds=0, responseTimeoutInSeconds=10)
    headers = {
        "X-Ms-Edge-ModuleId": "board/caller",
        "Content-Type": "application/json",
        "Authorization": token("board/caller"),
    }
    try:
        client.request(
            "POST",
            f"/twins/board/modules/{target}/methods?api-version=2020-09-30",
            json.dumps(body),
            headers,
        )
        response = client.getresponse()
        data = response.read(4096)
        if response.status != 200:
            return None
        return json.loads(data)
    finally:
        client.close()


def ready(target, name, expected):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            reply = invoke(target, name)
            if reply and reply.get("status") == 200 and expected(reply.get("payload")):
                return reply["payload"]
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(0.5)
    raise TimeoutError("probe not ready")


def leaf(peer):
    for method in ("ping", "slow", "ping"):
        topic, body, mid = peer.publication()
        path, _, query = topic.partition("?")
        require(path == METHODS + method + "/" and json.loads(body) == {}, "wrong leaf request")
        require(parse_qs(query).get("$rid"), "request ID missing")
        if mid:
            peer.ack(mid)
        if method == "ping":
            peer.publish("$iothub/methods/res/207/?" + query, b'{"leaf":true}')


def exercise(previous):
    ready("probe", "ping", lambda value: isinstance(value, dict) and value.get("ready") is True)
    sessions = ready("relay", "ready", lambda value: type(value) is int and value > previous)
    sample = 43 if previous else 42
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        record = CONTROL / "reported"
        if record.exists() and json.loads(record.read_bytes()) == {"observed": sample}:
            break
        time.sleep(0.1)
    else:
        raise TimeoutError("readback failed")
    result = dict(sessions=sessions, probe_ready=True, twin_readback=sample)
    device = connect("leaf", METHODS + "#")
    with device.sock, ThreadPoolExecutor(max_workers=1) as executor:
        observer = executor.submit(leaf, device)
        for name, key, expected in (
            ("module", "module", {"method": 200}),
            ("application", "application", {"method": 404}),
            ("device", "device", {"method": 207}),
            ("unavailable", "unavailable_gateway", {"gateway": 404}),
            ("timeout", "deadline", {"deadline": True}),
            ("device", "recovered_device", {"method": 207}),
        ):
            response = invoke("relay", name)
            require(response == {"status": 200, "payload": expected}, "wrong outcome")
            result[key] = response["payload"][next(iter(expected))]
        observer.result(timeout=15)
    return result


if __name__ == "__main__":
    print(json.dumps(exercise(int(sys.argv[1]))))
