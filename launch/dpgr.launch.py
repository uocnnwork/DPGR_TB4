"""One agent per robot; config paths and IDs are explicit launch arguments."""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    args = [DeclareLaunchArgument(name) for name in
            ('robot_id', 'run_id', 'robots_config', 'arena_config', 'runtime_config')]
    return LaunchDescription(args + [Node(
        package='dpgr_tb4', executable='dpgr_agent', name='dpgr_agent', output='screen',
        parameters=[{'robot_id': LaunchConfiguration('robot_id'),
                     'run_id': LaunchConfiguration('run_id'),
                     'robots_config': LaunchConfiguration('robots_config'),
                     'arena_config': LaunchConfiguration('arena_config'),
                     'runtime_config': LaunchConfiguration('runtime_config')}])])
