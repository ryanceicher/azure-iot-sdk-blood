"""A disposable workload socket and a strict, deliberately small MQTT 3.1.1 peer."""

import base64
import contextlib
import http.server
import json
import os
import socket
import socketserver
import ssl
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode

HOST = "127.0.0.1"
WINDOWS = os.name == "nt"
HUB = "fixture.azure-devices.invalid"
IDENTITY = "device/filter"
PREFIX = "devices/device/modules/filter/"
INPUTS = PREFIX + "#"
TWIN_RES = "$iothub/twin/res/"
DESIRED = "$iothub/twin/PATCH/properties/desired/"
GET = "$iothub/twin/GET/"
REPORT = "$iothub/twin/PATCH/properties/reported/"
TELEMETRY = PREFIX + "messages/events/"
DIGEST = base64.b64encode(b"synthetic signer result".ljust(32, b".")).decode()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


class Workload(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        require(self.path == "/trust-bundle?api-version=2018-06-28", "unexpected workload GET")
        self.server.trust_requests += 1
        self.reply({"certificate": self.server.certificate}, self.server.trust_status)

    def do_POST(self):
        require(self.path == "/modules/filter/genid/1/sign?api-version=2018-06-28", "wrong signer")
        length = int(self.headers["Content-Length"])
        require(0 < length < 4096, "bad sign request length")
        body = json.loads(self.rfile.read(length))
        require(body["keyId"] == "primary" and body["algo"] == "HMACSHA256", "wrong sign request")
        resource, expiry = base64.b64decode(body["data"], validate=True).decode().split("\n")
        require(unquote(resource) == HUB + "/" + PREFIX.rstrip("/"), "wrong signing scope")
        require(time.time() < int(expiry) <= time.time() + 86400, "invalid token expiry")
        self.server.sign_requests += 1
        status = self.server.sign_status
        if self.server.sign_requests <= self.server.fail_first_signs:
            status = 500
        if status == 200:
            self.server.signatures.add((unquote(resource), expiry))
        self.reply({"digest": self.server.digest}, status)

    def reply(self, obj, status):
        tail = self.server.sign_tail if "digest" in obj else self.server.trust_tail
        data = json.dumps({**obj, **self.server.extra_fields}).encode() + tail
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class WorkloadServer(socketserver.TCPServer if WINDOWS else socketserver.UnixStreamServer):
    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(3)
        return conn, addr

    def handle_error(self, request, address):
        self.failed = True


def certificate(folder, host):
    key = folder / "key"
    cert = folder / "cert"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:P-256",
            "-nodes",
            "-keyout",
            key,
            "-out",
            cert,
            "-days",
            "1",
            "-subj",
            "/CN=loopback",
            "-addext",
            f"subjectAltName=IP:{host}",
        ],
        check=True,
        capture_output=True,
        timeout=10,
    )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx, cert.read_text()


class Lab:
    def __init__(self, folder, listener, workload, deadline):
        self.folder = folder
        self.listener = listener
        self.workload = workload
        self.deadline = deadline
        self.tls, self.workload.certificate = certificate(folder, HOST)
        self.sessions = []
        self.https = None
        self.env = {
            "IOTEDGE_IOTHUBHOSTNAME": HUB,
            "IOTEDGE_GATEWAYHOSTNAME": HOST,
            "IOTEDGE_DEVICEID": "device",
            "IOTEDGE_MODULEID": "filter",
            "IOTEDGE_MODULEGENERATIONID": "1",
            "IOTEDGE_AUTHSCHEME": "sasToken",
            "IOTEDGE_WORKLOADURI": (
                f"http://{HOST}:{workload.server_address[1]}"
                if WINDOWS
                else "unix://" + workload.server_address
            ),
            "IOTEDGE_APIVERSION": "2020-07-07",
        }
        if WINDOWS:
            self.env["SystemRoot"] = os.environ["SystemRoot"]

    @contextlib.contextmanager
    def run(self, binary, *args, env=None):
        # No inherited credentials, Azure settings, proxy configuration, or trust paths.
        child = subprocess.Popen(
            [str(binary.resolve()), *args],
            cwd=self.folder,
            env=self.env if env is None else env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        # Windows has no SIGALRM. Bound every child by the remaining case
        # budget, including any time spent waiting for a worker's stderr.
        timer = None
        if self.deadline is not None:
            timer = threading.Timer(self.deadline - time.monotonic(), child.kill)
            timer.start()
        try:
            yield child
        finally:
            if timer:
                timer.cancel()
                timer.join()
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=5)

    def _timeout(self, seconds):
        if self.deadline is None:
            return seconds
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("scenario exceeded its wall-clock deadline")
        return min(seconds, remaining)

    @contextlib.contextmanager
    def accept(self, timeout=8):
        # Killing a stalled child cannot wake a listener waiting for it to connect.
        self.listener.settimeout(self._timeout(timeout))
        conn, _ = self.listener.accept()
        with conn:
            conn.settimeout(self._timeout(6))
            with self.tls.wrap_socket(conn, server_side=True) as sock:
                peer = Peer(sock)
                peer.connect(self.workload.signatures, self.workload.digest)
                self.sessions.append(peer.stats)
                yield peer


@contextlib.contextmanager
def laboratory(*, socket_dir=None, deadline=None):
    # The LL backend fixes the MQTT port. Bind before launching any child.
    with (
        tempfile.TemporaryDirectory(prefix="blood-edge-", dir=None if WINDOWS else "/tmp") as temp,
        socket.socket() as s,
    ):
        option = socket.SO_EXCLUSIVEADDRUSE if WINDOWS else socket.SO_REUSEADDR
        s.setsockopt(socket.SOL_SOCKET, option, 1)
        try:
            s.bind((HOST, 8883))
        except OSError as exc:
            raise RuntimeError("verification needs a free 127.0.0.1:8883") from exc
        s.listen()
        folder = Path(temp)
        address = (HOST, 0) if WINDOWS else str((socket_dir or folder) / "edge.sock")
        with WorkloadServer(address, Workload) as server:
            server.failed = False
            server.trust_requests = 0
            server.digest = DIGEST
            server.sign_tail = server.trust_tail = b""
            server.extra_fields = {}
            server.sign_requests = 0
            server.fail_first_signs = 0
            server.trust_status = server.sign_status = 200
            server.signatures = set()
            lab = Lab(folder, s, server, deadline)
            thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            thread.start()
            try:
                yield lab
            finally:
                server.shutdown()
                thread.join(timeout=4)
            require(not thread.is_alive() and not server.failed, "workload fixture failed")
            if deadline is not None:
                require(time.monotonic() < deadline, "scenario exceeded its wall-clock deadline")


def take(data):
    require(len(data) >= 2, "missing length")
    n = int.from_bytes(data[:2], "big")
    require(len(data) >= n + 2, "truncated field")
    return data[2 : n + 2], data[n + 2 :]


def remaining(n):
    result = bytearray()
    while n >= 128:
        result.append((n & 127) | 128)
        n >>= 7
    result.append(n)
    return bytes(result)


class Peer:
    def __init__(self, sock):
        self.sock = sock
        self.batch = None
        self.subscriptions = set()
        self.acks = []
        self.stats = {
            "tls": sock.version(),
            "mqtt": "3.1.1",
            "subscription_filters": 0,
            "pubacks_from_client": self.acks,
            "pubacks_from_peer": [],
            "publications": [],
        }

    def read(self, size):
        data = bytearray()
        while len(data) < size:
            chunk = self.sock.recv(size - len(data))
            if not chunk:
                raise EOFError("peer closed before expected packet")
            data.extend(chunk)
        return bytes(data)

    def packet(self):
        op = self.read(1)[0]
        n = 0
        for shift in range(0, 28, 7):
            digit = self.read(1)[0]
            n += (digit & 127) << shift
            if digit < 128:
                require(n <= 1024 * 1024, "oversize packet")
                return op, self.read(n)
        raise ValueError("malformed MQTT length")

    def connect(self, signatures, expected_digest=DIGEST):
        op, data = self.packet()
        protocol, rest = take(data)
        require(op == 16 and protocol == b"MQTT" and rest[0] == 4, "expected MQTT 3.1.1")
        require(rest[1] & 0xFD == 0xC0, "unexpected CONNECT flags")
        client, rest = take(rest[4:])
        user, rest = take(rest)
        password, rest = take(rest)
        require(not rest and client.decode() == IDENTITY, "unexpected client identity")
        require(user.decode().startswith(HUB + "/" + IDENTITY + "/?api-version="), "wrong username")
        scheme, fields = password.decode().split(" ", 1)
        token = dict(parse_qsl(fields, strict_parsing=True))
        require(
            scheme == "SharedAccessSignature" and token.get("sig") == expected_digest,
            "wrong signer",
        )
        require((token["sr"], token["se"]) in signatures, "CONNECT did not use workload signature")

    def connack(self, status=0, *, resumed=False):
        self.stats["session_present"] = resumed
        self.sock.sendall(bytes([32, 2, int(resumed), status]))

    def subscribe(self, data, *, acknowledge=True):
        require(len(data) > 2, "empty subscription")
        rest = data[2:]
        qos = bytearray()
        while rest:
            name, rest = take(rest)
            require(rest and rest[0] <= 1, "bad subscription QoS")
            self.stats["subscription_filters"] += 1
            self.subscriptions.add(name.decode())
            qos.append(rest[0])
            rest = rest[1:]
        if acknowledge:
            self.sock.sendall(b"\x90" + remaining(len(qos) + 2) + data[:2] + qos)

    @contextlib.contextmanager
    def together(self):
        # Deliver several packets in a single TLS write so one work step can
        # queue the stop request, an error and an operation completion.
        require(self.batch is None, "nested packet batch")
        self.batch = bytearray()
        try:
            yield
            self.sock.sendall(self.batch)
        finally:
            self.batch = None

    def emit(self, data):
        if self.batch is None:
            self.sock.sendall(data)
        else:
            self.batch.extend(data)

    def publish(self, topic, body, mid=0):
        raw = topic.encode()
        data = struct.pack(">H", len(raw)) + raw + (struct.pack(">H", mid) if mid else b"") + body
        self.emit(bytes([50 if mid else 48]) + remaining(len(data)) + data)

    def input(self, body, properties, name="input1", mid=7):
        require(INPUTS in self.subscriptions, "input subscription missing")
        topic = PREFIX + "inputs/" + name + "/" + urlencode(properties, quote_via=quote)
        self.publish(topic, body, mid)

    def ack(self, mid):
        require(mid != 0, "expected a QoS 1 publish")
        self.emit(b"\x40\x02" + struct.pack(">H", mid))
        self.stats["pubacks_from_peer"].append(mid)

    def receive(self):
        op, data = self.packet()
        if op == 130:
            self.subscribe(data)
        elif op == 64:
            require(len(data) == 2, "malformed PUBACK")
            self.acks.append(int.from_bytes(data, "big"))
        elif op == 192:
            self.sock.sendall(b"\xd0\x00")
        elif op in (48, 50, 58):
            topic, rest = take(data)
            mid = 0
            if op != 48:
                require(len(rest) >= 2, "missing packet ID")
                mid, rest = int.from_bytes(rest[:2], "big"), rest[2:]
                require(mid > 0, "invalid packet ID")
            self.stats["publications"].append({"id": mid, "bytes": len(rest), "dup": op == 58})
            return topic.decode(), rest, mid
        elif op == 224:
            raise EOFError("client disconnected")
        else:
            raise ValueError(f"unexpected MQTT control packet {op}")
        return None

    def ready(self):
        self.connack()
        while INPUTS not in self.subscriptions:
            require(self.receive() is None, "publish before subscription")

    def publication(self):
        while True:
            received = self.receive()
            if received is not None:
                return received
