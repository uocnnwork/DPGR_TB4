#!/usr/bin/env python3
"""Request a stationary AMCL update and capture covariance with subscription active."""
import argparse
import json
import math
import time

import rclpy
from geometry_msgs.msg import PoseWithCovarianceStamped
from rclpy.qos import QoSProfile, ReliabilityPolicy
from std_srvs.srv import Empty


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--robot', type=int, choices=range(1, 6), required=True)
    parser.add_argument('--duration', type=float, default=8.0)
    args = parser.parse_args()
    if not 2 <= args.duration <= 30:
        parser.error('duration must be within 2–30 s')

    rclpy.init()
    node = rclpy.create_node(f'dpgr_amcl_covariance_r{args.robot}')
    latest = []
    topic = f'/robot{args.robot}/amcl_pose'
    subscription = node.create_subscription(
        PoseWithCovarianceStamped, topic, lambda message: latest.append((time.time(), message)),
        QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE))
    client = node.create_client(Empty, f'/robot{args.robot}/request_nomotion_update')
    try:
        available = client.wait_for_service(timeout_sec=min(5, args.duration))
        if available:
            future = client.call_async(Empty.Request())
        else:
            future = None
        deadline = time.monotonic() + args.duration
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.2)
        result = {'robot': args.robot, 'service_available': available,
                  'service_accepted': future is not None and future.done() and future.exception() is None,
                  'pose_count': len(latest)}
        if latest:
            received_at, pose = latest[-1]
            covariance = pose.pose.covariance
            result['pose'] = {'x_m': pose.pose.pose.position.x,
                              'y_m': pose.pose.pose.position.y,
                              'covariance_xy_m2': covariance[0] + covariance[7],
                              'received_age_s': time.time() - received_at,
                              'frame_id': pose.header.frame_id}
            result['covariance_finite'] = math.isfinite(result['pose']['covariance_xy_m2'])
        print(json.dumps(result))
        return 0 if latest and available else 1
    finally:
        node.destroy_subscription(subscription)
        node.destroy_client(client)
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    raise SystemExit(main())
