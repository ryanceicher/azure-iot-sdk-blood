"""Check the staged contributor documentation, local links and GitHub forms."""

import posixpath
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit

import yaml
from pr_gate import MARKDOWN, SECTIONS, parse, visible_lines
from repo import git, staged_paths

REPORT = "https://github.com/ryanceicher/azure-iot-sdk-blood/security/advisories/new"
TEMPLATE = ".github/pull_request_template.md"
FORMS = {
    "question": {"environment", "question"},
    "bug": {"environment", "reproduction", "observed", "expected"},
    "feature": {"need", "scope", "proof"},
    "work-item": {"job", "scope", "exclusions", "proof"},
}


def staged(name):
    return git("cat-file", "blob", ":" + name).decode()


def markdown(text):
    tokens = MARKDOWN.parse(text)
    links, anchors = [], set()
    for i, token in enumerate(tokens):
        if token.type != "inline":
            continue
        for part in token.children:
            if part.type == "link_open":
                links.append(part.attrGet("href"))
            elif part.type == "image":
                links.append(part.attrGet("src"))
        if tokens[i - 1].type == "heading_open":
            title = "".join(
                part.content for part in token.children if part.type in ("text", "code_inline")
            )
            base = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
            anchor, n = base, 0
            while anchor in anchors:
                n += 1
                anchor = f"{base}-{n}"
            anchors.add(anchor)
    return links, anchors


def check_links(pages, paths):
    parts = {name: markdown(body) for name, body in pages.items()}
    index = "docs/README.md"
    unlinked = {path for path in pages if path.startswith("docs/")} - {index}
    for name, (links, _) in parts.items():
        for link in links:
            url = urlsplit(link)
            if url.scheme in ("https", "http", "mailto"):
                continue
            if url.scheme or url.netloc or url.path.startswith("/"):
                raise ValueError(f"{name} needs repository-relative links")
            target = (
                posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(url.path)))
                if url.path
                else name
            )
            if target not in paths:
                raise ValueError(f"{name} links to a missing file {target!a}")
            if url.fragment and target in parts and unquote(url.fragment) not in parts[target][1]:
                raise ValueError(f"{name} links to a missing heading in {target!a}")
            if name == index:
                unlinked.discard(target)
    if unlinked:
        raise ValueError(f"Link {min(unlinked)!a} from {index}")


def has_report_link(text):
    return any(
        part.type == "link_open" and part.attrGet("href") == REPORT
        for token in MARKDOWN.parse(text)
        for part in token.children or ()
    )


def check_forms():
    config = yaml.safe_load(staged(".github/ISSUE_TEMPLATE/config.yml"))
    if config["blank_issues_enabled"] is not False or not any(
        link["url"] == REPORT for link in config["contact_links"]
    ):
        raise ValueError("Restore the private reporting link and issue form chooser")
    for name, expected in FORMS.items():
        form = yaml.safe_load(staged(f".github/ISSUE_TEMPLATE/{name}.yml"))
        if not any(
            item["type"] == "markdown" and has_report_link(item["attributes"]["value"])
            for item in form["body"]
        ):
            raise ValueError(f"Restore the private reporting link in {name}.yml")
        ids = []
        for item in form["body"]:
            if item["type"] == "markdown":
                continue
            if item["type"] not in ("input", "textarea") or not item["attributes"]["label"]:
                raise ValueError(f"Check the input labels and field types in {name}.yml")
            if item["validations"]["required"] is True:
                ids.append(item["id"])
        if (
            not form["name"]
            or not form["description"]
            or set(ids) != expected
            or len(ids) != len(expected)
        ):
            raise ValueError(f"Restore the required fields in {name}.yml")


def check_template(body):
    visible = list(visible_lines(body))
    if [line for kind, line in visible if kind == "heading"] != list(SECTIONS):
        raise ValueError("Align the PR template sections with the evidence parser")
    lines = {line for kind, line in visible if kind in ("plain", "formatted")}
    if "Closes #" not in body or not {"Reviewed by", "Reviewed head", "Outcome"} <= lines:
        raise ValueError("Restore issue and review instructions in the PR template")
    try:
        parse(body, "0" * 40)
    except ValueError:
        return
    raise ValueError("An unfilled PR template must fail verification")


def main():
    paths = {p.decode() for p in staged_paths()}
    pages = {name: staged(name) for name in paths if name.endswith(".md")}
    for name in (
        "README.md",
        "AGENTS.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "CODE_OF_CONDUCT.md",
        "MAINTAINERS.md",
        TEMPLATE,
        "docs/README.md",
    ):
        if not pages.get(name, "").strip():
            raise ValueError(f"Restore {name} and stage it")
    check_links(pages, paths)
    if not has_report_link(pages["SECURITY.md"]):
        raise ValueError("Restore the private reporting link in SECURITY.md")
    check_forms()
    check_template(pages[TEMPLATE])
    print(f"Checked {len(pages)} Markdown files, {len(FORMS)} issue forms and the PR template.")


if __name__ == "__main__":
    try:
        main()
    except (yaml.YAMLError, TypeError, KeyError, subprocess.CalledProcessError):
        sys.exit("Check staged GitHub issue form syntax, required fields and configuration")
    except ValueError as exc:
        sys.exit(f"Documentation check failed — {exc}")
