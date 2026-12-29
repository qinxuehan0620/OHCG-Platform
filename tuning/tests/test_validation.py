"""CardSpec 结构与语义校验测试：覆盖 UC-03/UC-05 的合法与异常分支。"""

from __future__ import annotations

from ohcg.seed import build_demo_project
from ohcg.validation import validate_card, validate_protocol, validate_project


def _setup(card_id: str = "current-trend"):
    project = build_demo_project()
    card = project.card(card_id)
    assert card is not None
    return project, card


def _codes(result) -> set[str]:
    return {issue.code for issue in result.issues}


def test_valid_seed_cards_have_no_issues():
    project = build_demo_project()
    for card in project.cards:
        result = validate_card(card, project.protocol)
        assert result.ok, [i.to_dict() for i in result.issues]
        assert result.issues == []


def test_missing_binding_parameter_is_error():
    project, card = _setup()
    comp = card.components[0]
    assert comp.binding is not None
    comp.binding.param_id = "NOT_IN_DICT"
    result = validate_card(card, project.protocol)
    assert not result.ok
    issue = next(i for i in result.issues if i.code == "BINDING_PARAM_NOT_FOUND")
    assert issue.severity == "error"
    assert issue.component_id == comp.id
    assert "NOT_IN_DICT" in issue.message


def test_range_override_is_warning_not_error():
    project, card = _setup()
    comp = card.components[0]
    assert comp.binding is not None
    comp.binding.range_max = 30.0  # 字典为 20
    comp.binding.unit = "mA"
    result = validate_card(card, project.protocol)
    assert result.ok, [i.to_dict() for i in result.errors]
    assert {"BINDING_RANGE_OVERRIDE", "BINDING_UNIT_OVERRIDE"} <= _codes(result)
    assert all(i.severity == "warning" for i in result.issues)


def test_invalid_binding_range_and_decimals():
    project, card = _setup()
    comp = card.components[0]
    comp.binding.range_min = 20
    comp.binding.range_max = 20
    comp.binding.decimals = 9
    codes = _codes(validate_card(card, project.protocol))
    assert {"BINDING_RANGE_ORDER", "BINDING_DECIMALS"} <= codes


def test_alarm_without_binding_and_bounds_order():
    project, card = _setup()
    comp = card.components[0]
    comp.binding = None
    codes = _codes(validate_card(card, project.protocol))
    assert "ALARM_WITHOUT_BINDING" in codes

    project, card = _setup("power-monitor")
    comp = card.components[0]
    assert comp.alarm is not None
    comp.alarm.lower = 50
    comp.alarm.upper = 42
    codes = _codes(validate_card(card, project.protocol))
    assert "ALARM_BOUNDS_ORDER" in codes


def test_alarm_required_thresholds_by_condition():
    project, card = _setup()
    comp = card.components[0]
    assert comp.alarm is not None
    comp.alarm.condition = "above"
    comp.alarm.upper = None
    assert "ALARM_UPPER_REQUIRED" in _codes(validate_card(card, project.protocol))
    comp.alarm.condition = "below"
    comp.alarm.lower = None
    assert "ALARM_LOWER_REQUIRED" in _codes(validate_card(card, project.protocol))
    comp.alarm.condition = "outside"
    comp.alarm.lower = None
    assert "ALARM_OUTSIDE_BOUNDS_REQUIRED" in _codes(validate_card(card, project.protocol))


def test_invalid_alarm_enums_and_debounce():
    project, card = _setup()
    comp = card.components[0]
    assert comp.alarm is not None
    comp.alarm.condition = "teleport"
    comp.alarm.level = "apocalyptic"
    comp.alarm.debounce_samples = 999
    codes = _codes(validate_card(card, project.protocol))
    assert {"ALARM_CONDITION_INVALID", "ALARM_LEVEL_INVALID", "ALARM_DEBOUNCE_RANGE"} <= codes


def test_overlap_identifies_both_components():
    project, card = _setup()
    gauge = card.component("comp-current-gauge")
    assert gauge is not None
    gauge.y = 40  # 与 chart(y=4,h=54 -> 58) 重叠
    result = validate_card(card, project.protocol)
    overlaps = [i for i in result.issues if i.code == "LAYOUT_OVERLAP"]
    assert len(overlaps) == 1
    assert overlaps[0].component_id == "comp-current-chart"
    assert overlaps[0].related_component_id == "comp-current-gauge"
    assert not result.ok


def test_geometry_out_of_bounds_and_too_small():
    project, card = _setup()
    comp = card.components[0]
    comp.x = 98
    comp.y = 98
    comp.w = 4
    comp.h = 4
    codes = _codes(validate_card(card, project.protocol))
    assert {"LAYOUT_OUT_OF_BOUNDS", "LAYOUT_TOO_SMALL"} <= codes


def test_refresh_fps_tier_and_chart_history_limits():
    project, card = _setup()
    comp = card.components[0]
    comp.refresh.fps = 11
    comp.refresh.tier = "urgent"
    comp.props["history_points"] = 20
    comp.props["animated"] = "yes"  # 应为布尔
    codes = _codes(validate_card(card, project.protocol))
    assert {"REFRESH_FPS_RANGE", "REFRESH_TIER_INVALID", "PROP_HISTORY_RANGE", "PROP_BOOLEAN_INVALID"} <= codes


def test_empty_card_and_component_limits():
    project, card = _setup("link-status")
    card.components = []
    assert "CARD_EMPTY" in _codes(validate_card(card, project.protocol))

    project, card = _setup("link-status")  # small 上限 4
    source = card.components[0]
    for idx in range(4, 9):
        clone = source.__class__.from_dict(source.to_dict())
        clone.id = f"extra-{idx}"
        clone.x = 1
        clone.y = 1
        card.components.append(clone)
    codes = _codes(validate_card(card, project.protocol))
    assert "CARD_COMPONENT_LIMIT" in codes


def test_project_scale_limits_p09():
    project = build_demo_project()
    for idx in range(len(project.cards), 11):
        card = project.cards[0].clone()
        card.id = f"extra-card-{idx}"
        card.components.clear()
        project.cards.append(card)
        if len(project.cards) == 10:
            assert "PROJECT_CARD_LIMIT" not in _codes(validate_project(project))
    assert "PROJECT_CARD_LIMIT" in _codes(validate_project(project))

    project = build_demo_project()
    for idx in range(3, 6):  # 总组件数 9 + 3 = 12，不触发工程级总数错误
        clone = project.cards[2].components[0].__class__.from_dict(project.cards[2].components[0].to_dict())
        clone.id = f"extra-{idx}"
        clone.x = 1
        clone.y = 1
        project.cards[2].components.append(clone)
    assert project.component_count() == 12
    assert "PROJECT_COMPONENT_LIMIT" not in _codes(validate_project(project))

    project = build_demo_project()
    for idx in range(3, 7):  # 总组件数 9 + 4 = 13，超过 P-09 工程总数 12
        clone = project.cards[2].components[0].__class__.from_dict(project.cards[2].components[0].to_dict())
        clone.id = f"extra-{idx}"
        clone.x = 1
        clone.y = 1
        project.cards[2].components.append(clone)
    assert project.component_count() == 13
    assert "PROJECT_COMPONENT_LIMIT" in _codes(validate_project(project))


def test_protocol_validation_rules():
    project = build_demo_project()
    project.protocol[0].range_min = 100
    project.protocol[0].range_max = 0
    project.protocol[1].param_id = project.protocol[0].param_id
    project.protocol[2].lower_limit = 50
    project.protocol[2].upper_limit = 10
    codes = {i.code for i in validate_protocol(project.protocol)}
    assert {"PARAM_RANGE_ORDER", "PARAM_ID_DUPLICATE", "PARAM_LIMIT_ORDER"} <= codes


def test_validation_issue_serialization():
    project, card = _setup()
    card.components[0].x = 80
    result = validate_card(card, project.protocol)
    payload = result.to_dict()
    assert payload["ok"] is False
    assert payload["error_count"] == len(result.errors)
    assert payload["warning_count"] == len(result.warnings)
    assert payload["elapsed_ms"] >= 0
    assert all({"code", "severity", "message", "path"} <= set(item) for item in payload["issues"])
