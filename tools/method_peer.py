"""Loopback HTTPS method endpoint. Verify the credential without recording it."""

import http.server
import json
import ssl
import threading
from contextlib import contextmanager
from urllib.parse import parse_qsl

from edge_peer import DIGEST, HOST, HUB, IDENTITY, PREFIX, certificate, require


def boundary_string(size):
    data = json.dumps("☀\n" + "x" * (size - 7), ensure_ascii=False).encode()
    require(len(data) == size, "wrong JSON byte length")
    return data


class Gateway(http.server.ThreadingHTTPServer):
    daemon_threads = False

    def get_request(self):
        conn, addr = super().get_request()
        self.attempts += 1
        conn.settimeout(4)
        # Capture the expected failure on this connection. The next request
        # can use a new trust bundle while the old handler is still exiting.
        reject = self.bad_tls
        sock = self.context.wrap_socket(conn, server_side=True)
        sock.expect_rejection = reject
        return sock, addr

    def handle_error(self, request, client_address):
        self.failed = True


class Handler(http.server.BaseHTTPRequestHandler):
    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
            # Some TLS stacks reject the certificate after the server handshake.
            if not self.connection.expect_rejection:
                raise

    def log_message(self, *args):
        pass

    def do_POST(self):
        server = self.server
        server.requests += 1
        server.tls_versions.add(self.connection.version())
        self.connection.settimeout(5)
        scheme, params = self.headers["Authorization"].split(" ", 1)
        fields = dict(parse_qsl(params, strict_parsing=True))
        require(scheme == "SharedAccessSignature" and fields["sig"] == DIGEST, "bad signature")
        require(fields["sr"] == HUB + "/" + PREFIX.rstrip("/"), "bad method scope")
        require((fields["sr"], fields["se"]) in server.signatures, "unknown signature")
        require(self.headers["x-ms-edge-moduleId"] == IDENTITY, "wrong calling identity")
        require(self.headers.get_content_type() == "application/json", "wrong content type")
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        name = request["methodName"]
        target = "device/modules/other" if name == "echo" else "leaf"
        require(self.path == f"/twins/{target}/methods?api-version=2020-09-30", "wrong path")
        require(name not in server.seen, "unexpected method retry")
        server.seen.add(name)
        response, connect = (30, 0) if name in ("slow", "probe") else (7, 2)
        require(request["responseTimeoutInSeconds"] == response, "wrong response timeout")
        require(request["connectTimeoutInSeconds"] == connect, "wrong connect timeout")
        if name in ("n" * 99, "n" * 100):
            body = boundary_string(131071 + len(name) - 99)
            require(request["payload"] == json.loads(body), "wrong boundary value")
            self.reply(200, b'{"status":200,"payload":' + body + b"}")
        elif name.startswith("envelope"):
            case = int(name.removeprefix("envelope"))
            if case == 4:
                require(
                    request["payload"] == json.loads(boundary_string(131072)), "wrong large request"
                )
                self.reply(413, b'{"error":"too large"}')
                return
            require(request["payload"] is None, "unexpected payload")
            data = b'{"status":200,"payload":null}'
            if case == 0:
                data = b'{"status":200,"payload":' + boundary_string(131073) + b"}"
            if 1 <= case <= 3:
                data = data.ljust(132094 + case)
            self.reply(200, data)
        elif name == "echo":
            expected = {"values": [None, "☀", 12345678901234567890]}
            require(request["payload"] == expected, "wrong payload")
            require(server.release.wait(6), "blocked the MQTT loop")
            self.reply(
                200,
                '{"status":200,"payload":{"values":[null, "☀", 12345678901234567890]}}'.encode(),
            )
        elif name == "probe":
            require(request["payload"] == {}, "wrong example payload")
            self.reply(200, b'{"status":200,"payload":null}')
            server.accepted.set()
        elif name == "read":
            require(request["payload"] == {}, "wrong device payload")
            self.reply(200, b'{"status":404,"payload":null}')
        elif name == "close":
            server.accepted.set()
            require(server.release.wait(6), "did not close an in-flight call")
        elif name == "slow":
            server.release.wait(4)
        elif name in ("beforeRotation", "afterRotation"):
            require(request["payload"] == {}, "wrong rotation probe")
            self.reply(200, b'{"status":200,"payload":null}')
        elif name == "invalid":
            self.reply(200, b'{"status":200}')
        elif name == "oversize":
            self.reply(200, b"x" * 140000)
        else:
            require(request["payload"] is None, "wrong null argument")
            codes = {
                "missing": 404,
                "unauthorized": 401,
                "gatewayTimeout": 504,
                "redirect": 307,
                "recovered": 403,
            }
            self.reply(codes[name], b'{"status":200,"payload":"not a method response"}')

    def reply(self, code, data):
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        if code == 307:
            self.send_header("Location", "/unexpected")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLEOFError):
            if len(data) < 140000:
                raise


@contextmanager
def gateway(lab, fault=None, *, port=0):
    with Gateway((HOST, port), Handler) as server:
        server.attempts = server.requests = 0
        server.bad_tls = fault in ("trust", "hostname")
        server.context = lab.tls
        if server.bad_tls:
            host = HOST if fault == "trust" else "127.0.0.2"
            server.context, server.pem = certificate(lab.folder, host)
        server.accepted = threading.Event()
        server.release = threading.Event()
        server.seen = set()
        server.tls_versions = set()
        server.failed = False
        server.signatures = lab.workload.signatures
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.release.set()
            server.shutdown()
            thread.join(timeout=4)
            server.server_close()
            lab.https = {
                "connection_attempts": server.attempts,
                "requests": server.requests,
                "tls": sorted(server.tls_versions),
            }
        require(not thread.is_alive() and not server.failed, "HTTPS fixture failed")
