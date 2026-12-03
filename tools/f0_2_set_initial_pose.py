#!/usr/bin/env python3
"""Publish an operator-measured initial AMCL pose; this never commands motion."""
import argparse
import math
import time

import rclpy
from geometry_msgs.msg import PoseWithCovarianceStamped
from rclpy.qos import QoSProfile, ReliabilityPolicy


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--robot', type=int, choices=range(1, 6), required=True)
    p.add_argument('--x', type=float, required=True)
    p.add_argument('--y', type=float, required=True)
    p.add_argument('--yaw', type=float, required=True, help='radians in map frame')
    p.add_argument('--xy-std', type=float, default=0.5,
                   help='initial x/y standard deviation in metres (default: 0.5)')
    a = p.parse_args()
    if not all(math.isfinite(v) for v in (a.x, a.y, a.yaw)):
        p.error('x/y/yaw must be finite')
    if not math.isfinite(a.xy_std) or not 0 < a.xy_std <= 2:
        p.error('xy-std must be in (0, 2]')
    rclpy.init()
    node = rclpy.create_node(f'dpgr_initial_pose_r{a.robot}')
    topic = f'/robot{a.robot}/initialpose'
    pub = node.create_publisher(PoseWithCovarianceStamped, topic,
                                QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE))
    try:
        deadline = time.monotonic() + 10.0
        while pub.get_subscription_count() == 0 and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.2)
        if pub.get_subscription_count() == 0:
            raise RuntimeError(f'no AMCL subscriber on {topic}; start localization first')
        msg = PoseWithCovarianceStamped()
        msg.header.frame_id = 'map'
        msg.pose.pose.position.x = a.x
        msg.pose.pose.position.y = a.y
        msg.pose.pose.orientation.z = math.sin(a.yaw / 2)
        msg.pose.pose.orientation.w = math.cos(a.yaw / 2)
        msg.pose.covariance[0] = a.xy_std ** 2
        msg.pose.covariance[7] = a.xy_std ** 2
        msg.pose.covariance[35] = (math.pi / 12) ** 2
        # Time zero asks TF for the latest available transform.  Stamping this
        # with "now" can be newer than the latest odom->base_link sample, which
        # made AMCL reject R2's initial pose with future extrapolation.
        for _ in range(3):
            pub.publish(msg)
            rclpy.spin_once(node, timeout_sec=0.3)
        print(f'published {topic}: x={a.x}, y={a.y}, yaw={a.yaw} rad')
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
