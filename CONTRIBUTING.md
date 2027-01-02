# Contributing

Check [help and reporting routes](SECURITY.md#get-help) and the
[supported versions](SECURITY.md#supported-versions). For a change, start
with one [issue](https://github.com/ryanceicher/azure-iot-sdk-blood/issues/new/choose).
Explain the problem, boundaries and observable result. For a suspected vulnerability
use [private reporting](SECURITY.md#report-privately). Follow our
[code of conduct](CODE_OF_CONDUCT.md).

## Trusted setup

For native SDK development on Windows AMD64, follow the
[PowerShell setup and verification steps](docs/windows.md). The repository
hooks, release tooling and full `make check` workflow below run on Linux.

Use Linux AMD64, Git 2.42 or newer, GNU Make and CPython 3.11–3.14 with venv
and pip. Install Clang with matching LLD, a C and C++ build toolchain, GNU
binutils, CMake, OpenSSL, libcurl and UUID development headers. The offline
release tests require OpenSSH with `ssh-keygen -Y` signing and verification.
Use libcurl 7.77 or newer with OpenSSL, Unix sockets and asynchronous DNS.
On Ubuntu 24.04 the native build and offline checks use
`clang-18 lld-18 build-essential binutils cmake openssl openssh-client libssl-dev libcurl4-openssl-dev uuid-dev`.
Install `libclang-rt-18-dev` as well for the [sanitizer checks](docs/lifetime.md).
Work from an up-to-date remote default branch. Choose a short topic
name and a new directory for each change.

```sh
git fetch origin main
git worktree add --no-track -b docs/setup-example ../blood-iot-setup origin/main
cd ../blood-iot-setup
make setup-worktree
make check
```

Review the source before running setup. It downloads hash-pinned developer
tools into `.venv/tools` and builds the pinned [native dependency](docs/architecture.md#native-boundary)
under `dist/native/`. See the [Blood toolchain guide](docs/toolchain.md) for Clang and LLD requirements.
Ordinary checks run offline and need a free loopback port 8883. Hooks are shared by all
worktrees of this clone and execute code from the active checkout. Use a separate
disposable clone for untrusted work. Provision each trusted worktree before committing.

The installer preserves custom hooks and `core.hooksPath`. If it refuses to install,
integrate the [hook entry points](tools/hooks.py) with your existing setup.
Pre-commit and pre-merge-commit check the proposed commit. Pre-push checks the
destination and outgoing commits, including earlier states removed from the tip.
A fast-forward creates no merge commit. GitHub protection is the final control
on `main`. Never bypass a hook or push directly to `main`.

## T3 Code worktrees

The tracked [project settings](t3.json) default new threads to linked worktrees.
Review the configuration and trust the clone and its origin before enabling
project scripts. **Setup Worktree** runs synchronously for a clean topic branch
at the local `origin/main` revision. It calls `make setup-worktree`, which installs
the pinned tools, verifies Blood, copies the official skill, builds the native
SDK and adapter, installs the shared hooks and runs the doctor. Initial setup
requires network access. On an existing worktree run `make setup-native`
once before the first SDK check.

T3 loads the [setup check](tools/worktree_setup.py) from the exact
`refs/remotes/origin/main` commit. It requires a topic branch at that commit,
a clean index and matching file contents on disk. Extra files, including
ignored files, and index flags that can hide changes stop automatic setup.
This includes sparse checkouts and worktrees with assume-unchanged files.

If setup stops, inspect the revision and local files before running
`make setup-worktree` manually. For untrusted changes, use a separate disposable
clone without automatic setup. This check assumes you trust the clone, its
remote and the tracked project configuration.

**Doctor** verifies the compiler and skill. **Check** runs the full local gate.
These scripts also work as `make doctor` and `make check` without T3 Code.

## Check a change

- Work on repository tooling under [tools](tools/repo.py) and exercise it with
  disposable repositories under [tests](tests/test_repo.py). Link new guides
  from the [documentation index](docs/README.md).
- Stage the intended files. Run `make repo-check` for a quick check of the
  index, then `make check` for the full suite. Review `git diff --cached`.
  Put generated output in `dist/`. Keep credentials outside the checkout.
- Use [the verification procedure](.agents/skills/verify-azure-iot-sdk-blood/SKILL.md)
  for individual SDK cases. The full check exercises the real backend timeout
  and takes several minutes. Keep Azure credentials out of local tests.
- Compare the same scenario on the base and the candidate, including a
  deliberate failure for a new rule. Use synthetic data and a disposable remote.
  Record what happened and how you restored the passing state.

## Pull requests

Use the [template](.github/pull_request_template.md). Put `Closes #123` on its
own line, replacing 123 with the local issue number. Describe the scope and
separate the observed before and after results. Include copyable commands.
Keep the headings and review lines visible. Omit private data and command output
containing credentials.

For a nontrivial change, ask a fresh reviewer to inspect the exact diff and
replay the proof. Record who reviewed it, the full commit ID from
`git rev-parse HEAD`, findings, fixes and any recheck. Update the record after
a new push. Keep the record in the PR description so it can identify the final
commit. A trivial change may explain why no separate review was needed on the
`Reviewed by` line. Any tracking issue exception needs explicit maintainer
permission. Only the maintainer can submit or edit a waiver on their own PR. Use the standalone line
`Issue exception approved by @ryanceicher —` followed by a specific reason.
See [maintainer guidance](MAINTAINERS.md).

Save a draft outside the worktree and check it offline with
`.venv/tools/bin/python -I tools/pr_gate.py --head "$(git rev-parse HEAD)" < ../pr-body.md`.
The parser checks structure. The [PR evidence workflow](.github/workflows/pr-evidence.yml)
uses the base branch parser and verifies the linked issue on GitHub. A PR
number or transferred issue will fail. After editing the description, wait for
the new check. Rerunning an older event uses the old description. Reviewers
judge the evidence and the change.

Wait for required checks on the current head, resolve conversations, and
merge through GitHub. Every contribution is subject to the
[project license](LICENSE).
