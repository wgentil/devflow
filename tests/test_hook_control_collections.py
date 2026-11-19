"""Collection transport regressions; full retained correction controls, no test composition replacement."""
import copy
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path

import test_review_liveness_8a_correction_round as retained
from workflow_lib.document_units import canonical, digest
from workflow_lib.context_artifacts import store_context_artifact
from workflow_lib.hook_envelopes import project_control, load_control, HOST_MESSAGE
from workflow_lib.lifecycle_hooks import _finish
from workflow_lib.store import WorkflowError

CONTROL = json.loads(r'''
{
  "artifacts": {
    "combined_source_plan": "docs/plans/devflow-review-phase-evidence-liveness.json",
    "combined_source_spec_json": "docs/specs/devflow-review-phase-evidence-liveness.json",
    "combined_source_spec_markdown": "docs/specs/devflow-review-phase-evidence-liveness.md",
    "combined_source_targets": "docs/plans/devflow-review-phase-evidence-liveness-targets.json",
    "current_specification": "spec:865d19da6407277cf3dbc9fdb6fdcf062ce6b4cf7111aead8ce1202ffb555b1a"
  },
  "attempt_id": "74e1050afde477d3cb60107fde9178c781a7eac3962eae89",
  "authorization_scope": {},
  "blocked_items": [],
  "context": {
    "budget": {},
    "conflicts": [],
    "declined": [],
    "missing_required_slices": [],
    "provenance": {},
    "values": {}
  },
  "fix_rationales": {
    "records": [
      {
        "cause": {
          "kind": "confirmed",
          "text": "Canonical array order differed solely because the committed PR row sorts the accepted file list."
        },
        "contract_hash": "cb5940c28ac676b5032f757140401c6cbbc2d143edddec51f19bc6c563964979",
        "correction": "Use the same pure PR storage normalization at admission and the single replay comparison.",
        "evidence_refs": [
          "finding:CODE-8A-PR-EXACT-REPLAY-NORMALIZATION",
          "verification:4fde31ca27d240fcb242b2ee27c2b20b"
        ],
        "finding_hash": "cdd013e6d5a45a051e6ba8b6b5f9b4f1ef414d4134add2266d983a7998cc2a68",
        "finding_id": "CODE-8A-PR-EXACT-REPLAY-NORMALIZATION",
        "observed_failure": "The original identical PR retry conflicts after storage sorts reviewed_files.",
        "rationale_hash": "3fdccc9af398a09a34a7fd95e03fb582f534a6f35ceccace4b8685d10e6dc18e",
        "schema_version": 1,
        "scope": {
          "item_id": "PHASE-LIVE-ADMISSION-ACCEPTANCE",
          "role": "item"
        },
        "source_identity": "88f5fd8b9b55b64c0148b96fecafd36dadb0b0f88d14eb2313f7e4510f9f3a09",
        "why": "Canonical array order differed solely because the committed PR row sorts the accepted file list."
      },
      {
        "cause": {
          "kind": "confirmed",
          "text": "The request had legacy requirements omitted from the committed representation, while the comparison hashed raw request requirements."
        },
        "contract_hash": "cb5940c28ac676b5032f757140401c6cbbc2d143edddec51f19bc6c563964979",
        "correction": "Mirror committed requirements retention in the single replay comparison; controlled retained requirements still compare.",
        "evidence_refs": [
          "finding:SEC-LIVE8A-LEGACY-ACCEPTANCE-RETRY",
          "verification:4fde31ca27d240fcb242b2ee27c2b20b"
        ],
        "finding_hash": "1a65ec0937e7b1e6d6760202ebb235cb739228915e9e44f2c63d4b08dd3eba22",
        "finding_id": "SEC-LIVE8A-LEGACY-ACCEPTANCE-RETRY",
        "observed_failure": "The original identical legacy acceptance retry conflicts because historical storage omitted requirements.",
        "rationale_hash": "0d7d934473e975e47d2aee322938a8ae582e34e7d041de11cfbe71ad30f38483",
        "schema_version": 1,
        "scope": {
          "item_id": "PHASE-LIVE-ADMISSION-ACCEPTANCE",
          "role": "item"
        },
        "source_identity": "88f5fd8b9b55b64c0148b96fecafd36dadb0b0f88d14eb2313f7e4510f9f3a09",
        "why": "The request had legacy requirements omitted from the committed representation, while the comparison hashed raw request requirements."
      },
      {
        "cause": {
          "kind": "confirmed",
          "text": "The prior live check selected only effective seats rather than the named reusable assessment."
        },
        "contract_hash": "cb5940c28ac676b5032f757140401c6cbbc2d143edddec51f19bc6c563964979",
        "correction": "Verify retained evidence of the exact named original before a fresh reuse event; committed replay keeps stored facts.",
        "evidence_refs": [
          "finding:ARCH-LIVE8A-REUSE-ORIGINAL-EVIDENCE",
          "verification:4fde31ca27d240fcb242b2ee27c2b20b"
        ],
        "finding_hash": "ec0afaf4c0a498edaeab8d72107401db662f3cd4e383c45221de9757a64e4897",
        "finding_id": "ARCH-LIVE8A-REUSE-ORIGINAL-EVIDENCE",
        "observed_failure": "Fresh reuse wrongly succeeds for an older named report with missing phase evidence while a newer seat is intact.",
        "rationale_hash": "9b1299c053577a6a3a728435ab10f8b75609a8a4b2969c3aa2734c0f16e3aee7",
        "schema_version": 1,
        "scope": {
          "item_id": "PHASE-LIVE-ADMISSION-ACCEPTANCE",
          "role": "item"
        },
        "source_identity": "88f5fd8b9b55b64c0148b96fecafd36dadb0b0f88d14eb2313f7e4510f9f3a09",
        "why": "The prior live check selected only effective seats rather than the named reusable assessment."
      }
    ],
    "required": true
  },
  "implementation_contracts": {
    "binding": "14701b1676872c02362785b7f52a75116087cf39e492fab254c6fe4627843aaf",
    "records": [
      {
        "behaviors": [
          {
            "authority_refs": [
              "spec:865d19da6407277cf3dbc9fdb6fdcf062ce6b4cf7111aead8ce1202ffb555b1a#PHASE-LIVE-ADMISSION-ACCEPTANCE",
              "spec:865d19da6407277cf3dbc9fdb6fdcf062ce6b4cf7111aead8ce1202ffb555b1a#CORR-8A-FINDING-PROJECTION"
            ],
            "id": "finding-projection",
            "incorrect_behaviors": [
              "Full finding text is retained in mandatory inline controls and refuses an otherwise valid correction context with HOOK_OUTPUT_OVERFLOW."
            ],
            "target_ids": [
              "test_review_liveness_8a_correction_round.CorrectionRoundTests.test_real_three_findings_fit_and_round_trip"
            ],
            "text": "The exact real finding-bearing correction view fits8192 through verified references and full ordered bodies round-trip unchanged."
          },
          {
            "authority_refs": [
              "spec:865d19da6407277cf3dbc9fdb6fdcf062ce6b4cf7111aead8ce1202ffb555b1a#PHASE-LIVE-ADMISSION-ACCEPTANCE",
              "spec:865d19da6407277cf3dbc9fdb6fdcf062ce6b4cf7111aead8ce1202ffb555b1a#CORR-8A-FINDING-PROJECTION"
            ],
            "id": "pr-storage-normalization",
            "incorrect_behaviors": [
              "An identical PR report with unsorted reviewed_files conflicts against its sorted committed row."
            ],
            "target_ids": [
              "test_review_liveness_8a_correction_round.CorrectionRoundTests.test_pr_retry_storage_normalization"
            ],
            "text": "A committed identical legacy PR retry uses the same reviewed_files normalization as admission/storage, across CLI/command and both stores."
          },
          {
            "authority_refs": [
              "spec:865d19da6407277cf3dbc9fdb6fdcf062ce6b4cf7111aead8ce1202ffb555b1a#PHASE-LIVE-ADMISSION-ACCEPTANCE",
              "spec:865d19da6407277cf3dbc9fdb6fdcf062ce6b4cf7111aead8ce1202ffb555b1a#CORR-8A-FINDING-PROJECTION"
            ],
            "id": "legacy-acceptance-normalization",
            "incorrect_behaviors": [
              "The identical legacy report conflicts because the request requirements were omitted by historical storage."
            ],
            "target_ids": [
              "test_review_liveness_8a_correction_round.CorrectionRoundTests.test_legacy_acceptance_retry_normalization"
            ],
            "text": "A committed identical legacy acceptance retry preserves historical omission of requirements while controlled requirements remain bound."
          },
          {
            "authority_refs": [
              "spec:865d19da6407277cf3dbc9fdb6fdcf062ce6b4cf7111aead8ce1202ffb555b1a#PHASE-LIVE-ADMISSION-ACCEPTANCE",
              "spec:865d19da6407277cf3dbc9fdb6fdcf062ce6b4cf7111aead8ce1202ffb555b1a#CORR-8A-FINDING-PROJECTION"
            ],
            "id": "exact-original-reuse",
            "incorrect_behaviors": [
              "Unavailable evidence for an older named review is ignored because a newer effective review has valid evidence."
            ],
            "target_ids": [
              "test_review_liveness_8a_correction_round.CorrectionRoundTests.test_fresh_reuse_checks_exact_original_evidence"
            ],
            "text": "Fresh reuse verifies the exact named original review evidence even when a newer report owns the effective seat."
          }
        ],
        "bindings": {
          "authority_hash": "865d19da6407277cf3dbc9fdb6fdcf062ce6b4cf7111aead8ce1202ffb555b1a",
          "plan_hash": "e11250a239e6b6778f02ad895ee34dc7429eee0ab633cc9cd40dab24d4aa8282",
          "policy_hash": "8670ed6983e5861d9f1fe5c2bf50dffa083c6175a19e5465841b476527b2bd56",
          "questions_hash": "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
          "scope_hash": "8fb8c6b05048dec50e7767e247cc919794240d19593ca29658245509e1f90497",
          "source_identity": "88f5fd8b9b55b64c0148b96fecafd36dadb0b0f88d14eb2313f7e4510f9f3a09"
        },
        "checks": [
          "documentation",
          "full-platform-suite"
        ],
        "contract_hash": "cb5940c28ac676b5032f757140401c6cbbc2d143edddec51f19bc6c563964979",
        "intent_hash": "02d3e780ba6de673cf6c9ec96e6cab5733ad695e2bf9bace73d54c8852ae085e",
        "interfaces": [
          "project_control/load_control and lifecycle reference messaging.",
          "The one commands.review replay identity comparison and matching PR/acceptance storage normalization; fresh exact-review reuse with the actual workflow/session artifact root."
        ],
        "invariants": [
          "All53 original targets and all existing pins remain intact; inherited obligations are checked as preservation on the carried baseline.",
          "Every hook stays8192 with768 reserve. Finding rows retain every decision/control and bind complete artifact bodies; no version2 marker or hook-bound plumbing.",
          "Control-root write access is the trust boundary. All admission/acceptance checks remain; committed retries read stored facts without phase IO and still reject genuine conflicts.",
          "Default900 documentation/platform gates and all time, effects, selection and ownership checks stay unchanged. Current coordinator limits follow the exact Wayne exceptions, with noncompounding10percent only where authorized."
        ],
        "neighboring": [
          {
            "behavior": "Original53 target preservation plus already-correct artifact refusal and absent/empty-finding wire bytes.",
            "evidence_refs": [
              "tests/test_codex_report_phase_corrections.py",
              "tests/test_codex_report_phases.py",
              "tests/test_codex_selected_id_correction.py",
              "tests/test_gate_timeouts.py",
              "tests/test_review_phase_boundary_v5.py",
              "tests/test_review_phase_evidence_boundaries.py",
              "tests/test_review_phase_evidence_liveness.py",
              "tests/test_review_replay_conflicts.py",
              "tests/test_review_replay_identity.py",
              "tests/test_review_liveness_8a_correction_round.py"
            ],
            "reason": "Already correct on exact carried8a baseline; no assertion RED discrimination claimed for preservation.",
            "target_ids": [
              "test_codex_report_phase_corrections.CodexReportCorrectionTests.test_surrogate_commentary_retained_losslessly_with_valid_final",
              "test_codex_report_phase_corrections.CodexReportCorrectionTests.test_surrogate_final_is_terminal_unsealed_and_never_parsed",
              "test_codex_report_phase_corrections.CodexReportCorrectionTests.test_public_review_replay_refuses_deleted_evidence",
              "test_codex_report_phase_corrections.CodexReportCorrectionTests.test_public_review_replay_refuses_corrupted_evidence",
              "test_codex_report_phase_corrections.CodexReportCorrectionTests.test_public_review_replay_refuses_substituted_evidence",
              "test_codex_report_phase_corrections.CodexReportCorrectionTests.test_legacy_public_review_receipt_without_evidence_is_preserved",
              "test_codex_report_phases.CodexReportPhaseTests.test_commentary_partial_then_final_selects_exact_final_text",
              "test_codex_report_phases.CodexReportPhaseTests.test_missing_final_never_seals_json_commentary",
              "test_codex_report_phases.CodexReportPhaseTests.test_duplicate_final_answers_remain_unsealed",
              "test_codex_report_phases.CodexReportPhaseTests.test_all_null_and_missing_phases_preserve_legacy_join",
              "test_codex_report_phases.CodexReportPhaseTests.test_mixed_null_items_cannot_replace_the_final_answer",
              "test_codex_report_phases.CodexReportPhaseTests.test_unknown_phase_fails_closed",
              "test_codex_report_phases.CodexReportPhaseTests.test_all_original_items_are_bound_raw_evidence_through_receipt_replay",
              "test_codex_report_phases.CodexReportPhaseTests.test_selected_text_uses_unchanged_parser_seal_and_semantic_hash",
              "test_codex_selected_id_correction.SelectedIdCorrectionTests.test_selected_surrogate_id_is_lossless_terminal_and_replayable",
              "test_gate_timeouts.GateTimeoutTests.test_absent_timeout_preserves_900_second_default",
              "test_gate_timeouts.GateTimeoutTests.test_configuration_rejects_out_of_range_and_noninteger_timeouts",
              "test_gate_timeouts.GateTimeoutTests.test_configured_timeout_reaches_subprocess_through_harden_command",
              "test_gate_timeouts.GateTimeoutTests.test_remaining_run_budget_still_reduces_configured_timeout",
              "test_review_phase_boundary_v5.NarrowBoundaryTests.test_reference_only_public_acceptance_blocks_live_gate",
              "test_review_phase_boundary_v5.NarrowBoundaryTests.test_explicit_id_cannot_fall_back_to_another_reference",
              "test_review_phase_boundary_v5.NarrowBoundaryTests.test_record_handler_same_run_package_conflict",
              "test_review_phase_boundary_v5.NarrowBoundaryTests.test_cli_replay_rejects_run_action_and_package_conflicts",
              "test_review_phase_boundary_v5.NarrowBoundaryTests.test_locked_replay_checks_integrity_without_live_phase_io",
              "test_review_phase_boundary_v5.NarrowBoundaryTests.test_live_host_delivery_rechecks_reviews",
              "test_review_phase_boundary_v5.NarrowBoundaryTests.test_live_legacy_acceptance_cannot_fall_back",
              "test_review_phase_boundary_v5.NarrowBoundaryTests.test_record_handler_cross_run_conflict",
              "test_review_phase_boundary_v5.NarrowBoundaryTests.test_current_pin_claims_have_real_inputs",
              "test_review_phase_boundary_v5.NarrowBoundaryTests.test_public_pr_record_retains_receipt_and_historical_replay",
              "test_review_phase_boundary_v5.NarrowBoundaryTests.test_public_pr_fresh_publish_and_complete",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_pr_live_recording_refuses_missing_evidence",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_pr_historical_reducer_is_filesystem_free",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_pr_completion_rechecks_actual_root",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_latest_acceptance_cannot_fall_back",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_gate_status_cli_passes_locator_root",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_finding_consumer_refuses_changed_evidence",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_record_handler_replay_returns_stored_facts",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_finding_transactions_and_replay_in_workflow_and_session",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_acceptance_producer_cannot_ignore_invalid_latest_block",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_session_completion_checks_fresh_evidence_and_keeps_cached_facts",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_all_verdict_admission_checks_phase_evidence",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_missing_or_foreign_trusted_root_refuses_live_validator",
              "test_review_phase_evidence_boundaries.PhaseBoundaryTests.test_reuse_operation_replay_returns_original_facts",
              "test_review_phase_evidence_liveness.PhaseEvidenceLivenessTests.test_admission_refuses_changed_phase_evidence",
              "test_review_phase_evidence_liveness.PhaseEvidenceLivenessTests.test_replayed_admission_returns_committed_facts",
              "test_review_phase_evidence_liveness.PhaseEvidenceLivenessTests.test_reuse_refuses_changed_phase_evidence",
              "test_review_phase_evidence_liveness.PhaseEvidenceLivenessTests.test_coverage_excludes_changed_phase_evidence",
              "test_review_phase_evidence_liveness.PhaseEvidenceLivenessTests.test_host_completion_blocks_changed_phase_evidence",
              "test_review_phase_evidence_liveness.PhaseEvidenceLivenessTests.test_intact_and_legacy_evidence_keep_original_behavior",
              "test_review_replay_conflicts.ReviewReplayConflictTests.test_package_replay_rejects_changed_package",
              "test_review_replay_conflicts.ReviewReplayConflictTests.test_record_replay_rejects_changed_report_and_reviewer",
              "test_review_replay_identity.ReviewReplayIdentityTests.test_record_replay_binds_receipt_identity",
              "test_review_replay_identity.ReviewReplayIdentityTests.test_record_replay_binds_acceptance_requirements",
              "test_review_liveness_8a_correction_round.CorrectionRoundTests.test_finding_correspondence_and_artifact_integrity",
              "test_review_liveness_8a_correction_round.CorrectionRoundTests.test_no_findings_wire_bytes_unchanged"
            ]
          }
        ],
        "non_goals": [
          "No8b generic final workflow append hook; no historical hash/seal/record mutation, waiver, consolidation, requirement/test removal or commit.",
          "No source plumbing or source-default limit increase, no provider or remote action and no reviewer dispatch before the gates and current package/input measurements."
        ],
        "schema_version": 1,
        "scope": {
          "item_id": "PHASE-LIVE-ADMISSION-ACCEPTANCE",
          "role": "item"
        },
        "source_identity": "88f5fd8b9b55b64c0148b96fecafd36dadb0b0f88d14eb2313f7e4510f9f3a09"
      }
    ],
    "required": true
  },
  "instructions": {
    "common": "8a scope only; fresh commit7 RED28/25/0 and GREEN53; affected62/62 and standalone full suite; default900 gates, four sealed reviews then stop.",
    "kind": {}
  },
  "latest_attempts": {
    "PHASE-LIVE-ADMISSION-ACCEPTANCE": {
      "item_id": "PHASE-LIVE-ADMISSION-ACCEPTANCE",
      "result": null,
      "state_version": 1,
      "status": "active",
      "token": "74e1050afde477d3cb60107fde9178c781a7eac3962eae89"
    }
  },
  "preparation": {
    "binding_hash": "0000000000000000000000000000000000000000000000000000000000000000",
    "journal_version": 28,
    "preflight_ms": 9999999999999,
    "total_ms": 9999999999999,
    "worker_ms": 9999999999999
  },
  "run_id": "hardening-review-phase-evidence-liveness-8a-c1",
  "stage": "implementation",
  "unavailable_gates": [
    "hardening",
    "delivery"
  ],
  "work_items": [
    {
      "acceptance_criteria": [
        {
          "kind": "code-test",
          "text": "Satisfies8a criteria1-3/5: scoped source authority, exact hunk/coverage union, fresh exercising RED/GREEN and unchanged inherited contracts."
        },
        {
          "kind": "code-test",
          "text": "Satisfies8a criteria4/6: standalone documentation/platform and affected-module verification, unchanged controls and four sealed perspectives then stop without commit."
        },
        {
          "kind": "code-test",
          "text": "CORR-8A-FINDING-PROJECTION criteria1-8 plus the three confirmed correction oracles: exact carried8a RED4/55/0 and same-attempt GREEN59, projection first, unchanged pins/default8192, complete327680 correction package and <=262144 native inputs, gates then four sealed re-reviews within16 cumulative units."
        }
      ],
      "dependencies": [],
      "id": "PHASE-LIVE-ADMISSION-ACCEPTANCE",
      "kind": "code",
      "requirement_ids": [
        "PHASE-LIVE-ADMISSION-ACCEPTANCE",
        "CORR-8A-FINDING-PROJECTION"
      ]
    }
  ]
}
''')
PATHS = ('artifacts', 'context.provenance', 'context.values',
         'fix_rationales.records', 'unresolved_findings')
SEVERITIES = ('critical', 'important', 'minor', 'info', 'other')
STATUSES = ('open', 'resolved', 'waived', 'rejected', 'deferred', 'active', 'issued',
            'verified', 'result_recorded', 'abandoned', 'expired', 'answered', 'superseded', 'other')

def at(value, path):
    for part in path.split('.'):
        value = value[part]
    return value

def assign(value, path, content):
    parts = path.split('.')
    for part in parts[:-1]:
        value = value[part]
    value[parts[-1]] = content

def row(path, records):
    result = dict(name=path, record_count=len(records), binding_hash=digest(records))
    if path in ('unresolved_findings', 'fix_rationales.records'):
        fields = [('status', STATUSES)]
        if path == 'unresolved_findings':
            fields.insert(0, ('severity', SEVERITIES))
        for field, keys in fields:
            counts = dict.fromkeys(keys, 0)
            for record in records:
                key = record.get(field)
                counts[key if key in counts else 'other'] += 1
            result[field + '_counts'] = counts
    return result

def specimen(count=3):
    value = copy.deepcopy(CONTROL)
    value['unresolved_findings'] = copy.deepcopy(retained.REAL_FINDINGS)
    originals = {r['finding_id']: r for r in value['fix_rationales']['records']}
    for index in range(3, count):
        finding = copy.deepcopy(retained.REAL_FINDINGS[index % 3])
        prior = finding['id']
        finding['id'] = 'OWNED-FINDING-' + str(index).zfill(3)
        rationale = copy.deepcopy(originals[prior])
        rationale['finding_id'] = finding['id']
        rationale['finding_hash'] = digest(finding)
        rationale['rationale_hash'] = digest({k: v for k, v in rationale.items() if k != 'rationale_hash'})
        value['unresolved_findings'].append(finding)
        value['fix_rationales']['records'].append(rationale)
    return value

class CollectionProjectionTests(unittest.TestCase):
    def frame(self, root, full, desired=False):
        ref = store_context_artifact(root, full, {'kind': 'complete-retained-control-fixture'})
        wire = project_control(full)
        if desired:
            for path in PATHS:
                try:
                    records = at(full, path)
                except KeyError:
                    continue
                if records:
                    assign(wire, path, row(path, records))
            wire['collection_projection_version'] = 1
        wire['full_result_artifact_id'] = ref['artifact_id']
        body = dict(status='allow', reason_code='HOOK_COMPLETE', message=HOST_MESSAGE,
                    result=wire, artifact_refs=[ref], source_hashes={'owned': 'a' * 64},
                    configuration_hash='b' * 64)
        return wire, body, _finish(body, 'prepare-context', {}, time.monotonic(), 5, 8192, True)

    def bound(self, full):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wire, worker, wrapped = self.frame(root, full)
            self.assertLessEqual(len(canonical(worker)), 7424)
            self.assertLessEqual(len(canonical(wrapped)), 8192)
            self.assertEqual(wire['collection_projection_version'], 1)
            for inline in ('evidence_refs', 'instructions'):
                if inline in full:
                    self.assertEqual(wire[inline], full[inline], inline)
            for path in PATHS:
                try:
                    records = at(full, path)
                except KeyError:
                    continue
                if records:
                    self.assertEqual(canonical(at(wire, path)), canonical(row(path, records)))
            self.assertEqual(canonical(load_control(root, wire, expected=copy.deepcopy(full))), canonical(full))
            return len(canonical(worker)), len(canonical(wrapped))

    def test_current_correction_frame_with_rationales_fits(self):
        full = specimen()
        self.assertEqual(full['unresolved_findings'], retained.REAL_FINDINGS)
        self.assertEqual(len(full['fix_rationales']['records']), 3)
        self.bound(full)

    def test_30_findings_30_rationales_fit(self):
        self.bound(specimen(30))

    def test_100_findings_100_rationales_fit(self):
        self.bound(specimen(100))

    def test_mixed_body_fields_bound_controls_unchanged(self):
        full = specimen()
        full['artifacts']['owned-body'] = 'Full artifact description. ' * 1000
        full['context']['values']['owned-body'] = 'Full contextual value. ' * 1000
        full['context']['provenance']['owned-body'] = {'evidence': 'Full provenance. ' * 1000}
        full['evidence_refs'] = ['journal:bounded-fixture']
        full['clarifications'] = {'binding': 'c' * 64, 'records': [{'status': 'pending', 'text': 'Required human decision.'}]}
        full['questions'] = [{'status': 'pending', 'text': 'Required approval.'}]
        full['blockers'] = [{'reason': 'Required condition.', 'next_action': 'Human decision.'}]
        full['context']['declined'] = [{'status': 'declined', 'reason': 'Human decision.'}]
        full['context']['conflicts'] = [{'selected': 'owned', 'sealed': 'other'}]
        full['next_action'] = {'reason': 'Required decision.', 'message': 'Required action.', 'evidence_refs': ['owned']}
        self.bound(full)
        wire = project_control(full)
        for path in ('evidence_refs', 'instructions', 'clarifications', 'questions', 'blockers', 'context.declined',
                     'context.conflicts', 'latest_attempts', 'next_action', 'verdict', 'authorization_scope'):
            if path in full or '.' in path:
                self.assertEqual(at(wire, path), at(full, path))

    def test_collection_tamper_reorder_missing_refuses(self):
        full = specimen()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wire, _, _ = self.frame(root, full, desired=True)
            for path in ('unresolved_findings', 'fix_rationales.records'):
                for field, bad in [('name', 'foreign'), ('record_count', True), ('record_count', 3.0),
                                   ('record_count', 4), ('binding_hash', '0' * 64),
                                   ('status_counts', {'open': 3}), ('severity_counts', {'important': 0})]:
                    with self.subTest(path=path, field=field, bad=bad):
                        changed = copy.deepcopy(wire)
                        at(changed, path)[field] = bad
                        with self.assertRaises(WorkflowError):
                            load_control(root, changed, expected=full)
                for mutation in ('body', 'id', 'status', 'reorder', 'missing', 'extra'):
                    with self.subTest(path=path, mutation=mutation):
                        changed = copy.deepcopy(full)
                        rows = at(changed, path)
                        if mutation in ('body', 'id', 'status'):
                            rows[0][{'body': 'impact', 'id': 'id', 'status': 'status'}[mutation]] = 'altered'
                        elif mutation == 'reorder':
                            rows.reverse()
                        elif mutation == 'missing':
                            rows.pop()
                        else:
                            rows.append(copy.deepcopy(rows[0]))
                        other = store_context_artifact(root, changed, {'kind': 'changed-complete-body'})
                        with self.assertRaises(WorkflowError):
                            load_control(root, {**wire, 'full_result_artifact_id': other['artifact_id']}, expected=full)
            for marker in (None, True, 2):
                changed = copy.deepcopy(wire)
                if marker is None:
                    changed.pop('collection_projection_version')
                else:
                    changed['collection_projection_version'] = marker
                with self.assertRaises(WorkflowError):
                    load_control(root, changed, expected=full)
            changed = copy.deepcopy(wire)
            changed['unresolved_findings'] = full['unresolved_findings']
            with self.assertRaises(WorkflowError):
                load_control(root, changed, expected=full)
            artifact = root / 'context-artifacts' / (wire['full_result_artifact_id'] + '.json')
            raw = artifact.read_bytes()
            for missing in (False, True):
                artifact.unlink() if missing else artifact.write_bytes(raw + b'corrupt')
                with self.assertRaises(WorkflowError):
                    load_control(root, wire, expected=full)
                artifact.write_bytes(raw)

    def test_absent_collections_wire_bytes_unchanged(self):
        for variant, expected in zip(retained.NO_FINDING_VARIANTS, retained.NO_FINDING_DIGESTS):
            self.assertEqual(hashlib.sha256(canonical(project_control(
                {**copy.deepcopy(retained.BASE_CONTROL), **variant}))).hexdigest(), expected)
        empty = {**copy.deepcopy(retained.BASE_CONTROL), 'unresolved_findings': [],
                 'fix_rationales': {'required': False, 'records': []}, 'instructions': {},
                 'artifacts': {}, 'evidence_refs': [], 'context': {'values': {}, 'provenance': {}}}
        # Literal digest captured from the exact c1 producer before any source edit.
        self.assertEqual(hashlib.sha256(canonical(project_control(empty))).hexdigest(), '45ba1a884673dec42e6e45012da8a68899dc16b2ff8062eef65a049ca1ea9a3e')
