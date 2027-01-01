# Native adapter lifetime check

Use a trusted Linux AMD64 checkout with [the pinned tools](../CONTRIBUTING.md#trusted-setup),
a matching Clang compiler-rt package, procfs and a free loopback TCP port
8883. CI uses Ubuntu 24.04, Clang 18, LLD 18 and `libclang-rt-18-dev`.
Run after `make setup-worktree` with Blood 0.0.30 and the pinned C SDK.

```sh
python3 -E -s -B -W error tools/check_lifetime.py
python3 -E -s -B -W error tools/check_lifetime.py --long
```

The [driver](../tools/check_lifetime.py) builds a temporary archive and
links the [Blood exercise](../tests/module/lifetime.blood) with
`--dev --opt 2 --asan --frozen`. This optimized sanitizer profile avoids
the release linker's identical code folding, which emits warnings on the
Ubuntu 24.04 compiler-rt archive. The Blood build fails on any stderr.
The C adapter build uses `-Werror` and checks the compiler exit status.
The separate `make check` gate builds the normal release examples.
Both C adapter sources use address and undefined behavior instrumentation
with no recovery. Leak detection runs at process exit. The existing Azure C
archives and system libraries retain their normal build flags. The
[test-only wrapper](../tests/lifetime.c) counts client owners and checks the
identity of every incoming method handle as it passes to the pinned core's
response operation. No installed archive is changed.

## Workload and failure criteria

CI runs eight cycles with a 15 s watchdog per cycle and three minutes for
the step. Use 100 cycles for a release rehearsal. Each run uses one process,
disposable workload, MQTT and HTTPS peers, and synthetic data.

1. Open a client and obtain a snapshot. Require a 429 for an over-budget
   request. In the first cycle let a deferred request expire with 504 and
   check the stale token.
2. Hold an inbound method while forwarding a binary input, reading the
   twin, reporting state and invoking a device. Require backpressure on a
   fifth operation. Check IDs 1–4, their outcomes, and decreasing count
   and byte reservations down to zero before replying. Reject a second reply.
3. Leave send 5 without PUBACK and call 6 inside the HTTPS peer. Keep a
   method handle outstanding. Alternate dropping MQTT before close with
   closing on the live connection. Require exactly those two IDs and their
   reserved bytes as unconfirmed, no unread events and no close error.
   Reopen in the same process. Operation numbers are per client.
4. Check every close for zero owners, balanced method handles and unchanged
   descriptor count. After two warm-up cycles, take a baseline for each
   close path. Reject any subsequent increase in live allocator bytes for
   that path. This measure excludes ASan's quarantine of freed memory.
   RSS can vary independently. Require a clean sanitizer exit.

## Evidence

Inspect the new JSON under `dist/lifetime/` even on failure. Keep the
clean candidate SHA, binary digest, build flags, elapsed time, counts and
per-cycle measurements together. A failed run retains completed samples,
the failure stage and available child status and sanitizer categories.
Resolve failures privately before sharing evidence. Repeat the exact run
when a patch or toolchain changes. A dirty checkout cannot serve as release
evidence. The aggregate operation totals follow from the fixed sequence
and its per-ID assertions. These are local correctness checks. They do
not establish an Azure throughput target or rule out all leaks.
