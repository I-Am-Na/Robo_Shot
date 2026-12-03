cmake_minimum_required(VERSION 3.8)
project(robo_shot_interfaces)

find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)
find_package(builtin_interfaces REQUIRED)
find_package(action_msgs REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "action/Fueling.action"
  "action/CoverOpen.action"
  "action/CapOpen.action"
  "action/CapStore.action"
  "action/PumpPick.action"
  "action/PumpFuel.action"
  "action/Dispense.action"
  "action/PumpStore.action"
  "action/CapPick.action"
  "action/CapClose.action"
  "action/CoverClose.action"
  "action/GoHome.action"
  "msg/RobotState.msg"
  DEPENDENCIES builtin_interfaces action_msgs
)

ament_export_dependencies(rosidl_default_runtime)
ament_package()
