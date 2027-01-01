"""Observe output PUBACK and sink receipt independently with the released Edge Hub."""

import json
import subprocess
import sys

from check_acceptance import Laboratory, execute, handling_interrupts, module_env, podman
from edge_peer import require
from routing_probe import CASES, account

PHASES = tuple(CASES)


class RoutingLab(Laboratory):
    def routes(self):
        routes = {
            "routes__ingress": 'FROM /messages/modules/source/outputs/out INTO BrokeredEndpoint("/modules/filter/inputs/input1")',
            "routes__plain": """FROM /messages/modules/filter WHERE kind = 'plain' INTO BrokeredEndpoint("/modules/sink/inputs/plain")""",
        }
        if self.report["phase"] != "missing_route":
            routes["routes__named"] = (
                'FROM /messages/modules/filter/outputs/output1 INTO BrokeredEndpoint("/modules/sink/inputs/named")'
            )
        return routes

    def probes(self):
        self.report["stage"] = "routing"
        self.start(
            "filter",
            "acceptance",
            [*self.mount("filter"), "--entrypoint", "/opt/module/exercise"],
            module_env("filter"),
            args=["routing"],
        )
        raw = podman(
            "exec",
            self.containers["upstream"],
            "python3",
            "-E",
            "-s",
            "-B",
            "tools/routing_probe.py",
            self.report["phase"],
            timeout=180,
        )
        self.report["result"] = account(self.report["phase"], json.loads(raw))


class StopSuite(Exception):
    """Subprocess selectors can consume InterruptedError while retrying a wait."""


def between_labs(*_):
    raise StopSuite


def main():
    report = {
        "status": "failed",
        "skipped": ["host edgelet", "Azure provisioning", "cloud ingestion"],
        "runs": [],
    }
    try:
        with handling_interrupts(between_labs):
            for phase in PHASES:
                run = {"phase": phase, "restored_empty_lab": False}
                report["runs"].append(run)
                execute(run, False, RoutingLab)
                for field in ("head", "images", "edgeHub", "edgeAgent"):
                    require(run[field] == report["runs"][0][field], "candidate changed")
        report["status"] = "passed"
        return 0
    except (StopSuite, InterruptedError):
        report["status"] = "interrupted"
        return 130
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return 1
    finally:
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    sys.exit(main())
