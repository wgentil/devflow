"""How the Claude adapter delivers a hook decision: as a block (exit 2) or as an advisory (exit 0).

One rule for both the adapter (adapters/claude-code/hook.py) and the stop record (``host_hook``), so a result the agent
was never blocked by is never counted as a stop (task 27e M1-F3), and a real block is never hidden as an advisory. No
imports: the adapter loads this on every hook call."""

# Internal DevFlow failures: the prompt continues with the diagnostic on stderr only.
ADVISORY_PROMPT_REASONS = frozenset({'HOOK_OUTPUT_INVALID', 'HOOK_DEADLINE_EXCEEDED', 'HOOK_INTERNAL_ERROR'})
# State the reply to the agent can repair: the prompt continues and the agent receives the advisory with its recovery.
# Reference, scope, preparation and source-change refusals, corrupt state, unsupported policy and every human-approval
# refusal still block, as does every TaskCompleted refusal.
PROMPT_STATE_ADVISORIES = frozenset({'SPEC_NOT_APPROVED', 'SPEC_APPROVAL_STALE', 'PLAN_STALE', 'CONTEXT_BUDGET_EXCEEDED',
    'BINDING_DETACHED', 'LOCATOR_BINDING_MISMATCH', 'PROJECT_BINDING_MISMATCH', 'HOOK_OUTPUT_OVERFLOW',
    'RUN_NOT_FOUND', 'STALE_BINDING', 'CONTEXT_TASK_MISSING', 'CONTEXT_STAGE_UNAVAILABLE'})


def prompt_advisory(reason, decision):
    """Whether a returned block is an advisory on a prompt. An action refusal is one only when all it lacks is evidence."""
    if reason in PROMPT_STATE_ADVISORIES:
        return True
    codes = decision.get('reason_codes')
    return reason == 'ACTION_BLOCKED' and isinstance(codes, list) and bool(codes) and all(c == 'REQUIRED_EVIDENCE_MISSING' for c in codes)


def delivered_as_block(event, decision):
    """Whether the adapter delivers this ``status: block`` decision as a block. An unknown event fails closed (a block)."""
    if event == 'SessionStart':  # the adapter exits 0 on SessionStart whatever the decision
        return False
    if event == 'UserPromptSubmit':
        reason = decision.get('reason_code') or decision.get('error') or 'HOST_CHECK_FAILED'
        return not (reason in ADVISORY_PROMPT_REASONS or prompt_advisory(reason, decision))
    return True
