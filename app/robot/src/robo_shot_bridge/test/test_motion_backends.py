import threading

import pytest

from robo_shot_bridge.motion_backends import CommandGate, DoosanBackend, MotionStopped
from robo_shot_bridge.motion_steps import STEP_BY_KEY


def test_gate_blocks_commands_after_stop():
    gate = CommandGate()
    sent = []
    move = gate.wrap(lambda *a, **kw: sent.append((a, kw)) or 0)
    assert move([1], vel=10) == 0
    gate.stop()
    with pytest.raises(MotionStopped):
        move([2], vel=10)
    assert sent == [(([1],), {"vel": 10})]
    gate.reset()
    move([3])
    assert len(sent) == 2


def test_gate_stop_waits_for_command_in_flight():
    """발행 중인 명령이 컨트롤러에 들어간 뒤에야 정지 표시가 된다 (그 뒤 move_stop 이 그 명령을 멈춘다)."""
    gate = CommandGate()
    issuing, release = threading.Event(), threading.Event()

    def slow_command():
        issuing.set()
        release.wait(2.0)
        return 0

    t = threading.Thread(target=lambda: gate.issue(slow_command))
    t.start()
    assert issuing.wait(2.0)
    stopper = threading.Thread(target=gate.stop)
    stopper.start()
    stopper.join(0.1)
    assert stopper.is_alive()  # 발행이 끝날 때까지 정지 표시를 못 한다
    release.set()
    stopper.join(2.0)
    t.join(2.0)
    assert not stopper.is_alive()
    with pytest.raises(MotionStopped):
        gate.issue(lambda: 0)


class FakeMotion:
    """require_autonomous_mode 도중에 정지 요청이 들어오는 상황."""

    def __init__(self, gate: CommandGate, backend_ref: list):
        self.gate = gate
        self.backend_ref = backend_ref
        self.sent = []
        self._movel = gate.wrap(lambda *a, **kw: self.sent.append("movel") or 0)

    def require_autonomous_mode(self):
        self.backend_ref[0].stop()  # 확인과 발행 사이에 정지

    def cover_open(self):
        self._movel([0] * 6)

    def stop_motion(self):
        pass


def test_stop_before_issue_prevents_motion():
    gate = CommandGate()
    ref = []
    motion = FakeMotion(gate, ref)
    backend = DoosanBackend(motion, [0.0] * 6, gate=gate)
    ref.append(backend)
    with pytest.raises(MotionStopped):
        backend.run(STEP_BY_KEY["cover_open"], 1, "휘발유", 0.0, lambda *_: None, lambda: False)
    assert motion.sent == []


def test_cancel_blocks_next_command():
    gate = CommandGate()
    backend = DoosanBackend(object(), [0.0] * 6, gate=gate)
    backend.gate.should_stop = lambda: True
    with pytest.raises(MotionStopped):
        gate.issue(lambda: 0)
