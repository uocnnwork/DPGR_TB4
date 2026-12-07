"""Project-local map/AMCL launcher for Fast DDS bond recovery.

Lifecycle transitions are issued explicitly after both processes exist. This
avoids relying on the short heartbeat deadline during R1 preflight.
"""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from nav2_common.launch import RewrittenYaml
from launch_ros.descriptions import ParameterFile


def generate_launch_description():
    namespace = LaunchConfiguration('namespace')
    map_file = LaunchConfiguration('map')
    params_file = LaunchConfiguration('params_file')
    configured = ParameterFile(
        RewrittenYaml(source_file=params_file, root_key=namespace,
                      param_rewrites={}, convert_types=True),
        allow_substs=True)
    remaps = [('/tf', 'tf'), ('/tf_static', 'tf_static')]
    return LaunchDescription([
        DeclareLaunchArgument('namespace', default_value='robot1'),
        DeclareLaunchArgument('map'),
        DeclareLaunchArgument('params_file', default_value=(
            '/opt/ros/jazzy/share/turtlebot4_navigation/config/localization.yaml')),
        Node(package='nav2_map_server', executable='map_server',
             namespace=namespace, name='map_server', output='screen',
             parameters=[configured, {'yaml_filename': map_file}], remappings=remaps),
        Node(package='nav2_amcl', executable='amcl', namespace=namespace,
             name='amcl', output='screen', parameters=[configured], remappings=remaps),
    ])
