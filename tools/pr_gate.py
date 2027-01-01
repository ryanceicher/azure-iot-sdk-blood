"""Check visible PR evidence from stdin. Never execute or print contributor text."""

import argparse
import json
import re
import sys
from pathlib import Path

SECTIONS = ("Scope", "Before", "After", "Commands", "Independent review")
ISSUE = re.compile(r"Closes #([1-9][0-9]{0,9})", re.I)
MAINTAINER = "ryanceicher"
EXCEPTION = f"Issue exception approved by @{MAINTAINER} — "
PLACEHOLDER = re.compile(
    r"(?:n/?a|none|todo|tbd|pending|placeholder|fill (?:this )?in|looks (?:fine|good)|"
    r"lgtm|all good|(?:all )?(?:tests?|checks?) pass(?:ed)?|verified|done|no issue|"
    r"reviewer|name|reason|before|after|commands?)",
    re.I,
)


def visible_lines(body):
    fence = ""
    for raw in re.sub(r"<!--.*?(?:-->|$)", "", body, flags=re.S).splitlines():
        line = raw.strip()
        if fence:
            if len(line) >= len(fence) and not line.strip(fence[0]):
                fence = ""
            else:
                yield line, True
            continue
        if marker := re.match(r"^`{3,}|^~{3,}", line):
            fence = marker[0]
            continue
        if not line or line.startswith(">") or raw.expandtabs(4).startswith("    "):
            continue
        line = re.sub(r"~~.*?~~", "", line).strip()
        if re.search(r"</?[a-zA-Z][^>]*>", re.sub(r"`[^`]*`", "", line)):
            raise ValueError("Use visible Markdown without raw HTML for PR evidence")
        yield line, False


def meaningful(text, minimum=3):
    text = text.strip(" \t-*[]_`.:…!")
    return not PLACEHOLDER.fullmatch(text) and len(re.findall(r"\w+", text)) >= minimum


def parse(body, head):
    """Return the local issue number, or None for a documented maintainer exception."""
    if not re.fullmatch(r"[a-f0-9]{40}", head):
        raise ValueError("Supply the full PR head commit ID")
    links = []
    sections = {}
    current = None
    for line, code in visible_lines(body):
        if not code:
            if match := ISSUE.fullmatch(line):
                links.append(int(match[1]))
                continue
            if line.startswith(EXCEPTION) and meaningful(line.removeprefix(EXCEPTION)):
                links.append(None)
                continue
            if re.match(r"^#{1,6}\s", line):
                current = line[3:] if line.startswith("## ") else None
                if current in SECTIONS:
                    if current in sections:
                        raise ValueError(f"Use only one ## {current} section")
                    sections[current] = []
                continue
        if current in SECTIONS and (not code or current == "Commands"):
            sections[current].append(line)
    if len(links) != 1:
        raise ValueError("Link one local issue on its own line with Closes #123")
    for name in SECTIONS[:3]:
        if not any(meaningful(line) for line in sections.get(name, [])):
            raise ValueError(f"Describe the concrete result or change under ## {name}")
    if sections["Before"] == sections["After"]:
        raise ValueError("Give distinct Before and After observations")
    if not any(
        meaningful(line, 2) and not line.startswith("#") for line in sections.get("Commands", [])
    ):
        raise ValueError("Provide a reproducible command under ## Commands")
    review = sections.get("Independent review", [])
    for prefix, minimum in (("Reviewed by ", 1), ("Outcome ", 3)):
        values = [line.removeprefix(prefix) for line in review if line.startswith(prefix)]
        if len(values) != 1 or not meaningful(values[0], minimum):
            raise ValueError(f"Complete the {prefix.strip()} line under ## Independent review")
    heads = [
        line.removeprefix("Reviewed head ").strip("`")
        for line in review
        if line.startswith("Reviewed head ")
    ]
    if heads != [head]:
        raise ValueError("Record the exact current commit on the Reviewed head line")
    return links[0]


def parse_event(event):
    pr = event["pull_request"]
    issue = parse(pr["body"] or "", pr["head"]["sha"])
    if issue is None and pr["user"]["login"] != MAINTAINER:
        raise ValueError("Only the maintainer can record a tracking issue exception")
    return issue


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--head", help="check Markdown on stdin for this exact commit")
    source.add_argument("--event", type=Path, help="read a GitHub pull_request event as data")
    args = parser.parse_args()
    try:
        if args.event:
            issue = parse_event(json.loads(args.event.read_bytes()))
            # Only a validated number or a fixed marker crosses the CI shell boundary.
            print(issue if issue is not None else "exempt")
        else:
            parse(sys.stdin.read(), args.head)
            print("Checked visible evidence for the current head.")
    except (OSError, TypeError, KeyError, json.JSONDecodeError, UnicodeError):
        sys.exit("Invalid PR event data")
    except ValueError as exc:
        sys.exit(f"PR evidence incomplete — {exc}")
