# Limits registry and approvals

Every size, time and count limit that can stop a run is defined once in
`workflow_lib/limits.py` with a default and a hard upper bound. No setting can
exceed a hard bound. A refusal caused by a limit names the limit, the measured
value, the effective value, its source and the setting that changes it.

Precedence, lowest to highest: the registry default, the committed project
settings file `docs/devflow-settings.json` (read from `HEAD`, never the working
tree), and a run-scoped override. A run override above the project value needs
a recorded human approval (`run approve`, kind `limit-override`). The approval
uses the same user authority check as review authorizations: user-message
provenance and an actor independent of the run.

Command entry points (`run set-limit`) check the hard bound, the project value
and the approval, then record the accepted value in the `run.limit.overridden`
event. The journal reducer only stores it, so replay never depends on the
settings at `HEAD`. Journals written before these events replay unchanged.

The brief budget `context.brief_max_bytes` is the single default for every
context and host brief path; the hook wire bound, its reserve and deadline, and
the Claude adapter's input cap and helper timeout are read from the same
registry. The adapter reads the settings of the repository at the hook's `cwd`.
Unreadable or uncommitted settings leave the defaults and run overrides, never a
refusal.

See [project limits](../setup-and-usage.md#project-limits-and-run-overrides) for
the file format and commands, and the [example](../examples/devflow-settings.json).
