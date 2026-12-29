"""调优建议、回写、回滚与复测闭环测试。"""

from __future__ import annotations

import pytest

from ohcg.advisor import Advice, apply_patches
from ohcg.errors import ConflictError, RollbackError
from ohcg.lifecycle import mark_generated, submit_validation
from ohcg.metrics import acceptance_passed, evaluate_card
from ohcg.seed import build_demo_project
from ohcg.simulator import SimulationConfig
from ohcg.tuning import TuningController


def _generated_setup():
    project = build_demo_project()
    card = project.card("current-trend")
    assert card is not None
    submit_validation(card, valid=True)
    mark_generated(card)
    config = SimulationConfig(fps=30, duration_seconds=6.0, scenario="jitter", seed=20261220)
    return project, card, config


def test_analyze_generates_structured_advice():
    project, card, config = _generated_setup()
    controller = TuningController()
    outcome = controller.analyze(card, project.protocol, config)
    assert acceptance_passed(outcome.evaluation.metrics) is False
    advice = outcome.advice
    assert len(advice) == 4
    assert [a.id for a in advice] == ["ADV-01", "ADV-02", "ADV-03", "ADV-04"]
    assert {a.category for a in advice} == {"refresh", "memory", "alarm", "animation"}
    assert all(a.patches for a in advice)
    assert all(a.expected_gain for a in advice)
    assert all(a.selected_by_default for a in advice)
    assert all(a.target_component_id for a in advice)
    # 建议是由指标驱动，而不是固定脚本：JSON 可序列化且字段完整
    payloads = [a.to_dict() for a in advice]
    assert Advice.from_dict(payloads[0]).to_dict() == payloads[0]
    assert "3 样本" in next(a.title for a in advice if a.category == "alarm")
    assert advice[0].priority == "high"


def test_apply_all_advice_passes_a03_and_preserves_before():
    project, card, config = _generated_setup()
    controller = TuningController()
    outcome = controller.analyze(card, project.protocol, config)
    before_raw = card.to_dict()
    wb = controller.write_back(card, project.protocol, outcome.advice)
    assert card.to_dict() == before_raw  # 原对象不被替换
    assert wb.before.version == "1.0.0"
    assert wb.after.version == "1.1.0"
    assert wb.after.state == "tuned"
    assert wb.continued_from_tuned is False
    assert wb.validation.ok
    history = [e.to_dict() for e in wb.after.history]
    assert history[-1]["action"] == "参数回写"
    assert history[-1]["from"] == "generated" and history[-1]["to"] == "tuned"
    assert history[-1]["version"] == "1.1.0"
    chart = wb.after.component("comp-current-chart")
    assert chart is not None
    assert chart.refresh.fps == 3
    assert chart.props["history_points"] == 120
    assert chart.props["downsample"] is True
    assert chart.props["animated"] is False
    assert chart.alarm is not None and chart.alarm.debounce_samples == 3
    gauge = wb.after.component("comp-current-gauge")
    assert gauge is not None and gauge.alarm is not None and gauge.alarm.debounce_samples == 3

    after = evaluate_card(wb.after, project.protocol, config)
    assert acceptance_passed(after.metrics) is True
    assert after.metrics.alarm_switches == 0
    assert after.metrics.avg_frame_time_ms < outcome.evaluation.metrics.avg_frame_time_ms
    assert after.metrics.memory_growth_pct < outcome.evaluation.metrics.memory_growth_pct


def test_partial_advice_only_changes_selected_targets():
    project, card, config = _generated_setup()
    controller = TuningController()
    outcome = controller.analyze(card, project.protocol, config)
    alarm_advice = [a for a in outcome.advice if a.category == "alarm"]
    assert len(alarm_advice) == 1
    wb = controller.write_back(card, project.protocol, alarm_advice)
    chart = wb.after.component("comp-current-chart")
    assert chart is not None
    assert chart.refresh.fps == 10  # 未选择刷新建议
    assert chart.alarm is not None and chart.alarm.debounce_samples == 3
    after = evaluate_card(wb.after, project.protocol, config)
    assert after.metrics.alarm_switches == 0
    assert acceptance_passed(after.metrics) is False  # 只修告警不足以通过 A-03
    assert wb.applied_advices[0].id == alarm_advice[0].id


def test_writeback_from_tuned_continues_and_bumps_version():
    project, card, config = _generated_setup()
    controller = TuningController()
    outcome = controller.analyze(card, project.protocol, config)
    first = controller.write_back(card, project.protocol, outcome.advice)
    tuned = first.after
    assert tuned.state == "tuned"
    second_advice = Advice(
        id="ADV-MANUAL",
        title="进一步降低曲线刷新率 3 → 2 fps",
        category="refresh",
        priority="low",
        target_component_id="comp-current-chart",
        target_component_ids=["comp-current-chart"],
        target_name="电源电流曲线",
        rationale="继续调优测试",
        patches=[{"op": "set", "component_id": "comp-current-chart", "field": "refresh.fps", "value": 2}],
        expected_gain="进一步降低负载",
    )
    wb = controller.write_back(tuned, project.protocol, [second_advice])
    assert wb.continued_from_tuned is True
    assert wb.after.state == "tuned"
    assert wb.after.version == "1.2.0"
    tail = [e.to_dict() for e in wb.after.history[-2:]]
    assert tail[0]["action"] == "继续调优" and tail[0]["from"] == "tuned" and tail[0]["to"] == "generated"
    assert tail[1]["action"] == "参数回写" and tail[1]["version"] == "1.2.0"
    chart = wb.after.component("comp-current-chart")
    assert chart is not None and chart.refresh.fps == 2


def test_invalid_patch_rolls_back_to_previous_version():
    project, card, _ = _generated_setup()
    bad = Advice(
        id="ADV-BAD",
        title="非法刷新率",
        category="refresh",
        priority="high",
        target_component_id="comp-current-chart",
        target_component_ids=["comp-current-chart"],
        target_name="电源电流曲线",
        rationale="用于验证回滚",
        patches=[{"op": "set", "component_id": "comp-current-chart", "field": "refresh.fps", "value": 99}],
        expected_gain="",
    )
    before = card.to_dict()
    with pytest.raises(RollbackError) as exc:
        TuningController().write_back(card, project.protocol, [bad])
    assert exc.value.code == "WRITEBACK_ROLLED_BACK"
    assert any(i["code"] == "REFRESH_FPS_RANGE" for i in exc.value.issues)
    # 版本、状态与组件配置均保持原值，只追加一条回滚审计事件
    assert card.version == "1.0.0"
    assert card.state == "generated"
    for key in ("id", "name", "size", "components"):
        assert card.to_dict()[key] == before[key]
    assert card.history[-1].action == "回写失败，已回滚"
    assert card.history[-1].version == "1.0.0"


def test_unknown_patch_field_rolls_back():
    project, card, _ = _generated_setup()
    bad = Advice(
        id="ADV-BAD",
        title="未知字段",
        category="refresh",
        priority="low",
        target_component_id="comp-current-chart",
        target_component_ids=["comp-current-chart"],
        target_name="chart",
        rationale="",
        patches=[{"op": "set", "component_id": "comp-current-chart", "field": "refresh.secret", "value": 1}],
        expected_gain="",
    )
    with pytest.raises(RollbackError):
        TuningController().write_back(card, project.protocol, [bad])
    assert card.version == "1.0.0" and card.state == "generated"
    assert card.history[-1].action == "回写失败，已回滚"


def test_writeback_requires_generated_state_and_selection():
    project = build_demo_project()
    card = project.card("current-trend")
    assert card is not None
    controller = TuningController()
    advice = Advice(
        id="ADV-X",
        title="x",
        category="refresh",
        priority="low",
        target_component_id="comp-current-chart",
        target_component_ids=["comp-current-chart"],
        target_name="x",
        rationale="x",
        patches=[{"op": "set", "component_id": "comp-current-chart", "field": "refresh.fps", "value": 5}],
        expected_gain="x",
    )
    with pytest.raises(ConflictError) as exc:
        controller.write_back(card, project.protocol, [advice])
    assert exc.value.code == "INVALID_STATE_FOR_WRITEBACK"
    card.state = "generated"
    with pytest.raises(ConflictError) as exc2:
        controller.write_back(card, project.protocol, [])
    assert exc2.value.code == "NO_ADVICE_SELECTED"


def test_apply_patches_rejects_unknown_target_or_operation():
    project = build_demo_project()
    card = project.card("current-trend")
    assert card is not None
    with pytest.raises(ValueError):
        apply_patches(card, [{"op": "delete", "component_id": "comp-current-chart", "field": "refresh.fps", "value": 1}])
    with pytest.raises(ValueError):
        apply_patches(card, [{"op": "set", "component_id": "nope", "field": "refresh.fps", "value": 1}])
    with pytest.raises(ValueError):
        apply_patches(card, [{"op": "set", "component_id": "comp-current-chart", "field": "refresh.fps", "value": "bad"}])
