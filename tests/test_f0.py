"""Local checks for the F0 fail-closed gate; these are not robot evidence."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import f0


class F0Tests(unittest.TestCase):
    def test_placeholder_configuration_is_not_ready(self):
        robots, arena = f0.load_config()
        issues = f0.config_audit(robots, arena)
        self.assertNotIn('arena.polygon_m_unverified', issues)
        self.assertNotIn('R4.hostname_unverified', issues)
        self.assertNotIn('R4.camera_topic_unverified', issues)
        self.assertNotIn('R1.camera_topic_unverified', issues)
        self.assertIn('R4.pose_topic_unverified', issues)
        self.assertIn('R1.pose_topic_unverified', issues)

    def test_valid_geometry_then_outside_pose_rejected(self):
        robots, arena = f0.load_config()
        for i, robot in enumerate(robots['robots']):
            for key in f0.ROBOT_FIELDS:
                robot[key] = f'{key}-{i}'
        robots['software']['dpgr_revision'] = 'test-commit'
        robots['software']['turtlebot4_image'] = 'test-image'
        for key in f0.ARENA_FIELDS:
            arena[key] = 'map' if key == 'frame_id' else 1
        arena['polygon_m'] = [[0, 0], [10, 0], [10, 10], [0, 10]]
        arena['initial_pose'] = {r['robot_id']: [2, 2, 0] for r in robots['robots']}
        self.assertEqual(f0.config_audit(robots, arena), [])
        bad = copy.deepcopy(arena)
        bad['initial_pose']['R1'] = [20, 2, 0]
        self.assertIn('R1.initial_pose_outside_arena', f0.config_audit(robots, bad))

    def test_restore_audit_requires_same_identity_and_uuid(self):
        item = {'robot_id': 'R1', 'observed_hostname': 'tb4-1',
                'ready_for_radio_trial': True,
                'commands': {'active_connection_uuid': {'output': 'uuid-1'}}}
        with tempfile.TemporaryDirectory() as td:
            before = Path(td) / 'before.json'
            after = Path(td) / 'after.json'
            before.write_text(json.dumps(item))
            after.write_text(json.dumps(item))
            report = f0.restore_audit(before, after)
            self.assertTrue(report['passed'])
            self.assertFalse(report['watchdog_verified'])
            other = copy.deepcopy(item)
            other['commands']['active_connection_uuid']['output'] = 'uuid-2'
            after.write_text(json.dumps(other))
            self.assertFalse(f0.restore_audit(before, after)['passed'])


if __name__ == '__main__':
    unittest.main()
