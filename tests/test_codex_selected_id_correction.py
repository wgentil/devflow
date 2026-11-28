"""One additive target; original pinned verification files remain unchanged."""
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/workflow/scripts'))
from workflow_lib import adversarial_reviews,native_runtime,sqlite_store,store
from control_store_fixtures import legacy_root
import test_codex_report_phases as phases
import test_codex_report_phase_corrections as fixtures
from host_isolation import isolate_hosts

class SelectedIdCorrectionTests(unittest.TestCase):
    def setUp(self):
        isolate_hosts(self)

    def test_selected_surrogate_id_is_lossless_terminal_and_replayable(self):
        selected_id='owned-\ud800-id-\udfff'
        values=[phases.item(selected_id,phases.FINAL,'final_answer')]
        for initialize in (legacy_root,sqlite_store.initialize_store):
            with self.subTest(storage=initialize.__name__):
                helper=fixtures.CodexReportCorrectionTests()
                self.addCleanup(helper.doCleanups)
                owned=helper.owned_review(initialize,values)
                problem=None
                try:receipt=helper.call(owned)
                except UnicodeError as error:problem=type(error).__name__
                self.assertIsNone(problem,'Selected ID must not prevent a durable terminal receipt.')
                self.assertEqual(receipt['status'],'allow')
                run=store.read_state(owned[1])['data']['runs']['run']
                self.assertEqual(run['native_invocations']['specialist']['status'],'completed')
                self.assertEqual(run['effects']['specialist']['status'],'completed')
                self.assertEqual(run['model_receipts']['specialist'],receipt)
                selection=receipt['report_selection']
                self.assertEqual(selection['selected_item_id_encoding'],'json-string-ascii')
                self.assertEqual(json.loads(selection['selected_item_id']),selected_id)
                selection['selected_item_id'].encode('ascii')
                self.assertEqual(native_runtime.inspect_agent_messages(owned[1],receipt)['items'],values)
                self.assertEqual((owned[1]/receipt['output_ref']).read_bytes(),phases.FINAL.encode())
                self.assertEqual(receipt['review_report_hash'],adversarial_reviews.semantic_report_hash(phases.REPORT))
                self.assertTrue(owned[3].closed)
                requests=list(owned[3].rpc.requests)
                replay=helper.call(owned)
                self.assertTrue(replay.pop('replayed'))
                self.assertEqual(replay,receipt)
                self.assertEqual(owned[3].rpc.requests,requests,'Replay must not relaunch transport.')
