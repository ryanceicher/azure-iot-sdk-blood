"""Check visible PR evidence from stdin. Never execute or print contributor text."""

import argparse
import json
import re
import sys
from pathlib import Path

from markdown_it import MarkdownIt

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


MARKDOWN = MarkdownIt("commonmark").enable("strikethrough")


def validate_html(token):
    # A CommonMark HTML block can continue after the first comment closes.
    # Accept a single well-formed comment only, with no trailing raw markup.
    if token.type in {"html_block", "html_inline"} and not re.fullmatch(
        r"<!--(?!>|->)(?:(?!--).)*-->", token.content.strip(), re.S
    ):
        raise ValueError("Use visible Markdown and complete HTML comments without extra markup")


def visible_lines(body):
    """Read top-level sections and paragraphs, ignoring hidden reference definitions."""
    tokens = MARKDOWN.parse(body)
    for i, token in enumerate(tokens):
        validate_html(token)
        for child in token.children or ():
            validate_html(child)
        if token.level != 0:
            continue
        if token.type == "fence":
            for line in token.content.splitlines():
                yield "code", line.strip()
        if token.type == "heading_open":
            yield "heading", tokens[i + 1].content if token.tag == "h2" else ""
        if token.type != "paragraph_open":
            continue
        paragraph = tokens[i + 1]
        lines = [""]
        for part in paragraph.children:
            if part.type in ("s_open", "s_close"):
                raise ValueError("Remove struck-through evidence")
            if part.type in ("hardbreak", "softbreak"):
                lines.append("")
            elif part.type == "text":
                lines[-1] += part.content
            elif part.type == "code_inline":
                lines[-1] += f"`{part.content}`"
        source = paragraph.content.splitlines()
        raw = {line.strip() for line in source}
        indented = {line.strip() for line in source if line.expandtabs(4).startswith("    ")}
        for line in lines:
            text = line.strip()
            if text and text not in indented:
                yield "plain" if text in raw else "formatted", text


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
    for kind, line in visible_lines(body):
        if kind == "heading":
            current = line
            if current in SECTIONS:
                if current in sections:
                    raise ValueError(f"Use only one ## {current} section")
                sections[current] = []
            continue
        if kind == "plain":
            if match := ISSUE.fullmatch(line):
                links.append(int(match[1]))
                continue
            if line.startswith(EXCEPTION) and meaningful(line.removeprefix(EXCEPTION)):
                links.append(None)
                continue
        if current in SECTIONS and (kind != "code" or current == "Commands"):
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
    if issue is None and (
        pr["user"]["login"] != MAINTAINER or event["sender"]["login"] != MAINTAINER
    ):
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
