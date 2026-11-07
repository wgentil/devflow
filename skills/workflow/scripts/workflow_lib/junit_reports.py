"""JUnit failure-phase classification from shipped and approved literal markers."""
import base64
import binascii
import json
from pathlib import Path
import xml.etree.ElementTree as ET
from .store import WorkflowError


def _markers(governing_receipt):
    definition = Path(__file__).resolve().parents[4] / 'definitions/junit-assertion-markers.json'
    value = json.loads(definition.read_text(encoding='utf-8'))
    if value.get('schema_version') != 1:
        raise WorkflowError('JUNIT_MARKERS_INVALID', 'Unsupported assertion-marker definition.')
    markers = list(value['assertion_markers'])
    for record in (governing_receipt or {}).get('files', {}).values():
        path = Path(record.get('path', ''))
        if path.suffix.lower() != '.json' or path.name in {'devflow-context.json', 'devflow-org.json'}:
            continue
        try:
            content = json.loads(base64.b64decode(record['content_base64'], validate=True))
        except (KeyError, ValueError, UnicodeError, binascii.Error) as exc:
            raise WorkflowError('JUNIT_MARKERS_INVALID', 'Approved governing JSON could not be decoded.') from exc
        if not isinstance(content, dict) or 'junit_assertion_markers' not in content:
            continue
        extension = content['junit_assertion_markers']
        if not isinstance(extension, list):
            raise WorkflowError('JUNIT_MARKERS_INVALID', 'junit_assertion_markers must be a list of literal strings.')
        markers.extend(extension)
    if not markers or any(not isinstance(marker, str) or not marker.strip() for marker in markers):
        raise WorkflowError('JUNIT_MARKERS_INVALID', 'Assertion markers must be nonempty literal strings.')
    return list(dict.fromkeys(markers))


def failure_phases(stdout, governing_receipt=None):
    """The outcome parser has already validated XML shape and unique case IDs."""
    markers = _markers(governing_receipt)
    phases = {}
    for case in ET.fromstring(stdout).findall('.//testcase'):
        identity = '.'.join(part for part in (case.get('classname'), case.get('name')) if part)
        phase = 'unknown'
        if case.find('error') is not None:
            phase = 'setup-or-runtime'
        else:
            for failure in case.findall('failure'):
                text = '\n'.join((failure.get('type', ''), failure.get('message', ''), ''.join(failure.itertext())))
                if any(marker in text for marker in markers):
                    phase = 'test-assertion'
                    break
        phases[identity] = phase
    return phases
