"""Check actual example errors, local CI output and verifier records for synthetic markers."""

import json
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

import blood_toolchain as tool
import method_peer
import verify_edge as verifier
from edge_peer import DIGEST, require

ROOT = verifier.ROOT
MARK = "synthetic-private-7dc9"
FORBIDDEN = (
    MARK,
    DIGEST,
    quote(DIGEST, safe=""),
    "SharedAccessSignature",
    "-----BEGIN CERTIFICATE",
    "-----BEGIN PRIVATE KEY",
)


def clean(data):
    return not any(item.encode() in data for item in FORBIDDEN)


def environment(lab, app):
    for key, value, expected in (
        (
            "IOTEDGE_MODULEID",
            MARK + "/invalid",
            "InvalidEnvironment { variable: IOTEDGE_MODULEID }",
        ),
        ("EdgeHubConnectionString", MARK + "-credential", "AmbiguousCredentials"),
    ):
        with lab.run(app, env={**lab.env, key: value}) as child:
            verifier.finish(child, 1, f"Open failed: Error.{expected}\n".encode())
    require(not lab.workload.trust_requests, "invalid configuration reached workload")
    lab.workload.extra_fields["detail"] = MARK + "-trust"
    lab.workload.trust_status = 500
    with lab.run(app) as child:
        verifier.finish(child, 1, b"Open failed: Error.WorkloadUnavailable\n")
    require(lab.workload.trust_requests == 1, "missing workload failure")


def connection(lab, app):
    lab.workload.extra_fields["detail"] = MARK + "-identity"
    verifier.refused(lab, app)
    require(lab.workload.sign_requests == 1, "missing signed connection")


def invalid_method(lab, app):
    with lab.run(app, "device", "leaf", MARK + "/bad", json.dumps(MARK + "-argument")) as child:
        verifier.finish(child, 2, b"Invocation failed: Error.InvalidMethodName\n")
    require(not lab.workload.sign_requests, "invalid method reached signing")


def signing(lab, app):
    lab.workload.extra_fields["detail"] = MARK + "-signer"
    verifier.invoke_refused(lab, app, "sign")
    require(lab.workload.sign_requests >= 2, "missing signing failure")


def method(lab, app):
    marked = set()

    class Marked(method_peer.Handler):
        def reply(self, code, data):
            if code >= 300:
                marked.add(code)
                data = json.dumps({"detail": MARK + "-gateway"}).encode()
            super().reply(code, data)

    with patch.object(method_peer, "Handler", Marked):
        verifier.invoke_failures(lab, app)
    require(marked == {401, 403, 404, 307, 504}, "missing marked gateway failure")


def fail_probe(lab, app):
    # Demonstrate that even an exception carrying untrusted peer text is safe.
    raise ValueError(MARK + "-exception")


CASES = {
    "config": (environment, "filter"),
    "connection": (connection, "exercise"),
    "invoke-argument": (invalid_method, "invoke"),
    "invoke-signing": (signing, "exercise"),
    "invoke-method": (method, "exercise"),
    "recovery": (verifier.route, "filter"),
}


def probe(directory):
    binaries = {
        name: tool.executable(ROOT / "dist" / name) for name in ("exercise", "filter", "invoke")
    }
    with patch.dict(verifier.SCENARIOS, {**CASES, "negative": (fail_probe, "filter")}):
        verifier.verify_cases(binaries, CASES, directory=directory)
        try:
            verifier.verify_cases(binaries, ["negative"], directory=directory)
        except RuntimeError as error:
            # An unsuppressed exception chain also reaches the CI console.
            require(clean("".join(traceback.format_exception(error)).encode()), "unsafe traceback")
            print(error, file=sys.stderr)
            return
    raise ValueError("expected a failure")


def main():
    # Capture the same streams CI would collect, including the fixture threads.
    # Never reflect the raw output of a failed check.
    with tempfile.TemporaryDirectory() as temp:
        result = subprocess.run(
            [sys.executable, "-E", "-s", "-B", "-W", "error", __file__, "--probe", temp],
            capture_output=True,
            cwd=ROOT,
            timeout=65,
        )
        reports = [path.read_bytes() for path in Path(temp).glob("*.json")]
        require(result.returncode == 0, "diagnostic exercise failed")
        require(
            all(clean(data) for data in [result.stdout, result.stderr, *reports]),
            "unexpected material in diagnostic output",
        )
        require(
            result.stderr.decode() == "Local case negative failed (ValueError)" + os.linesep,
            "unexpected CI error text",
        )
        require(len(reports) == 2, "missing diagnostic report")
        statuses = {
            case: row["status"]
            for data in reports
            for case, row in json.loads(data)["results"].items()
        }
        require(
            statuses == {**dict.fromkeys(CASES, "passed"), "negative": "failed"},
            "missing failure or recovery evidence",
        )
        require(
            all(not clean(b"prefix " + word.encode() + b" suffix") for word in FORBIDDEN),
            "marker control failed",
        )
    print("Checked six local scenarios, captured output and both success and failure records")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--probe":
        probe(Path(sys.argv[2]))
    else:
        try:
            main()
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            sys.exit("Diagnostic check failed. Inspect the case locally with synthetic data.")
