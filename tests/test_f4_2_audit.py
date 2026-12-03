"""Mutation tests: an apparently successful run must not hide false success."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from f4_2_audit import audit


SOURCE = (Path(__file__).resolve().parents[1] / 'evidence/f2_3_20261122'
          / 'f23-move-20261122c')


class F42AuditTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.run = Path(self.temporary.name) / SOURCE.name
        shutil.copytree(SOURCE, self.run, ignore=shutil.ignore_patterns('*.worker.log'))

    def change(self, rid, event, mutate, update_collection_hash=True):
        path = self.run / rid / 'events.jsonl'
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        match = next(row for row in rows if row['event'] == event)
        mutate(match)
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        if update_collection_hash:
            report_path = self.run / 'collection-audit.json'
            report = json.loads(report_path.read_text())
            report['robots'][rid]['hashes']['events.jsonl'] = hashlib.sha256(
                path.read_bytes()).hexdigest()
            report_path.write_text(json.dumps(report) + '\n')

    def test_original_run_proves_ack_and_move(self):
        result = audit(self.run)
        self.assertTrue(result['passed'], result['issues'])
        self.assertEqual(result['images']['ack_proven'], 17)
        self.assertEqual(result['moves']['move_image_proven'], 1)

    def test_tampered_log_detected_by_collection_hash(self):
        self.change('R5', 'IMAGE_ACK', lambda row: row.update(job_id='forged'), False)
        self.assertIn('R5:collected_hash_changed', audit(self.run)['issues'])

    def test_false_app_ack_rejected_even_with_recomputed_hash(self):
        self.change('R5', 'IMAGE_ACK', lambda row: row.update(job_id='forged'))
        self.assertTrue(any('ack_without_local_job' in item for item in audit(self.run)['issues']))

    def test_detach_before_permit_rejected(self):
        self.change('R5', 'MOVE_PERMIT_RX', lambda row: row.update(event='MOVE_COMMIT_RX'))
        self.assertTrue(any('move_detach_without_full_authorization' in item
                            for item in audit(self.run)['issues']))

    def test_inter_group_image_rejected(self):
        self.change('R1', 'GROUP_OBSERVED',
                    lambda row: row.update(group_id='forged-other-group'))
        self.assertTrue(any('inter_group_image' in item for item in audit(self.run)['issues']))

    def test_unmatched_sd_response_rejected(self):
        self.change('R2', 'SD_RESPONSE_MATCHED',
                    lambda row: row.update(message_id='forged'))
        self.assertTrue(any('sd_match_without_rx' in item for item in audit(self.run)['issues']))


if __name__ == '__main__':
    unittest.main()
