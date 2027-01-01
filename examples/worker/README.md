# A long-running module

[Worker](main.blood) uses the public client with input and twin watching
enabled. It stays in one polling loop. The [filter](../filter/main.blood)
shows the smaller one-message case. From a prepared checkout run the
following against disposable local peers.

```sh
make sdk-build
python3 -E -s -B tools/verify_edge.py --case worker-drain --case worker-force --case worker-fair --case worker-read-error \
  --case worker-unread --case worker-unconfirmed --case worker-stale-read
```

The two shutdown cases build on the same sequence. The peer serves a full desired
snapshot at version 1 with an integer `threshold` of 10, then patches it to
20. Worker reports the applied value and checks the status and operation
ID. It ignores the duplicate version 2. A value outside 0 through 255,
a missing setting or a wrong type leaves the last valid threshold in
place. Until there is a valid value, the example drops data inputs.

A gap in desired versions pauses admission and triggers a full GET. The
worker resumes from a snapshot with threshold 40. It also requests a
snapshot after reconnect if needed. A failed read, a stale response with
no baseline, a rejected report, a failed delivery or overflow ends the
example. In `worker-read-error` the peer rejects the recovery GET and the example
reports the failed read ID before exiting. A supervisor can decide whether to reopen. This is a one-setting
policy. It does not merge arbitrary JSON or persist data.

Route disposable binary messages to `input1`. The first byte must meet
the active threshold to forward the original message to `output1`.
An input PUBACK can precede processing. The worker uses one pending SDK
slot, coalesces pending setting changes to the latest value and holds at most one
additional eligible input on backpressure. It retries that input after the
accepted operation finishes, using the decision made at receipt. It drops
further inputs when the buffer is full. When both reports and buffered
inputs are ready it alternates between them. The `worker-fair` case holds a
report open during a new patch and input, then delays delivery while the
next patch and input arrive. It checks both IDs and the latest reported
threshold. Only an accepted operation has an
ID. A matching output PUBACK confirms peer receipt, with no guarantee of
downstream handling. A production application that cannot tolerate loss
needs separate durable storage and deduplication.

## Stop and drain

Only route the `stop` input from a trusted control source. Any message on
that input requests shutdown. The worker stops admission, discards work
that has no ID, and polls outstanding operations for up to one second
before calling close once. In the first replay the peer releases the final
acknowledgment during the drain. Expect `Send 7 acknowledged` and `Drained`
from the worker. In the second it withholds that acknowledgment. Expect
`Unconfirmed 7` and exit 2. The verifier checks these diagnostics and
prints a pass for each scenario. An unconfirmed ID may already have been
delivered. Blindly retrying it can create duplicates.

An error can leave a result in `close().unread`. The example records each
terminal outcome from both poll and close. The `worker-unread` replay sends
a stop, invalid twin and PUBACK together. Send 2 is acknowledged even
though the worker exits early. The `worker-unconfirmed` control leaves out
the PUBACK, so ID 2 is uncertain. The `worker-stale-read` case identifies
the recovery read that returned obsolete state. These cases log operation
IDs, status and counts without logging message bodies or twin documents.

In the [module image](../../docs/container.md) select `/opt/module/worker`.
Send the control input before asking the container runtime to terminate.
The example has no signal handler. SIGTERM or SIGKILL can end it without
a close report. The one-second timer is checked between polls. A synchronous
native workload call can delay both the stop event and the next timer
check. Set an independent outer deadline in the supervisor and treat
outstanding work as uncertain if it must stop the process.
