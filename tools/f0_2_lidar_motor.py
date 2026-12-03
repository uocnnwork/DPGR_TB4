#!/usr/bin/env python3
"""Call the TurtleBot 4 LiDAR motor service; never commands the mobile base."""
import argparse
import json
import time

import rclpy
from std_srvs.srv import Empty


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--robot', type=int, choices=range(1, 6), required=True)
    p.add_argument('--action', choices=('start', 'stop'), required=True)
    a = p.parse_args()
    rclpy.init()
    node = rclpy.create_node(f'dpgr_lidar_motor_r{a.robot}')
    service = f'/robot{a.robot}/{a.action}_motor'
    client = node.create_client(Empty, service)
    try:
        if not client.wait_for_service(timeout_sec=8.0):
            raise RuntimeError(f'service unavailable: {service}')
        future = client.call_async(Empty.Request())
        deadline = time.monotonic() + 12.0
        while not future.done() and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.2)
        if not future.done():
            raise TimeoutError(f'service timed out: {service}')
        future.result()
        print(json.dumps({'service': service, 'success': True}))
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
