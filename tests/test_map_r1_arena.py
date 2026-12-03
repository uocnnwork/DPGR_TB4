"""The operator-selected map and mobility polygon must fail closed."""
import math
import random
import unittest
from pathlib import Path

import yaml

from dpgr_tb4.config import Settings
from dpgr_tb4.motion import Arena, PoseState, point_inside


ROOT = Path(__file__).resolve().parents[1]


class MapR1ArenaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.arena = Arena(yaml.safe_load((ROOT / 'config/arena.yaml').read_text()))

    def test_selected_map_and_boundary(self):
        self.assertEqual(self.arena.occupancy.width, 374)
        self.assertEqual(self.arena.occupancy.height, 561)
        self.assertTrue(self.arena.valid((-3.0, 0.0)))
        self.assertFalse(self.arena.valid((0.5, 0.0)))
        self.assertFalse(self.arena.valid((-0.143, 0.083)))

    def test_nonfree_map_cell_inside_polygon_is_rejected(self):
        point = (-7.75, 8.65)
        self.assertTrue(point_inside(point, self.arena.polygon))
        self.assertFalse(self.arena.valid(point))

    def test_random_waypoints_remain_safe(self):
        rng = random.Random(20261127)
        self.assertTrue(all(self.arena.valid(self.arena.sample(rng))
                            for _ in range(100)))

    def test_nearby_waypoints_and_complete_path(self):
        origin = (-3.7, 4.0)
        rng = random.Random(31)
        for _ in range(100):
            goal = self.arena.sample_near(rng, origin, 0.3, 1.0)
            self.assertTrue(0.3 <= math.dist(origin, goal) <= 1.0)
            self.assertTrue(self.arena.path_valid((origin, goal)))
        forward = self.arena.sample_near(rng, origin, 0.3, 0.42, heading=1.1)
        bearing = math.atan2(forward[1] - origin[1], forward[0] - origin[0])
        self.assertLessEqual(abs(bearing - 1.1), math.pi / 3)
        # A detour through a mapped obstacle cannot pass merely because its
        # endpoint is inside the selected polygon.
        self.assertFalse(self.arena.path_valid(((-7.75, 8.4), (-7.75, 8.9))))

    def test_pose_gate_rejects_excess_covariance(self):
        pose = PoseState('map', 2, 0.5)
        self.assertTrue(pose.update('map', -3.7, 4.0, 0.524))
        self.assertFalse(pose.trustworthy())
        self.assertTrue(pose.update('map', -3.7, 4.0, 0.408))
        self.assertTrue(pose.trustworthy())
        self.assertTrue(pose.refresh_tf(-3.6, 4.1))
        self.assertEqual(pose.pose, (-3.6, 4.1))
        self.assertIs(type(pose.trustworthy()), bool)

    def test_installed_agent_gets_absolute_selected_map(self):
        settings = Settings.read('R1', 'map_r1_test',
                                 ROOT / 'config/robots.yaml',
                                 ROOT / 'config/arena.yaml',
                                 ROOT / 'config/runtime.yaml')
        self.assertEqual(Path(settings.arena['map_yaml']), ROOT / 'maps/map_r1.yaml')
        self.assertTrue(Arena(settings.arena).valid((-3.0, 0.0)))
        self.assertEqual(settings.config_hashes['map_yaml'][:12], '7feb2c39a0d7')


if __name__ == '__main__':
    unittest.main()
