import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, TimerAction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    my_bot = get_package_share_directory('my_bot')
    slam = get_package_share_directory('slam_toolbox')
    nav2 = get_package_share_directory('nav2_bringup')
    use_realsense = LaunchConfiguration('use_realsense')
    use_realsense_scan = LaunchConfiguration('use_realsense_scan')

    def include(path, args=None):
        return IncludeLaunchDescription(
            PythonLaunchDescriptionSource(path),
            launch_arguments=(args or {}).items(),
        )

    # 1) Robot: robot_state_publisher + ros2_control + diff_cont (t = 0 s)
    robot = include(
        os.path.join(my_bot, 'launch', 'launch_robot.launch.py'),
        {'use_realsense': use_realsense},
    )

    # 2) Phone remote: rosbridge (port 9090) + web page server (8000) + web_video_server (8080) + YOLO26 (t = 0 s)
    phone = include(os.path.join(my_bot, 'launch', 'phone_remote.launch.py'))

    # 2b) RealSense D455: Color + Depth + Aligned Depth (t = 5 s, after rsp/controller_manager)
    realsense = TimerAction(period=5.0, actions=[
        include(
            os.path.join(my_bot, 'launch', 'realsense.launch.py'),
            {
                'enable_align_depth': 'true',
                'enable_laserscan': use_realsense_scan,
            },
        ),
    ])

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
    safety_monitor = Node(
        package='nav2_collision_monitor',
        executable='collision_monitor',
        name='safety_monitor',
        parameters=[os.path.join(my_bot, 'config', 'safety_monitor.yaml')],
    )
    safety_lifecycle = Node(
        package='nav2_lifecycle_manager',
        executable='lifecycle_manager',
        name='lifecycle_manager_safety',
        parameters=[{'autostart': True, 'node_names': ['safety_monitor']}],
    )
    mux = TimerAction(period=25.0, actions=[twist_mux, twist_stamper, safety_monitor, safety_lifecycle])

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

    return LaunchDescription([
        DeclareLaunchArgument(
            'use_realsense',
            default_value='true',
            description='Include RealSense D455 link in robot URDF'),
        DeclareLaunchArgument(
            'use_realsense_scan',
            default_value='false',
            description='Publish 2D /scan from D455 pointcloud (keep false when RPLIDAR is active)'),
        robot,
        phone,
        realsense,
        lidar,
        mux,
        slam_launch,
        nav2_launch,
    ])
