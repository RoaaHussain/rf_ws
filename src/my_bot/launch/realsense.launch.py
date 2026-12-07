import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def launch_setup(context, *args, **kwargs):
    params_file = LaunchConfiguration('params_file').perform(context)
    enable_laserscan = LaunchConfiguration('enable_laserscan').perform(context).lower() == 'true'
    enable_preprocess = LaunchConfiguration('enable_preprocess').perform(context).lower() == 'true'
    enable_align_depth = LaunchConfiguration('enable_align_depth').perform(context).lower() == 'true'
    enable_infra_stereo = LaunchConfiguration('enable_infra_stereo').perform(context).lower() == 'true'

    camera_overrides = {
        'align_depth.enable': enable_align_depth,
    }
    if enable_align_depth:
        # realsense2_camera drops /camera/aligned_depth_to_color/image_raw frames when disparity_filter is enabled
        camera_overrides['disparity_filter.enable'] = False
    if enable_infra_stereo:
        # Isaac ROS ESS stereo network requires clean Left/Right IR frames without IR laser dots
        camera_overrides.update({
            'enable_infra1': True,
            'enable_infra2': True,
            'depth_module.emitter_enabled': 0,
        })

    if not enable_preprocess:
        camera_overrides.update({
            'decimation_filter.enable': False,
            'disparity_filter.enable': False,
            'spatial_filter.enable': False,
            'temporal_filter.enable': False,
            'hole_filling_filter.enable': False,
            'clip_distance': -2.0,
        })

    realsense_node = Node(
        package='realsense2_camera',
        executable='realsense2_camera_node',
        name='camera',
        namespace='',
        output='screen',
        parameters=[params_file, camera_overrides],
    )

    actions = [realsense_node]

    if enable_laserscan:
        pointcloud_to_laserscan_node = Node(
            package='pointcloud_to_laserscan',
            executable='pointcloud_to_laserscan_node',
            name='pointcloud_to_laserscan',
            output='screen',
            remappings=[
                ('cloud_in', '/camera/depth/color/points'),
                ('scan', '/scan'),
            ],
            parameters=[params_file],
        )
        actions.append(pointcloud_to_laserscan_node)

    return actions


def generate_launch_description():
    default_params_file = os.path.join(
        get_package_share_directory('my_bot'),
        'config',
        'realsense_d455_params.yaml',
    )

    return LaunchDescription([
        DeclareLaunchArgument(
            'params_file',
            default_value=default_params_file,
            description='Path to RealSense D455 & pointcloud_to_laserscan YAML parameters'),
        DeclareLaunchArgument(
            'enable_preprocess',
            default_value='true',
            description='Enable D455 depth post-processing filter chain (false for raw A/B testing)'),
        DeclareLaunchArgument(
            'enable_align_depth',
            default_value='false',
            description='Publish depth aligned to RGB (enabled automatically when AI perception is on)'),
        DeclareLaunchArgument(
            'enable_infra_stereo',
            default_value='false',
            description='Publish Left/Right IR streams with emitter off for Isaac ROS ESS'),
        DeclareLaunchArgument(
            'enable_laserscan',
            default_value='true',
            description='Publish 2D /scan from D455 point cloud for slam_toolbox/Nav2'),
        OpaqueFunction(function=launch_setup),
    ])
