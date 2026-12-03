#!/usr/bin/env python3
"""Ask AMCL for a scan update while the robot remains stationary."""
import argparse
import sys
import time

import rclpy
from std_srvs.srv import Empty


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--robot', type=int, choices=range(1, 6), required=True)
    parser.add_argument('--timeout', type=float, default=8.0)
    args = parser.parse_args()
    if not 0 < args.timeout <= 30:
        parser.error('timeout must be in (0, 30]')
    rclpy.init()
    node = rclpy.create_node(f'dpgr_nomotion_r{args.robot}')
    try:
        name = f'/robot{args.robot}/request_nomotion_update'
        client = node.create_client(Empty, name)
        if not client.wait_for_service(timeout_sec=args.timeout):
            print(f'{name}: unavailable', file=sys.stderr)
            return 1
        future = client.call_async(Empty.Request())
        deadline = time.monotonic() + args.timeout
        while not future.done() and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.2)
        if not future.done() or future.exception():
            print(f'{name}: no successful response', file=sys.stderr)
            return 1
        print(f'{name}: accepted')
        return 0
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    raise SystemExit(main())
