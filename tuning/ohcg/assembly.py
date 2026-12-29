"""装配控制器（分析类图 control 类）：组件增删改、布局、复制、层级与对齐。

本原型的编辑语义：对已生成/已调优卡片做任何修改时，先另存出一个新的草稿
版本（保留旧版本与其生成物、报告）；校验失败的卡片修正后回到草稿。该行为
对应 UC-03「保存描述，写入新版本并保留上一版本」，是图 3-4 生命周期的原型扩展。
"""

from __future__ import annotations

import re
from typing import Any

from .constants import COMPONENT_TYPES, DEFAULT_CARD_FPS, STATES
from .errors import ConflictError, NotFoundError
from .models import (
    AlarmRule,
    CardSpec,
    ComponentInstance,
    ParamBinding,
    RefreshPolicy,
    StateEvent,
    TelemetryParam,
)
from .utils import as_float, as_int, bump_version, now_iso

EPSILON = 1e-6


def fork_draft_for_edit(card: CardSpec) -> CardSpec:
    """返回可编辑的草稿克隆；若原状态非草稿则提升次版本并记录事件。"""

    if card.state == "archived":
        raise ConflictError("已归档的卡片不可再编辑；请从归档版本复制新卡片", code="CARD_ARCHIVED")
    working = card.clone()
    if working.state == "draft":
        return working
    if working.state == "validation_failed":
        working.state = "draft"
        working.history.append(
            StateEvent(
                action="修正后重新提交",
                from_state="validation_failed",
                to_state="draft",
                version=working.version,
                at=now_iso(),
                detail="开始编辑校验失败版本，回到草稿",
            )
        )
        return working
    old_state = working.state
    working.version = bump_version(working.version, "minor")
    working.state = "draft"
    working.history.append(
        StateEvent(
            action="编辑并另存为新草稿",
            from_state=old_state,
            to_state="draft",
            version=working.version,
            at=now_iso(),
            detail=f"保留 {card.version} 的生成物与报告，基于其内容创建 {working.version} 草稿",
        )
    )
    return working


def _require_editable(card: CardSpec) -> None:
    if card.state not in ("draft", "validation_failed"):
        raise ConflictError(
            f"卡片「{card.name}」当前为「{STATES.get(card.state, card.state)}」，"
            "请先调用 fork_draft_for_edit 另存为草稿再编辑",
            code="CARD_NOT_DRAFT",
        )


def _rects_overlap(x: float, y: float, w: float, h: float, other: ComponentInstance) -> bool:
    return x < other.x + other.w - EPSILON and other.x < x + w - EPSILON and y < other.y + other.h - EPSILON and other.y < y + h - EPSILON


def _find_free_slot(card: CardSpec, w: float, h: float) -> tuple[float, float] | None:
    """扫描 2% 网格寻找不与现有组件重叠的放置位置。"""

    max_x = 100.0 - w
    max_y = 100.0 - h
    if max_x < 0 or max_y < 0:
        return None
    y = 2.0
    while y <= max_y + EPSILON:
        x = 2.0
        while x <= max_x + EPSILON:
            if not any(_rects_overlap(x, y, w, h, c) for c in card.components):
                return round(x, 1), round(y, 1)
            x += 2.0
        y += 2.0
    return None


def _next_id(card: CardSpec, component_type: str) -> str:
    prefix = "comp-" + re.sub(r"[^a-z0-9]+", "-", component_type.lower()).strip("-")
    existing = {c.id for c in card.components}
    index = 1
    while f"{prefix}-{index}" in existing:
        index += 1
    return f"{prefix}-{index}"


def add_component(
    card: CardSpec,
    component_type: str,
    *,
    x: float | None = None,
    y: float | None = None,
    w: float | None = None,
    h: float | None = None,
    name: str | None = None,
    title: str | None = None,
) -> ComponentInstance:
    """新增组件；未指定位置时自动寻找不重叠空位。"""

    _require_editable(card)
    if component_type not in COMPONENT_TYPES:
        raise ConflictError(f"未知组件类型：{component_type}", code="COMPONENT_TYPE_UNKNOWN")
    meta = COMPONENT_TYPES[component_type]
    width = float(w if w is not None else meta.default_width)
    height = float(h if h is not None else meta.default_height)
    if x is None or y is None:
        slot = _find_free_slot(card, width, height)
        if slot is None:
            raise ConflictError(
                "当前画布没有足够的空白区域放置新组件，请调整布局或移除组件",
                code="NO_SPACE_FOR_COMPONENT",
            )
        x = slot[0] if x is None else x
        y = slot[1] if y is None else y
    comp = ComponentInstance(
        id=_next_id(card, component_type),
        type=component_type,
        name=(name or meta.label).strip() or meta.label,
        x=float(x),
        y=float(y),
        w=width,
        h=height,
        z_index=card.next_z_index(),
        props={**meta.default_props, **({"title": title} if title else {})},
        binding=None,
        alarm=None,
        refresh=RefreshPolicy(fps=DEFAULT_CARD_FPS, tier="normal"),
    )
    card.components.append(comp)
    return comp


def update_component(card: CardSpec, component_id: str, patch: dict[str, Any]) -> ComponentInstance:
    """对组件字段做局部更新；语义是否合法由 validation 即时判定。"""

    _require_editable(card)
    comp = card.component(component_id)
    if comp is None:
        raise NotFoundError(f"组件不存在：{component_id}", code="COMPONENT_NOT_FOUND")
    if not isinstance(patch, dict):
        raise ValueError("组件更新内容必须是 JSON 对象")
    allowed = {"name", "x", "y", "w", "h", "z_index", "props", "refresh", "binding", "alarm"}
    unknown = sorted(set(patch) - allowed)
    if unknown:
        raise ValueError(f"不支持的组件字段：{', '.join(unknown)}")
    if "name" in patch:
        comp.name = str(patch["name"]).strip()
    for field in ("x", "y", "w", "h"):
        if field in patch:
            setattr(comp, field, as_float(patch[field], field))
    if "z_index" in patch:
        comp.z_index = as_int(patch["z_index"], "z_index")
    if "props" in patch:
        if not isinstance(patch["props"], dict):
            raise ValueError("props 必须是 JSON 对象")
        merged = dict(comp.props)
        merged.update(patch["props"])
        comp.props = merged
    if "refresh" in patch:
        if not isinstance(patch["refresh"], dict):
            raise ValueError("refresh 必须是 JSON 对象")
        comp.refresh = RefreshPolicy.from_dict({**comp.refresh.to_dict(), **patch["refresh"]})
    if "binding" in patch:
        binding = patch["binding"]
        if binding is None:
            comp.binding = None
        elif isinstance(binding, dict):
            base = comp.binding.to_dict() if comp.binding else {"range_min": 0, "range_max": 100, "decimals": 1, "unit": ""}
            comp.binding = ParamBinding.from_dict({**base, **binding})
        else:
            raise ValueError("binding 必须是 JSON 对象或 null")
    if "alarm" in patch:
        alarm = patch["alarm"]
        if alarm is None:
            comp.alarm = None
        elif isinstance(alarm, dict):
            base = comp.alarm.to_dict() if comp.alarm else {}
            comp.alarm = AlarmRule.from_dict({**base, **alarm})
        else:
            raise ValueError("alarm 必须是 JSON 对象或 null")
    return comp


def bind_param(card: CardSpec, component_id: str, param: TelemetryParam | None) -> ComponentInstance:
    """绑定参数并用参数字典填充默认单位/量程/小数位；传 None 解除绑定。"""

    _require_editable(card)
    comp = card.component(component_id)
    if comp is None:
        raise NotFoundError(f"组件不存在：{component_id}", code="COMPONENT_NOT_FOUND")
    if param is None:
        comp.binding = None
        return comp
    comp.binding = ParamBinding.from_param(param)
    return comp


def remove_component(card: CardSpec, component_id: str) -> None:
    _require_editable(card)
    comp = card.component(component_id)
    if comp is None:
        raise NotFoundError(f"组件不存在：{component_id}", code="COMPONENT_NOT_FOUND")
    card.components = [c for c in card.components if c.id != component_id]


def duplicate_component(card: CardSpec, component_id: str) -> ComponentInstance:
    """复制组件到最近的空白区域；样式、绑定、告警与刷新策略一并复制。"""

    _require_editable(card)
    source = card.component(component_id)
    if source is None:
        raise NotFoundError(f"组件不存在：{component_id}", code="COMPONENT_NOT_FOUND")
    clone = ComponentInstance.from_dict(source.to_dict())
    clone.id = _next_id(card, clone.type)
    base_name = source.name[:24]
    clone.name = f"{base_name} 副本"
    slot = _find_free_slot(card, clone.w, clone.h)
    if slot is not None:
        clone.x, clone.y = slot
    else:
        clone.x = min(max(0.0, source.x + 4.0), 100.0 - clone.w)
        clone.y = min(max(0.0, source.y + 4.0), 100.0 - clone.h)
    clone.z_index = card.next_z_index()
    card.components.append(clone)
    return clone


def align_component(card: CardSpec, component_id: str, mode: str) -> ComponentInstance:
    """将组件对齐到画布的 left/center/right/top/middle/bottom。"""

    _require_editable(card)
    comp = card.component(component_id)
    if comp is None:
        raise NotFoundError(f"组件不存在：{component_id}", code="COMPONENT_NOT_FOUND")
    if mode == "left":
        comp.x = 4.0
    elif mode == "center":
        comp.x = round((100.0 - comp.w) / 2.0, 2)
    elif mode == "right":
        comp.x = round(96.0 - comp.w, 2)
    elif mode == "top":
        comp.y = 4.0
    elif mode == "middle":
        comp.y = round((100.0 - comp.h) / 2.0, 2)
    elif mode == "bottom":
        comp.y = round(96.0 - comp.h, 2)
    else:
        raise ConflictError(f"未知对齐方式：{mode}", code="ALIGN_MODE_INVALID")
    return comp


def change_layer(card: CardSpec, component_id: str, direction: str) -> ComponentInstance:
    """上移/下移一层并规范化 z_index。direction: forward | backward。"""

    _require_editable(card)
    ordered = sorted(card.components, key=lambda c: (c.z_index, c.id))
    ids = [c.id for c in ordered]
    if component_id not in ids:
        raise NotFoundError(f"组件不存在：{component_id}", code="COMPONENT_NOT_FOUND")
    idx = ids.index(component_id)
    if direction == "forward" and idx < len(ordered) - 1:
        ordered[idx], ordered[idx + 1] = ordered[idx + 1], ordered[idx]
    elif direction == "backward" and idx > 0:
        ordered[idx], ordered[idx - 1] = ordered[idx - 1], ordered[idx]
    elif direction not in ("forward", "backward"):
        raise ConflictError(f"未知层级方向：{direction}", code="LAYER_DIRECTION_INVALID")
    for z, comp in enumerate(ordered):
        comp.z_index = z
    card.components.sort(key=lambda c: (c.z_index, c.id))
    target = card.component(component_id)
    assert target is not None
    return target


def validate_geometry_change(card: CardSpec, component_id: str, x: float, y: float) -> list[str]:
    """返回把组件移动到 (x,y) 后的重叠对象名称；用于 UI 拖动即时提示。"""

    comp = card.component(component_id)
    if comp is None:
        return []
    conflicts = []
    for other in card.components:
        if other.id == component_id:
            continue
        if _rects_overlap(x, y, comp.w, comp.h, other):
            conflicts.append(other.name)
    return conflicts
