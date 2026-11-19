# Retained phase-evidence recovery example

This example illustrates decisions, not a recorded execution or approval.
Plugin users ask the agent to inspect the named evidence; no manual setup is
required.

1. An independent native review completes and its sealed report is retained.
2. Its `agent_messages_ref` file is deleted, corrupted or replaced by another
   invocation's bytes.
3. Admission and reuse refuse with `NATIVE_MESSAGE_EVIDENCE_INVALID`; current
   coverage is incomplete and the invalid seat is ineligible. Host completion
   blocks with the same leaf reason. No replacement worker is started.
4. Restore the exact original bytes from a trusted copy. A fresh live check can
   then use the unchanged receipt/report if all other bindings remain current.
   Without those bytes, seek explicit authorization for a new review.

State replay still reproduces the historical report and its original hashes;
it cannot prove current file availability. A receipt with none of the three
phase-evidence fields is genuinely legacy and retains its existing behavior.
A partial set refuses.

The actual root supplied by the caller is authority. Do not copy a root from the
report or artifact, strip commentary, reseal a report, or replace receipt hashes.
See [the native contract](../native-models.md#live-phase-evidence).

For example, deleting evidence after PR publication blocks a new `pr complete`.
Replaying the already-committed `pr publish` returns its stored facts with no
new publication. A new finding disposition or acceptance still checks evidence.
An intact older acceptance cannot replace an invalid latest assessment.

An exact delivery retry likewise returns stored facts. A different run, action,
package or operation request conflicts, rather than selecting another receipt.
Control-root write access is the trust boundary; keep the original journal and
sealed reports unchanged. Historical PR replay stays filesystem-free. An exact
legacy PR retry with unsorted reviewed files compares after the same sorting used
by storage. Legacy acceptance retries preserve the committed requirements shape;
changed retained requirements still conflict. Fresh reuse of an older review checks
that original receipt's evidence rather than substituting a newer seat's receipt.
