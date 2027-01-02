# Azure IoT SDK for Blood

## Working agreement

- Keep one problem per PR. For a supplied issue, run `gh issue view <number>`,
  reproduce against current `origin/main` in a disposable checkout and link
  `Closes #<number>`. For a new idea, give the four-line Job, Scope, Not yours
  and Done check brief before editing. Open an issue unless explicitly exempted.
- Work on a topic branch in a dedicated worktree. Follow the
  [trusted setup](CONTRIBUTING.md#trusted-setup) and never bypass hooks.
- Run `make check` and replay a real failure and recovery. Get a fresh independent
  reviewer for each nontrivial change. Recheck fixes and record the exact final
  head in the [PR template](.github/pull_request_template.md).
- Use the external `repo-guardrails` skill in `correct` mode on the second
  occurrence of a mistake and in read-only `help` mode for workflow questions.
- Use disposable local services and synthetic data. Obtain explicit approval
  before live Azure use or billing. Keep the SDK distinct from the Edge runtime.
  Separate planned capabilities from demonstrated behavior.

## Blood

Read the official Blood 0.0.30 skill before writing Blood. Look for a matching
`.agents/skills/blood/SKILL.md` or use
`~/.blood/toolchains/v0.0.30/share/skill/SKILL.md`. Run `blood guide`,
`blood guide list` and `blood --version`. Confirm the pin first. Consult focused
guides, `blood pkg search` and `blood map --sig` before adding helpers. Compile
examples and run compiler commands serially because the store is shared.
Linux AMD64 is the deployment target. For local Windows AMD64 development,
see the [PowerShell workflow](docs/windows.md). The packaged Windows skill
is under `share/blood/skill`.

## Guardrails

| Decision | Enforcement |
| --- | --- |
| Topic branches and protected destinations | [Git hooks](tools/hooks.py) and GitHub protection on `main` |
| Staged paths and text | [Index check](tools/repo.py) and [partial staging tests](tests/test_repo.py) |
| Secrets, generated files and staged policy isolation | [Publication check](tools/publication.py), [regressions](tests/test_publication.py) and [CI](.github/workflows/ci.yml) |
| Docs, issue forms and PR format | `make docs-check` and [offline evidence parser](tools/pr_gate.py) |
| Edge lab interruption and routing evidence | [Lab lifecycle](tools/check_acceptance.py) and [routing controls](tests/test_routing.py) |
| Current PR description, reviewed head and linked issue | [PR evidence workflow](.github/workflows/pr-evidence.yml) and [event tests](tests/test_pr_workflow.py) |
| Compiler, resources, skill and release smoke test | [Toolchain checks](tools/blood_toolchain.py) and `make blood-check` |
| Native Windows development, loopback-only peers and warnings as errors | [PowerShell checks](tools/windows.ps1), [native setup](tools/native.py) and [Windows CI](.github/workflows/ci.yml) |
| Module API, Git consumer and local delivery evidence | [SDK check](tools/check_sdk.py), [compatibility inventory](docs/compatibility.md) and [verification skill](.agents/skills/verify-azure-iot-sdk-blood/SKILL.md) |
| Worker results during polling and close | [Shared result handling](examples/worker/main.blood) and [batched shutdown checks](tools/verify_edge.py) |
| Automatic setup on fresh topic worktrees | [T3 configuration](t3.json), [base revision check](tools/worktree_setup.py) and [worktree tests](tests/test_worktrees.py) |
| Scope, credible proof and review independence | [Maintainer judgment](MAINTAINERS.md) |
