"""R5 diagnostic Nav2 launch with scan message-filter INFO suppressed.

Run only for stationary stream audits; this file does not bridge commands.
"""
import os

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, GroupAction, IncludeLaunchDescription, OpaqueFunction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import PushRosNamespace, SetRemap


def launch_setup(context, *args, **kwargs):
    namespace = LaunchConfiguration('namespace').perform(context)
    namespace_path = '/' + namespace.lstrip('/') if namespace else ''
    nav2_file = os.path.join(os.path.dirname(__file__), 'nav2_f0_2_navigation_r5.launch.py')
    return [GroupAction([
        PushRosNamespace(namespace),
        SetRemap(namespace_path + '/global_costmap/scan', namespace_path + '/scan'),
        SetRemap(namespace_path + '/local_costmap/scan', namespace_path + '/scan'),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(nav2_file),
            launch_arguments={
                'use_sim_time': LaunchConfiguration('use_sim_time'),
                'params_file': LaunchConfiguration('params_file'),
                'use_composition': 'False',
                'namespace': namespace_path,
                'log_level': 'warn',
            }.items(),
        ),
    ])]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('namespace', default_value='robot5'),
        DeclareLaunchArgument('params_file'),
        DeclareLaunchArgument('use_sim_time', default_value='false'),
        OpaqueFunction(function=launch_setup),
    ])
