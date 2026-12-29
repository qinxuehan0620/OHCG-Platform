"""CardSpec 结构与语义校验（SRS F-07、UC-03/UC-05）。

校验分为阻断级错误（error）与提示级差异（warning）。只有 error 会阻止保存后
的「提交校验/生成」；量程覆盖、单位覆盖等差异按 UC-03 备选流记录为 warning。
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

from .constants import (
    ALARM_CONDITIONS,
    ALARM_LEVELS,
    CARD_SIZES,
    COMPONENT_TYPES,
    MAX_CARD_FPS,
    MAX_CARDS_PER_PROJECT,
    MAX_COMPONENTS_PER_CARD,
    MAX_COMPONENTS_PER_PROJECT,
    MAX_PROJECT_PARAMETERS,
    MIN_CARD_FPS,
    TIERS,
)
from .models import CardSpec, ComponentInstance, Project, TelemetryParam
from .utils import parse_semver

EPSILON = 1e-6


@dataclass(frozen=True)
class Issue:
    code: str
    severity: str  # error | warning
    message: str
    path: str = ""
    component_id: str | None = None
    related_component_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "path": self.path,
        }
        if self.component_id:
            payload["component_id"] = self.component_id
        if self.related_component_id:
            payload["related_component_id"] = self.related_component_id
        return payload


@dataclass
class ValidationResult:
    issues: list[Issue]
    elapsed_ms: float = 0.0

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "elapsed_ms": round(self.elapsed_ms, 3),
            "issues": [i.to_dict() for i in self.issues],
        }


def _err(code: str, message: str, path: str = "", **kwargs: Any) -> Issue:
    return Issue(code=code, severity="error", message=message, path=path, **kwargs)


def _warn(code: str, message: str, path: str = "", **kwargs: Any) -> Issue:
    return Issue(code=code, severity="warning", message=message, path=path, **kwargs)


def _finite(value: float) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(float(value))


def validate_protocol(params: list[TelemetryParam]) -> list[Issue]:
    """校验参数字典：编号唯一、量程合法、上下限顺序正确。"""

    issues: list[Issue] = []
    if not params:
        issues.append(_err("PROTOCOL_EMPTY", "遥测协议为空，至少需要 1 个参数", "protocol"))
        return issues
    if len(params) > MAX_PROJECT_PARAMETERS:
        issues.append(
            _err(
                "PROJECT_PARAM_LIMIT",
                f"单工程参数数 {len(params)} 超过 P-09 上限 {MAX_PROJECT_PARAMETERS}",
                "protocol",
            )
        )
    seen: set[str] = set()
    for idx, param in enumerate(params):
        path = f"protocol[{idx}]"
        if not param.param_id.strip():
            issues.append(_err("PARAM_ID_EMPTY", "参数编号不能为空", f"{path}.param_id"))
        elif param.param_id in seen:
            issues.append(_err("PARAM_ID_DUPLICATE", f"参数编号重复：{param.param_id}", f"{path}.param_id"))
        seen.add(param.param_id)
        if not param.name.strip():
            issues.append(_err("PARAM_NAME_EMPTY", f"参数 {param.param_id or idx} 缺少名称", f"{path}.name"))
        if not (_finite(param.range_min) and _finite(param.range_max)):
            issues.append(_err("PARAM_RANGE_NAN", f"参数 {param.param_id} 的量程不是有限数值", f"{path}.range"))
        elif param.range_min >= param.range_max:
            issues.append(
                _err(
                    "PARAM_RANGE_ORDER",
                    f"参数 {param.param_id} 的量程下限 {param.range_min} 必须小于上限 {param.range_max}",
                    f"{path}.range",
                )
            )
        if param.decimals < 0 or param.decimals > 4:
            issues.append(_err("PARAM_DECIMALS", f"参数 {param.param_id} 的小数位应在 0–4 之间", f"{path}.decimals"))
        if param.lower_limit is not None or param.upper_limit is not None:
            if param.lower_limit is not None and param.upper_limit is not None:
                if param.lower_limit >= param.upper_limit:
                    issues.append(
                        _err(
                            "PARAM_LIMIT_ORDER",
                            f"参数 {param.param_id} 的下限必须小于上限",
                            f"{path}.limits",
                        )
                    )
    return issues


def _validate_geometry(comp: ComponentInstance, idx: int) -> list[Issue]:
    issues: list[Issue] = []
    path = f"components[{idx}]"
    values = {"x": comp.x, "y": comp.y, "w": comp.w, "h": comp.h}
    if not all(_finite(v) for v in values.values()):
        return [_err("LAYOUT_NAN", f"组件 {comp.name or comp.id} 的位置或尺寸不是有限数值", path, component_id=comp.id)]
    if comp.w < 8 or comp.h < 8:
        issues.append(
            _err(
                "LAYOUT_TOO_SMALL",
                f"组件「{comp.name}」尺寸过小（至少 8% × 8%）",
                path,
                component_id=comp.id,
            )
        )
    if comp.x < -EPSILON or comp.y < -EPSILON:
        issues.append(
            _err("LAYOUT_NEGATIVE", f"组件「{comp.name}」的坐标不能为负", path, component_id=comp.id)
        )
    if comp.x + comp.w > 100 + EPSILON or comp.y + comp.h > 100 + EPSILON:
        issues.append(
            _err(
                "LAYOUT_OUT_OF_BOUNDS",
                f"组件「{comp.name}」超出画布边界（x+w 与 y+h 应不超过 100%）",
                path,
                component_id=comp.id,
            )
        )
    return issues


def _validate_binding(
    comp: ComponentInstance,
    idx: int,
    params_by_id: dict[str, TelemetryParam],
) -> list[Issue]:
    issues: list[Issue] = []
    binding = comp.binding
    if binding is None:
        return issues
    path = f"components[{idx}].binding"
    if not binding.param_id:
        issues.append(_err("BINDING_PARAM_EMPTY", f"组件「{comp.name}」的绑定缺少参数编号", path, component_id=comp.id))
        return issues
    param = params_by_id.get(binding.param_id)
    if param is None:
        issues.append(
            _err(
                "BINDING_PARAM_NOT_FOUND",
                f"组件「{comp.name}」绑定的参数 {binding.param_id} 不在参数字典中",
                f"{path}.param_id",
                component_id=comp.id,
            )
        )
        return issues
    if not (_finite(binding.range_min) and _finite(binding.range_max)):
        issues.append(
            _err(
                "BINDING_RANGE_NAN",
                f"组件「{comp.name}」的绑定量程不是有限数值",
                f"{path}.range",
                component_id=comp.id,
            )
        )
    elif binding.range_min >= binding.range_max:
        issues.append(
            _err(
                "BINDING_RANGE_ORDER",
                f"组件「{comp.name}」的绑定量程下限必须小于上限",
                f"{path}.range",
                component_id=comp.id,
            )
        )
    if binding.decimals < 0 or binding.decimals > 4:
        issues.append(
            _err(
                "BINDING_DECIMALS",
                f"组件「{comp.name}」的小数位应在 0–4 之间",
                f"{path}.decimals",
                component_id=comp.id,
            )
        )
    # UC-03 备选流 5a：允许覆盖字典量程/单位，但记录差异供生成时提示。
    if (
        abs(binding.range_min - param.range_min) > EPSILON
        or abs(binding.range_max - param.range_max) > EPSILON
    ):
        issues.append(
            _warn(
                "BINDING_RANGE_OVERRIDE",
                (
                    f"组件「{comp.name}」的量程 [{binding.range_min:g}, {binding.range_max:g}] "
                    f"与参数字典 [{param.range_min:g}, {param.range_max:g}] 不一致，将按覆盖值渲染并记录差异"
                ),
                f"{path}.range",
                component_id=comp.id,
            )
        )
    if binding.unit != param.unit:
        issues.append(
            _warn(
                "BINDING_UNIT_OVERRIDE",
                f"组件「{comp.name}」的单位「{binding.unit}」与参数字典「{param.unit}」不一致",
                f"{path}.unit",
                component_id=comp.id,
            )
        )
    return issues


def _validate_alarm(comp: ComponentInstance, idx: int) -> list[Issue]:
    issues: list[Issue] = []
    alarm = comp.alarm
    if alarm is None:
        return issues
    path = f"components[{idx}].alarm"
    if comp.binding is None:
        issues.append(
            _err(
                "ALARM_WITHOUT_BINDING",
                f"组件「{comp.name}」配置了告警规则但尚未绑定参数",
                path,
                component_id=comp.id,
            )
        )
    if alarm.condition not in ALARM_CONDITIONS:
        issues.append(
            _err(
                "ALARM_CONDITION_INVALID",
                f"组件「{comp.name}」的告警触发条件非法：{alarm.condition}",
                f"{path}.condition",
                component_id=comp.id,
            )
        )
    if alarm.level not in ALARM_LEVELS:
        issues.append(
            _err(
                "ALARM_LEVEL_INVALID",
                f"组件「{comp.name}」的告警等级非法：{alarm.level}",
                f"{path}.level",
                component_id=comp.id,
            )
        )
    if not isinstance(alarm.debounce_samples, int) or alarm.debounce_samples < 0 or alarm.debounce_samples > 100:
        issues.append(
            _err(
                "ALARM_DEBOUNCE_RANGE",
                f"组件「{comp.name}」的告警防抖样本数应在 0–100 之间",
                f"{path}.debounce_samples",
                component_id=comp.id,
            )
        )
    lower, upper = alarm.lower, alarm.upper
    if lower is not None and not _finite(lower):
        issues.append(
            _err("ALARM_LOWER_NAN", f"组件「{comp.name}」的告警下限不是有限数值", f"{path}.lower", component_id=comp.id)
        )
    if upper is not None and not _finite(upper):
        issues.append(
            _err("ALARM_UPPER_NAN", f"组件「{comp.name}」的告警上限不是有限数值", f"{path}.upper", component_id=comp.id)
        )
    if lower is not None and upper is not None and _finite(lower) and _finite(upper) and lower >= upper:
        issues.append(
            _err(
                "ALARM_BOUNDS_ORDER",
                f"组件「{comp.name}」的告警下限 {lower:g} 必须小于上限 {upper:g}",
                f"{path}.bounds",
                component_id=comp.id,
            )
        )
    condition = alarm.condition
    if condition == "above" and upper is None:
        issues.append(
            _err(
                "ALARM_UPPER_REQUIRED",
                f"组件「{comp.name}」使用「高于上限」条件时必须填写告警上限",
                f"{path}.upper",
                component_id=comp.id,
            )
        )
    if condition == "below" and lower is None:
        issues.append(
            _err(
                "ALARM_LOWER_REQUIRED",
                f"组件「{comp.name}」使用「低于下限」条件时必须填写告警下限",
                f"{path}.lower",
                component_id=comp.id,
            )
        )
    if condition == "outside":
        if lower is None or upper is None:
            issues.append(
                _err(
                    "ALARM_OUTSIDE_BOUNDS_REQUIRED",
                    f"组件「{comp.name}」使用「超出上下限」条件时必须同时填写下限与上限",
                    f"{path}.bounds",
                    component_id=comp.id,
                )
            )
    return issues


def _validate_refresh(comp: ComponentInstance, idx: int) -> list[Issue]:
    issues: list[Issue] = []
    path = f"components[{idx}].refresh"
    if not isinstance(comp.refresh.fps, int) or not (MIN_CARD_FPS <= comp.refresh.fps <= MAX_CARD_FPS):
        issues.append(
            _err(
                "REFRESH_FPS_RANGE",
                f"组件「{comp.name}」的刷新率应在 {MIN_CARD_FPS}–{MAX_CARD_FPS} 次/秒之间",
                f"{path}.fps",
                component_id=comp.id,
            )
        )
    if comp.refresh.tier not in TIERS:
        issues.append(
            _err(
                "REFRESH_TIER_INVALID",
                f"组件「{comp.name}」的刷新优先级非法：{comp.refresh.tier}",
                f"{path}.tier",
                component_id=comp.id,
            )
        )
    return issues


def _validate_props(comp: ComponentInstance, idx: int) -> list[Issue]:
    issues: list[Issue] = []
    path = f"components[{idx}].props"
    props = comp.props
    title = props.get("title")
    if title is not None:
        if not isinstance(title, str) or not title.strip():
            issues.append(
                _err("PROP_TITLE_EMPTY", f"组件「{comp.name}」的标题不能为空", f"{path}.title", component_id=comp.id)
            )
        elif len(title) > 30:
            issues.append(
                _err("PROP_TITLE_LENGTH", f"组件「{comp.name}」的标题不应超过 30 个字符", f"{path}.title", component_id=comp.id)
            )
    for flag in ("animated", "gradient", "downsample"):
        if flag in props and not isinstance(props[flag], bool):
            issues.append(
                _err(
                    "PROP_BOOLEAN_INVALID",
                    f"组件「{comp.name}」的属性 {flag} 必须是布尔值",
                    f"{path}.{flag}",
                    component_id=comp.id,
                )
            )
    if comp.type == "timeline_chart":
        history = props.get("history_points", 360)
        if isinstance(history, bool) or not isinstance(history, int) or not (30 <= history <= 1440):
            issues.append(
                _err(
                    "PROP_HISTORY_RANGE",
                    f"组件「{comp.name}」的曲线历史点数应为 30–1440 的整数",
                    f"{path}.history_points",
                    component_id=comp.id,
                )
            )
    return issues


def _overlap(a: ComponentInstance, b: ComponentInstance) -> bool:
    return (
        a.x < b.x + b.w - EPSILON
        and b.x < a.x + a.w - EPSILON
        and a.y < b.y + b.h - EPSILON
        and b.y < a.y + a.h - EPSILON
    )


def validate_card(
    card: CardSpec,
    params: list[TelemetryParam] | dict[str, TelemetryParam],
    *,
    project_component_count: int | None = None,
) -> ValidationResult:
    """对一个 CardSpec 做完整的结构、布局、绑定与告警校验。"""

    started = time.perf_counter()
    params_by_id = params if isinstance(params, dict) else {p.param_id: p for p in params}
    issues: list[Issue] = []

    if not card.id:
        issues.append(_err("CARD_ID_EMPTY", "卡片标识不能为空", "id"))
    if not card.name:
        issues.append(_err("CARD_NAME_EMPTY", "卡片名称不能为空", "name"))
    elif len(card.name) > 40:
        issues.append(_err("CARD_NAME_LENGTH", "卡片名称不应超过 40 个字符", "name"))
    if card.size not in CARD_SIZES:
        issues.append(_err("CARD_SIZE_INVALID", f"未知卡片尺寸：{card.size}", "size"))
    try:
        parse_semver(card.version)
    except ValueError:
        issues.append(_err("CARD_VERSION_INVALID", f"卡片版本号不是语义版本：{card.version}", "version"))

    size_meta = CARD_SIZES.get(card.size)
    max_components = min(size_meta.max_components if size_meta else MAX_COMPONENTS_PER_CARD, MAX_COMPONENTS_PER_CARD)
    if len(card.components) == 0:
        issues.append(_err("CARD_EMPTY", "卡片至少需要 1 个组件", "components"))
    if len(card.components) > max_components:
        issues.append(
            _err(
                "CARD_COMPONENT_LIMIT",
                f"卡片「{card.name}」包含 {len(card.components)} 个组件，超过该尺寸上限 {max_components}",
                "components",
            )
        )
    if project_component_count is not None and project_component_count > MAX_COMPONENTS_PER_PROJECT:
        issues.append(
            _err(
                "PROJECT_COMPONENT_LIMIT",
                f"单工程组件总数 {project_component_count} 超过 P-09 上限 {MAX_COMPONENTS_PER_PROJECT}",
                "project.components",
            )
        )

    seen_ids: set[str] = set()
    for idx, comp in enumerate(card.components):
        path = f"components[{idx}]"
        if not comp.id:
            issues.append(_err("COMPONENT_ID_EMPTY", "组件标识不能为空", f"{path}.id"))
        elif comp.id in seen_ids:
            issues.append(
                _err("COMPONENT_ID_DUPLICATE", f"组件标识重复：{comp.id}", f"{path}.id", component_id=comp.id)
            )
        else:
            seen_ids.add(comp.id)
        if not comp.name.strip():
            issues.append(_err("COMPONENT_NAME_EMPTY", f"第 {idx + 1} 个组件缺少名称", f"{path}.name", component_id=comp.id))
        if comp.type not in COMPONENT_TYPES:
            issues.append(
                _err(
                    "COMPONENT_TYPE_UNKNOWN",
                    f"组件「{comp.name or comp.id}」的类型 {comp.type} 不在组件库中",
                    f"{path}.type",
                    component_id=comp.id,
                )
            )
        issues.extend(_validate_geometry(comp, idx))
        issues.extend(_validate_refresh(comp, idx))
        issues.extend(_validate_binding(comp, idx, params_by_id))
        issues.extend(_validate_alarm(comp, idx))
        issues.extend(_validate_props(comp, idx))

    # 几何重叠：无论层级如何，重叠都阻止保存/生成（UC-03 异常流 2a）。
    for i in range(len(card.components)):
        for j in range(i + 1, len(card.components)):
            a, b = card.components[i], card.components[j]
            if _overlap(a, b):
                issues.append(
                    _err(
                        "LAYOUT_OVERLAP",
                        f"组件「{a.name}」与「{b.name}」布局重叠，请调整位置或尺寸",
                        f"components[{i}]",
                        component_id=a.id,
                        related_component_id=b.id,
                    )
                )
    return ValidationResult(issues=issues, elapsed_ms=(time.perf_counter() - started) * 1000.0)


def validate_project(project: Project) -> ValidationResult:
    """工程级校验：协议、卡片数量与 P-09 规模约束。"""

    started = time.perf_counter()
    issues = validate_protocol(project.protocol)
    if not project.id:
        issues.append(_err("PROJECT_ID_EMPTY", "工程标识不能为空", "id"))
    if not project.name:
        issues.append(_err("PROJECT_NAME_EMPTY", "工程名称不能为空", "name"))
    if not project.cards:
        issues.append(_err("PROJECT_NO_CARDS", "工程至少需要 1 张卡片", "cards"))
    if len(project.cards) > MAX_CARDS_PER_PROJECT:
        issues.append(
            _err(
                "PROJECT_CARD_LIMIT",
                f"单工程卡片数 {len(project.cards)} 超过上限 {MAX_CARDS_PER_PROJECT}",
                "cards",
            )
        )
    card_ids: set[str] = set()
    total_components = project.component_count()
    for idx, card in enumerate(project.cards):
        if card.id in card_ids:
            issues.append(_err("CARD_ID_DUPLICATE", f"卡片标识重复：{card.id}", f"cards[{idx}].id"))
        card_ids.add(card.id)
        result = validate_card(
            card,
            project.protocol,
            project_component_count=total_components if idx == 0 else None,
        )
        for issue in result.issues:
            # 避免在每张卡片上重复工程级总数错误。
            if issue.code == "PROJECT_COMPONENT_LIMIT" and idx > 0:
                continue
            issues.append(
                Issue(
                    code=issue.code,
                    severity=issue.severity,
                    message=f"[{card.name}] {issue.message}",
                    path=f"cards[{idx}].{issue.path}" if issue.path else f"cards[{idx}]",
                    component_id=issue.component_id,
                    related_component_id=issue.related_component_id,
                )
            )
    return ValidationResult(issues=issues, elapsed_ms=(time.perf_counter() - started) * 1000.0)


def summarize_issues(issues: list[Issue] | list[dict[str, Any]]) -> str:
    """将问题列表压缩为一行，用于异常消息。"""

    messages: list[str] = []
    for item in issues[:5]:
        if isinstance(item, Issue):
            messages.append(item.message)
        else:
            messages.append(str(item.get("message", "")))
    if len(issues) > 5:
        messages.append(f"等 {len(issues)} 项")
    return "；".join(messages) if messages else "无"
