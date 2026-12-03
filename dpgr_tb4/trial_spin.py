"""Guarded in-place turn used only by the three-frame intra-group smoke run."""
import math
import time

from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from sensor_msgs.msg import LaserScan
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy


class TrialSpin:
    def __init__(self, node, robot_id, angular_speed=0.12, duration_s=3.0,
                 min_clearance_m=0.8):
        if robot_id not in ('R3', 'R5') or not 0 < angular_speed <= 0.15 or not 0 < duration_s <= 5:
            raise ValueError('trial spin only supports bounded R3/R5 rotation')
        self.node = node
        self.robot_id = robot_id
        self.topic_prefix = f'/robot{robot_id[1:]}'
        self.speed = angular_speed
        self.duration = duration_s
        self.clearance = min_clearance_m
        self.odom = None
        self.scan = None
        qos = QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT,
                         durability=DurabilityPolicy.VOLATILE)
        self.publisher = node.create_publisher(Twist, self.topic_prefix + '/cmd_vel_unstamped', qos)
        node.create_subscription(Odometry, self.topic_prefix + '/odom', self._odom, qos)
        node.create_subscription(LaserScan, self.topic_prefix + '/scan', self._scan, qos)

    @staticmethod
    def _yaw(orientation):
        return math.atan2(2 * (orientation.w * orientation.z +
                               orientation.x * orientation.y),
                          1 - 2 * (orientation.y ** 2 + orientation.z ** 2))

    def _odom(self, msg):
        self.odom = (time.monotonic(), self._yaw(msg.pose.pose.orientation),
                     msg.twist.twist.angular.z)

    def _scan(self, msg):
        valid = [r for r in msg.ranges if math.isfinite(r) and
                 msg.range_min < r < msg.range_max]
        self.scan = (time.monotonic(), min(valid) if valid else 0.0)

    def _safe(self):
        now = time.monotonic()
        if not self.odom or not self.scan or now - self.odom[0] > 0.6 or now - self.scan[0] > 0.6:
            raise RuntimeError('spin requires fresh odometry and LiDAR')
        if self.scan[1] < self.clearance:
            raise RuntimeError('spin clearance below threshold')

    def execute(self, stop_event):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            try:
                self._safe()
                break
            except RuntimeError:
                if stop_event.wait(.1):
                    raise RuntimeError('spin interrupted before start')
        self._safe()
        publishers = self.node.get_publishers_info_by_topic(self.topic_prefix + '/cmd_vel_unstamped')
        allowed = {self.node.get_name(), 'zenoh_bridge_ros2dds'}
        if not publishers or any(p.node_name not in allowed for p in publishers):
            raise RuntimeError('another velocity command publisher is active')
        if abs(self.odom[2]) > .05:
            raise RuntimeError(f'{self.robot_id} is already rotating')
        before = self.odom[1]
        began = time.monotonic()
        command = Twist()
        command.angular.z = self.speed
        try:
            while time.monotonic() - began < self.duration:
                if stop_event.is_set():
                    raise RuntimeError('spin interrupted')
                self._safe()
                self.publisher.publish(command)
                time.sleep(.08)
        finally:
            zero = Twist()
            for _ in range(15):
                self.publisher.publish(zero)
                time.sleep(.08)
        self._safe()
        delta = (self.odom[1] - before + math.pi) % (2 * math.pi) - math.pi
        if abs(delta) < .12:
            raise RuntimeError('odometry did not confirm the turn')
        return {'angle_rad': round(delta, 3), 'duration_s': round(time.monotonic()-began, 3),
                'min_clearance_m': round(self.scan[1], 3)}
