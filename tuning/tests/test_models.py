"""分析模型实体与版本工具的单元测试。"""

from __future__ import annotations

import pytest

from ohcg.models import CardSpec, ComponentInstance, StateEvent, TelemetryParam
from ohcg.seed import build_demo_project
from ohcg.utils import bump_version, compare_versions, is_valid_id, parse_semver
from ohcg.validation import validate_project


def test_demo_seed_shape_and_validation():
    project = build_demo_project()
    assert project.id == "ohcg-demo"
    assert len(project.protocol) == 9
    assert [c.id for c in project.cards] == ["power-monitor", "current-trend", "link-status"]
    assert [c.size for c in project.cards] == ["medium", "medium", "small"]
    assert all(card.state == "draft" for card in project.cards)
    assert project.component_count() == 9
    result = validate_project(project)
    assert result.ok, [i.to_dict() for i in result.errors]
    assert result.warnings == []


def test_telemetry_param_format_and_limit_detection():
    param = TelemetryParam("TEMP", "温度", "℃", -20, 60, "热控", 2, 0.0, 45.0)
    assert param.span() == 80
    assert param.format_value(12.345) == "12.35"
    assert param.format_value(None) == "--"
    assert param.is_out_of_limit(45.0) is False  # 边界值不算越限
    assert param.is_out_of_limit(45.01) is True
    assert param.is_out_of_limit(-0.01) is True
    assert param.format_value(1.2) != "1.20000"


def test_component_and_card_roundtrip():
    project = build_demo_project()
    card = project.card("current-trend")
    assert card is not None
    chart = card.component("comp-current-chart")
    assert chart is not None
    raw = chart.to_dict()
    restored = ComponentInstance.from_dict(raw)
    assert restored.to_dict() == raw
    assert restored.binding is not None and restored.binding.param_id == "BUS_CURRENT"
    assert restored.alarm is not None and restored.alarm.debounce_samples == 0
    assert restored.refresh.fps == 10
    assert restored.template_ref.startswith("timeline_chart@")

    card_raw = card.to_dict()
    restored_card = CardSpec.from_dict(card_raw)
    assert restored_card.to_dict() == card_raw
    assert restored_card.content_digest() == card.content_digest()

    cloned = project.clone()
    assert cloned.to_dict() == project.to_dict()
    cloned.cards[1].components[0].refresh.fps = 1
    assert project.cards[1].components[0].refresh.fps == 10  # 深拷贝隔离


def test_content_digest_ignores_history_and_state():
    project = build_demo_project()
    card = project.cards[0]
    digest = card.content_digest()
    card.state = "validated"
    card.history.append(
        StateEvent("测试", "draft", "validated", card.version, "2026-12-20T00:00:00+08:00")
    )
    assert card.content_digest() == digest
    card.components[0].x = 5
    assert card.content_digest() != digest


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1.0.0", "1.1.0"), ("1.9.9", "1.10.0"), ("2.3.4", "2.3.5")],
)
def test_bump_version(raw, expected):
    part = "minor" if expected.split(".")[1] != raw.split(".")[1] else "patch"
    assert bump_version(raw, part) == expected


def test_semver_and_id_helpers():
    assert parse_semver("1.2.3") == (1, 2, 3)
    assert compare_versions("1.2.3", "1.10.0") == -1
    assert compare_versions("2.0.0", "2.0.0") == 0
    assert bump_version("1.9.9", "major") == "2.0.0"
    with pytest.raises(ValueError):
        parse_semver("v1.0")
    assert is_valid_id("power-monitor")
    assert not is_valid_id("Power Monitor")
    assert not is_valid_id("x")
