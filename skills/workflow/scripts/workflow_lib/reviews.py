"""Content-bound review packages and independent reviewer records."""

from __future__ import annotations

from .action_policy import enforcement_version

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from .context import literal_repo_path
import re
import subprocess
from .git_paths import git_paths, resolve_repo_path
from .store import WorkflowError
from .subprocess_env import minimal_env

ROLES = {"item", "branch", "acceptance"}
# The report schema the validators below enforce; report_contract renders it for every reviewer (AUT-9, D8 and A3).
REVIEW_VERDICTS = ('pass', 'request-changes', 'block')
PR_VERDICTS = ('pass', 'changes-requested', 'human-decision-required', 'blocked')
FINDING_SEVERITIES = ('critical', 'important', 'minor', 'info')
PERSPECTIVES = ('code', 'test', 'architecture', 'security')
RECORD_FIELDS = ('closure_dispositions', 'test_oracles', 'protected_dispositions')
LINEAGE_RECORD_FIELDS = ('finding_equivalences', 'finding_partitions', 'finding_dispositions')
RECORD_SHAPE = 'a JSON array of objects (records); [] when there are none'
FINDING_SHAPE = {'id': 'unique nonempty string', 'severity': '|'.join(FINDING_SEVERITIES), 'path': 'string',
                 'line': 'positive integer'}


def normalize_report_for_storage(run, role, report, *, committed=None):
    """Mirror storage semantics without changing raw reports, seals or IDs.

    A committed acceptance row records whether requirements were retained.
    Retries use that historical fact rather than a later policy selection.
    """
    result = deepcopy(report)
    if role == 'pr' and isinstance(result.get('reviewed_files'), list) and all(
            isinstance(path, str) for path in result['reviewed_files']):
        result['reviewed_files'] = sorted(result['reviewed_files'])
    if role == 'acceptance':
        from .review_authorizations import controlled_acceptance
        retained = ('requirements' in committed if committed is not None
                    else controlled_acceptance(run))
        if not retained:
            result.pop('requirements', None)
    return result


class ReviewReportInvalid(WorkflowError, ValueError):
    """A submitted review report failed validation (AUT-9, D8). Still a ValueError for callers that catch one (the
    reducers, the review driver); the CLI reports it as REVIEW_REPORT_INVALID with the failing field and what it expects."""


def _expected_record(field):
    if field == 'test_oracles':
        from .oracle_acceptance import TEST_ORACLE_FIELDS
        return {'shape': RECORD_SHAPE, 'record_fields': list(TEST_ORACLE_FIELDS)}
    return RECORD_SHAPE


CLOSURE_DISPOSITIONS = ('resolved', 'unresolved')


def closure_contract() -> dict:
    """#19: the closure_dispositions entry finding_closure.validate_closure accepts, for the reviewer instructions."""
    return {'required_for': "every finding in package.closure_required that your perspective covers (its "
                            "required_perspectives empty or naming yours; an acceptance review disposes of all of them); when closure_required is absent or empty, no "
                            "finding awaits closure and closure_dispositions may be omitted or []",
            'dispositions': list(CLOSURE_DISPOSITIONS),
            'entry': {'finding_id': 'the closure_required finding_id', 'disposition': "'resolved' closes it after "
                      "independent checking; 'unresolved' keeps it open (give a reason)",
                      'source_identity': "this package's source_identity", 'finding_hash': 'the closure_required finding_hash',
                      'obligations': 'exactly the closure_required obligations', 'proof_ids': 'exactly the closure_required proof_ids',
                      'proof_applicability': '{proof_id: [obligations it proves]} covering every obligation, when proof_ids is not empty',
                      'execution_inapplicable': "{reason, evidence_refs: ['package:<package_hash>']} when proof_ids is empty",
                      'reason': "why, for 'unresolved'"}}


def closure_pending(run: dict, role: str, item_id=None) -> list:
    """#19: the open findings in this review's scope with a recorded correction candidate, awaiting closure."""
    if role not in {'item', 'branch', 'acceptance'}:
        return []
    from .finding_closure import finding_hash, acceptance_finding
    out = []
    for finding in run.get('unresolved_findings', []) or []:
        if not isinstance(finding, dict) or finding.get('status') == 'resolved' or finding.get('id') not in (run.get('corrections') or {}):
            continue
        if acceptance_finding(finding) != (role == 'acceptance'):  # ruling AT1: only acceptance closes acceptance findings
            continue
        if role == 'item' and finding.get('item_id') != item_id:
            continue
        candidate = run['corrections'][finding['id']]
        required = set(finding.get('required_perspectives', []))
        if finding.get('required_perspective'):
            required.add(finding['required_perspective'])
        out.append({'finding_id': finding['id'], 'finding_hash': finding_hash(finding),
                    'obligations': list(finding.get('obligations', [finding['id']])),
                    'proof_ids': list(candidate.get('proof_ids', [])), 'required_perspectives': sorted(required)})
    return out


def report_invalid(message, *, field, expected, package_hash=None, reviewer_blockers=None):
    """The named refusal for one failed report check: the field or fields, what each expects, and blocker ids naming the
    report (its package) and the field. ``field`` may be a list when one check covers several fields. Task 27f G4:
    ``reviewer_blockers`` are the reasons the reviewer itself gave for not reviewing (bounded), surfaced as its cause."""
    fields = [field] if isinstance(field, str) else list(field)
    bound = package_hash if isinstance(package_hash, str) and package_hash else 'unbound'
    details = {'field': fields[0], 'fields': fields, 'expected': expected, 'package_hash': package_hash,
               'blocker_ids': [f'review-report:{bound[:12]}:{name}' for name in fields]}
    if reviewer_blockers:
        details['reviewer_blockers'] = [str(reason)[:500] for reason in reviewer_blockers][:4]
        message += '. The reviewer reported it could not review: ' + '; '.join(details['reviewer_blockers'])
    named = WorkflowError('REVIEW_REPORT_INVALID', message, details)
    return ReviewReportInvalid(named.code, named.message, named.details)


def _stated_blockers(report) -> list:
    """Task 27f G4 (codex1 W1-code-1): the reasons a reviewer output gives in ``blockers[].reason`` when it has no verdict."""
    if not isinstance(report, dict) or report.get('verdict') in set(REVIEW_VERDICTS):
        return []
    rows = report.get('blockers') if isinstance(report.get('blockers'), list) else []
    return [row['reason'] for row in rows if isinstance(row, dict) and isinstance(row.get('reason'), str) and row['reason'].strip()]


class ReviewPreparationChanged(WorkflowError, ValueError):
    """The package's questions, proofs or declared inputs changed after it was prepared (AUT-9). Still a ValueError for callers
    that catch one; the CLI reports it as this named refusal with what changed and how to prepare again."""


def _canonical(value: dict) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False, encoding='utf-8', env=minimal_env())
    if result.returncode:
        raise ValueError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


FULL_SHA = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')


def require_full_revisions(repo_heads) -> None:
    """Task 27h (CX3-F4): `review package` binds each repository's base and head by their full commit ids. An
    abbreviated (or symbolic) one is refused, naming the full id, before anything is prepared; a package recorded with
    one could never be recorded against (its head is compared with the full HEAD)."""
    from .store import NamedRejection
    for repo_id, source in sorted((repo_heads or {}).items() if isinstance(repo_heads, dict) else []):
        if not isinstance(source, dict) or not isinstance(source.get('location'), str):
            continue
        for field in ('base', 'head'):
            given = source.get(field)
            if not isinstance(given, str) or not given:
                continue
            try:
                full = _git(literal_repo_path(source['location']), 'rev-parse', '--verify', '--quiet', given + '^{commit}').strip()
            except ValueError:
                full = None
            if not FULL_SHA.fullmatch(given) or full != given:
                raise NamedRejection('REVIEW_REVISION_ABBREVIATED',
                                     f'review package needs the full commit id for {repo_id} {field} (given {given!r}).',
                                     {'repo_id': repo_id, 'field': field, 'given': given, 'full': full})


def _commit_records(repo: Path, base: str, head: str) -> tuple[list[dict], list[str]]:
    _git(repo, "cat-file", "-e", f"{base}^{{commit}}")
    _git(repo, "cat-file", "-e", f"{head}^{{commit}}")
    commits = [value for value in _git(repo, "rev-list", "--reverse", f"{base}..{head}").splitlines() if value]
    records, unattributed = [], []
    for commit in commits:
        message = _git(repo, "show", "-s", "--format=%B", commit)
        work_items = sorted(set(re.findall(r"(?m)^Work-Item:\s*(\S+)\s*$", message)))
        files = sorted(git_paths(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", commit))
        records.append({"sha": commit, "subject": _git(repo, "show", "-s", "--format=%s", commit).strip(),
                        "work_item_ids": work_items, "files": files,
                        "diff": _git(repo, "show", "--format=", "--binary", commit)})
        if not work_items:
            unattributed.append(commit)
    return records, unattributed


def _require_scoped_input_paths(scope_request, role, item_id, repo_heads) -> None:
    """Task 27f G1-b (ruling AX2): `--input-paths-json` is an object ``{repo_id: [paths]}`` for an explicit item review.
    codex1 passed a JSON array; the refusal names the shape and the run's repository ids."""
    known = sorted(repo_heads)
    reason = ('item-required' if item_id is None else 'role-not-item' if role != 'item'
              else 'not-an-object' if not isinstance(scope_request, dict)
              else 'unknown-repository' if set(scope_request) - set(repo_heads) else None)
    if reason is None:
        return
    kinds = {dict: 'object', list: 'array', str: 'string', bool: 'boolean', int: 'number', float: 'number', type(None): 'null'}
    details = {'reason': reason, 'received_type': kinds.get(type(scope_request), type(scope_request).__name__),
               'known_repository_ids': known, 'expected': {'<repo_id>': ['<path>', '...']},
               **({'item_id': item_id} if item_id else {}), 'role': role}
    if reason == 'unknown-repository':
        details['unknown_repository_ids'] = sorted(set(scope_request) - set(repo_heads))
    text = {'item-required': 'scoped input paths need an explicit --item',
            'role-not-item': 'scoped input paths apply only to an item review (--role item)',
            'not-an-object': 'scoped input paths are a JSON object {repo_id: [paths]}, not a JSON ' + details['received_type'],
            'unknown-repository': 'scoped input paths name unknown repository ids '
                                  + ', '.join(details.get('unknown_repository_ids', []))}[reason]
    raise WorkflowError('REVIEW_INPUT_PATHS_INVALID', '--input-paths-json: ' + text + '; known repository ids: '
                        + (', '.join(known) or 'none') + '.', details)


def prepare_review(run: dict, role: str, repo_heads: dict,
                   prior_findings: list[dict] | None = None, item_id: str | None = None,
                   input_paths: dict | None = None) -> dict:
    if role not in ROLES or not isinstance(repo_heads, dict) or not repo_heads:
        raise ValueError("review role and repository head manifest are required")
    if role == 'item' and item_id:  # review M1: a lineage GREEN's recorded additions are checked live before review
        item = next((row for row in run.get('plan', {}).get('work_items', []) if row.get('id') == item_id), {})
        location = (run.get('repositories', {}).get(item.get('repo_id')) or {}).get('location')
        if location and any((p.get('red_source') or {}).get('lineage') for p in run.get('verification_proofs', {}).values()):
            from .requested_lineage import recheck_lineage_greens
            recheck_lineage_greens(run, item_id, location)
        from .test_challenges import package_red_guard  # task 27i (ruling IA2): the RED-time coverage check, again
        package_red_guard(run, item_id)
    if prior_findings is not None:
        if not isinstance(prior_findings,list):raise ValueError('prior findings must be an array of finding objects with unique IDs.')
        seen=set()
        for finding in prior_findings:
            if (not isinstance(finding,dict) or not isinstance(finding.get('id'),str) or not finding['id'].strip()
                    or finding['id'] in seen
                    or 'severity' in finding and (not isinstance(finding['severity'],str) or finding['severity'] not in {'critical','important','minor','info'})
                    or 'path' in finding and (not isinstance(finding['path'],str) or not finding['path'])
                    or 'line' in finding and (type(finding['line']) is not int or finding['line']<1)):
                raise ValueError('prior findings need unique IDs and valid optional severity critical|important|minor|info, path and positive line.')
            seen.add(finding['id'])
    if item_id is not None:
        item = run.get('items',{}).get(item_id,{})
        if role != 'item' or not item_review_candidate(run,item_id) or not item.get('attempts'):
            raise ValueError('Explicit item review requires a completed item with recorded attempt.')
    scope_request = input_paths
    if scope_request is not None:
        _require_scoped_input_paths(scope_request, role, item_id, repo_heads)
        from .review_inputs import capture_review_inputs, item_scope_complete
    repositories = {}
    review_inputs=[]
    input_paths = set()
    for repo_id, source in sorted(repo_heads.items()):
        if not isinstance(source, dict) or not all(isinstance(source.get(k), str) and source[k]
                                                   for k in ("location", "base", "head")):
            from .store import NamedRejection
            missing = [k for k in ("location", "base", "head") if not (isinstance(source, dict) and isinstance(source.get(k), str) and source[k])]
            raise NamedRejection('REVIEW_REPOSITORY_INCOMPLETE', "each review repository requires location, base, and head",
                                 {'repo_id': repo_id, 'missing': missing})
        repo = literal_repo_path(source["location"])
        commits, unattributed = _commit_records(repo, source["base"], source["head"])
        status = _git(repo, "status", "--porcelain", "--untracked-files=all")
        diff = _git(repo, "diff", "--binary", "HEAD")
        scoped = None
        scope_reason = 'WHOLE_REPOSITORY_DEFAULT'
        if scope_request is not None and repo_id in scope_request:
            candidate = capture_review_inputs(repo,scope_request[repo_id])
            complete,scope_reason = item_scope_complete(run,item_id,repo_id,scope_request[repo_id],commits,repo)
            if complete:
                scoped = candidate
                input_paths.update(scoped['paths'])
        untracked_names = git_paths(repo, "ls-files", "--others", "--exclude-standard")
        if scoped is not None:
            untracked_names = [name for name in untracked_names if name in scoped['paths']]
        untracked = {}
        for name in sorted(untracked_names):
            path = resolve_repo_path(repo, name)
            if not path.is_relative_to(repo) or not path.is_file():
                raise ValueError("untracked review input escapes the repository")
            content = path.read_bytes()
            untracked[name] = hashlib.sha256(content).hexdigest()
            input_paths.add(name)
        for record in commits:
            input_paths.update(record["files"])
        from .review_policy import review_version
        if review_version(run) is not None:
            names=set(scoped['paths'] if scoped is not None else
                [name for record in commits for name in record['files']]+untracked_names+
                git_paths(repo,'diff','--name-only','HEAD'))
            input_paths.update(names)
            review_inputs.extend({'repo_id':repo_id,'path':name} for name in sorted(names))
        repositories[repo_id] = {"base": source["base"], "head": source["head"],
            "location": str(repo),
            "head_verified": _git(repo, "rev-parse", "HEAD").strip() == source["head"],
            "commits": commits, "unattributed_changes": unattributed,
            "worktree_status": status, "worktree_diff": diff, "untracked_hashes": untracked,
            "input_hash": hashlib.sha256(_canonical({"head": source["head"], "status": status,
                "diff": diff, "untracked": untracked, "commits": commits}).encode()).hexdigest()}
        if scope_request is not None:
            repositories[repo_id].update(liveness_mode='scoped' if scoped is not None else 'whole',scope_reason=scope_reason)
            if scoped is not None:repositories[repo_id]['input_scope']=scoped
    requirements = sorted({requirement for item in run.get("plan", {}).get("work_items", [])
                           for requirement in item.get("requirement_ids", [])})
    criteria = {item["id"]: item.get("acceptance_criteria", [])
                for item in run.get("plan", {}).get("work_items", [])}
    body = {"schema_version": 1, "run_id": run.get("id"), "role": role,
            "spec_hash": run.get("plan", {}).get("spec_hash"),
            "plan_hash": hashlib.sha256(_canonical(run.get("plan", {})).encode()).hexdigest(),
            "repositories": repositories, "artifacts": run.get("artifacts", {}),
            "criteria": criteria, "requirements": requirements if role == "acceptance" else [],
            "prior_findings": prior_findings or [], "input_paths": sorted(input_paths)}
    if item_id is not None:
        body.update(schema_version=2,item_id=item_id,item_attempt_token=run['items'][item_id]['attempts'][-1]['token'],
                    governing_digest=run.get('governing_digest'))
    if enforcement_version(run) == 1:
        from .enforcement_live import source_observation
        body['source_identity'] = source_observation(run)['source_identity']
        if run.get('protected_inventories'):
            from .enforcement_live import protection_observations
            from .protected_changes import protected_content_hash
            observed = protection_observations(run)
            if any(o.get('changed_paths') or o.get('inventory_changed') for o in observed.values()):
                # Only a protected-change review binds protected content; a code review keeps whole-worktree staleness.
                body['protected_content_hashes'] = {key: protected_content_hash(o) for key, o in observed.items()}
        from .review_enforcement import review_bindings
        body['enforcement_bindings'] = review_bindings(run, role, item_id, live=True)
        pending = closure_pending(run, role, item_id)
        if pending:  # #19: name every corrected finding awaiting the reviewer's explicit disposition
            body['closure_required'] = pending
            body['closure_dispositions'] = closure_contract()
    from .review_policy import review_version
    if review_version(run) is not None:
        from .adversarial_reviews import adversarial_bindings,logical_scope
        scope=logical_scope(role,item_id)
        from .adversarial_reviews import assessment
        from .document_units import digest
        body['adversarial_bindings']=adversarial_bindings(run,scope)
        body['review_inputs']=review_inputs
        from .adversarial_reviews import report_contract
        body['report_contract']=report_contract(role,assessment=assessment(run,scope))
        from .adversarial_reviews import review_material
        body.update(review_material(run,scope))
        if role in ('item','branch'):
            from .oracle_acceptance import oracle_expectations  # task 27f G3: the exact values admission compares
            expectations=oracle_expectations(run,scope)
            if expectations:body['oracle_expectations']=expectations
        body['review_policy']=deepcopy(run['review_policy'])
        body['review_requirements']=assessment(run,scope)
        body['risk_record']=deepcopy(run.get('risk_assessments',{}).get(digest(scope)))
    body = deepcopy(body)
    body["package_hash"] = hashlib.sha256(_canonical(body).encode()).hexdigest()
    return body


def record_review(run: dict, package_hash: str, reviewer: dict, report: dict, *, control_root=None) -> dict:
    from .review_evidence import verify_review_evidence
    verify_review_evidence(control_root, run, {**report,
        'model_invocation_id': reviewer.get('model_invocation_id') or report.get('model_invocation_id'),
            'invocation_ref': reviewer.get('invocation_ref') or report.get('invocation_ref')})
    role = reviewer.get("role") if isinstance(reviewer, dict) else None
    actor = reviewer.get("actor_id") if isinstance(reviewer, dict) else None
    invocation = reviewer.get("invocation_ref") if isinstance(reviewer, dict) else None
    if role not in ROLES or not isinstance(actor, str) or not actor.strip() or not isinstance(invocation, str) or not invocation.strip():
        raise ValueError("reviewer role, distinct actor ID, and invocation reference are required")
    if reviewer.get("tool_available") is not True:
        from .store import NamedRejection  # task 27h (CX3-F4): the flag is missing; tooling may well be there
        raise NamedRejection('REVIEW_TOOL_UNCONFIRMED', 'review record needs --tool-available: the reviewer confirms it '
                             'had its independent review tooling', {'flag': '--tool-available'})
    implementer = run.get("actors", {}).get("implementer")
    if not implementer or actor in set(run.get('implementer_actors', [])) | {implementer}:
        raise ValueError("reviewer actor must be distinct from implementer and prior reviewer roles")
    package = run.get("review_packages", {}).get(package_hash)
    from .stored_records import require_package
    package = require_package(package)
    if not package or package.get("package_hash") != package_hash or package.get("role") != role:
        raise ValueError("review package is missing, stale, or bound to a different role")
    current_plan_hash = hashlib.sha256(_canonical(run.get("plan", {})).encode()).hexdigest()
    if package.get("plan_hash") != current_plan_hash or package.get("spec_hash") != run.get("plan", {}).get("spec_hash"):
        raise ValueError("review package is stale after a plan or specification amendment")
    if package.get('schema_version') == 2 and package.get('artifacts') != run.get('artifacts',{}):
        raise ValueError('Review artifact inputs changed after package preparation.')
    for repo_id,repo in package.get("repositories", {}).items():
        location = Path(repo["location"])
        if package.get('schema_version') == 2 and repo.get('liveness_mode') == 'scoped':
            from .review_inputs import scoped_repository_current
            checked=scoped_repository_current(location,repo)
            if not checked['current']:
                raise ValueError(f"Review inputs changed in {repo_id}: {checked['changed_paths']}; omitted={checked['omitted_count']}; {checked['reason']}")
            continue
        if repo.get("head_verified") is not True:
            from .store import NamedRejection  # task 27h (CX3-F4): never recordable; prepare a package at the full HEAD
            raise NamedRejection('REVIEW_HEAD_NOT_VERIFIED', f'The review package for {repo_id} was prepared with head '
                                 f'{repo.get("head")!r}, which was not the full current HEAD; prepare the package again.',
                                 {'repo_id': repo_id, 'head': repo.get('head'), 'role': package.get('role'),
                                  **({'item_id': package['item_id']} if package.get('item_id') else {})})
        if (_git(location, "rev-parse", "HEAD").strip() != repo["head"]
                or _git(location, "status", "--porcelain", "--untracked-files=all") != repo["worktree_status"]
                or _git(location, "diff", "--binary", "HEAD") != repo["worktree_diff"]):
            from .review_inputs import whole_review_change_diagnostics
            raise ValueError('Review inputs changed after package preparation: '+str(whole_review_change_diagnostics(location,repo)))
        current = {}
        for name in git_paths(location, "ls-files", "--others", "--exclude-standard"):
            current[name] = hashlib.sha256(resolve_repo_path(location, name).read_bytes()).hexdigest()
        if current != repo["untracked_hashes"]:
            from .review_inputs import whole_review_change_diagnostics
            raise ValueError('Review untracked inputs changed after package preparation: '+str(whole_review_change_diagnostics(location,repo)))
    if enforcement_version(run) is not None:
        from .review_enforcement import review_bindings_current
        if not review_bindings_current(run, package, live=True):
            from .review_enforcement import changed_review_bindings
            raise ReviewPreparationChanged('REVIEW_PREPARATION_CHANGED', 'Review question, proof or declared input bindings changed after preparation.',
                {'reason': 'REVIEW_PREPARATION_CHANGED', 'package_hash': package_hash, 'role': role, 'item_id': package.get('item_id'),
                 **changed_review_bindings(run, package)})
    if report.get("package_hash") != package_hash or report.get("verdict") not in set(REVIEW_VERDICTS):
        failed = [name for name, ok in (('package_hash', report.get("package_hash") == package_hash),
                                        ('verdict', report.get("verdict") in set(REVIEW_VERDICTS))) if not ok]
        raise report_invalid("review report must bind the package and use a supported verdict", field=failed,
                             expected={name: package_hash if name == 'package_hash' else list(REVIEW_VERDICTS) for name in failed},
                             package_hash=package_hash, reviewer_blockers=_stated_blockers(report))
    from .adversarial_reviews import refuse_deferred_question  # task 27i-2 (IB3): fresh records only
    refuse_deferred_question({**report, 'role': role, 'package_hash': package_hash,
                              'perspective': report.get('perspective') or reviewer.get('perspective')})
    if package.get('schema_version') == 2:
        validate_item_review_scope(run,package,report)
    reviews = run.get("reviews", {}).get(role, [])
    for prior_role, entries in run.get("reviews", {}).items():
        if prior_role != role and any(entry.get("actor_id") == actor for entry in entries):
            raise ValueError("reviewer actor IDs must be distinct across review roles")
    require_correction_round(run,{**report,'role':role})
    item_id = report.get("item_id")
    if role == "item" and (not isinstance(item_id, str) or item_id not in
                            {item.get("id") for item in run.get("plan", {}).get("work_items", [])}):
        raise report_invalid("item review must identify a planned work item", field='item_id',
                             expected=sorted(item.get("id") for item in run.get("plan", {}).get("work_items", [])),
                             package_hash=package_hash)
    if not isinstance(report.get("findings"), list):
        raise report_invalid("review findings must be an array", field='findings', expected='a JSON array of finding objects',
                             package_hash=package_hash)
    finding_ids = set()
    for finding in report["findings"]:
        if (not isinstance(finding, dict) or not isinstance(finding.get("id"), str) or not finding["id"]
                or finding["id"] in finding_ids or finding.get("severity") not in set(FINDING_SEVERITIES)
                or not isinstance(finding.get("path"), str) or type(finding.get("line")) is not int
                or finding["line"] < 1):
            raise report_invalid("each finding needs a unique ID, severity critical|important|minor|info, path, and positive line",
                                 field='findings', expected=FINDING_SHAPE, package_hash=package_hash)
        finding_ids.add(finding["id"])
    if report["verdict"] == "request-changes" and not finding_ids:
        raise report_invalid("request-changes requires at least one finding", field='findings',
                             expected='at least one finding when the verdict is request-changes', package_hash=package_hash)
    storage_report = normalize_report_for_storage(run, role, report)
    review = {"schema_version": 1, "package_hash": package_hash, "role": role,
              "actor_id": actor, "invocation_ref": invocation, "verdict": report["verdict"],
              "findings": report["findings"], "review_id": hashlib.sha256(
                  _canonical({"package": package_hash, "actor": actor, "invocation": invocation,
                              "report": report}).encode()).hexdigest()}
    if 'blockers' in report:
        blockers = report['blockers']
        if (not isinstance(blockers, list) or any(
                not isinstance(row, dict) or not isinstance(row.get('reason'), str)
                or not row['reason'].strip() or not isinstance(row.get('next_action'), str)
                or not row['next_action'].strip() for row in blockers)):
            raise report_invalid('review blockers need nonempty reason and next_action strings', field='blockers',
                                 expected={'reason': 'nonempty string', 'next_action': 'nonempty string'}, package_hash=package_hash)
        review['blockers'] = deepcopy(blockers)
    if 'reviewed_files' in report:
        files = report['reviewed_files']
        if not isinstance(files, list) or any(not isinstance(path, str) or not path.strip() for path in files):
            raise report_invalid('reviewed_files must be an array of nonempty path strings', field='reviewed_files',
                                 expected='a JSON array of nonempty path strings', package_hash=package_hash)
        review['reviewed_files'] = deepcopy(files)
    if enforcement_version(run) == 1:
        if report.get('perspective') is not None:
            perspective = report['perspective']
            if (perspective not in set(PERSPECTIVES)
                    or reviewer.get('perspective', perspective) != perspective):
                raise report_invalid('Review perspective must be supported and match its actual reviewer request.',
                                     field='perspective', expected=[reviewer['perspective']] if reviewer.get('perspective')
                                     else list(PERSPECTIVES), package_hash=package_hash)
            review['perspective'] = perspective
        for field in RECORD_FIELDS:
            values = report.get(field, [])
            if not isinstance(values, list) or any(not isinstance(v, dict) for v in values):
                raise report_invalid(field + ' must be an array of records', field=field, expected=_expected_record(field),
                                     package_hash=package_hash)
            review[field] = deepcopy(values)
        still_open = {f.get('id') for f in run.get('unresolved_findings', []) or [] if isinstance(f, dict) and f.get('status') != 'resolved'}
        perspective = report.get('perspective') or reviewer.get('perspective')  # R3: the dispatched perspective otherwise
        pending = [row for row in package.get('closure_required', []) if row.get('finding_id') in still_open
                   and (not row.get('required_perspectives') or perspective in row['required_perspectives'])]
        listed = {row['finding_id'] for row in pending}
        invalid = sorted({row.get('finding_id') for row in report.get('closure_dispositions', [])
                          if row.get('finding_id') in listed and row.get('disposition') not in CLOSURE_DISPOSITIONS})
        if invalid:  # R2: an entry without a valid disposition is not an answer
            raise report_invalid('Each closure_dispositions entry needs disposition resolved or unresolved: ' + ', '.join(invalid),
                                 field='closure_dispositions', expected={'finding_ids': invalid, **closure_contract()},
                                 package_hash=package_hash)
        answered = {row.get('finding_id') for row in report.get('closure_dispositions', [])}
        missing = [row['finding_id'] for row in pending if row['finding_id'] not in answered]
        if report.get('verdict') == 'pass' and missing:  # #19: never leave a corrected finding silently open
            raise report_invalid('A passing review must dispose of every corrected finding awaiting closure: ' + ', '.join(missing),
                                 field='closure_dispositions', expected={'finding_ids': missing, **closure_contract()},
                                 package_hash=package_hash)
    if item_id:
        review["item_id"] = item_id
    if package.get('schema_version') == 2:
        review['schema_version']=2
        review['item_attempt_token']=package['item_attempt_token']
    from .review_policy import review_version
    if review_version(run) is not None:
        from .adversarial_reviews import validate_adversarial_review
        review['adversarial_bindings']=deepcopy(package.get('adversarial_bindings'))
        if reviewer.get('model_invocation_id') or report.get('model_invocation_id'):
            review['model_invocation_id']=reviewer.get('model_invocation_id') or report['model_invocation_id']
        for key in ('risk_confirmation','diagnostic','test_quality','reviewed_inputs','review_input_ref','finding_equivalences','finding_partitions','finding_dispositions'):
            if key in report:review[key]=deepcopy(report[key])
        if role!='acceptance':
            from .adversarial_reviews import require_gate_fields  # task 27j (W9-F1): fresh records only
            require_gate_fields(run,package,review)
            validate_adversarial_review(run,package,review)
        else:
            from .adversarial_reviews import validate_acceptance_review
            from .review_authorizations import controlled_acceptance
            if controlled_acceptance(run):
                review['requirements'] = deepcopy(storage_report.get('requirements'))
            validate_acceptance_review(run,package,review)
            # Round 1 M2: the findings an acceptance review adds pass the item-finding shape rules, each named, before record.
            from .adversarial_reviews import normalized_findings
            normalized_findings(review)
            review['index_findings'] = True  # task 27c: its findings become open findings, the same as item findings
    if enforcement_version(run) == 1:
        from .oracle_acceptance import validate_oracle_acceptance
        if 'test_quality' in report:review['test_quality']=deepcopy(report['test_quality'])
        review['semantic_approvals'] = validate_oracle_acceptance(run, package, review)
        validate_review_contract(run,review)
        from .protected_changes import stamp_protected_dispositions
        stamps = stamp_protected_dispositions(run, review.get('protected_dispositions'))
        if stamps: review['protected_content_hashes'] = stamps
    return review


def correction_impact(run: dict, changed_inputs: list[str]) -> dict:
    if not isinstance(changed_inputs, list) or any(not isinstance(value, str) for value in changed_inputs):
        raise ValueError("changed_inputs must be a list of paths")
    from .stored_records import package_metadata
    known = {path for package in run.get("review_packages", {}).values() for path in package_metadata(package).get("input_paths", [])}
    unknown = not changed_inputs or any(value not in known for value in changed_inputs)
    affected = []
    for role, reviews in run.get("reviews", {}).items():
        packages = run.get("review_packages", {})
        for review in reviews:
            package = packages.get(review.get("package_hash"), {})
            inputs = set(package_metadata(package).get("input_paths", []))
            if unknown or inputs.intersection(changed_inputs):
                affected.append(review.get("review_id"))
    return {"invalidate_all": unknown, "changed_inputs": sorted(set(changed_inputs)),
            "affected_review_ids": sorted(value for value in affected if value)}


def record_adjudication(run: dict, role: str, actor_id: str, decision: str, rationale: str,
                        cost_if_wrong: str, item_id: str | None = None) -> dict:
    if role not in ROLES or decision not in {"approve", "return", "reject"}:
        raise ValueError("adjudication requires a supported role and decision")
    if any(not isinstance(value, str) or not value.strip() for value in (actor_id, rationale, cost_if_wrong)):
        raise ValueError("adjudication requires actor, rationale, and cost if wrong")
    rounds = sum(review.get("verdict") == "request-changes" and
                 (role != "item" or review.get("item_id") == item_id)
                 for review in run.get("reviews", {}).get(role, []))
    limit = {"item": 4, "branch": 1, "acceptance": 1}[role]
    if rounds < limit or role == "item" and not item_id:
        raise ValueError("adjudication is available only after the role's correction limit")
    if actor_id in run.get("implementer_actors", []) or actor_id in run.get("actors", {}).values():
        raise ValueError("adjudicator must be independent of the implementation and review roles")
    record = {"schema_version": 1, "role": role, "item_id": item_id, "actor_id": actor_id.strip(),
              "decision": decision, "rationale": rationale.strip(), "cost_if_wrong": cost_if_wrong.strip(),
              "correction_rounds": rounds}
    record["id"] = hashlib.sha256(_canonical(record).encode()).hexdigest()
    return record


def validate_item_review_scope(run: dict, package: dict, report: dict) -> None:
    item_id = package.get('item_id')
    item = run.get('items',{}).get(item_id,{})
    if package.get('role') == 'item' and report.get('item_id') != item_id:
        raise report_invalid('Item review must match the completed item, current attempt and governing inputs.',
                             field='item_id', expected=item_id, package_hash=package.get('package_hash'))
    if package.get('role') != 'item' or report.get('item_id') != item_id:
        raise ValueError('Item review must match the completed item, current attempt and governing inputs.')
    require_item_review_current(run, package)


class ItemReviewSuperseded(WorkflowError, ValueError):
    """Task 27f G1-a (ruling AX1, #16): an item package that can no longer be reviewed. Still a ValueError, so the reducer
    keeps wrapping it as INVALID_EVENT on replay; the CLI reports this named refusal with its reason and recovery."""


def item_review_superseded(run: dict, package: dict):
    """Why an item package's reports can no longer be recorded, as refusal details, or None while it is current:
    ``attempt-changed`` (a new attempt), ``governing-changed``, ``item-reopened`` (a request-changes review of the item, by
    another perspective, made it pending) or ``not-review-candidate``."""
    item_id = package.get('item_id')
    item = run.get('items', {}).get(item_id, {})
    attempts = item.get('attempts') or []
    base = {'item_id': item_id, 'package_hash': package.get('package_hash'), 'run_id': run.get('id')}
    current = attempts[-1].get('token') if attempts else None
    if current != package.get('item_attempt_token'):
        return {**base, 'reason': 'attempt-changed', 'package_attempt_token': package.get('item_attempt_token'),
                'current_attempt_token': current}
    if package.get('governing_digest') != run.get('governing_digest'):
        return {**base, 'reason': 'governing-changed'}
    if not item_review_candidate(run, item_id):
        reopening = [row for row in run.get('reviews', {}).get('item', []) if isinstance(row, dict)
                     and row.get('item_id') == item_id and row.get('verdict') == 'request-changes']
        if item.get('status') == 'pending' and reopening:
            latest = reopening[-1]
            return {**base, 'reason': 'item-reopened', 'reopened_by_review_id': latest.get('review_id'),
                    **({'reopened_by_perspective': latest['perspective']} if latest.get('perspective') else {}),
                    'status': item.get('status')}
        return {**base, 'reason': 'not-review-candidate', 'status': item.get('status')}
    return None


_SUPERSEDED_TEXT = {
    'attempt-changed': 'the item has a newer attempt than the one this package reviews',
    'governing-changed': 'the governing inputs changed after this package was prepared',
    'item-reopened': 'a request-changes review of the item reopened it, so no report on this package can count',
    'not-review-candidate': 'the item is neither complete nor under an active reviewable attempt'}


def require_item_review_current(run: dict, package: dict) -> None:
    """Refuse ITEM_REVIEW_SUPERSEDED (record time, and dispatch time before any effect)."""
    details = item_review_superseded(run, package)
    if details:
        raise ItemReviewSuperseded('ITEM_REVIEW_SUPERSEDED', 'Item review package ' + str(package.get('package_hash'))
                                   + ' for ' + str(package.get('item_id')) + ' is superseded: '
                                   + _SUPERSEDED_TEXT[details['reason']] + '.', details)


def validate_review_contract(run,review):
    """Durable independence, perspective and correction limits; no live I/O."""
    role=review.get('role');actor=review.get('actor_id');invocation=review.get('invocation_ref')
    if not actor or not invocation:raise ValueError('Actual reviewer actor and invocation required.')
    perspective=review.get('perspective')
    if perspective is not None and perspective not in set(PERSPECTIVES):
        raise report_invalid('Review perspective must be supported.',field='perspective',expected=list(PERSPECTIVES),
                             package_hash=review.get('package_hash'))
    for entries in run.get('reviews',{}).values():
        for prior in entries:
            if prior.get('invocation_ref')==invocation:raise ValueError('Each assessment requires a fresh actual invocation.')
            if prior.get('actor_id')==actor and prior.get('perspective')!=perspective:
                raise ValueError('Different perspectives require distinct actual actors.')
    require_correction_round(run,review)
    findings=review.get('findings')
    if not isinstance(findings,list) or any(not isinstance(f,dict) for f in findings):
        raise report_invalid('Structured findings required.',field='findings',expected='a JSON array of finding objects',
                             package_hash=review.get('package_hash'))
    if review.get('verdict')=='request-changes' and not findings:
        raise report_invalid('request-changes requires findings.',field='findings',
                             expected='at least one finding when the verdict is request-changes',package_hash=review.get('package_hash'))
    for field in RECORD_FIELDS+LINEAGE_RECORD_FIELDS:
        if not isinstance(review.get(field,[]),list) or any(not isinstance(v,dict) for v in review.get(field,[])):
            raise report_invalid(field+' must be an array of records',field=field,expected=_expected_record(field),
                                 package_hash=review.get('package_hash'))


def item_review_candidate(run,item_id):
    item=run.get('items',{}).get(item_id,{})
    if item.get('status')=='complete':return True
    from .review_policy import review_version
    active=run.get('active_attempt') or {};attempts=item.get('attempts',[])
    return (review_version(run)==1 and bool(attempts) and active.get('item_id')==item_id and
        active.get('token')==attempts[-1].get('token') and active.get('status')=='active')


def require_correction_round(run,review):
    """A source revision is one round; independent seats do not spend extra rounds."""
    role=review.get('role');limit={'item':4,'branch':1,'acceptance':1}.get(role)
    if limit is None or review.get('verdict')!='request-changes':return
    previous=[r for r in run.get('reviews',{}).get(role,[]) if r.get('verdict')=='request-changes'
        and (role!='item' or r.get('item_id')==review.get('item_id'))]
    from .review_policy import review_version
    if review_version(run) is None:
        exhausted=len(previous)>=limit
    else:
        if review.get('diagnostic') is True:return
        from .stored_records import package_metadata
        def revision(row):
            package=package_metadata(run.get('review_packages',{}).get(row.get('package_hash'),{}))
            return package.get('source_identity') or row.get('package_hash') or row.get('invocation_ref')
        rounds={revision(r) for r in previous if r.get('diagnostic') is not True}
        exhausted=revision(review) not in rounds and len(rounds)>=limit
    if exhausted:raise ValueError(f'{role} correction limit reached; adjudication is required')
