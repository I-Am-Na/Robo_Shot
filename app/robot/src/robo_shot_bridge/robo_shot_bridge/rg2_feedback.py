"""Read OnRobot RG2 gripper feedback (width, grip detected) over Modbus TCP."""
# OnRobot RG2 그리퍼 상태(폭, 잡기 감지)를 Modbus TCP 로 읽습니다. 명령은 부분 열기(move)만 보냅니다.
# 참고: ~/robotpractice/compare_gripper_width.py (같은 레지스터, 실측 확인)
# 그리퍼 열고 닫기는 여전히 두산 디지털 출력(robot_motion.DoosanMotion._grip)으로 한다.

from dataclasses import dataclass
import threading

RG2_HOST = '192.168.1.1'  # OnRobot Compute Box
RG2_PORT = 502
RG2_SLAVE_ID = 65
COMMAND_REGISTER_ADDRESS = 0  # [목표 힘(0.1N), 목표 폭(0.1mm), 제어]
CONTROL_GRIP_WITH_OFFSET = 16  # 손가락 끝 오프셋을 반영한 폭으로 이동
MAX_WIDTH_MM = 110.0
MAX_FORCE_N = 40.0
STATUS_REGISTER_ADDRESS = 258
STATUS_REGISTER_COUNT = 18
BUSY_BIT = 1 << 0  # 손가락이 움직이는 중
GRIP_DETECTED_BIT = 1 << 1  # 손가락이 물체에 막혀 멈춤 (잡음)
S1_TRIGGERED_BIT = 1 << 3  # 안전 스위치 1 이 눌렸었음
S2_TRIGGERED_BIT = 1 << 5  # 안전 스위치 2 가 눌렸었음
SAFETY_ERROR_BIT = 1 << 6  # 안전 오류: 이 동안 그리퍼는 디지털 입력(열기·닫기) 명령을 무시한다.
#                            풀려면 안전 스위치가 눌려 있지 않은지 확인한 뒤 그리퍼 전원을 껐다 켠다 (Compute Box 웹 화면 등)
CONNECT_TIMEOUT = 1.0  # (s)


class RG2FeedbackError(RuntimeError):
    """RG2 Modbus feedback could not be read."""


@dataclass(frozen=True)
class RG2State:
    width_mm: float  # 손가락 사이 폭 (손가락 끝 오프셋 반영)
    width_without_offset_mm: float
    status: int

    @property
    def busy(self) -> bool:
        return bool(self.status & BUSY_BIT)

    @property
    def grip_detected(self) -> bool:
        return bool(self.status & GRIP_DETECTED_BIT)

    @property
    def safety_error(self) -> bool:
        return bool(self.status & SAFETY_ERROR_BIT)

    def describe(self) -> str:
        text = (f'width {self.width_mm:.1f} mm (no offset {self.width_without_offset_mm:.1f}), '
                f'grip detected {"YES" if self.grip_detected else "NO"}, busy {"YES" if self.busy else "NO"}')
        if self.safety_error:
            switches = [name for name, bit in (('S1', S1_TRIGGERED_BIT), ('S2', S2_TRIGGERED_BIT)) if self.status & bit]
            text += (f', SAFETY ERROR (status {self.status}'
                     f'{", " + "/".join(switches) + " triggered" if switches else ""}): '
                     'open/close commands are ignored until the gripper is power-cycled')
        return text


class RG2Feedback:
    """Lazily connected, read-only RG2 Modbus client."""

    def __init__(self, host=RG2_HOST, port=RG2_PORT, slave_id=RG2_SLAVE_ID):
        self.host = host
        self.port = port
        self.slave_id = slave_id
        self._client = None
        self._lock = threading.Lock()

    def _connect(self):
        if self._client is None:
            try:
                from pymodbus.client import ModbusTcpClient
            except ImportError as error:
                raise RG2FeedbackError('pymodbus is not installed (pip install pymodbus).') from error
            self._client = ModbusTcpClient(host=self.host, port=self.port, timeout=CONNECT_TIMEOUT)
        if not self._client.connected and not self._client.connect():
            raise RG2FeedbackError(f'Could not connect to the RG2 Modbus endpoint {self.host}:{self.port}.')
        return self._client

    def move(self, width_mm: float, force_n: float) -> None:
        """Command the fingers to width_mm (fingertip offset included); does not wait."""
        if not (0.0 <= width_mm <= MAX_WIDTH_MM and 0.0 < force_n <= MAX_FORCE_N):
            raise ValueError(f'RG2 width {width_mm} mm / force {force_n} N out of range.')
        values = [round(force_n * 10), round(width_mm * 10), CONTROL_GRIP_WITH_OFFSET]
        with self._lock:
            client = self._connect()
            try:
                try:
                    response = client.write_registers(
                        address=COMMAND_REGISTER_ADDRESS, values=values, slave=self.slave_id)
                except TypeError:  # pymodbus 3.10+
                    response = client.write_registers(
                        address=COMMAND_REGISTER_ADDRESS, values=values, device_id=self.slave_id)
            except Exception as error:  # noqa: BLE001
                client.close()
                raise RG2FeedbackError(f'RG2 command failed: {error}') from error
            if response.isError():
                raise RG2FeedbackError(f'RG2 command failed: {response}')

    def read(self) -> RG2State:
        """Read the RG2 status registers once."""
        with self._lock:
            client = self._connect()
            try:
                try:
                    response = client.read_holding_registers(
                        address=STATUS_REGISTER_ADDRESS, count=STATUS_REGISTER_COUNT, slave=self.slave_id)
                except TypeError:  # pymodbus 3.10+ 는 slave 대신 device_id
                    response = client.read_holding_registers(
                        address=STATUS_REGISTER_ADDRESS, count=STATUS_REGISTER_COUNT, device_id=self.slave_id)
            except Exception as error:  # noqa: BLE001 - 연결 끊김 등은 다음 읽기에서 다시 연결
                client.close()
                raise RG2FeedbackError(f'RG2 status read failed: {error}') from error
            if response.isError():
                raise RG2FeedbackError(f'RG2 status read failed: {response}')
            registers = response.registers
            if len(registers) != STATUS_REGISTER_COUNT:
                raise RG2FeedbackError(
                    f'RG2 returned {len(registers)} status registers; expected {STATUS_REGISTER_COUNT}.')
            return RG2State(registers[17] / 10.0, registers[9] / 10.0, registers[10])

    def close(self) -> None:
        with self._lock:
            if self._client is not None:
                self._client.close()
                self._client = None
