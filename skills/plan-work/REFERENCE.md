# plan-work procedures

Map every approved requirement to one or more work items. Declare dependencies and the criteria required by each item kind. Use the shared validator before dispatch; only items whose dependencies are complete are eligible.

## Item verification fields

Every `code` item declares `verification_inputs` (the repository-relative test files it locks) and `verification_target_ids` (the test IDs that prove it). Where the run policy requires them (every enforced run), `run start` reports every code item that lacks either, all at once, as `VERIFICATION_DECLARATION_MISSING` with its exact `run amend-item` recovery. Plans validate as before. Other kinds are unchanged.

An item may also declare `verification_command: {"argv": [...], "env_allow": [...], "report_format": "json"|"junit"}`, the command its RED and GREEN will run. Plans without it validate exactly as before. `run start` dry-checks the declared command of every item in one pass (argv binds each declared test path, no inline interpreter unless listed in `interpreter_allow`, a valid `env_allow`, and a structured report) and returns the `preflight` report: `VERIFY_ARGV_UNBOUND`, `VERIFY_INTERPRETER_FORBIDDEN`, `ENV_ALLOW_INVALID` and the warning `RUNNER_REPORT_UNSTRUCTURED`, each with its recovery. `run preflight` shows the same report again. See the [build guide](../build-work/GUIDE.md#prerequisites-checked-before-work-starts).
