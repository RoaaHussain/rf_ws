import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription, TimerAction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import Node


def generate_launch_description():
    my_bot = get_package_share_directory('my_bot')
    slam = get_package_share_directory('slam_toolbox')
    nav2 = get_package_share_directory('nav2_bringup')

    def include(path, args=None):
        return IncludeLaunchDescription(
            PythonLaunchDescriptionSource(path),
            launch_arguments=(args or {}).items(),
        )

    # 1) Robot: robot_state_publisher + ros2_control + diff_cont (t = 0 s)
    robot = include(os.path.join(my_bot, 'launch', 'launch_robot.launch.py'))

    # 2) Phone remote: rosbridge (port 9090) + web page server (t = 0 s)
    phone = include(os.path.join(my_bot, 'launch', 'phone_remote.launch.py'))

    # 3) LiDAR (t = 4 s, after ros2_control is up)
    lidar = TimerAction(period=20.0, actions=[
        include(os.path.join(my_bot, 'launch', 'rplidar.launch.py')),
    ])

    # 4) twist_mux -> twist_stamper (t = 6 s)
    twist_mux = Node(
        package='twist_mux',
        executable='twist_mux',
        parameters=[os.path.join(my_bot, 'config', 'twist_mux.yaml')],
        remappings=[('cmd_vel_out', 'diff_cont/cmd_vel_unstamped')],
    )
    twist_stamper = Node(
        package='twist_stamper',
        executable='twist_stamper',
        remappings=[
            ('cmd_vel_in', 'diff_cont/cmd_vel_unstamped'),
            ('cmd_vel_out', 'diff_cont/cmd_vel'),
        ],
    )
    mux = TimerAction(period=25.0, actions=[twist_mux, twist_stamper])

    # 5) SLAM (t = 10 s, needs LiDAR and odometry)
    slam_launch = TimerAction(period=30.0, actions=[
        include(
            os.path.join(slam, 'launch', 'online_async_launch.py'),
            {
                'params_file': os.path.join(
                    my_bot, 'config', 'mapper_params_online_async.yaml'),
                'use_sim_time': 'false',
            },
        ),
    ])

    # 6) Nav2 (t = 15 s, needs the map from SLAM)
    nav2_launch = TimerAction(period=35.0, actions=[
        include(
            os.path.join(nav2, 'launch', 'navigation_launch.py'),
            {'use_sim_time': 'false'},
        ),
    ])

    return LaunchDescription([robot, phone, lidar, mux, slam_launch, nav2_launch])
