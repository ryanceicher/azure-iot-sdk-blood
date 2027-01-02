# Documentation

Start with the [first-run guide](quickstart.md) and
[v0.1.0 release notes](../CHANGELOG.md). The target is a Linux AMD64
module on IoT Edge 1.6 with Blood 0.0.30. Local tests use disposable peers.
A [separate Edge Hub 1.6.8 VM exercise](../README.md#try-the-local-module)
observed inbound and outbound methods. Cloud ingestion remains unverified.

- [Develop and test locally on Windows AMD64](windows.md)
- [Run the filter and use the client](client.md)
- [Install the package and matching native adapter](install.md)
- [Compare the C# reference and local evidence](compatibility.md)
- [Repeat native lifetime checks under sanitizers](lifetime.md)
- [Understand the backend and ownership decision](architecture.md)
- [Replay a local failure and recovery](../.agents/skills/verify-azure-iot-sdk-blood/SKILL.md)
- [Set up a trusted worktree](../CONTRIBUTING.md#trusted-setup)
- [Verify the Blood toolchain](toolchain.md)
- [Build and exercise a module image](container.md)
- [Run private Edge acceptance](acceptance.md)
- [Observe routing, acknowledgment and recovery](routing.md)
- [Check a change](../CONTRIBUTING.md#check-a-change)
- [Prepare a pull request](../CONTRIBUTING.md#pull-requests)
- [Review trust boundaries and safe diagnostics](trust.md)
- [Report a vulnerability privately](../SECURITY.md#report-privately)
- [Understand merge review](../MAINTAINERS.md#merge-review)
- [Inventory dependencies and stage notices](dependencies.md)
- [Stage and verify a source candidate](bundle.md)
- [Rehearse and authorize a release](release.md)
- [Read the project license](../LICENSE)
