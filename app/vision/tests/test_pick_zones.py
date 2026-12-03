import json

import pytest

from robo_shot_vision.config import load_config
from robo_shot_vision.pick_zones import save_zones

BASE = {"server_url": "http://localhost:8000", "auto_zones": True, "cm_lines": [
    {"line_num": 2, "outer": [[0, 0], [1, 0], [1, 1], [0, 1]], "width_cm": 16.5, "length_cm": 23.5},
    {"line_num": 1, "outer": [[0, 0], [1, 0], [1, 1], [0, 1]], "width_cm": 15.6, "length_cm": 23.2}]}


def test_save_zones_writes_outer_by_line_num_and_turns_off_auto(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(BASE), encoding="utf-8")
    q1 = [(561, 174), (764, 172), (774, 304), (539, 298)]
    q2 = [(524, 389), (806, 392), (835, 655), (484, 652)]
    save_zones(p, [q1, q2])
    cfg = load_config(p)
    by = {z.line_num: z for z in cfg.cm_lines}
    assert by[1].outer == q1 and by[2].outer == q2
    assert cfg.auto_zones is False
    assert by[1].width_cm == 15.6          # 다른 값은 그대로


def test_save_zones_keep_auto(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(BASE), encoding="utf-8")
    save_zones(p, [[(0, 0), (9, 0), (9, 9), (0, 9)]] * 2, keep_auto=True)
    assert load_config(p).auto_zones is True


def test_save_zones_wrong_count(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(BASE), encoding="utf-8")
    with pytest.raises(ValueError):
        save_zones(p, [[(0, 0), (9, 0), (9, 9), (0, 9)]])
