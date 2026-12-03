"""R5-only Nav2 composition trial; no changes to R2/R3 profiles."""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, GroupAction, IncludeLaunchDescription, OpaqueFunction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node, PushRosNamespace, SetRemap


ARGUMENTS = [
    DeclareLaunchArgument('use_sim_time', default_value='false', choices=['true', 'false']),
    DeclareLaunchArgument('params_file', default_value=PathJoinSubstitution([
        get_package_share_directory('turtlebot4_navigation'), 'config', 'nav2.yaml'])),
    DeclareLaunchArgument('namespace', default_value=''),
]


def launch_setup(context, *args, **kwargs):
    namespace = LaunchConfiguration('namespace')
    namespace_str = namespace.perform(context).lstrip('/')
    nav_launch = os.path.join(os.path.dirname(__file__), 'nav2_f0_2_navigation_r5.launch.py')
    group = GroupAction([
        PushRosNamespace(namespace),
        SetRemap('/' + namespace_str + '/global_costmap/scan', '/' + namespace_str + '/scan'),
        SetRemap('/' + namespace_str + '/local_costmap/scan', '/' + namespace_str + '/scan'),
        Node(package='rclcpp_components', executable='component_container_mt',
             name='nav2_container', output='screen'),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(nav_launch),
            launch_arguments={
                'use_sim_time': LaunchConfiguration('use_sim_time'),
                'params_file': LaunchConfiguration('params_file').perform(context),
                'use_composition': 'True',
                'container_name': 'nav2_container',
                'namespace': '/' + namespace_str,
            }.items(),
        ),
    ])
    return [group]


def generate_launch_description():
    return LaunchDescription(ARGUMENTS + [OpaqueFunction(function=launch_setup)])
