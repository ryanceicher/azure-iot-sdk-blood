# Maintainers

[@ryanceicher](https://github.com/ryanceicher) maintains this independent project.
Use [private reporting](SECURITY.md#report-privately) for security concerns.
For private code-of-conduct or administrative inquiries, email
[ryanceicher@gmail.com](mailto:ryanceicher@gmail.com).

## Merge review

Confirm the linked issue, the current reviewed head, the scope and the actual
before and after results. Verify the independent reviewer had fresh context and
that material findings were fixed and rechecked. Automation cannot determine
whether a review was independent. Reserve exceptions for genuinely trivial
changes and explicitly authorized departures from the issue workflow.

Review changes to enforcement, publishing, identity, trust and FFI safety
explicitly. Check that no credentials or private data enter the repository or
public evidence. Resolve conversations and require green checks on the current
up-to-date head before merging through GitHub.

While there is one eligible maintainer, branch protection requires a PR with
zero formal GitHub approvals. Revisit that count and stale approval dismissal
when a second eligible reviewer joins. Bind a new required check to the GitHub
Actions application only after it has reported on a real PR.
