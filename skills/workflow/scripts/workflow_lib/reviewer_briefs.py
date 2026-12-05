"""AUT-8 (task 27i-3, CX4-F1): the fixed reviewer brief for each role and perspective.

DevFlow builds the Task section of every workflow and acceptance reviewer turn from ``definitions/reviewer-briefs.json``
only. The file ships in ``definitions/``, so the release fingerprint every binding checks (``check_release``) covers it,
as it covers the other definitions. A host ``prompt`` is never added: when one is supplied, only its sha256 is recorded
(``host_prompt_ignored``)."""
import hashlib
import json
from functools import lru_cache

from .releases import PACKAGE_ROOT

PATH = PACKAGE_ROOT / 'definitions/reviewer-briefs.json'
REVIEW_STAGES = frozenset({'review', 'acceptance'})


@lru_cache(maxsize=1)
def _definition():
    return json.loads(PATH.read_text(encoding='utf-8'))


def _sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def fixed_brief(role, perspective):
    """``{'id', 'sha256', 'text'}`` of the brief for ``role`` (item, branch, pr or acceptance) and ``perspective``
    (None for acceptance or a perspective-less review)."""
    document = _definition()
    key = str(role) + ('/' + str(perspective) if perspective else '')
    text = document['briefs'][key]
    return {'id': document['id'] + '#' + key, 'sha256': _sha(text), 'text': text}


def reviewer_route(binding, stage):
    """Whether an invocation is a reviewer turn whose Task section DevFlow owns."""
    return isinstance(binding, dict) and binding.get('role') != 'implementer' and stage in REVIEW_STAGES


def binding_brief(binding):
    return fixed_brief(str(binding.get('role', '')).removesuffix('-reviewer'), binding.get('perspective'))


def host_prompt_disclosure(request):
    """``{'sha256': ...}`` of a host-supplied prompt (an empty string included), else None. The text is never kept."""
    if not isinstance(request, dict) or 'prompt' not in request:
        return None
    value = request['prompt']
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False)
    return {'sha256': _sha(text)}


def receipt_fields(brief, ignored):
    """The fields a reviewer receipt records: the brief's id and hash, and the host-prompt disclosure when present."""
    return {'reviewer_brief': {'id': brief['id'], 'sha256': brief['sha256']},
            **({'host_prompt_ignored': dict(ignored)} if ignored else {})}
