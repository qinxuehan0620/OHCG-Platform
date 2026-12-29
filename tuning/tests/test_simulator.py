"""仿真注入器测试：场景、订阅过滤、确定性、帧率与参数规模。"""

from __future__ import annotations

import math
import time

import pytest

from ohcg.constants import SCENARIOS
from ohcg.seed import demo_protocol
from ohcg.simulator import (
    SimulationConfig,
    TelemetrySimulator,
    expand_protocol,
)


def _config(**overrides):
    base = dict(fps=30, duration_seconds=0.5, scenario="normal", seed=20261220, param_count=None, realtime=False)
    base.update(overrides)
    return SimulationConfig(**base)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"fps": 0},
        {"fps": 31},
        {"fps": "abc"},
        {"duration_seconds": 0},
        {"duration_seconds": 30000},
        {"scenario": "meteor"},
        {"param_count": 0},
        {"param_count": 300},
    ],
)
def test_config_validation(kwargs):
    with pytest.raises((ValueError, TypeError)):
        _config(**kwargs)


def test_expand_protocol_to_200_parameters():
    expanded = expand_protocol(demo_protocol(), 200)
    assert len(expanded) == 200
    ids = [p.param_id for p in expanded]
    assert len(set(ids)) == 200
    assert ids[:9] == [p.param_id for p in demo_protocol()]
    assert ids[9] == "SIM_010"
    # 参数少于协议长度时取前 N 个
    assert len(expand_protocol(demo_protocol(), 3)) == 3
    assert len(expand_protocol(demo_protocol(), None)) == 9


def test_frame_count_timestamps_and_subscription():
    sim = TelemetrySimulator(demo_protocol(), _config(fps=20, duration_seconds=0.5), subscribed_ids=["BUS_VOLTAGE", "LINK_SNR"])
    assert sim.frame_count == 10
    first = sim.frame_at(0)
    second = sim.frame_at(1)
    assert first.index == 0 and first.timestamp_ms == 0
    assert math.isclose(second.timestamp_ms, 50.0)
    assert set(first.values) == {"BUS_VOLTAGE", "LINK_SNR"}
    assert "BAT_TEMP" not in first.values
    with pytest.raises(IndexError):
        sim.frame_at(10)


def test_normal_scenario_stays_within_range_and_limits():
    config = _config(fps=10, duration_seconds=2, scenario="normal")
    sim = TelemetrySimulator(demo_protocol(), config)
    for frame in sim.iter_frames(realtime=False):
        for param in sim.params:
            value = frame.values[param.param_id]
            assert param.range_min <= value <= param.range_max
            assert not param.is_out_of_limit(value), (param.param_id, value)


def test_overlimit_scenario_crosses_limits():
    config = _config(fps=10, duration_seconds=0.4, scenario="overlimit")
    sim = TelemetrySimulator(demo_protocol(), config)
    frame = sim.frame_at(0)
    for pid in ("BUS_VOLTAGE", "BAT_TEMP", "BUS_CURRENT", "STORAGE_USED"):
        assert frame.values[pid] > next(p for p in demo_protocol() if p.param_id == pid).upper_limit
    assert frame.values["LINK_SNR"] < 8.0


def test_jitter_scenario_alternates_around_threshold():
    config = _config(fps=10, duration_seconds=0.4, scenario="jitter")
    sim = TelemetrySimulator(demo_protocol(), config)
    even = sim.frame_at(0).values
    odd = sim.frame_at(1).values
    assert even["BUS_VOLTAGE"] > 28.0 and odd["BUS_VOLTAGE"] < 28.0
    assert even["BAT_TEMP"] > 45.0 and odd["BAT_TEMP"] < 45.0
    assert even["LINK_SNR"] > 8.0 and odd["LINK_SNR"] < 8.0
    # 仅用于验证防抖：抖动值在阈值两侧交替
    assert set(SCENARIOS) == {"normal", "overlimit", "jitter"}


@pytest.mark.parametrize("fps", [1, 5, 15, 30])
def test_injection_fps_and_frame_counts(fps):
    sim = TelemetrySimulator(demo_protocol(), _config(fps=fps, duration_seconds=1.0, param_count=200))
    assert sim.frame_count == fps
    result = sim.run(realtime=False)
    assert result.target_fps == fps
    assert result.frames == fps
    assert result.parameters == 200
    assert math.isclose(result.effective_fps, fps, rel_tol=1e-6)
    assert result.subscribed_parameters == 200


def test_deterministic_checksum_and_scenario_difference():
    a = TelemetrySimulator(demo_protocol(), _config(scenario="jitter", duration_seconds=0.5)).run()
    b = TelemetrySimulator(demo_protocol(), _config(scenario="jitter", duration_seconds=0.5)).run()
    c = TelemetrySimulator(demo_protocol(), _config(scenario="normal", duration_seconds=0.5)).run()
    assert a.checksum == b.checksum
    assert a.checksum != c.checksum
    assert len(a.checksum) == 64


def test_injection_summary_has_no_raw_values():
    result = TelemetrySimulator(demo_protocol(), _config()).run()
    payload = result.to_dict()
    assert "values" not in payload
    assert "frames" not in payload or isinstance(payload["frames"], int)
    assert set(payload) == {
        "frames",
        "target_fps",
        "effective_fps",
        "duration_seconds",
        "parameters",
        "subscribed_parameters",
        "scenario",
        "seed",
        "checksum",
        "wall_elapsed_ms",
        "realtime",
    }


def test_realtime_injection_paces_frames():
    # 0.6 秒 @10 fps ≈ 0.5 秒挂钟；留足 Windows 计时抖动余量。
    config = _config(fps=10, duration_seconds=0.6, realtime=True, param_count=9)
    result = TelemetrySimulator(demo_protocol(), config).run()
    assert result.realtime is True
    assert result.frames == 6
    assert result.wall_elapsed_ms >= 350
    assert 6.0 <= result.effective_fps <= 15.0


def test_accelerated_mode_does_not_wait():
    config = _config(fps=30, duration_seconds=10, realtime=False)
    started = time.perf_counter()
    result = TelemetrySimulator(demo_protocol(), config).run()
    elapsed = time.perf_counter() - started
    assert result.frames == 300
    assert elapsed < 1.0
