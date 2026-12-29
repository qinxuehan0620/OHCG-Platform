"""仿真指标、内存模型与 A-03 判定测试。"""

from __future__ import annotations

import pytest

from ohcg.advisor import apply_patches
from ohcg.metrics import (
    acceptance_checks,
    acceptance_passed,
    component_render_cost_ms,
    evaluate_card,
    forecast_memory,
    render_work_ms_per_second,
)
from ohcg.seed import build_demo_project
from ohcg.simulator import SimulationConfig


def _setup():
    project = build_demo_project()
    card = project.card("current-trend")
    assert card is not None
    config = SimulationConfig(fps=30, duration_seconds=6.0, scenario="jitter", seed=20261220)
    evaluation = evaluate_card(card, project.protocol, config)
    return project, card, config, evaluation


def test_baseline_fails_all_three_a03_checks():
    _, _, _, evaluation = _setup()
    m = evaluation.metrics
    assert m.render_fps < 30
    assert m.avg_frame_time_ms > 16
    assert m.memory_growth_pct > 10
    assert m.dropped_frames > 0
    checks = acceptance_checks(m)
    assert [c["passed"] for c in checks] == [False, False, False]
    assert acceptance_passed(m) is False
    assert {c["id"] for c in checks} == {"A-03-fps", "A-03-frame-time", "A-03-memory"}


def test_jitter_alarm_chatter_is_suppressed_by_debounce():
    project, card, config, evaluation = _setup()
    assert evaluation.metrics.alarm_switches > 0
    assert evaluation.metrics.alarm_switches_per_second == 60.0
    assert set(evaluation.alarm_by_component) == {"comp-current-chart", "comp-current-gauge"}
    assert all(item["switches"] > 100 for item in evaluation.alarm_by_component.values())

    debounced = apply_patches(
        card,
        [
            {"op": "set", "component_id": "comp-current-chart", "field": "alarm.debounce_samples", "value": 3},
            {"op": "set", "component_id": "comp-current-gauge", "field": "alarm.debounce_samples", "value": 3},
        ],
    )
    result = evaluate_card(debounced, project.protocol, config)
    assert result.metrics.alarm_switches == 0
    assert result.metrics.alarm_switches_per_second == 0.0


def test_normal_and_overlimit_alarm_behaviour():
    project, card, _, _ = _setup()
    normal = evaluate_card(card, project.protocol, SimulationConfig(fps=30, duration_seconds=1.0, scenario="normal"))
    assert normal.metrics.alarm_switches == 0
    over = evaluate_card(card, project.protocol, SimulationConfig(fps=30, duration_seconds=1.0, scenario="overlimit"))
    # 两个告警组件在持续越限场景中各触发一次状态切换（防抖为 0 也不反复抖动）
    assert over.metrics.alarm_switches == 2
    assert all(item["final_active"] for item in over.alarm_by_component.values())


def test_memory_model_animation_and_history_effects():
    project, card, _, _ = _setup()
    base = forecast_memory(card, 6.0)
    assert base.animated_components == 1
    assert base.animation_leak_mb == pytest.approx(3.6)
    assert base.growth_pct > 10

    no_anim = apply_patches(card, [{"op": "set", "component_id": "comp-current-chart", "field": "props.animated", "value": False}])
    mem_no_anim = forecast_memory(no_anim, 6.0)
    assert mem_no_anim.animation_leak_mb == 0
    assert mem_no_anim.end_mb < base.end_mb

    capped = apply_patches(
        card,
        [
            {"op": "set", "component_id": "comp-current-chart", "field": "props.history_points", "value": 120},
            {"op": "set", "component_id": "comp-current-chart", "field": "props.downsample", "value": True},
        ],
    )
    mem_capped = forecast_memory(capped, 6.0)
    assert mem_capped.start_history_points == 60
    assert mem_capped.appended_points < base.appended_points
    assert mem_capped.end_mb < base.end_mb


def test_forecast_memory_caps_animation_leak_for_long_runs():
    project = build_demo_project()
    card = project.card("power-monitor")
    assert card is not None
    short = forecast_memory(card, 2.0)
    long = forecast_memory(card, 28800.0)
    assert short.animation_leak_mb == 0.6 * 2.0
    assert long.animation_leak_mb == 16.0  # 每动画组件封顶 16 MB
    assert long.growth_pct > 10


def test_component_cost_model_modifiers():
    project = build_demo_project()
    card = project.card("current-trend")
    assert card is not None
    chart = card.component("comp-current-chart")
    assert chart is not None
    baseline_cost = component_render_cost_ms(chart)
    assert baseline_cost > 60

    no_anim = apply_patches(card, [{"op": "set", "component_id": chart.id, "field": "props.animated", "value": False}]).component(chart.id)
    assert component_render_cost_ms(no_anim) == baseline_cost - 2.0

    short_history = apply_patches(
        card,
        [
            {"op": "set", "component_id": chart.id, "field": "props.animated", "value": False},
            {"op": "set", "component_id": chart.id, "field": "props.history_points", "value": 120},
        ],
    ).component(chart.id)
    assert component_render_cost_ms(short_history) < component_render_cost_ms(no_anim)
    assert render_work_ms_per_second(apply_patches(card, [])) == render_work_ms_per_second(card)


def test_tuned_demo_passes_and_target_fps_is_respected():
    project = build_demo_project()
    card = project.card("current-trend")
    assert card is not None
    tuned = apply_patches(
        card,
        [
            {"op": "set", "component_id": "comp-current-chart", "field": "refresh.fps", "value": 3},
            {"op": "set", "component_id": "comp-current-chart", "field": "props.history_points", "value": 120},
            {"op": "set", "component_id": "comp-current-chart", "field": "props.downsample", "value": True},
            {"op": "set", "component_id": "comp-current-chart", "field": "props.animated", "value": False},
            {"op": "set", "component_id": "comp-current-chart", "field": "alarm.debounce_samples", "value": 3},
            {"op": "set", "component_id": "comp-current-gauge", "field": "alarm.debounce_samples", "value": 3},
        ],
    )
    result = evaluate_card(tuned, project.protocol, SimulationConfig(fps=30, duration_seconds=6.0, scenario="jitter"))
    assert acceptance_passed(result.metrics) is True
    assert result.metrics.render_fps == 30.0
    assert result.metrics.dropped_frames == 0
    assert result.metrics.alarm_switches == 0
    assert result.metrics.avg_frame_time_ms < 16
    assert result.metrics.memory_growth_pct < 10
