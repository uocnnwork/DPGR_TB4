"""Pose/waypoint adapter. Movement is gated by a measured arena and fresh pose."""
import math
import random
import time
from pathlib import Path

import yaml


def point_inside(point, polygon):
    x, y = point
    inside = False
    for i, (xi, yi) in enumerate(polygon):
        xj, yj = polygon[i - 1]
        if (yi > y) != (yj > y) and x < xi + (y - yi) * (xj - xi) / (yj - yi):
            inside = not inside
    return inside


def distance_to_segment(point, start, end):
    px, py = point
    ax, ay = start
    bx, by = end
    dx, dy = bx - ax, by - ay
    t = max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy))) \
        if dx or dy else 0
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


class OccupancyMap:
    """Read the selected ROS occupancy PGM and reject non-free waypoint disks."""

    def __init__(self, map_yaml):
        spec = yaml.safe_load(Path(map_yaml).read_text())
        self.resolution = float(spec['resolution'])
        self.origin_x, self.origin_y = map(float, spec['origin'][:2])
        if self.resolution <= 0 or spec.get('mode') != 'trinary':
            raise ValueError('unsupported occupancy map')
        data = (Path(map_yaml).parent / spec['image']).read_bytes()
        # map_saver writes a binary P5 image. Reject other encodings rather
        # than interpreting an unexpected map as free floor.
        parts = data.split(b'\n', 3)
        if len(parts) != 4 or parts[0] != b'P5' or parts[2] != b'255':
            raise ValueError('expected 8-bit P5 occupancy map')
        self.width, self.height = map(int, parts[1].split())
        self.pixels = parts[3]
        if self.width <= 0 or self.height <= 0 or len(self.pixels) != self.width * self.height:
            raise ValueError('occupancy map dimensions mismatch')

    def free_disk(self, point, radius_m):
        x, y = point
        col = int(round((x - self.origin_x) / self.resolution))
        row = self.height - 1 - int(round((y - self.origin_y) / self.resolution))
        radius_px = math.ceil(radius_m / self.resolution)
        # Include cell half-diagonal so a goal cannot graze an occupied cell.
        limit_sq = (radius_m / self.resolution + math.sqrt(0.5)) ** 2
        for dy in range(-radius_px - 1, radius_px + 2):
            for dx in range(-radius_px - 1, radius_px + 2):
                if dx * dx + dy * dy > limit_sq:
                    continue
                px, py = col + dx, row + dy
                if px < 0 or px >= self.width or py < 0 or py >= self.height:
                    return False
                if self.pixels[py * self.width + px] < 250:
                    return False
        return True


class Arena:
    def __init__(self, config):
        self.polygon = config['polygon_m']
        self.forbidden = config.get('forbidden_polygons_m') or []
        self.clearance = config['robot_radius_m'] + config['safety_margin_m']
        if len(self.polygon) < 3 or self.clearance <= 0:
            raise ValueError('unmeasured or unsafe arena')
        map_name = config.get('map_yaml')
        self.occupancy = OccupancyMap(
            Path(__file__).resolve().parents[1] / map_name) if map_name else None

    def valid(self, point):
        if not point_inside(point, self.polygon):
            return False
        if any(point_inside(point, p) for p in self.forbidden):
            return False
        for polygon in [self.polygon, *self.forbidden]:
            for i, vertex in enumerate(polygon):
                if distance_to_segment(point, vertex, polygon[i - 1]) < self.clearance:
                    return False
        if self.occupancy is not None and not self.occupancy.free_disk(point, self.clearance):
            return False
        return True

    def sample(self, rng):
        x_values, y_values = zip(*self.polygon)
        for _ in range(1000):
            point = (rng.uniform(min(x_values), max(x_values)),
                     rng.uniform(min(y_values), max(y_values)))
            if self.valid(point):
                return point
        raise RuntimeError('arena has no sampled safe waypoint')

    def path_valid(self, points, step_m=0.025):
        if not points or step_m <= 0:
            return False
        if not self.valid(points[0]):
            return False
        for start, end in zip(points, points[1:]):
            distance = math.dist(start, end)
            count = max(1, math.ceil(distance / step_m))
            for index in range(1, count + 1):
                ratio = index / count
                point = (start[0] + ratio * (end[0] - start[0]),
                         start[1] + ratio * (end[1] - start[1]))
                if not self.valid(point):
                    return False
        return True

    def sample_near(self, rng, center, min_step_m, max_step_m, heading=None):
        if not self.valid(center) or not 0 < min_step_m <= max_step_m:
            raise ValueError('invalid safe waypoint origin or step limits')
        for _ in range(200):
            angle = (rng.uniform(-math.pi, math.pi) if heading is None else
                     heading + rng.uniform(-math.pi / 3, math.pi / 3))
            distance = rng.uniform(min_step_m, max_step_m)
            point = (center[0] + distance * math.cos(angle),
                     center[1] + distance * math.sin(angle))
            if self.path_valid((center, point)):
                return point
        raise RuntimeError('no nearby safe waypoint')


class PoseState:
    def __init__(self, frame_id, max_age_s, max_covariance_xy_m2):
        self.frame_id, self.max_age_s = frame_id, max_age_s
        self.max_covariance_xy_m2 = max_covariance_xy_m2
        self.pose = None
        self.updated_monotonic = 0
        self.covariance_xy = float('inf')
        self.covariance_updated_monotonic = 0
        self.velocity = (0.0, 0.0)
        self.yaw = None

    def update(self, frame_id, x, y, covariance_xy):
        if frame_id != self.frame_id or covariance_xy < 0 or not all(
            math.isfinite(v) for v in (x, y, covariance_xy)):
            return False
        now = time.monotonic()
        if self.pose is not None and 0.2 <= now - self.updated_monotonic <= 10:
            dt = now - self.updated_monotonic
            vx, vy = (x - self.pose[0]) / dt, (y - self.pose[1]) / dt
            self.velocity = (vx, vy) if math.hypot(vx, vy) <= 0.5 else (0.0, 0.0)
        self.pose = (float(x), float(y))
        self.covariance_xy = float(covariance_xy)
        self.updated_monotonic = now
        self.covariance_updated_monotonic = now
        return True

    def refresh_tf(self, x, y, yaw=None):
        if not all(math.isfinite(v) for v in (x, y)) or (
                yaw is not None and not math.isfinite(yaw)):
            return False
        self.pose = (float(x), float(y))
        if yaw is not None:
            self.yaw = float(yaw)
        self.updated_monotonic = time.monotonic()
        return True

    def covariance_current(self, max_age_s=30):
        return (self.covariance_updated_monotonic > 0 and
                time.monotonic() - self.covariance_updated_monotonic <= max_age_s)

    def trustworthy(self):
        return bool(self.pose is not None and
                time.monotonic() - self.updated_monotonic <= self.max_age_s and
                self.covariance_current() and
                self.covariance_xy <= self.max_covariance_xy_m2)
