#!/usr/bin/env python3
"""Delay LiDAR delivery to SLAM while preserving measurement timestamps."""
import collections
import time
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import LaserScan

class ScanDelay(Node):
    def __init__(self):
        super().__init__('dpgr_scan_delay', namespace='/robot5')
        self.delay_s = 0.6
        self.pending = collections.deque(maxlen=40)
        self.seen = collections.deque(maxlen=80)
        qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
        self.publisher = self.create_publisher(LaserScan, 'dpgr/scan_delayed', qos)
        self.create_subscription(LaserScan, 'scan', self.receive, qos)
        self.create_timer(0.02, self.flush)

    def receive(self, msg):
        stamp = (msg.header.stamp.sec, msg.header.stamp.nanosec)
        if stamp in self.seen:
            return
        self.seen.append(stamp)
        self.pending.append((time.monotonic(), msg))

    def flush(self):
        while self.pending and time.monotonic() - self.pending[0][0] >= self.delay_s:
            _, msg = self.pending.popleft()
            self.publisher.publish(msg)

def main():
    rclpy.init()
    node = ScanDelay()
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        rclpy.shutdown()

if __name__ == '__main__':
    main()
