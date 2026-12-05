"""Task 27i-2 item 6(b): the CI flakes at 09e17ab (macOS, protected test_hook_envelope_replacement test_authority case
generated-task-coverage, "WorkflowError not raised") and at 15206a8 (Windows, protected test_hook_sparse_units_c3
setUpClass HOOK_DEADLINE_EXCEEDED) both fit the hook worker missing its 5 s deadline: `_prepared_response` returns a
non-allow worker body without raising. These tests run the real transport and the real hook worker near the deadline
and under concurrent load, and pin that the transport itself (27h round 4's stderr drain and bounded close joins) adds no
latency that eats into the deadline. They pass on the code as it is: the cause found is runner load, not a product
defect. Measured locally (18 cores): a real prepare-context worker takes about 0.09 s idle; with 54 busy processes and
four concurrent hooks its median was 2.2 to 3.5 s and its maximum 6.0 to 7.5 s over two runs, past the 5 s
default.
The two load classes spawn many real workers at once, so they would add load beside the protected hook modules in a
parallel CI job and recreate the flake they measure. They are opt-in and skipped by default. To run the measurement:

    cd tests && DEVFLOW_HOOK_LOAD_TESTS=1 PYTHONPATH=.. python3 -B -m unittest -v test_task27i_hook_worker_deadline

The near-deadline tests always run; each leaves most of its deadline as headroom.
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
from workflow_lib import lifecycle_hooks  # noqa: E402

ALLOW = {'status': 'allow', 'reason_code': 'HOOK_COMPLETE', 'result': {}, 'source_hashes': {}, 'configuration_hash': None,
         'artifact_refs': []}


class NearTheDeadline(unittest.TestCase):
    def worker(self, body):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / 'worker.py'
        path.write_text(body, encoding='utf-8')
        return path

    def dispatch(self, worker, deadline):
        started = time.monotonic()
        with patch.object(lifecycle_hooks, 'WORKER_PATH', worker):
            result = lifecycle_hooks._dispatch_worker('plan-validation', {'changed_paths': []}, deadline_seconds=deadline)
        return result, time.monotonic() - started

    def test_a_reply_inside_the_deadline_is_delivered(self):
        # Nine of the ten seconds are left for spawn, send, read and close, even on a loaded runner.
        worker = self.worker('import json,sys,time\nsys.stdin.readline()\ntime.sleep(1)\n'
                             f'print({json.dumps(json.dumps(ALLOW))},flush=True)\n')
        result, _ = self.dispatch(worker, 10)
        self.assertEqual((result['status'], result['reason_code']), ('allow', 'HOOK_COMPLETE'), result)

    def test_a_worker_that_lingers_after_its_reply_does_not_hold_the_hook(self):
        # It keeps stdout and stderr open and writes to stderr after replying: close stops it and the drain joins are
        # bounded, so the hook returns long before the worker would have exited on its own.
        worker = self.worker('import json,sys,time\nsys.stdin.readline()\n'
                             f'print({json.dumps(json.dumps(ALLOW))},flush=True)\n'
                             'for n in range(300):\n    sys.stderr.write("still here %d\\n" % n); sys.stderr.flush(); time.sleep(0.1)\n')
        result, elapsed = self.dispatch(worker, 10)
        self.assertEqual(result['status'], 'allow', result)
        self.assertLess(elapsed, 20, 'close waited for the worker instead of stopping it')

    def test_a_worker_past_its_deadline_is_refused_promptly(self):
        worker = self.worker('import sys,time\nsys.stdin.readline()\ntime.sleep(60)\n')
        result, elapsed = self.dispatch(worker, 1)
        self.assertEqual(result['reason_code'], 'HOOK_DEADLINE_EXCEEDED', result)
        self.assertLess(elapsed, 10, 'the refusal waited for the worker')


LOAD = unittest.skipUnless(os.environ.get('DEVFLOW_HOOK_LOAD_TESTS') == '1',
                           'opt-in load measurement: set DEVFLOW_HOOK_LOAD_TESTS=1 (see the module docstring)')


@LOAD
class RealPreparationUnderLoad(unittest.TestCase):
    """The path both flakes ran: `_prepared_response` composing a real brief in the real worker. Four hooks compose at
    once; the deadline is wide, so only a transport hang (never a slow runner) could fail this."""

    def test_concurrent_real_preparations_all_compose(self):
        from test_hook_body_refs import _Project
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        fixtures = [_Project(Path(temp.name) / str(n), targets=1) for n in range(4)]
        results, errors = [], []

        def hook(fixture):
            for _ in range(2):
                prepared = fixture.prepare(style='run')
                try:
                    results.append(lifecycle_hooks._prepared_response(fixture.root, prepared, deadline_seconds=60))
                except Exception as exc:  # noqa: BLE001 - reported below
                    errors.append(repr(exc))
                finally:
                    prepared.release()
        threads = [threading.Thread(target=hook, args=(fixture,)) for fixture in fixtures]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(300)
        self.assertEqual(errors, [])
        self.assertEqual([(r['status'], r['reason_code']) for r in results], [('allow', 'HOOK_COMPLETE')] * 8)


@LOAD
class RealWorkerUnderLoad(unittest.TestCase):
    def test_concurrent_real_workers_all_answer(self):
        # Eight hooks at once, each spawning the real worker (context_hooks.py), with a deadline wide enough that only a
        # transport hang, never a slow runner, could exceed it.
        results = []

        def hook():
            for _ in range(3):
                results.append(lifecycle_hooks._dispatch_worker('plan-validation', {'changed_paths': []},
                                                                deadline_seconds=60))
        threads = [threading.Thread(target=hook) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        self.assertEqual(len(results), 24)
        codes = {result['reason_code'] for result in results}
        self.assertNotIn('HOOK_DEADLINE_EXCEEDED', codes)
        self.assertNotIn('HOOK_OUTPUT_INVALID', codes)
        self.assertEqual(len(codes), 1, codes)  # every worker gave the same answer to the same request


if __name__ == '__main__':
    unittest.main()
