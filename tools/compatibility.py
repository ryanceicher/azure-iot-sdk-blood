"""Validate the pinned ModuleClient inventory against this run's local observations."""

from pathlib import Path

DOCUMENT = Path(__file__).resolve().parents[1] / "docs/compatibility.md"
# Each public declaration, including conditional DisposeAsync on the net8.0 target.
INVENTORY = {
    "explicit": ("Create", (82, 95, 108, 122, 136, 151), None),
    "connection-string": ("CreateFromConnectionString", (163, 175, 187), None),
    "workload": (
        "CreateFromEnvironmentAsync",
        (198, 209, 220),
        {"environment", "forward", "hostname", "signer", "signer-recovery", "trust"},
    ),
    "diagnostics": ("DiagnosticSamplingPercentage", (239,), None),
    "operation-timeout": ("OperationTimeoutInMilliseconds", (251,), None),
    "product": ("ProductInfo", (260,), None),
    "retry": ("SetRetryPolicy", (275,), {"no-retry", "restart"}),
    "open": ("OpenAsync", (283, 291), {"forward", "refused", "stalled"}),
    "close": ("CloseAsync", (297, 305), {"lost-ack", "offline", "timeout"}),
    "complete": ("CompleteAsync", (313, 323, 331, 341), None),
    "abandon": ("AbandonAsync", (349, 359, 366, 376), None),
    "send": ("SendEventAsync", (400, 425), {"multiple", "offline", "timeout"}),
    "batch": ("SendEventBatchAsync", (434, 445), None),
    "method": (
        "SetMethodHandlerAsync",
        (458, 471),
        {"methods", "method-limits", "method-reconnect", "method-opt-out", "method-timeout"},
    ),
    "default-method": ("SetMethodDefaultHandlerAsync", (484, 497), {"methods"}),
    "status": ("SetConnectionStatusChangesHandler", (505,), {"refused", "restart"}),
    "dispose": ("Dispose", (514,), {"offline"}),
    "async-dispose": ("DisposeAsync", (548,), None),
    "desired": ("SetDesiredPropertyUpdateCallbackAsync", (581, 597), {"twins"}),
    "read": ("GetTwinAsync", (605, 614), {"on-demand", "twins"}),
    "report": ("UpdateReportedPropertiesAsync", (621, 631), {"offline", "on-demand", "twins"}),
    "output": ("SendEventAsync", (661, 688), {"forward", "lost-ack", "restart"}),
    "output-batch": ("SendEventBatchAsync", (703, 716), None),
    "input": ("SetInputMessageHandlerAsync", (729, 743), {"forward", "overflow"}),
    "fallback": ("SetMessageHandlerAsync", (758, 772), {"multiple"}),
    "device-method": (
        "InvokeMethodAsync",
        (783, 796),
        {
            "invoke",
            "invoke-failures",
            "invoke-trust",
            "invoke-hostname",
            "invoke-sign",
            "invoke-pem",
            "invoke-trust-json",
            "invoke-sign-json",
            "invoke-digest",
            "invoke-bundle",
            "invoke-paused",
            "invoke-close",
        },
    ),
    "module-method": ("InvokeMethodAsync", (809, 823), {"invoke"}),
}


LIMITED = {
    "retry",
    "input",
    "read",
    "method",
    "default-method",
    "desired",
    "fallback",
    "module-method",
    "device-method",
}


def validate(text, results):
    table = text.split("## Member inventory\n", 1)[-1].split("\n## ", 1)[0]
    rows = [line for line in table.splitlines() if line.startswith("|")]
    seen = set()
    for row in rows[2:]:
        fields = [field.strip() for field in row.split("|")[1:-1]]
        if len(fields) != 8 or not all(fields):
            raise ValueError("malformed compatibility row")
        key, member, lines, _, _, support, level, cases = fields
        if key not in INVENTORY or key in seen:
            raise ValueError(f"invalid or duplicate scenario {key}")
        seen.add(key)
        name, declarations, required = INVENTORY[key]
        if member != name or tuple(map(int, lines.split(","))) != declarations:
            raise ValueError(f"{key} has mismatched source declarations")
        expected = "deferred" if required is None else "limited" if key in LIMITED else "supported"
        if support != expected:
            raise ValueError(f"{key} must be classified as {expected}")
        if level == "unverified" and cases == "-" and required is None:
            continue
        if level != "simulated" or not required:
            raise ValueError(f"{key} has an unsupported evidence level or claim")
        if sorted(cases.split(", ")) != sorted(required):
            raise ValueError(f"{key} does not cite its required scenarios")
        for case in required:
            result = results.get(case, {})
            if result.get("status") != "passed" or result.get("evidence") != "simulated":
                raise ValueError(f"{key} needs a passing local result for {case}")
    if seen != INVENTORY.keys():
        raise ValueError("incomplete ModuleClient inventory")
    return len(seen)
