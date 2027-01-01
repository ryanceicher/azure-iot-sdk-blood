"""Exercise a local draft with synthetic authorization. No publication or network client."""

import argparse
import contextlib
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

import inventory
import stage_bundle
import verify_bundle as bundle
from verify_bundle import digest, identity, read_asset, require

PRINCIPAL = "ryanceicher/azure-iot-sdk-blood"
NAMESPACE = "azure-iot-sdk-blood-release"
CHECKS = {"Repository", "Blood Linux AMD64"}


@dataclass(frozen=True)
class Snapshot:
    """Disposable stand-ins for the independent approval and current GitHub state."""

    approved: str
    main: str
    checks: dict
    approved_sums: str
    project: str = PRINCIPAL
    approver: str = "ryanceicher"
    tag_used: bool = False


def preflight(snapshot, revision, assets):
    require(snapshot.project == PRINCIPAL, "wrong repository")
    require(snapshot.approver == "ryanceicher", "missing authorization")
    require(snapshot.main == revision == snapshot.approved, "stale candidate")
    require(
        CHECKS <= snapshot.checks.keys()
        and all(result == (revision, "success") for result in snapshot.checks.values()),
        "missing, stale or failed check",
    )
    require(not snapshot.tag_used, "reserved or published tag")
    require(digest(assets["SHA256SUMS"]) == snapshot.approved_sums, "unapproved checksums")


def run(folder, args, data=b""):
    # No inherited agent socket, signing identities, proxy settings, tokens or Python path.
    return subprocess.run(
        args,
        cwd=folder,
        env={"HOME": str(folder), "PATH": os.defpath, "LC_ALL": "C"},
        capture_output=True,
        input=data,
        timeout=30,
    )


def sign(folder, key, sums):
    result = run(folder, ["ssh-keygen", "-Y", "sign", "-f", key, "-n", NAMESPACE], sums)
    require(result.returncode == 0 and result.stdout, "test signing failed")
    return result.stdout


def signer(folder):
    key = folder / "rehearsal-only"
    result = run(
        folder, ["ssh-keygen", "-q", "-t", "ed25519", "-C", "test-only", "-N", "", "-f", key]
    )
    require(result.returncode == 0, "temporary signer unavailable")
    public = key.with_suffix(".pub").read_text()
    allowed = folder / "allowed"
    allowed.write_text(f'{PRINCIPAL} namespaces="{NAMESPACE}" {public}')
    return key, allowed


def checksums(assets, tag, revision):
    names = (identity(tag, revision) + "-source.tar.gz", "manifest.json", "verify_bundle.py")
    return "".join(f"{digest(assets[name])}  {name}\n" for name in names).encode()


def upload(draft, assets, *, stop_after=None):
    # Resume only an exact subset in this same private, unpublished draft.
    existing = inventory.installed_files(draft)
    require(existing.items() <= assets.items(), "draft diverged")
    for index, (name, data) in enumerate(assets.items()):
        if index == stop_after:
            return
        if name not in existing:
            with (draft / name).open("xb") as out:
                out.write(data)
    inventory.verify(draft, assets)


def approvals(assets):
    return digest(assets["SHA256SUMS"]), digest(assets["SHA256SUMS.sig"])


def consumer(folder, allowed, tag, revision, approved, principal=PRINCIPAL):
    # Verify with a separately provisioned trust root and the consumer's expected identity.
    sums = read_asset(folder / "SHA256SUMS")
    signature = folder / "SHA256SUMS.sig"
    require(digest(read_asset(signature)) == approved[1], "signature file changed")
    result = run(
        folder,
        [
            "ssh-keygen",
            "-Y",
            "verify",
            "-f",
            allowed,
            "-I",
            principal,
            "-n",
            NAMESPACE,
            "-s",
            signature,
        ],
        sums,
    )
    require(result.returncode == 0, "signature rejected")
    require(digest(sums) == approved[0], "unapproved checksums")
    assets = inventory.installed_files(folder)
    require(sums == checksums(assets, tag, revision), "asset digest mismatch")
    manifest = json.loads(assets["manifest.json"])
    require(manifest["repository"] == bundle.REPOSITORY, "unexpected project")
    require(manifest["tag"] == tag and manifest["revision"] == revision, "unexpected source")
    result = run(
        folder,
        [sys.executable, "-I", "-B", "verify_bundle.py", "--tag", tag, "--revision", revision],
    )
    require(result.returncode == 0, "standalone verification failed")


def exercise(folder, unsigned, tag, revision):
    receipt = dict(
        mode="local-rehearsal",
        published=False,
        authorization="synthetic",
        checks="simulated",
        revision=revision,
        repository=bundle.REPOSITORY,
        tag=tag,
        reviewed_sums_sha256=digest(unsigned["SHA256SUMS"]),
        blocked=[],
    )

    def reject(reason, operation, *args):
        try:
            operation(*args)
        except ValueError as exc:
            require(str(exc) == reason, "unexpected rejection")
            receipt["blocked"].append(reason)
        else:
            raise ValueError("negative control was accepted")

    # An actual publication requires a separate maintainer decision and fresh remote checks.
    checks = dict.fromkeys(CHECKS, (revision, "success"))
    approval = Snapshot(revision, revision, checks, receipt["reviewed_sums_sha256"])
    other = ("a" if revision[0] != "a" else "b") + revision[1:]
    failed = {**checks, "Repository": (revision, "failure")}
    for reason, change in (
        ("missing authorization", dict(approver="")),
        ("stale candidate", dict(main=other)),
        ("missing, stale or failed check", dict(checks=failed)),
        ("reserved or published tag", dict(tag_used=True)),
        ("unapproved checksums", dict(approved_sums="")),
    ):
        reject(reason, preflight, replace(approval, **change), revision, unsigned)
    preflight(approval, revision, unsigned)
    key, allowed = signer(folder)
    assets = {**unsigned, "SHA256SUMS.sig": sign(folder, key, unsigned["SHA256SUMS"])}
    draft = folder / "private-draft"
    draft.mkdir()
    upload(draft, assets, stop_after=2)
    partial = inventory.installed_files(draft)
    require(len(partial) == 2, "interruption did not leave a partial draft")
    name = next(iter(partial))
    (draft / name).write_bytes(b"incomplete")
    reject("draft diverged", upload, draft, assets)
    # Restore only the synthetic fixture, then retry the actual interrupted state.
    (draft / name).write_bytes(partial[name])
    upload(draft, assets)
    upload(draft, assets)
    receipt["retry"] = dict(before=len(partial), after=len(assets), identical=True)

    downloaded = folder / "fresh-download"
    inventory.stage(downloaded, inventory.installed_files(draft))
    approved = approvals(assets)
    consumer(downloaded, allowed, tag, revision, approved)
    reject(
        "signature rejected",
        consumer,
        downloaded,
        allowed,
        tag,
        revision,
        approved,
        "elsewhere/project",
    )
    reject("unexpected source", consumer, downloaded, allowed, tag, other, approved)
    sidecar = downloaded / "SHA256SUMS.sig"
    sidecar.write_bytes(assets[sidecar.name] + b"\n")
    reject("signature file changed", consumer, downloaded, allowed, tag, revision, approved)
    sidecar.write_bytes(assets[sidecar.name])
    path = downloaded / "verify_bundle.py"
    path.write_bytes(b"changed")
    reject("asset digest mismatch", consumer, downloaded, allowed, tag, revision, approved)
    path.write_bytes(assets[path.name])
    # Exercise project and package-version checks even with valid test signatures.
    for field, value, reason in (
        ("repository", "https://example.invalid/other", "unexpected project"),
        ("version", "0.0.0", "standalone verification failed"),
    ):
        manifest = {**json.loads(assets["manifest.json"]), field: value}
        bad = {**unsigned, "manifest.json": bundle.encode(manifest)}
        bad["SHA256SUMS"] = checksums(bad, tag, revision)
        bad["SHA256SUMS.sig"] = sign(folder, key, bad["SHA256SUMS"])
        test = folder / field
        inventory.stage(test, bad)
        reject(reason, consumer, test, allowed, tag, revision, approvals(bad))

    preflight(approval, revision, assets)
    inventory.verify(draft, assets)
    consumer(downloaded, allowed, tag, revision, approved)
    receipt["verification"] = "independent directory and isolated offline verifier, test signer"
    # Tabletop defect after simulated publication. The used tag stays reserved.
    reject(
        "reserved or published tag", preflight, replace(approval, tag_used=True), revision, assets
    )
    inventory.verify(draft, assets)
    receipt["defect"] = "preserve bytes, warn affected users, require a new reviewed version"
    return receipt


def rehearse(candidate, tag, revision):
    identity(tag, revision)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        rebuilt = folder / "rebuilt"
        with contextlib.redirect_stdout(sys.stderr):
            stage_bundle.stage(rebuilt, tag, revision)
        unsigned = inventory.installed_files(rebuilt)
        inventory.verify(candidate, unsigned)
        receipt = exercise(folder, unsigned, tag, revision)
        inventory.verify(candidate, unsigned)
        require(inventory.checkout() == revision, "candidate changed during rehearsal")
        return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    try:
        print(
            json.dumps(rehearse(args.candidate, args.tag, args.revision), indent=2, sort_keys=True)
        )
    except (*bundle.ERRORS, subprocess.SubprocessError) as exc:
        sys.exit(f"Release rehearsal failed — {exc}")
