"""주유 11단계 정의와 순서 규칙 (ROS 의존 없음, 단위 테스트 대상).

각 단계 = 로봇 동작 액션 1개 (robo_shot_interfaces/action/<action>.action).
fuel_motion_server 는 단계마다 액션 서버를 하나씩 열고,
fueling_action_server 는 이 순서대로 액션을 호출한다.
"""

from dataclasses import dataclass

# 그리퍼에 든 것 (명령 기준. RG2 잡힘 센서가 없어 실제로 잡았는지는 확인하지 않는다)
EMPTY, CAP, NOZZLE = 0, 1, 2


@dataclass(frozen=True)
class Step:
    index: int  # 1~11 (Fueling.STEP_*)
    key: str  # ROS 액션 이름 끝부분, DoosanMotion 메서드 이름
    name: str  # 화면·로그용 한국어 이름
    action: str  # 인터페이스 타입 이름
    requires_done: tuple[str, ...]  # 먼저 끝나 있어야 하는 단계 key
    requires_holding: int  # 시작할 때 그리퍼 상태
    holding_after: int  # 끝난 뒤 그리퍼 상태
    uses_line: bool = False
    uses_fuel: bool = False
    # 이 단계가 끝나면 더 이상 사실이 아닌 앞 단계 (역동작: 캡 닫기 → '캡 열림'은 지금 상태가 아님)
    clears: tuple[str, ...] = ()

    @property
    def ros_name(self) -> str:
        return "/robo_shot/dispense" if self.key == "dispense" else f"/robo_shot/arm/{self.key}"


STEPS: tuple[Step, ...] = (
    Step(1, "cover_open", "커버 열기", "CoverOpen", (), EMPTY, EMPTY, uses_line=True),
    Step(2, "cap_open", "캡 열기", "CapOpen", ("cover_open",), EMPTY, CAP, uses_line=True),
    Step(3, "cap_store", "캡 보관", "CapStore", ("cap_open",), CAP, EMPTY),
    Step(4, "pump_pick", "노즐 집기", "PumpPick", ("cap_store",), EMPTY, NOZZLE, uses_fuel=True),
    Step(5, "pump_fuel", "노즐 넣기", "PumpFuel", ("pump_pick",), NOZZLE, NOZZLE, uses_line=True),
    Step(6, "dispense", "주유", "Dispense", ("pump_fuel",), NOZZLE, NOZZLE, uses_fuel=True),
    Step(7, "pump_place", "노즐 반납", "PumpPlace", ("pump_fuel",), NOZZLE, EMPTY, uses_line=True, uses_fuel=True,
         clears=("pump_pick", "pump_fuel", "dispense")),
    Step(8, "cap_pick", "캡 집기", "CapPick", ("pump_place",), EMPTY, CAP, clears=("cap_store",)),
    Step(9, "cap_close", "캡 닫기", "CapClose", ("cap_pick",), CAP, EMPTY, uses_line=True,
         clears=("cap_open", "cap_pick")),
    Step(10, "cover_close", "커버 닫기", "CoverClose", ("cap_close",), EMPTY, EMPTY, uses_line=True,
         clears=("cover_open", "cap_open", "cap_store", "pump_pick", "pump_fuel", "dispense", "cap_pick")),
    Step(11, "go_home", "대기 자세", "GoHome", (), EMPTY, EMPTY),
)
STEP_BY_KEY = {s.key: s for s in STEPS}
STEP_COUNT = len(STEPS)


class OrderError(Exception):
    """순서가 맞지 않는 동작 요청 (WRONG_ORDER)."""


class MotionState:
    """로봇이 지금 무엇을 들고 있고, 앞 단계 중 무엇이 '지금도' 유효한지 (명령 기준).

    done 은 완료 이력이 아니라 현재 상태다: 역동작(노즐 반납·캡 닫기·커버 닫기)이 끝나면
    그 동작이 되돌린 앞 단계를 지운다 (Step.clears). 그래서 11단계를 끝낸 뒤 커버가 닫힌 상태에서
    캡 열기를 바로 요청하면 '커버 열기'가 먼저 필요하다고 거절된다.
    """

    def __init__(self) -> None:
        self.holding = EMPTY
        self.done: set[str] = set()

    def check(self, step: Step) -> None:
        """시작해도 되는지. 안 되면 OrderError."""
        if self.holding != step.requires_holding:
            raise OrderError(
                f"{step.name}: 그리퍼 상태가 맞지 않습니다 (필요 {_holding_name(step.requires_holding)}, "
                f"지금 {_holding_name(self.holding)})"
            )
        missing = [k for k in step.requires_done if k not in self.done]
        if missing:
            names = ", ".join(STEP_BY_KEY[k].name for k in missing)
            raise OrderError(f"{step.name}: 먼저 끝나야 하는 단계가 있습니다 ({names})")

    def finish(self, step: Step) -> None:
        if step.key == "cover_open":  # 새 주유 시작
            self.done.clear()
        self.done -= set(step.clears)
        self.done.add(step.key)
        self.holding = step.holding_after

    @property
    def nozzle_returned(self) -> bool:
        return "pump_place" in self.done

    @property
    def port_closed(self) -> bool:
        return {"cap_close", "cover_close"} <= self.done

    def reset(self) -> None:
        """관리자가 로봇을 직접 정리한 뒤 (빈손, 아무 단계도 안 함)."""
        self.holding = EMPTY
        self.done.clear()


def _holding_name(h: int) -> str:
    return {EMPTY: "빈손", CAP: "캡", NOZZLE: "노즐"}.get(h, str(h))


def dispense_at(elapsed_s: float, flow_lps: float, amount: int, unit_price: float) -> tuple[int, float, bool]:
    """모의 주유: elapsed_s초 지났을 때 (금액, 리터, 끝났는지).

    리터가 flow_lps로 늘고 금액 = 리터 × 단가. 결제 금액에 닿으면 정확히 그 금액에서 멈춘다.
    """
    if amount <= 0 or unit_price <= 0 or flow_lps <= 0:
        raise ValueError("amount, unit_price, flow_lps 는 0보다 커야 합니다.")
    target_liters = amount / unit_price
    liters = max(0.0, elapsed_s) * flow_lps
    if liters >= target_liters:
        return amount, round(target_liters, 2), True
    return int(liters * unit_price), round(liters, 2), False
