"""装配控制器测试：新增、局部更新、绑定、复制、对齐、层级与草稿分叉。"""

from __future__ import annotations

import pytest

from ohcg.assembly import (
    add_component,
    align_component,
    bind_param,
    change_layer,
    duplicate_component,
    fork_draft_for_edit,
    remove_component,
    update_component,
    validate_geometry_change,
)
from ohcg.errors import ConflictError, NotFoundError
from ohcg.lifecycle import mark_generated, submit_validation
from ohcg.models import CardSpec
from ohcg.seed import build_demo_project, demo_protocol


def _blank_card(size: str = "medium") -> CardSpec:
    return CardSpec(id="test-card", name="测试卡片", size=size, state="draft")


def test_fork_draft_bumps_version_only_when_leaving_draft():
    project = build_demo_project()
    card = project.card("current-trend")
    assert card is not None
    unchanged = fork_draft_for_edit(card)
    assert unchanged.version == "1.0.0" and unchanged.state == "draft"

    submit_validation(card, valid=True)
    mark_generated(card)
    forked = fork_draft_for_edit(card)
    assert forked.state == "draft"
    assert forked.version == "1.1.0"
    assert forked.history[-1].action == "编辑并另存为新草稿"
    assert forked.history[-1].from_state == "generated" and forked.history[-1].to_state == "draft"
    assert forked.components[0].refresh.fps == card.components[0].refresh.fps
    # 原卡片不被修改
    assert card.state == "generated" and card.version == "1.0.0"

    card.state = "archived"
    with pytest.raises(ConflictError) as exc:
        fork_draft_for_edit(card)
    assert exc.value.code == "CARD_ARCHIVED"


def test_add_component_auto_places_without_overlap():
    card = _blank_card()
    first = add_component(card, "telemetry_value")
    second = add_component(card, "telemetry_value")
    third = add_component(card, "attitude_indicator")
    assert first.id == "comp-telemetry-value-1"
    assert len({first.id, second.id, third.id}) == 3
    assert first.z_index == 0 and second.z_index == 1 and third.z_index == 2
    assert first.binding is None and first.alarm is None
    assert first.props["title"] == "遥测数值"
    assert first.refresh.fps == 5 and first.refresh.tier == "normal"
    # 几何上两两不重叠且在画布内
    for i, a in enumerate(card.components):
        assert a.x >= 0 and a.y >= 0 and a.x + a.w <= 100 and a.y + a.h <= 100
        for b in card.components[i + 1 :]:
            assert not (a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h)
    with pytest.raises(ConflictError):
        add_component(card, "plasma_cannon")


def test_add_component_reports_no_space():
    card = _blank_card("small")
    for _ in range(3):
        add_component(card, "link_status")
    with pytest.raises(ConflictError) as exc:
        add_component(card, "link_status")
    assert exc.value.code == "NO_SPACE_FOR_COMPONENT"


def test_update_component_and_validation_helpers():
    card = _blank_card()
    comp = add_component(card, "telemetry_value")
    updated = update_component(
        card,
        comp.id,
        {
            "name": "母线电压",
            "x": 10,
            "y": 12,
            "w": 40,
            "h": 30,
            "props": {"title": "母线电压", "animated": True},
            "refresh": {"fps": 10, "tier": "high"},
        },
    )
    assert updated.name == "母线电压"
    assert (updated.x, updated.y, updated.w, updated.h) == (10, 12, 40, 30)
    assert updated.props["animated"] is True
    assert updated.props["title"] == "母线电压"
    assert updated.refresh.fps == 10 and updated.refresh.tier == "high"
    with pytest.raises(ValueError):
        update_component(card, comp.id, {"type": "timeline_chart"})
    with pytest.raises(ValueError):
        update_component(card, comp.id, {"refresh": {"fps": "fast"}})
    with pytest.raises(NotFoundError):
        update_component(card, "missing", {"name": "x"})
    assert validate_geometry_change(card, comp.id, 80, 80) == []

    other = add_component(card, "threshold_gauge", x=10, y=12, w=44, h=42)
    conflicts = validate_geometry_change(card, other.id, 15, 15)
    assert "母线电压" in conflicts


def test_bind_param_fills_defaults_and_unbind_clears_alarm():
    card = _blank_card()
    comp = add_component(card, "telemetry_value")
    param = next(p for p in demo_protocol() if p.param_id == "BUS_VOLTAGE")
    bind_param(card, comp.id, param)
    assert comp.binding is not None
    assert comp.binding.param_id == "BUS_VOLTAGE"
    assert comp.binding.range_max == 32.0 and comp.binding.unit == "V"
    from ohcg.models import AlarmRule

    comp.alarm = AlarmRule("above", 0, 28, "critical", 0)
    bind_param(card, comp.id, None)
    assert comp.binding is None
    with pytest.raises(NotFoundError):
        bind_param(card, "nope", None)


def test_duplicate_component_gets_unique_id_and_free_slot():
    card = _blank_card()
    original = add_component(card, "telemetry_value")
    original.props["title"] = "母线电压"
    original.refresh.fps = 10
    clone = duplicate_component(card, original.id)
    assert clone.id != original.id
    assert clone.id.startswith("comp-telemetry-value-")
    assert clone.name.endswith("副本")
    assert clone.props["title"] == "母线电压"
    assert clone.refresh.fps == 10
    assert clone.z_index == max(c.z_index for c in card.components)
    assert validate_geometry_change(card, clone.id, clone.x, clone.y) == []
    with pytest.raises(NotFoundError):
        duplicate_component(card, "missing")


def test_align_and_layer_operations():
    card = _blank_card()
    a = add_component(card, "telemetry_value", x=20, y=30, w=40, h=30)
    b = add_component(card, "threshold_gauge", x=30, y=40, w=30, h=20)
    align_component(card, a.id, "left")
    assert a.x == 4.0
    align_component(card, a.id, "center")
    assert a.x == 30.0
    align_component(card, a.id, "right")
    assert a.x == 56.0
    align_component(card, a.id, "top")
    assert a.y == 4.0
    align_component(card, a.id, "middle")
    assert a.y == 35.0
    align_component(card, a.id, "bottom")
    assert a.y == 66.0
    with pytest.raises(ConflictError):
        align_component(card, a.id, "diagonal")

    # a z=0, b z=1；把 a 上移一层，z 重排为 b=0, a=1
    change_layer(card, a.id, "forward")
    assert a.z_index == 1 and b.z_index == 0
    change_layer(card, a.id, "backward")
    assert a.z_index == 0 and b.z_index == 1
    change_layer(card, a.id, "backward")  # 已到底，不变
    assert a.z_index == 0 and b.z_index == 1
    with pytest.raises(ConflictError):
        change_layer(card, a.id, "upward")


def test_remove_component_and_draft_only_guard():
    card = _blank_card()
    comp = add_component(card, "telemetry_value")
    remove_component(card, comp.id)
    assert card.components == []
    with pytest.raises(NotFoundError):
        remove_component(card, comp.id)

    card.state = "generated"
    with pytest.raises(ConflictError) as exc:
        add_component(card, "telemetry_value")
    assert exc.value.code == "CARD_NOT_DRAFT"
