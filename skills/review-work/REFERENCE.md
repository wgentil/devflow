# review-work procedures

## Independent review gates

```mermaid
flowchart TD
    Inputs["Check spec and applicable governing inputs"] --> Policy{"Changed governing files?"}
    Policy -->|Yes| Approve["Separate exact-diff human approval"]
    Policy -->|No| Item
    Approve --> Reassess["Reassess plan and verification; revalidate"]
    Reassess --> Fresh["Start fresh run for changed governing digest"]
    Fresh --> Item
    Item["Verified item"] --> Package["Prepare content-bound package for current role"]
    Package --> Native["Resolve native review model; preserve attached package scope"]
    Native --> Reviewer["Separate invocation with distinct reviewer actor"]
    Reviewer --> Verdict{"Recorded verdict"}
    Verdict -->|Pass| Stage{"Current role"}
    Stage -->|Item| More{"All items complete and reviewed?"}
    More -->|No| Next["Return to next eligible item"]
    More -->|Yes| Branch["Prepare branch review"]
    Branch --> Package
    Stage -->|Branch| Acceptance["Prepare acceptance review"]
    Acceptance --> Package
    Stage -->|Acceptance| Requirements["Record every requirement verdict with evidence"]
    Requirements --> Complete{"All requirements MET?"}
    Complete -->|Yes| Hardening["Configured hardening and delivery checks"]
    Hardening --> Choice{"Delivery choice"}
    Choice -->|Create PR| PRPackage["Read GitHub PR and prepare exact-head full-diff package"]
    PRPackage --> PRReviewer["Distinct PR reviewer covers every changed file"]
    PRReviewer --> PRVerdict{"PR verdict"}
    PRVerdict -->|Pass with green CI| Publish["Publish report and required status; confirm readback"]
    PRVerdict -->|Changes requested| PRFix["pr rework resets proofs; implementer repairs and renews gates"]
    PRFix --> PRRefresh["pr refresh binds verified new head"]
    PRRefresh --> PRPackage
    PRPackage -.->|External PR update: pr sync| PRFix
    PRVerdict -->|Human decision required| PRHuman["Record scoped human choice; fresh review"]
    PRHuman -->|Accept| PRPackage
    PRHuman -->|Request changes| PRFix
    PRHuman -->|Reject| Blocked
    PRVerdict -->|Blocked| Blocked
    Complete -->|No| Fix["Agent reworks and renews affected verification"]
    Verdict -->|Request changes| Limit{"Correction wave available?"}
    Limit -->|Yes| Fix
    Fix --> Package
    Limit -->|No| Adjudication["Independent adjudication required"]
    Verdict -->|Block| Blocked["Remain blocked until cause is resolved"]
```

Correction budgets are four waves for item review and one each for branch and
acceptance review. The diagram shows agent handoffs, not automatic worker
dispatch. Changed content needs a fresh package and affected judgments must be
renewed. Adjudication does not manufacture missing verification or acceptance.

Use the active run ID and registered repository IDs. Prepare a read-only package for the item, branch, or acceptance role. Supply each repository's base and exact current head. The package includes the complete commit range, Work-Item attribution, working-tree and untracked changes, artifact references, criteria, prior findings, and a content hash.

Review the package in a separate host invocation. A reviewer must use one stable actor ID per role per run, distinct from the implementer and every other reviewer role. Reuse that role actor across items, with a fresh genuine invocation each time. Record the real invocation reference and a structured report bound to the package hash. If independent review tooling or the separate invocation is unavailable, leave the gate blocked; do not record a self-review as independent.

```sh
python3 <plugin-root>/skills/workflow/scripts/run.py review package \
  --root <control-root> --run-id <run-id> --role branch \
  --repositories-json '{"service":{"location":"<checkout>","base":"<base-sha>","head":"<head-sha>"}}'

python3 <plugin-root>/skills/workflow/scripts/run.py review record \
  --root <control-root> --run-id <run-id> --package-hash <package-hash> \
  --actor-id <independent-reviewer-id> --invocation-ref <review-invocation-reference> \
  --tool-available --report-json '{"package_hash":"<package-hash>","verdict":"pass","findings":[]}'
```

Use verdicts `pass`, `request-changes`, or `block`. Item review permits four correction waves; a fifth unresolved request requires adjudication. Branch and acceptance reviews permit one correction wave; a subsequent request requires adjudication. After changes, prepare a new package. Unknown correction impact invalidates all dependent judgments. Acceptance must address every requirement and cannot silently waive prior accepted requirements.

For a user-chosen GitHub PR, `review pr-package` reads all hosted PR pages and CI evidence, compares every hosted file and commit with the exact local base-to-head diff, and records bounded diff batches. Missing local fork commits, truncated GitHub lists, absent CI, or changed inputs block packaging. Attach a distinct `pr-reviewer` to that package. Its report uses `pass`, `changes-requested`, `human-decision-required`, or `blocked`, lists every file in `reviewed_files`, and gives structured findings. Two automatic correction rounds are allowed; later rework needs a recorded independent human direction. After a published changes-requested report, `pr rework` invalidates all item proofs, reviews, acceptance and hardening, then the implementer repairs and renews them. `pr refresh` binds a newly verified delivery manifest and new hosted head to the existing PR. Human options carry accept, request-changes or reject effects; only accept can precede a later pass, and no choice waives CI. `pr publish` posts a concise report, inline findings where the diff supports them, and the required status. `pr complete` needs a fresh package, live ruleset verification, and confirmed success on the exact head. External PR updates require `pr sync`, renewed gates and `pr refresh` before a fresh review; the helper does not watch GitHub continuously.

## Item-bound correction packages

`review package --role item --item ID` creates a version-2 package bound to that
completed item's current token and governing inputs. Its report must identify
the same item. `request-changes` reopens the item only after package, findings,
correction-limit and independent-actor checks pass; it does not reopen other items
or erase prior proof. Use the returned retry action and renew verification before
another package. Legacy packages keep their previous behavior and cannot imply
this transition. Branch and acceptance gates require renewed affected evidence.

## Scoped item review liveness

For an explicitly item-bound package, `--input-paths-json` accepts a repository-ID
map of exact relative file paths, for example `{"app":["src/greeting.py","tests/test_greeting.py"]}`.
Include every item-attributed changed source, declared test and local criterion/
artifact input. List dependency/configuration inputs the reviewer needs too. Paths
are repository-specific; directories, escaping/symlinked inputs and `.git` files
are not scoped source inputs. Up to 1,024 paths per repository are accepted.

The helper verifies known coverage against commit attribution and the item's
recorded GREEN test paths, plus all dirty/index paths included in the package
(their item attribution is unknown). Missing/unknown coverage retains whole-tree mode with
an explicit reason; inspect each repository's `liveness_mode` and `scope_reason`.
Explicit scope does not relax verifier freshness or branch/acceptance review.

Scoped snapshots bind worktree content/type, index and HEAD entries, including
packaged untracked or absent optional inputs. Unrelated next-item files/commits
can advance while that snapshot stays identical and the packaged head remains an
ancestor. Changed packaged inputs, history rewrite, plan/governing/attempt or
artifact changes require a fresh package. Both host completion and review record
use this same check. Diagnostics list up to 64 changed paths with omission count;
old whole-tree packages can disclose unavailable per-path detail for legacy metadata.

Finding metadata commands and atomic closure: [finding lineage](../../docs/reference/adversarial-review.md#finding-lineage-and-dispositions).

For review without a workflow, use [standalone review](../../docs/reference/adversarial-review.md#standalone-selected-scope-review); developer command shapes are in the linked CLI reference.

## Authorized observed reviewer models

Workflow-only consent may select one named deep-reasoning/high reviewer with
unvalidated suitability. Its native receipt keeps the
`review_authorization_hash`, eligibility basis and trusted settings: observed
provider/model/effort, or Claude's model and declared effort. It never sets `capability_validated`
to true. Review admission, current coverage and reuse reject revoked consent,
missing native lineage and changed settings. Independent actor, complete input,
test-oracle and exact-head gates still apply. Acceptance keeps its ordinary
requirements-review role; once that role is opted in, omitting its actual
receipt cannot fall through the historical optional-receipt path. New consent
receives a new proposal identity and cannot revive an older revoked invocation.
Review summaries retain eligibility, suitability and unknown revision metadata
in portable JSON, Markdown and CSV exports.

Authorized reviewer calls require explicit positive `context_max_bytes`. Acceptance records retain requirements under a separate versioned output seal; historical semantic hashes do not change. Each v1 acceptance needs a receipt (authorized or released-validated) binding actor, package and invocation; opt-in adds sealed verdicts. Known attached/detached agent identities cannot authorize or revoke consent; consent actors cannot later become reviewer agents. Prepared delivery manifests and readiness disclose the unvalidated eligibility basis and unknown revisions.

## Hook body references

Inline hook item/contract rows contain IDs, hashes and counts. Load the complete
verified artifact before using bodies; the helper validates their correspondence
and returns full views to internal consumers. Decision fields stay inline and
control-only overflow still blocks. See [the wire contract](../../docs/context-efficiency.md#hook-body-references).

```mermaid
flowchart LR
    Inline[Inline decisions and body references] --> Verify[Verify artifact and bindings]
    Verify --> Full[Complete verified bodies]
    Full --> Stage[Independent review consumer]
```


## Sealed report fields

`review record` preserves optional `blockers` and `reviewed_files` exactly as the
reviewer reported them. `blockers` must be an array of objects with nonempty
string `reason` and `next_action`; additional fields and nested evidence remain
intact. `reviewed_files` must be an array of nonempty path strings. Array order,
text and values are retained without sorting or normalization; stored arrays do
not alias the caller's report. Absent fields stay absent and supplied empty arrays
stay empty. `reviewed_files` does not replace repository-qualified `reviewed_inputs`
or grant coverage. The verdict is retained; recording a block does not grant pass.

The existing actual-output seal binds every nonempty field. Validation and exact
copying precede its unchanged comparison. Malformed fields or altered sealed
content refuse; never omit blockers, rewrite a report, or reseal output to admit
it. Existing historical decisions are not backfilled or relabelled. See the
[example](../../docs/examples/sealed-review-report.json).

For self-hosted repair, use fresh `python -B` from the candidate worktree's helper. Observe source and refresh release attachments
before packaging/review; current fingerprints, full package verification and
the original seal comparison still apply. A commit is not the helper's source
selector. Commit an exact reviewed tree only after the required acceptance.

`verify_review_input` remains content-read-only but takes a writable storage pin
and lock. Truly read-only reviewer sandboxes may report this limitation. A GC-safe read-only inspector is a Phase 2 candidate, outside this repair;
never claim that helper verified an input when its lock acquisition failed.

[Checks](../../docs/native-models.md#live-phase-evidence).
