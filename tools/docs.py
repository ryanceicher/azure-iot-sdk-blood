"""Check the staged contributor documentation, local links and GitHub forms."""

import posixpath
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit

import yaml
from pr_gate import SECTIONS, parse
from repo import git, staged_paths

REPORT = "https://github.com/ryanceicher/azure-iot-sdk-blood/security/advisories/new"
TEMPLATE = ".github/pull_request_template.md"
FORMS = {
    "bug": {"environment", "reproduction", "observed", "expected"},
    "feature": {"need", "scope", "proof"},
    "work-item": {"job", "scope", "exclusions", "proof"},
}


def staged(name):
    return git("cat-file", "blob", ":" + name).decode()


def markdown(text):
    """Extract inline links and ordinary Markdown heading anchors outside code."""
    clean = re.sub(r"<!--.*?-->|^```.*?^```[ \t]*$", "", text, flags=re.S | re.M)
    clean = re.sub(r"`[^`\n]*`", "", clean)
    links = re.findall(r"\]\(([^)\s]+)\)", clean)
    headings = re.findall(r"^#{1,6}\s+(.+)$", clean, flags=re.M)
    anchors = {re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in headings}
    return links, anchors


def check_links(pages, paths):
    parts = {name: markdown(body) for name, body in pages.items()}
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
    index = "docs/README.md"
    guides = {path for path in pages if path.startswith("docs/")} - {index}
    for guide in guides:
        if posixpath.relpath(guide, "docs") not in parts[index][0]:
            raise ValueError(f"Link {guide!a} from {index}")


def check_forms():
    config = yaml.safe_load(staged(".github/ISSUE_TEMPLATE/config.yml"))
    if config["blank_issues_enabled"] is not False or not any(
        link["url"] == REPORT for link in config["contact_links"]
    ):
        raise ValueError("Restore the private reporting link and issue form chooser")
    for name, expected in FORMS.items():
        form = yaml.safe_load(staged(f".github/ISSUE_TEMPLATE/{name}.yml"))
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
    if re.findall(r"^## (.*)$", body, flags=re.M) != list(SECTIONS):
        raise ValueError("Align the PR template sections with the evidence parser")
    if not all(
        label in body for label in ("Closes #", "Reviewed by ", "Reviewed head ", "Outcome ")
    ):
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
    if REPORT not in pages["SECURITY.md"]:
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
