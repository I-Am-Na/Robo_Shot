"""ROS 2 motion interface for the Doosan M0609 robot."""
# 두산 M0609 로봇을 위한 ROS 2 모션 인터페이스입니다.

from contextlib import contextmanager
import math
import time

from robo_shot_bridge import poses

COVER_START_VELOCITY = 70.0  # COVER_START로 이동할 때의 속도
COVER_START_ACCELERATION = 70.0  # COVER_START로 이동할 때의 가속도


class DoosanMotion:
    """Provide position queries and Doosan mode, motion, and gripper commands."""
# 위치 조회와 두산 로봇 모드, 모션, 그리퍼 명령을 제공합니다.

    def __init__(
        self,
        get_current_posj,
        get_current_posx,
        movej,
        movel,
        movec,
        amovel,
        amovec,
        check_motion,
        mwait,
        set_digital_output,
        wait,
        on,
        off,
        base_reference,
        tool_reference,
        set_robot_mode,
        manual_mode,
        autonomous_mode,
        relative_motion_mode,
        get_robot_mode,
        node,
    ):
        """Store Doosan API functions and ROS state for later use."""
        # 나중에 사용할 두산 API 함수와 ROS 상태를 저장합니다.
        self.node = node
        self._get_current_posj = get_current_posj
        self._get_current_posx = get_current_posx
        self._movej = movej
        self._movel = movel
        self._movec = movec
        self._amovel = amovel
        self._amovec = amovec
        self._check_motion = check_motion
        self._mwait = mwait
        self._set_digital_output = set_digital_output
        self._wait = wait
        self._on = on
        self._off = off
        self._base_reference = base_reference
        self._tool_reference = tool_reference
        self._set_robot_mode = set_robot_mode
        self._manual_mode = manual_mode
        self._autonomous_mode = autonomous_mode
        self._relative_motion_mode = relative_motion_mode
        self._get_robot_mode = get_robot_mode

    def set_manual_mode(self) -> None:
        """Switch the robot controller to manual mode."""
        # 로봇 컨트롤러를 수동 모드로 전환합니다.
        result = self._set_robot_mode(self._manual_mode)
        if result != 0:
            raise RuntimeError(
                f'Setting manual mode failed with result {result}.'
            )

    def set_autonomous_mode(self) -> None:
        """Switch the robot controller to autonomous mode."""
        # 로봇 컨트롤러를 자율 모드로 전환합니다.
        result = self._set_robot_mode(self._autonomous_mode)
        if result != 0:
            raise RuntimeError(
                f'Setting autonomous mode failed with result {result}.'
            )

    def get_robot_mode_name(self) -> str:
        """Return the current robot mode name."""
        # 현재 로봇 모드의 이름을 반환합니다.
        mode = self._get_robot_mode()
        if mode == -1:
            raise RuntimeError('Could not read the current robot mode.')
        if mode == self._manual_mode:
            return 'manual'
        if mode == self._autonomous_mode:
            return 'autonomous'
        return f'unknown ({mode})'

    def toggle_robot_mode(self) -> str:
        """Toggle between manual and autonomous mode."""
        # 수동 모드와 자율 모드를 서로 전환합니다.
        mode = self._get_robot_mode()
        if mode == -1:
            raise RuntimeError('Could not read the current robot mode.')
        if mode == self._manual_mode:
            self.set_autonomous_mode()
            return 'autonomous'
        if mode == self._autonomous_mode:
            self.set_manual_mode()
            return 'manual'
        raise RuntimeError(f'Cannot toggle unknown robot mode: {mode}')

    def require_autonomous_mode(self) -> None:
        """Require autonomous mode before an operation can continue."""
        # 작업을 계속하기 전에 자율 모드인지 확인합니다.
        mode = self._get_robot_mode()
        if mode == -1:
            raise RuntimeError('Could not read the current robot mode.')
        if mode != self._autonomous_mode:
            raise RuntimeError(
                'Scan arc requires autonomous mode. Switch the robot to '
                'autonomous mode and run again.'
            )

    def is_motion_idle(self):
        """Return whether the controller reports no motion in progress."""
        # 컨트롤러가 현재 움직이고 있지 않은지(유휴 상태인지) 반환합니다.
        from DSR_ROBOT2 import DR_STATE_IDLE

        status = self._check_motion()
        if status < 0:
            raise RuntimeError('Could not read the robot motion state.')
        return status == DR_STATE_IDLE

    def get_current_joint_positions(self):
        """Get the six current joint positions."""
        # 현재 6축 관절 위치를 조회합니다.
        positions = self._get_current_posj()
        if positions == -1:
            raise RuntimeError('Could not read the robot joint position.')
        return list(positions)

    def get_current_cartesian_position(self):
        """Get the current base-referenced Cartesian position."""
        # 현재 베이스 좌표계를 기준으로 한 직교 좌표 위치를 조회합니다.
        result = self._get_current_posx(ref=self._base_reference)
        if (
            not isinstance(result, tuple)
            or len(result) != 2
            or result[0] is None
        ):
            raise RuntimeError('Could not read the current Cartesian position.')
        return list(result[0])

    def inverse_kinematics(self, position, solution_space=0):
        """Calculate six joint values for a requested TCP pose."""
        # 요청된 TCP 자세에 대응하는 6축 관절 값을 역기구학으로 계산합니다.
        from DSR_ROBOT2 import ikin

        result = ikin(
            position,
            solution_space,
            ref=self._base_reference,
        )
        if result is None:
            raise RuntimeError(
                'No inverse-kinematics solution for the requested TCP pose.'
            )
        if isinstance(result, (int, float)):
            if result == -1:
                raise RuntimeError(
                    'No inverse-kinematics solution for the requested TCP pose.'
                )
        if hasattr(result, 'tolist'):
            result = result.tolist()
        if isinstance(result, tuple):
            result = list(result)
        if not isinstance(result, list) or len(result) != 6:
            raise RuntimeError(
                'Invalid inverse-kinematics result.'
            )
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            for value in result
        ):
            raise RuntimeError(
                'Invalid inverse-kinematics joint values.'
            )
        return list(result)

    def get_current_tcp_name(self) -> str:
        """Get the name of the currently selected TCP."""
        # 현재 선택된 TCP의 이름을 조회합니다.
        from DSR_ROBOT2 import get_tcp

        name = get_tcp()
        if name == -1:
            raise RuntimeError('Could not read the current TCP name.')
        return str(name)

    def set_tcp(self, name: str) -> None:
        """Select a TCP in manual mode and restore the prior mode."""
        # 등록된 TCP를 선택하고 실제 활성화 여부를 확인합니다.
        if not name:
            raise ValueError('TCP name must not be empty.')

        if self.get_current_tcp_name() == name:
            return

        original_mode = self._get_robot_mode()
        if original_mode == -1:
            raise RuntimeError('Could not read the current robot mode.')
        if original_mode not in (self._manual_mode, self._autonomous_mode):
            raise RuntimeError(
                f'Cannot select a TCP in robot mode {original_mode}.'
            )

        motion_status = self._check_motion()
        if motion_status < 0:
            raise RuntimeError('Could not read the robot motion state.')
        if motion_status != 0:
            raise RuntimeError(
                'Cannot select a TCP while robot motion is active '
                f'(status {motion_status}).'
            )

        restore_autonomous_mode = original_mode == self._autonomous_mode
        operation_error = None
        try:
            if restore_autonomous_mode:
                self.set_manual_mode()
                if self._get_robot_mode() != self._manual_mode:
                    raise RuntimeError(
                        'Robot did not enter manual mode for TCP selection.'
                    )

            from DSR_ROBOT2 import set_tcp

            result = set_tcp(name)
            if result != 0:
                raise RuntimeError(
                    f'Selecting TCP {name!r} failed with result {result}.'
                )
            current_name = self.get_current_tcp_name()
            if current_name != name:
                raise RuntimeError(
                    f'TCP selection did not take effect: requested {name!r}, '
                    f'but the active TCP is {current_name!r}.'
                )
        except RuntimeError as error:
            operation_error = error
        finally:
            if restore_autonomous_mode:
                try:
                    self.set_autonomous_mode()
                    restored_mode = self._get_robot_mode()
                    if restored_mode != original_mode:
                        raise RuntimeError(
                            'Autonomous mode was requested, but the robot '
                            f'mode is {restored_mode}.'
                        )
                except RuntimeError as error:
                    if operation_error is not None:
                        raise RuntimeError(
                            f'{operation_error} Also failed to restore '
                            f'autonomous mode: {error}'
                        ) from error
                    raise

        if operation_error is not None:
            raise operation_error

        restored_mode = self._get_robot_mode()
        if restored_mode != original_mode:
            raise RuntimeError(
                'TCP changed, but the original robot mode was not restored '
                f'(expected {original_mode}, got {restored_mode}).'
            )

    def set_tool(self, name: str) -> None:
        """Select a registered Tool profile and verify that it became active."""
        # 등록된 Tool 프로필을 선택하고 실제 활성화 여부를 확인합니다.
        if not name:
            raise ValueError('Tool name must not be empty.')

        from DSR_ROBOT2 import set_tool

        result = set_tool(name)
        if result != 0:
            raise RuntimeError(
                f'Selecting Tool {name!r} failed with result {result}.'
            )
        current_name = self.get_current_tool_name()
        if current_name != name:
            raise RuntimeError(
                f'Tool selection did not take effect: requested {name!r}, '
                f'but the active Tool is {current_name!r}.'
            )

    def get_current_tool_name(self) -> str:
        """Get the name of the currently selected tool."""
        # 현재 선택된 툴의 이름을 조회합니다.
        from DSR_ROBOT2 import get_tool

        name = get_tool()
        if name == -1:
            raise RuntimeError('Could not read the current tool name.')
        return str(name)

    def get_tool_force(self):
        """Read the six-axis force and torque in the active tool frame."""
        # 활성 툴 좌표계 기준 6축 힘과 토크를 읽습니다.
        from DSR_ROBOT2 import get_tool_force

        result = get_tool_force(ref=self._tool_reference)
        if result == -1:
            raise RuntimeError('Could not read the tool force/torque.')
        if not isinstance(result, (list, tuple)) or len(result) != 6:
            raise RuntimeError(
                'The tool force/torque API returned an invalid result.'
            )

        values = []
        for value in result:
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise RuntimeError(
                    'The tool force/torque API returned a non-finite value.'
                )
            values.append(float(value))
        return values

    def get_current_tool_flange_position(self):
        """Get the current tool-flange position."""
        # 현재 툴-플랜지 위치를 조회합니다.
        from DSR_ROBOT2 import get_current_tool_flange_posx

        result = get_current_tool_flange_posx(ref=self._base_reference)
        if isinstance(result, tuple) and len(result) == 2:
            result = result[0]
        if isinstance(result, list):
            result = list(result)
        elif isinstance(result, tuple):
            result = list(result)
        else:
            result = None
        if result is None or len(result) != 6:
            raise RuntimeError(
                'Could not read the current tool-flange position.'
            )
        return list(result)

    def get_current_tool_configuration(self):
        """Report that Tool weight, CoG, and inertia cannot be queried."""
        # 툴 중량, 무게중심, 관성 정보를 조회할 수 없음을 알립니다.
        raise RuntimeError(
            'The connected Doosan ROS API does not expose a getter for '
            'the current Tool weight, center-of-gravity, or inertia.'
        )

    def move_joints(self, joints, velocity, acceleration):
        """Move synchronously to the requested joint positions."""
        # 요청된 관절 위치로 동기 방식의 관절 모션을 수행합니다.
        result = self._movej(joints, vel=velocity, acc=acceleration)
        if result != 0:
            raise RuntimeError(f'movej failed with result {result}.')
        self._mwait()

    def start_joint_position(self, joints, velocity, acceleration):
        """Start an asynchronous joint-position motion."""
        # 비동기 관절 위치 모션을 시작합니다.
        from DSR_ROBOT2 import amovej

        result = amovej(joints, vel=velocity, acc=acceleration)
        if result != 0:
            raise RuntimeError(f'amovej failed with result {result}.')

    def move_task_position(self, position, velocity, acceleration):
        """Move synchronously to a base-referenced task position."""
        # 베이스 좌표계 기준 작업 위치로 동기 방식의 직선 모션을 수행합니다.
        result = self._movel(
            position,
            vel=velocity,
            acc=acceleration,
            ref=self._base_reference,
        )
        if result != 0:
            raise RuntimeError(f'movel failed with result {result}.')
        self._mwait()

    def move_tool_relative_position(self, increments, velocity, acceleration):
        """Move by a relative task offset in the active tool frame."""
        # 활성 툴 좌표계 기준의 상대 작업 증분만큼 이동합니다.
        result = self._movel(
            increments,
            vel=velocity,
            acc=acceleration,
            ref=self._tool_reference,
            mod=self._relative_motion_mode,
        )
        if result != 0:
            raise RuntimeError(
                f'Tool-relative movel failed with result {result}.'
            )
        self._mwait()

    def move_task_arc(self, via, endpoint, velocity, acceleration):
        """Move synchronously through an arc defined by via and endpoint poses."""
        # 중간 자세와 끝 자세로 정의된 원호 모션을 동기 방식으로 수행합니다.
        result = self._movec(
            via,
            endpoint,
            vel=velocity,
            acc=acceleration,
            ref=self._base_reference,
        )
        if result != 0:
            raise RuntimeError(f'movec failed with result {result}.')
        self._mwait()

    def start_task_position(self, position, velocity, acceleration):
        """Start an asynchronous task-position motion."""
        # 비동기 작업 위치 모션을 시작합니다.
        result = self._amovel(
            position,
            vel=velocity,
            acc=acceleration,
            ref=self._base_reference,
        )
        if result != 0:
            raise RuntimeError(f'amovel failed with result {result}.')

    def start_task_arc(self, via, endpoint, velocity, acceleration):
        """Start an asynchronous arc motion."""
        # 비동기 원호 모션을 시작합니다.
        result = self._amovec(
            via,
            endpoint,
            vel=velocity,
            acc=acceleration,
            ref=self._base_reference,
        )
        if result != 0:
            raise RuntimeError(f'amovec failed with result {result}.')

    def wait_for_motion(self, on_poll=None):
        """Wait until asynchronous motion starts and becomes idle."""
        # 비동기 모션이 시작된 뒤 유휴 상태가 될 때까지 대기합니다.
        from DSR_ROBOT2 import DR_STATE_IDLE

        start_deadline = time.monotonic() + 2.0
        motion_started = False
        while True:
            status = self._check_motion()
            if status < 0:
                raise RuntimeError('Could not read the robot motion state.')
            if status != DR_STATE_IDLE:
                motion_started = True
            elif motion_started or time.monotonic() >= start_deadline:
                return

            if on_poll is not None:
                on_poll()
            time.sleep(0.05)

    def stop_motion(self):
        """Request a controller stop through the ROS motion-stop service."""
        # ROS 모션 정지 서비스를 통해 컨트롤러 정지를 요청합니다.
        import rclpy
        from DSR_ROBOT2 import DR_SSTOP
        from dsr_msgs2.srv import MoveStop

        client = self.node.create_client(
            MoveStop, 'dsr_controller2/motion/move_stop'
        )
        try:
            if not client.wait_for_service(timeout_sec=1.0):
                raise RuntimeError(
                    'Robot motion stop service is unavailable. '
                    'Use the robot emergency stop if motion continues.'
                )

            request = MoveStop.Request()
            request.stop_mode = DR_SSTOP
            future = client.call_async(request)
            rclpy.spin_until_future_complete(
                self.node, future, timeout_sec=3.0
            )
            if not future.done():
                raise TimeoutError(
                    'Timed out waiting for the robot motion stop response. '
                    'Use the robot emergency stop if motion continues.'
                )
            response = future.result()
            if response is None or not response.success:
                raise RuntimeError(
                    'Robot motion stop was rejected. '
                    'Use the robot emergency stop if motion continues.'
                )
        finally:
            self.node.destroy_client(client)

    def rotate_base_yaw(self, angle, velocity, acceleration):
        """Rotate the base yaw by a relative angle."""
        # 베이스 좌표계의 방향을 상대 각도만큼 회전합니다.
        result = self._movel(
            [0.0, 0.0, 0.0, 0.0, 0.0, angle],
            vel=velocity,
            acc=acceleration,
            ref=self._base_reference,
            mod=self._relative_motion_mode,
        )
        if result != 0:
            raise RuntimeError(f'Base yaw rotation failed with result {result}.')
        self._mwait()

    def _grip(self, close: bool) -> None:
        """Set both gripper digital outputs and wait briefly."""
        # 그리퍼의 두 디지털 출력 값을 설정하고 잠시 대기합니다.
        output_values = (
            (1, self._on if close else self._off),
            (2, self._off if close else self._on),
        )
        for output, value in output_values:
            result = self._set_digital_output(output, value)
            if result != 0:
                raise RuntimeError(
                    f'Setting gripper digital output {output} failed '
                    f'with result {result}.'
                )
        self._wait(1.5)

    def grip_close(self) -> None:
        """Close the RG2 gripper."""
        # RG2 그리퍼를 닫습니다.
        self._grip(True)

    def grip_open(self) -> None:
        """Open the RG2 gripper."""
        # RG2 그리퍼를 엽니다.
        self._grip(False)

    def cover_open(self) -> None:
        """Open the fuel-door cover."""
        # 주유구 커버를 엽니다.
        # poses.py의 COVER_START 자세로 먼저 직선 이동합니다.
        result = self._movel(
            poses.COVER_START,
            vel=COVER_START_VELOCITY,
            acc=COVER_START_ACCELERATION,
            ref=self._base_reference,
        )
        if result != 0:
            raise RuntimeError(f'movel to COVER_START failed with result {result}.')
        self._mwait()
        raise NotImplementedError(
            'Fuel-door cover motion is not implemented; '
            'calibrated poses are required.'
        )

    def cap_open(self) -> None:
        """Locate and remove the fuel-door cap."""
        # 주유구 캡의 위치를 찾아 분리합니다.
        raise NotImplementedError(
            'Fuel-door cap removal motion is not implemented; '
            'calibrated poses are required.'
        )

    def cap_store(self) -> None:
        """Store the removed fuel-door cap at its storage position."""
        # 분리한 주유구 캡을 보관 위치에 거는 동작을 수행합니다.
        raise NotImplementedError(
            'Fuel-door cap storage motion is not implemented; '
            'calibrated poses are required.'
        )

    def pump_pick(self) -> None:
        """Locate and pick up the fuel pump."""
        # 연료 펌프의 위치를 찾은 뒤 들어 올립니다.
        raise NotImplementedError(
            'Fuel-pump motion is not implemented; '
            'calibrated poses are required.'
        )

    def pump_fuel(self) -> None:
        """Approach the open fuel-filler opening and insert the picked pump."""
        # 집은 펌프를 열린 주유구로 접근해 넣습니다.
        # poses.py의 COVER_START 자세로 먼저 직선 이동합니다.
        result = self._movel(
            poses.COVER_START,
            vel=COVER_START_VELOCITY,
            acc=COVER_START_ACCELERATION,
            ref=self._base_reference,
        )
        if result != 0:
            raise RuntimeError(f'movel to COVER_START failed with result {result}.')
        self._mwait()
        raise NotImplementedError(
            'Fuel-pump insertion motion is not implemented; '
            'calibrated poses are required.'
        )

    def pump_place(self) -> None:
        """Withdraw the pump after fueling and return it to its pump position."""
        # 연료 주입이 끝나면 펌프를 뒤로 빼고 주유기가 있던 위치로 돌려놓습니다.
        raise NotImplementedError(
            'Fuel-pump withdrawal and placement motion is not implemented; '
            'calibrated poses are required.'
        )

    def cap_pick(self) -> None:
        """Locate and pick up the stored fuel-door cap after fueling."""
        # 주유를 완료한 뒤 보관된 주유구 캡의 위치를 찾아 집습니다.
        raise NotImplementedError(
            'Fuel-door cap pickup motion is not implemented; '
            'calibrated poses are required.'
        )

    def cap_close(self) -> None:
        """Locate the fuel-filler position and put the cap back in place."""
        # 주유구 위치를 찾아 캡을 다시 돌려 넣습니다.
        raise NotImplementedError(
            'Fuel-door cap closing motion is not implemented; '
            'calibrated poses are required.'
        )

    def cover_close(self) -> None:
        """Close the fuel-door cover."""
        # 주유구 커버를 닫습니다.
        raise NotImplementedError(
            'Fuel-door cover closing motion is not implemented; '
            'calibrated poses are required.'
        )


@contextmanager
def robot_session(robot_id, robot_model):
    """Initialize ROS and the Doosan API, then release them on exit."""
    # ROS와 두산 API를 초기화하고 종료 시 해제합니다.
    import rclpy
    import DR_init

    rclpy.init()
    node = None
    try:
        node = rclpy.create_node('doosan_m0609_control', namespace=robot_id)
        DR_init.__dsr__id = robot_id
        DR_init.__dsr__model = robot_model
        DR_init.__dsr__node = node

        from DSR_ROBOT2 import (
            DR_BASE,
            DR_TOOL,
            OFF,
            ON,
            get_current_posj,
            get_current_posx,
            movej,
            movel,
            movec,
            amovel,
            amovec,
            check_motion,
            mwait,
            set_digital_output,
            set_robot_mode,
            wait,
            ROBOT_MODE_MANUAL,
            ROBOT_MODE_AUTONOMOUS,
            DR_MV_MOD_REL,
            get_robot_mode,
        )

        yield DoosanMotion(
            get_current_posj,
            get_current_posx,
            movej,
            movel,
            movec,
            amovel,
            amovec,
            check_motion,
            mwait,
            set_digital_output,
            wait,
            ON,
            OFF,
            DR_BASE,
            DR_TOOL,
            set_robot_mode,
            ROBOT_MODE_MANUAL,
            ROBOT_MODE_AUTONOMOUS,
            DR_MV_MOD_REL,
            get_robot_mode,
            node,
        )
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
