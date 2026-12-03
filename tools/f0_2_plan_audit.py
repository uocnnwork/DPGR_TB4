#!/usr/bin/env python3
"""Read-only Nav2 plan check against the DPGR polygon and occupancy map."""
import argparse
import json
import math
from pathlib import Path

import rclpy
from action_msgs.msg import GoalStatus
from nav2_msgs.action import ComputePathToPose
from rclpy.action import ActionClient
import yaml

from dpgr_tb4.motion import Arena


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--robot', type=int, choices=range(1, 6), required=True)
    parser.add_argument('--x', type=float, required=True)
    parser.add_argument('--y', type=float, required=True)
    parser.add_argument('--yaw', type=float, required=True)
    parser.add_argument('--arena', type=Path, required=True)
    args = parser.parse_args()
    config = yaml.safe_load(args.arena.read_text())
    path = Path(config['map_yaml'])
    if not path.is_absolute():
        candidates = [args.arena.resolve().parent.parent / path,
                      Path.home() / 'DPGR_TB4' / path]
        path = next((item for item in candidates if item.is_file()), candidates[0])
    config['map_yaml'] = str(path)
    arena = Arena(config)
    rclpy.init()
    node = rclpy.create_node(f'dpgr_plan_audit_r{args.robot}')
    client = ActionClient(node, ComputePathToPose,
                          f'/robot{args.robot}/compute_path_to_pose')
    try:
        if not client.wait_for_server(timeout_sec=15):
            raise RuntimeError('planner unavailable')
        goal = ComputePathToPose.Goal()
        goal.goal.header.frame_id = 'map'
        goal.goal.header.stamp = node.get_clock().now().to_msg()
        goal.goal.pose.position.x = args.x
        goal.goal.pose.position.y = args.y
        goal.goal.pose.orientation.z = math.sin(args.yaw / 2)
        goal.goal.pose.orientation.w = math.cos(args.yaw / 2)
        goal.use_start = False
        request = client.send_goal_async(goal)
        rclpy.spin_until_future_complete(node, request, timeout_sec=15)
        if not request.done() or not request.result().accepted:
            raise RuntimeError('planner rejected goal')
        result = request.result().get_result_async()
        rclpy.spin_until_future_complete(node, result, timeout_sec=20)
        if not result.done() or result.result().status != GoalStatus.STATUS_SUCCEEDED:
            raise RuntimeError('planner failed')
        points = [(pose.pose.position.x, pose.pose.position.y)
                  for pose in result.result().result.path.poses]
        safe = arena.path_valid(points)
        length = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
        print(json.dumps({'robot': args.robot, 'safe': safe,
                          'points': len(points), 'length_m': round(length, 3),
                          'goal': [args.x, args.y, args.yaw]}))
        return 0 if safe else 2
    finally:
        client.destroy()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    raise SystemExit(main())
