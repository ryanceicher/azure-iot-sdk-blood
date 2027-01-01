"""Run the real Edge Agent and Hub in a private rootless Podman laboratory."""

import argparse
import base64
import json
import os
import platform
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from acceptance_fixture import AGENT, DEVICES, HUB, MODULES, VERSION, image
from edge_peer import require

ROOT = Path(__file__).resolve().parents[1]
PINS = {
    AGENT: "sha256:47ad408a9b038eb84b6780c7a6b64fa811fe168e2c804cdc17f849834dc987f1",
    HUB: "sha256:00a2cf876fca8b401c3fe0b138c37844d0c46580052f72505ea419d174399bf6",
}
LABEL = "org.azure-iot-sdk-blood.acceptance"
REVISION = "org.opencontainers.image.revision"
UPSTREAM, GATEWAY = "10.143.238.2", "10.143.238.3"
SOCKET = "unix:///workload/work.sock"


def run(*args, timeout=60):
    return subprocess.run(
        args,
        cwd=ROOT,
        check=True,
        capture_output=True,
        timeout=timeout,
        start_new_session=True,
        text=True,
    ).stdout.strip()


def podman(*args, timeout=60):
    return run("podman", "--remote=false", *args, timeout=timeout)


def inspect(ref, *, digest=None, head=None):
    data = json.loads(podman("image", "inspect", ref))[0]
    require(data["Os"] == "linux" and data["Architecture"] == "amd64", "wrong platform")
    require(re.fullmatch("sha256:[a-f0-9]{64}", data["Digest"]), "missing digest")
    require(re.fullmatch("[a-f0-9]{64}", data["Id"]), "missing image ID")
    if digest:
        require(data["Digest"] == digest, "wrong runtime digest")
    if head:
        require(data["Config"]["Labels"][REVISION] == head, "wrong revision")
        require(data["Config"]["User"] == "10001:10001", "unexpected candidate user")
    return {"id": data["Id"], "digest": data["Digest"]}


def build_target(command, checkpoint):
    # Reap the build client on interruption, including SIGTERM sent only to this process.
    deadline = time.monotonic() + 2400
    with subprocess.Popen(
        command,
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as child:
        try:
            while child.poll() is None:
                checkpoint()
                if time.monotonic() >= deadline:
                    raise TimeoutError
                time.sleep(0.2)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        checkpoint()
        require(child.returncode == 0, "image build failed")


def build(root, head, checkpoint):
    # No caller-provided module tag, checkout bind mount or untracked context.
    source = root / "source"
    source.mkdir()
    archive = root / "source.tar"
    run("git", "archive", "-o", archive, head)
    run("tar", "-xf", archive, "-C", source)
    result = {}
    for target in ("peer", "module", "acceptance"):
        checkpoint()
        iid = root / target
        build_target(
            [
                "podman",
                "--remote=false",
                "build",
                "--force-rm",
                "--layers",
                "--target",
                target,
                "--label",
                f"{REVISION}={head}",
                "--iidfile",
                iid,
                source,
            ],
            checkpoint,
        )
        result[target] = inspect(iid.read_text().strip(), head=head)
    return result


def generate(root):
    fixture, hub = root / "fixture", root / "hub"
    fixture.mkdir()
    hub.mkdir()
    common = ["-new", "-nodes", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256"]
    run(
        "openssl",
        "req",
        *common,
        "-x509",
        "-days",
        "1",
        "-subj",
        "/CN=Fixture CA",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
        "-keyout",
        fixture / "ca.key",
        "-out",
        fixture / "ca.pem",
    )
    shutil.copy(fixture / "ca.pem", hub / "ca.pem")
    for prefix, host, directory in (("up", "cloud.test", fixture), ("hub", "gateway.test", hub)):
        key, cert = directory / (prefix + ".key"), directory / (prefix + ".pem")
        request, ext = fixture / "request", fixture / "extensions"
        run("openssl", "req", *common, "-subj", "/CN=" + host, "-keyout", key, "-out", request)
        ext.write_text(
            f"subjectAltName=DNS:{host}\nbasicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n"
        )
        run(
            "openssl",
            "x509",
            "-req",
            "-in",
            request,
            "-CA",
            fixture / "ca.pem",
            "-CAkey",
            fixture / "ca.key",
            "-CAcreateserial",
            "-out",
            cert,
            "-days",
            "1",
            "-extfile",
            ext,
        )
    (fixture / "ca.key").unlink()
    # Hub drops privileges during startup. Its mount contains its own credentials only.
    hub.chmod(0o755)
    for file in ("hub.key", "hub.pem", "ca.pem"):
        (hub / file).chmod(0o644)
    names = [*DEVICES, *("board/" + module for module in MODULES)]
    keys = {name: base64.b64encode(secrets.token_bytes(32)).decode() for name in names}
    (fixture / "keys").write_text(json.dumps(keys))
    return keys["board/$edgeHub"]


def module_env(module):
    settings = dict(
        IOTEDGE_IOTHUBHOSTNAME="cloud.test",
        IOTEDGE_DEVICEID="board",
        IOTEDGE_MODULEID=module,
        IOTEDGE_MODULEGENERATIONID="1",
        IOTEDGE_AUTHSCHEME="sasToken",
        IOTEDGE_WORKLOADURI=SOCKET,
        IOTEDGE_APIVERSION="2020-07-07",
    )

    if module != "$edgeAgent":
        settings["IOTEDGE_GATEWAYHOSTNAME"] = "gateway.test"
    return settings


def gateway_env(key):
    return dict(
        configSource="local",
        EDGEDEVICEHOSTNAME="gateway.test",
        EdgeHubDevServerCertificateFile="/fixture/hub.pem",
        EdgeHubDevServerPrivateKeyFile="/fixture/hub.key",
        EdgeHubDevTrustBundleFile="/fixture/ca.pem",
        SSL_CERT_FILE="/fixture/ca.pem",
        IotHubConnectionString="HostName=cloud.test;DeviceId=board;ModuleId=$edgeHub;SharedAccessKey="
        + key,
        AuthenticationMode="Scope",
        UpstreamProtocol="Mqtt",
        ClientCertAuthEnabled="false",
        usePersistentStorage="false",
        SendRuntimeQualityTelemetry="false",
        amqpSettings__enabled="false",
        OptimizeForPerformance="false",
    )


class Laboratory:
    def __init__(self, root, report):
        self.root = root
        self.report = report
        self.control = root / "control"
        self.control.mkdir()
        self.name = "blood-" + secrets.token_hex(16)
        self.label = LABEL + "=" + self.name
        self.containers = {}
        self.cancelled = False

    def cancel(self, *_):
        # Let the in-flight engine operation finish so its ID can be accounted for.
        self.cancelled = True

    def checkpoint(self):
        if self.cancelled:
            raise InterruptedError

    def wait(self, marker):
        deadline = time.monotonic() + 60
        while not (self.control / marker).exists():
            self.checkpoint()
            if time.monotonic() >= deadline:
                raise TimeoutError
            time.sleep(0.1)

    def owned(self, network=False):
        command = ("network", "ls", "--no-trunc") if network else ("ps", "-a", "--no-trunc")
        return podman(*command, "--filter", "label=" + self.label, "--format", "{{.ID}}").split()

    def cleanup(self):
        # Attempt every independent removal, even if another resource disappeared.
        self.report["restored_empty_lab"] = False
        for network, action in (
            (False, ("rm", "--force", "--time", "1")),
            (True, ("network", "rm")),
        ):
            try:
                resources = self.owned(network)
            except (OSError, subprocess.SubprocessError):
                continue
            for resource in resources:
                try:
                    podman(*action, resource)
                except (OSError, subprocess.SubprocessError):
                    continue
        containers, networks = self.owned(), self.owned(network=True)
        require(not containers and not networks, "incomplete cleanup")
        self.report["restored_empty_lab"] = True

    def restart_hub(self):
        cid = self.containers[HUB]
        inspect_started = ("inspect", "--format", "{{.State.StartedAt}}", cid)
        before = podman(*inspect_started)
        (self.control / "restart").touch()
        podman("restart", "--time", "1", cid)
        after = podman(*inspect_started)
        require(before and after and before != after, "gateway did not restart")
        self.report["hub_process_restarted"] = True

    def start(self, role, target, options, env=None, args=()):
        self.checkpoint()
        if env:
            settings = self.root / (role + ".env")
            settings.write_text("".join(f"{k}={v}\n" for k, v in env.items()))
            options = [*options, "--env-file", settings]
        self.containers[role] = podman(
            "run",
            "-d",
            "--pull=never",
            "--http-proxy=false",
            "--log-driver=none",
            "--label",
            self.label,
            "--name",
            self.name + "-" + role,
            "--network",
            self.name,
            "--add-host",
            "cloud.test:" + UPSTREAM,
            "--add-host",
            "gateway.test:" + GATEWAY,
            "--sysctl=net.ipv4.ip_unprivileged_port_start=0",
            *options,
            self.report["images"][target]["id"],
            *args,
        )
        self.checkpoint()

    def version(self, role):
        data = json.loads(podman("exec", self.containers[role], "cat", "/app/versionInfo.json"))
        require(
            data["version"] == VERSION
            and re.fullmatch("[0-9]+", data["build"])
            and re.fullmatch("[a-f0-9]{40}", data["commit"]),
            "unexpected runtime version",
        )
        self.report[role] = {k: data[k] for k in ("version", "build", "commit")}

    def mount(self, name):
        return ["-v", f"{self.control / name}:/workload:ro,z"]

    def routes(self):
        return {}

    def launch(self):
        key = generate(self.root)
        podman(
            "network",
            "create",
            "--label",
            self.label,
            "--internal",
            "--disable-dns",
            "--subnet",
            "10.143.238.0/24",
            self.name,
        )
        network = json.loads(podman("network", "inspect", self.name))[0]
        require(
            network["internal"]
            and not network["dns_enabled"]
            and network["labels"][LABEL] == self.name,
            "network isolation missing",
        )
        self.start(
            "upstream",
            "peer",
            [
                "--ip",
                UPSTREAM,
                "--user",
                "0",
                "-v",
                f"{self.root / 'fixture'}:/fixture:ro,z",
                "-v",
                f"{self.control}:/control:z",
                "--entrypoint",
                "python3",
            ],
            args=["-E", "-s", "-B", "tools/acceptance_fixture.py"],
        )
        self.wait("ready")
        self.report["stage"] = "agent"
        self.start(
            AGENT,
            AGENT,
            [*self.mount(AGENT), "-v", f"{self.root / 'hub/ca.pem'}:/fixture/ca.pem:ro,z"],
            dict(
                **module_env("$edgeAgent"),
                SSL_CERT_FILE="/fixture/ca.pem",
                IOTEDGE_MANAGEMENTURI=SOCKET,
                UpstreamProtocol="Mqtt",
                Metrics__Enabled="false",
                UsePersistentStorage="false",
                SendRuntimeQualityTelemetry="false",
                DisableDeviceAnalyticsMetadata="true",
            ),
        )
        self.wait("start")
        self.version(AGENT)
        self.report["stage"] = "gateway"
        self.start(
            HUB,
            HUB,
            ["--ip", GATEWAY, "-v", f"{self.root / 'hub'}:/fixture:ro,z"],
            {**gateway_env(key), **self.routes()},
        )
        self.version(HUB)
        (self.control / "started").touch()
        self.wait("applied")
        self.report["agent_plan"] = 200

    def probes(self):
        self.start(
            "probe",
            "module",
            [*self.mount("probe"), "--entrypoint", "/opt/module/methods"],
            module_env("probe"),
        )
        self.start("relay", "acceptance", self.mount("relay"), module_env("relay"))
        previous = 0
        for stage in ("initial", "after_restart"):
            self.report["stage"] = stage
            if previous:
                self.restart_hub()
            self.checkpoint()
            outcome = json.loads(
                podman(
                    "exec",
                    self.containers["upstream"],
                    "python3",
                    "-E",
                    "-s",
                    "-B",
                    "tools/acceptance_probe.py",
                    str(previous),
                    timeout=210,
                )
            )
            previous = validate(outcome, previous)
            self.report[stage] = outcome
            self.checkpoint()


def validate(outcome, previous):
    sessions = outcome["sessions"]
    require(type(sessions) is int and previous < sessions < 1000, "missing new connection")
    expected = dict(
        sessions=sessions,
        probe_ready=True,
        twin_readback=43 if previous else 42,
        module=200,
        application=404,
        device=207,
        unavailable_gateway=404,
        deadline=True,
        recovered_device=207,
    )
    require(
        json.dumps(outcome, sort_keys=True) == json.dumps(expected, sort_keys=True),
        "invalid probe evidence",
    )
    return sessions


@contextmanager
def handling_interrupts(handler):
    with ExitStack() as restore:
        for sig in (signal.SIGTERM, signal.SIGINT):
            restore.callback(signal.signal, sig, signal.signal(sig, handler))
        yield


def execute(report, interrupt, lab_type=Laboratory):
    report["stage"] = "preflight"
    require(platform.system() == "Linux" and platform.machine() == "x86_64", "wrong host")
    require(not run("git", "status", "--porcelain", "--untracked-files=all"), "dirty checkout")
    report["head"] = head = run("git", "rev-parse", "--verify", "HEAD")
    require(re.fullmatch("[a-f0-9]{40}", head), "bad revision")
    info = podman(
        "info",
        "--format",
        "{{.Host.Security.Rootless}} {{.Host.OS}}/{{.Host.Arch}} {{.Version.Version}}",
    )
    rootless, host, version = info.split()
    require(
        rootless == "true" and host == "linux/amd64" and re.fullmatch(r"[0-9.]+", version),
        "wrong engine",
    )
    report.update(host=host, podman=version)
    report["images"] = {
        role: inspect(image(role).split(":")[0] + "@" + digest, digest=digest)
        for role, digest in PINS.items()
    }
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        lab = lab_type(root, report)
        require(not lab.owned() and not lab.owned(network=True), "lab collision")
        with handling_interrupts(lab.cancel):
            try:
                report["stage"] = "build"
                report["images"].update(build(root, head, lab.checkpoint))
                lab.checkpoint()
                report["stage"] = "network"
                lab.launch()
                if interrupt:
                    os.kill(os.getpid(), signal.SIGTERM)
                lab.checkpoint()
                lab.probes()
            finally:
                lab.cleanup()
            lab.checkpoint()
            report["stage"] = "complete"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--interrupt", action="store_true", help="send SIGTERM after Agent plan completion"
    )
    args = parser.parse_args()
    report = dict(
        status="failed",
        restored_empty_lab=False,
        skipped=["host edgelet", "Azure provisioning", "cloud ingestion"],
    )
    try:
        execute(report, args.interrupt)
        report["status"] = "passed"
        return 0
    except InterruptedError:
        report["status"] = "interrupted"
        return 130
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return 1
    finally:
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    sys.exit(main())
