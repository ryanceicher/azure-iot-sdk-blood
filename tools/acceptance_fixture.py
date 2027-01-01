"""Private test doubles for upstream twins, device scope and local Edge services.

Run only inside the disposable peer. Nothing here talks to an engine or Azure.
"""

import base64
import hmac
import json
import os
import socketserver
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote

from edge_peer import GET, REPORT, TWIN_RES, Peer, require, take

FIXTURE = Path("/fixture")
CONTROL = Path("/control")
VERSION = "1.6.8"
DEVICES = ("board", "leaf")
MODULES = ("$edgeAgent", "$edgeHub", "probe", "relay", "caller", "source", "filter", "sink")
AGENT, HUB = "edgeAgent", "edgeHub"
SCOPE = "ms-azure-iot-edge://fixture.test/devices/board-000"
LOOKUP = "/devices/board/modules/$edgeHub/devicesAndModulesInTargetDeviceScope"


def keys():
    return json.loads((FIXTURE / "keys").read_bytes())


def scope():
    result = {"devices": [], "modules": [], "continuationLink": None}
    for name, key in keys().items():
        auth = {"type": "sas", "symmetricKey": {"primaryKey": key, "secondaryKey": key}}
        item = dict(deviceId="board", generationId="1", authentication=auth)
        if "/" in name:
            item["moduleId"] = name.split("/")[1]
            result["modules"].append(item)
        else:
            item.update(deviceId=name, status="enabled", capabilities={"iotEdge": name == "board"})
            if name == "board":
                item["deviceScope"] = SCOPE
            else:
                item["parentScopes"] = [SCOPE]
            result["devices"].append(item)
    return result


def image(role):
    return f"mcr.microsoft.com/azureiotedge-{role[4:].lower()}:{VERSION}"


def deployment():
    system = {
        role: dict(type="docker", settings=dict(image=image(role), createOptions=""))
        for role in (AGENT, HUB)
    }
    system[HUB].update(status="running", restartPolicy="always")
    return {
        "$version": 1,
        "schemaVersion": "1.0",
        "runtime": dict(type="docker", settings=dict(minDockerVersion="v1.25", loggingOptions="")),
        "systemModules": system,
        "modules": {},
    }


def allowed(request):
    # Only the fixed Hub can trigger a marker. Never apply submitted env, mounts or options.
    return (
        request.get("name") == HUB
        and request.get("type") == "docker"
        and request.get("config", {}).get("settings", {}).get("image") == image(HUB)
        and all(
            item["key"].lower()
            in {
                "iotedge_workloaduri",
                "iotedge_authscheme",
                "iotedge_modulegenerationid",
                "iotedge_iothubhostname",
                "edgedevicehostname",
                "iotedge_deviceid",
                "iotedge_moduleid",
                "runtimeloglevel",
                "upstreamprotocol",
                "iotedge_apiversion",
            }
            for item in request["config"].get("env", [])
        )
    )


def inventory():
    roles = (AGENT, HUB) if (CONTROL / "started").exists() else (AGENT,)
    return {
        "modules": [
            dict(
                id=role,
                name=role,
                type="docker",
                config=dict(
                    settings=dict(image=image(role), createOptions={}, imageHash=""), env=[]
                ),
                status=dict(runtimeStatus=dict(status="running")),
            )
            for role in roles
        ],
        "identities": [
            dict(moduleId="$" + role, managedBy="iotEdge", generationId="1", authType="Sas")
            for role in (AGENT, HUB)
        ],
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, value, code=200):
        body = b"" if code == 204 else json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @property
    def route(self):
        return unquote(self.path.partition("?")[0]).rstrip("/")

    def body(self):
        length = int(self.headers.get("Content-Length", "0"))
        require(0 <= length < 65536, "invalid request size")
        return self.rfile.read(length)


class Scope(Handler):
    def do_POST(self):
        self.body()
        if self.route == LOOKUP:
            self.reply(scope())
        else:
            self.reply({}, 403)


class Workload(Handler):
    @property
    def agent(self):
        return self.server.module == "$edgeAgent"

    def do_PUT(self):
        if self.agent and self.route == "/identities/$edgeHub":
            self.reply(inventory()["identities"][1])
        else:
            self.reply({}, 403)

    def do_GET(self):
        if self.route == "/trust-bundle":
            self.reply({"certificate": (FIXTURE / "ca.pem").read_text()})
        elif self.agent and self.route == "/systeminfo":
            self.reply(
                dict(
                    osType="linux",
                    architecture="amd64",
                    version=VERSION,
                    kernel_version="test",
                    operating_system="linux",
                    cpus=2,
                    virtualized="yes",
                    provisioning=dict(type="manual", dynamicReprovisioning=False),
                )
            )
        elif self.agent and self.route in ("/modules", "/identities"):
            self.reply(inventory())
        else:
            self.reply({}, 403)

    def do_POST(self):
        module = self.server.module
        prefix = f"/modules/{module}/genid/1/"
        body = self.body()
        if self.route == prefix + "sign":
            request = json.loads(body)
            raw = base64.b64decode(request["data"], validate=True)
            resource, expiry = raw.decode().split("\n")
            require(request["algo"] == "HMACSHA256" and request["keyId"] == "primary", "bad signer")
            require(
                unquote(unquote(resource)) == "cloud.test/devices/board/modules/" + module,
                "wrong resource",
            )
            require(time.time() < int(expiry) <= time.time() + 86400, "bad expiry")
            key = base64.b64decode(keys()["board/" + module])
            self.reply({"digest": base64.b64encode(hmac.digest(key, raw, "sha256")).decode()})
        elif not self.agent:
            self.reply({}, 403)
        elif self.route == prefix + "encrypt":
            # Opaque placeholder for an unused backup in an ephemeral agent.
            self.reply({"ciphertext": base64.b64encode(os.urandom(32)).decode()})
        elif self.route in ("/modules/edgeHub/prepareupdate", "/modules"):
            request = json.loads(body)
            if not allowed(request):
                self.reply({}, 403)
            elif self.route != "/modules":
                (CONTROL / "prepared").touch()
                self.reply({}, 204)
            elif (CONTROL / "prepared").exists():
                (CONTROL / "created").touch()
                self.reply(
                    dict(id=HUB, status=dict(runtimeStatus=dict(status="stopped")), **request), 201
                )
            else:
                self.reply({}, 409)
        elif self.route == "/modules/edgeHub/start" and (CONTROL / "created").exists():
            (CONTROL / "start").touch()
            for _ in range(300):
                if (CONTROL / "started").exists():
                    self.reply({}, 204)
                    return
                time.sleep(0.1)
            self.reply({}, 504)
        else:
            self.reply({}, 403)


def twin(client, topic, body):
    agent = client == "board/$edgeAgent"
    require(agent or client == "board/relay", "unexpected twin")
    record = CONTROL / "reported"
    generation = 2 if (CONTROL / "restart").exists() else 1
    if topic.startswith(GET):
        desired = deployment() if agent else {"sample": 41 + generation, "$version": generation}
        reported = {"$version": 1}
        if not agent and record.exists():
            reported.update(json.loads(record.read_bytes()))
        return 200, json.dumps(dict(desired=desired, reported=reported)).encode()
    require(topic.startswith(REPORT), "unexpected twin operation")
    patch = json.loads(body)
    if agent:
        if (
            patch.get("lastDesiredStatus", {}).get("code") == 200
            and patch.get("lastDesiredVersion") == 1
        ):
            (CONTROL / "applied").touch()
    else:
        require(patch == {"observed": 41 + generation}, "wrong reported patch")
        temporary = CONTROL / "incoming"
        temporary.write_bytes(body)
        temporary.replace(record)
    return 204, b""


class Upstream(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            with self.server.tls.wrap_socket(self.request, server_side=True) as sock:
                peer = Peer(sock)
                opcode, data = peer.packet()
                require(opcode == 16, "expected connect")
                client, _ = take(data[10:])
                require(client.decode() in keys(), "unexpected client")
                peer.connack()
                while True:
                    name, body, mid = peer.publication()
                    if mid:
                        peer.ack(mid)
                    if name.startswith("$iothub/twin/"):
                        rid = parse_qs(name.partition("?")[2])["$rid"][0]
                        status, response = twin(client.decode(), name, body)
                        peer.publish(f"{TWIN_RES}{status}/?$rid={rid}", response)
        except (EOFError, OSError):
            pass


def start(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()


def main():
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(FIXTURE / "up.pem", FIXTURE / "up.key")
    identity = ThreadingHTTPServer(("0.0.0.0", 443), Scope)
    identity.socket = tls.wrap_socket(identity.socket, server_side=True)
    start(identity)
    for module in ("$edgeAgent", "relay", "probe", "filter"):
        directory = CONTROL / module.lstrip("$")
        directory.mkdir()
        directory.chmod(0o755)
        path = directory / "work.sock"
        server = socketserver.ThreadingUnixStreamServer(str(path), Workload)
        server.module = module
        # Only this identity's directory is mounted in its container.
        path.chmod(0o666)
        start(server)
    with socketserver.ThreadingTCPServer(("0.0.0.0", 8883), Upstream) as broker:
        broker.tls = tls
        (CONTROL / "ready").touch()
        broker.serve_forever()


if __name__ == "__main__":
    main()
