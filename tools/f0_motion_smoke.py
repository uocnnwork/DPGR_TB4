#!/usr/bin/env python3
"""Very short, attended TB4 velocity smoke test; always publish a stop command."""
import json
import math
import signal
import time

import rclpy
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy


def main():
    rclpy.init()
    node = rclpy.create_node('dpgr_f0_motion_smoke')
    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                     durability=DurabilityPolicy.VOLATILE)
    pub = node.create_publisher(Twist, '/robot4/cmd_vel_unstamped', qos)
    samples = []
    stopped = False

    def on_odom(msg):
        samples.append((time.monotonic(), msg.pose.pose.position.x,
                        msg.pose.pose.position.y, msg.twist.twist.linear.x))

    odom_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                          durability=DurabilityPolicy.TRANSIENT_LOCAL)
    node.create_subscription(Odometry, '/robot4/odom', on_odom, odom_qos)

    def stop(*_):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        deadline = time.monotonic() + 20
        while rclpy.ok() and len(samples) < 3 and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.1)
        if len(samples) < 3:
            raise RuntimeError('No live odometry; motion was not started')
        before = samples[-1]
        cmd = Twist()
        cmd.linear.x = 0.03  # m/s, below the proposed 0.05 m/s cap
        start = time.monotonic()
        while rclpy.ok() and not stopped and time.monotonic() - start < 0.75:
            pub.publish(cmd)
            rclpy.spin_once(node, timeout_sec=0.1)
        stop()
        print(json.dumps({'command_mps': 0.03, 'command_duration_s': time.monotonic()-start,
                          'odom_samples': len(samples),
                          'displacement_m': math.hypot(samples[-1][1]-before[1],
                                                        samples[-1][2]-before[2]),
                          'peak_reported_speed_mps': max(abs(x[3]) for x in samples),
                          'motion_started': True}), flush=True)
    finally:
        zero = Twist()
        until = time.monotonic() + 2.0
        while rclpy.ok() and time.monotonic() < until:
            pub.publish(zero)
            rclpy.spin_once(node, timeout_sec=0.1)
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
