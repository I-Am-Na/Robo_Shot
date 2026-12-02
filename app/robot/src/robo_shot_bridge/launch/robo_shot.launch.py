"""중간 연결 노드 + (시뮬레이션) 로봇 노드 실행.

ros2 launch robo_shot_bridge robo_shot.launch.py server_url:=http://localhost:8000
  motion_seconds:=1.0   시뮬레이션 동작 1개 시간
  flow_lps:=2.0         모의 주유 속도(L/s)
  backend:=sim|doosan   동작 수행 방식 (doosan: dsr_bringup2 를 먼저 띄우고 로봇을 자율 모드로)
  robot_id:=dsr01 robot_model:=m0609  두산 로봇 namespace/모델
  vision_preview:=true  cap_open 카메라+YOLO 검출 화면 (창 + /robo_shot/cap_vision/preview)
  use_sim_robot:=false  로봇 노드를 로봇 PC에서 따로 띄울 때

노드
  server_bridge          서버 polling → Fueling 전송 → 완료 보고
  fueling_action_server  Fueling 1건 → 11단계 동작 액션을 차례로 호출
  fuel_motion_server     단계별 동작 액션 11개 + 정지/해제 서비스
"""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue

from robo_shot_bridge.poses import HOME

HOME_JOINTS = [float(v) for v in HOME]  # go_home 대기 자세 (poses.HOME)


def generate_launch_description() -> LaunchDescription:
    arg = LaunchConfiguration
    use_sim_robot = arg("use_sim_robot")
    return LaunchDescription([
        DeclareLaunchArgument("server_url", default_value="http://localhost:8000"),
        DeclareLaunchArgument("poll_interval", default_value="0.5"),
        DeclareLaunchArgument("motion_seconds", default_value="1.0"),
        DeclareLaunchArgument("flow_lps", default_value="2.0"),
        DeclareLaunchArgument("backend", default_value="sim"),
        DeclareLaunchArgument("use_sim_robot", default_value="true"),
        DeclareLaunchArgument("robot_id", default_value="dsr01"),
        DeclareLaunchArgument("robot_model", default_value="m0609"),
        DeclareLaunchArgument("vision_preview", default_value="false"),
        Node(
            package="robo_shot_bridge", executable="server_bridge", name="server_bridge", output="screen",
            parameters=[{"server_url": arg("server_url"), "poll_interval": arg("poll_interval")}],
        ),
        Node(
            package="robo_shot_bridge", executable="fueling_action_server", name="fueling_action_server",
            output="screen", condition=IfCondition(use_sim_robot),
        ),
        Node(
            package="robo_shot_bridge", executable="fuel_motion_server", name="fuel_motion_server", output="screen",
            parameters=[{"backend": arg("backend"), "motion_seconds": arg("motion_seconds"),
                         "flow_lps": arg("flow_lps"), "home_joints": HOME_JOINTS,
                         "robot_id": arg("robot_id"), "robot_model": arg("robot_model"),
                         "vision_preview": ParameterValue(arg("vision_preview"), value_type=bool)}],
            condition=IfCondition(use_sim_robot),
        ),
    ])
