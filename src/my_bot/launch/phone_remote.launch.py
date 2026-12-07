import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    web_dir = os.path.join(get_package_share_directory('my_bot'), 'web')
    enable_detection = LaunchConfiguration('enable_detection')

    rosbridge = Node(
        package='rosbridge_server',
        executable='rosbridge_websocket',
        output='screen',
    )
    web = ExecuteProcess(
        cmd=['python3', '-m', 'http.server', '8000'],
        cwd=web_dir,
        output='screen',
    )
    video_server = Node(
        package='web_video_server',
        executable='web_video_server',
        name='web_video_server',
        parameters=[{
            'port': 8080,
            'default_stream_type': 'mjpeg',
        }],
        output='screen',
    )
    object_detection = Node(
        package='my_bot',
        executable='d455_object_detection.py',
        name='d455_object_detection',
        condition=IfCondition(enable_detection),
        output='screen',
    )

    return LaunchDescription([
        DeclareLaunchArgument(
            'enable_detection',
            default_value='true',
            description='Run YOLO26 object detection and publish /perception/debug_image'),
        rosbridge,
        web,
        video_server,
        object_detection,
    ])
