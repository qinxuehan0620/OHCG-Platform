"""调优建议引擎：根据基准指标与描述配置给出可回写的结构化建议。

每条 Advice 都携带一组可审计的 set patches；回写由 ``apply_patches`` 完成，
随后必须经过校验、重新生成与复测，收益以复测结果为准。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .constants import (
    ACCEPT_MEMORY_GROWTH_MAX_PCT,
    ALARM_LEVELS,
    COMPONENT_TYPES,
    RECOMMENDED_FPS,
    TIERS,
)
from .metrics import EvaluationResult, TuningMetrics, forecast_memory, render_work_ms_per_second
from .models import CardSpec, ComponentInstance
from .simulator import SimulationConfig


@dataclass
class Advice:
    id: str
    title: str
    category: str  # refresh | memory | animation | visual | alarm
    priority: str  # high | medium | low
    target_component_id: str | None
    target_component_ids: list[str]
    target_name: str
    rationale: str
    patches: list[dict[str, Any]]
    expected_gain: str
    estimated_frame_time_saving_ms: float = 0.0
    estimated_memory_saving_mb: float = 0.0
    estimated_memory_growth_reduction_pp: float = 0.0
    estimated_alarm_switch_reduction_per_s: float = 0.0
    selected_by_default: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "category": self.category,
            "priority": self.priority,
            "target_component_id": self.target_component_id,
            "target_component_ids": list(self.target_component_ids),
            "target_name": self.target_name,
            "rationale": self.rationale,
            "patches": [dict(p) for p in self.patches],
            "expected_gain": self.expected_gain,
            "estimated_frame_time_saving_ms": round(self.estimated_frame_time_saving_ms, 3),
            "estimated_memory_saving_mb": round(self.estimated_memory_saving_mb, 3),
            "estimated_memory_growth_reduction_pp": round(self.estimated_memory_growth_reduction_pp, 3),
            "estimated_alarm_switch_reduction_per_s": round(self.estimated_alarm_switch_reduction_per_s, 3),
            "selected_by_default": self.selected_by_default,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Advice":
        return cls(
            id=str(data.get("id", "")),
            title=str(data.get("title", "")),
            category=str(data.get("category", "refresh")),
            priority=str(data.get("priority", "medium")),
            target_component_id=data.get("target_component_id"),
            target_component_ids=list(data.get("target_component_ids") or []),
            target_name=str(data.get("target_name", "")),
            rationale=str(data.get("rationale", "")),
            patches=[dict(p) for p in data.get("patches", [])],
            expected_gain=str(data.get("expected_gain", "")),
            estimated_frame_time_saving_ms=float(data.get("estimated_frame_time_saving_ms", 0.0)),
            estimated_memory_saving_mb=float(data.get("estimated_memory_saving_mb", 0.0)),
            estimated_memory_growth_reduction_pp=float(data.get("estimated_memory_growth_reduction_pp", 0.0)),
            estimated_alarm_switch_reduction_per_s=float(data.get("estimated_alarm_switch_reduction_per_s", 0.0)),
            selected_by_default=bool(data.get("selected_by_default", True)),
        )


_PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}
_CATEGORY_LABEL = {
    "refresh": "刷新策略",
    "memory": "历史缓冲",
    "animation": "持续动效",
    "visual": "绘制开销",
    "alarm": "告警防抖",
}


def apply_patches(card: CardSpec, patches: list[dict[str, Any]]) -> CardSpec:
    """把一组白名单 set patch 应用到卡片克隆；未知字段抛 ValueError。"""

    updated = card.clone()
    for patch in patches:
        if patch.get("op") != "set":
            raise ValueError(f"不支持的调优补丁操作：{patch.get('op')!r}")
        component_id = patch.get("component_id")
        field_name = patch.get("field")
        value = patch.get("value")
        comp = updated.component(str(component_id))
        if comp is None:
            raise ValueError(f"调优补丁指向不存在的组件：{component_id!r}")
        if field_name == "refresh.fps":
            comp.refresh.fps = int(value)
        elif field_name == "refresh.tier":
            comp.refresh.tier = str(value)
        elif field_name == "alarm.debounce_samples":
            if comp.alarm is None:
                raise ValueError(f"组件 {component_id} 未配置告警，无法设置防抖")
            comp.alarm.debounce_samples = int(value)
        elif field_name == "alarm.level":
            if comp.alarm is None:
                raise ValueError(f"组件 {component_id} 未配置告警，无法设置等级")
            comp.alarm.level = str(value)
        elif field_name == "props.animated":
            comp.props["animated"] = bool(value)
        elif field_name == "props.gradient":
            comp.props["gradient"] = bool(value)
        elif field_name == "props.history_points":
            comp.props["history_points"] = int(value)
        elif field_name == "props.downsample":
            comp.props["downsample"] = bool(value)
        else:
            raise ValueError(f"不支持的调优补丁字段：{field_name!r}")
    return updated


def _title(comp: ComponentInstance) -> str:
    value = comp.props.get("title")
    return str(value) if value else comp.name


def _advice_id_sort_key(adv: Advice) -> tuple[int, float, str]:
    impact = (
        adv.estimated_frame_time_saving_ms
        + adv.estimated_memory_saving_mb * 0.15
        + adv.estimated_alarm_switch_reduction_per_s * 0.25
    )
    return (_PRIORITY_RANK.get(adv.priority, 3), -impact, adv.title)


def generate_advice(card: CardSpec, evaluation: EvaluationResult, config: SimulationConfig) -> list[Advice]:
    """按规则生成调优建议，再用同一成本/内存模型估算单项收益。"""

    metrics = evaluation.metrics
    target_fps = config.fps
    duration = config.duration_seconds
    work_before = render_work_ms_per_second(card)
    memory_before = forecast_memory(card, duration)
    advice: list[Advice] = []

    def estimate(patch_list: list[dict[str, Any]]) -> tuple[TuningMetrics, float, float, float, float]:
        patched = apply_patches(card, patch_list)
        work_after = render_work_ms_per_second(patched)
        saving_ms = max(0.0, (work_before - work_after) / target_fps)
        memory_after = forecast_memory(patched, duration)
        mem_saving = max(0.0, memory_before.end_mb - memory_after.end_mb)
        growth_pp = max(0.0, memory_before.growth_pct - memory_after.growth_pct)
        return metrics, saving_ms, mem_saving, growth_pp, memory_after.growth_pct

    # 1) 刷新率：高开销曲线与低优先级状态组件
    for comp in card.components:
        rec_table = RECOMMENDED_FPS.get(comp.type)
        if not rec_table or comp.refresh.tier not in rec_table:
            continue
        recommended = rec_table[comp.refresh.tier]
        if comp.refresh.fps <= recommended:
            continue
        patches = [{"op": "set", "component_id": comp.id, "field": "refresh.fps", "value": recommended}]
        _, saving, mem_saving, growth_pp, _ = estimate(patches)
        priority = "high" if saving >= 2.0 else ("medium" if saving >= 0.45 else "low")
        type_label = COMPONENT_TYPES[comp.type].label if comp.type in COMPONENT_TYPES else comp.type
        advice.append(
            Advice(
                id="",
                title=f"降低「{_title(comp)}」刷新率 {comp.refresh.fps} → {recommended} fps",
                category="refresh",
                priority=priority,
                target_component_id=comp.id,
                target_component_ids=[comp.id],
                target_name=f"{comp.name}（{comp.id}）",
                rationale=(
                    f"{type_label}当前为{TIERS.get(comp.refresh.tier, comp.refresh.tier)}，"
                    f"建议上限 {recommended} fps。该组件一次重绘的模型开销约 "
                    f"{evaluation.component_costs.get(comp.id, 0):.2f} ms。"
                ),
                patches=patches,
                expected_gain=(
                    f"预计每帧节省约 {saving:.2f} ms，刷新负载减少约 {saving * target_fps:.1f} ms/s"
                ),
                estimated_frame_time_saving_ms=saving,
                estimated_memory_saving_mb=mem_saving,
                estimated_memory_growth_reduction_pp=growth_pp,
            )
        )

    # 2) 曲线历史缓冲与降采样
    for comp in card.components:
        if comp.type != "timeline_chart":
            continue
        history = int(comp.props.get("history_points", 360))
        downsample = bool(comp.props.get("downsample", False))
        if history <= 120 and downsample:
            continue
        patches = [
            {"op": "set", "component_id": comp.id, "field": "props.history_points", "value": min(history, 120)},
            {"op": "set", "component_id": comp.id, "field": "props.downsample", "value": True},
        ]
        _, saving, mem_saving, growth_pp, _ = estimate(patches)
        priority = "high" if (saving >= 2.0 or metrics.memory_growth_pct > ACCEPT_MEMORY_GROWTH_MAX_PCT) else "medium"
        advice.append(
            Advice(
                id="",
                title=f"为「{_title(comp)}」启用降采样并限制历史点数 {history} → {min(history, 120)}",
                category="memory",
                priority=priority,
                target_component_id=comp.id,
                target_component_ids=[comp.id],
                target_name=f"{comp.name}（{comp.id}）",
                rationale=(
                    f"曲线保留 {history} 个历史点，单次重绘随点数线性增耗，且样本按 {comp.refresh.fps} fps 写入缓冲；"
                    "降采样按 1/4 写入并限制到 120 点，可同时降低重绘成本与内存增长。"
                ),
                patches=patches,
                expected_gain=(
                    f"预计每帧节省约 {saving:.2f} ms；本仿真时长内内存少增长约 {mem_saving:.2f} MB"
                    f"（内存增长率约 -{growth_pp:.1f} 个百分点）"
                ),
                estimated_frame_time_saving_ms=saving,
                estimated_memory_saving_mb=mem_saving,
                estimated_memory_growth_reduction_pp=growth_pp,
            )
        )

    # 3) 动效与渐变开销
    for comp in card.components:
        if comp.props.get("animated"):
            patches = [{"op": "set", "component_id": comp.id, "field": "props.animated", "value": False}]
            _, saving, mem_saving, growth_pp, _ = estimate(patches)
            priority = "medium" if (saving >= 0.45 or mem_saving >= 1.0) else "low"
            advice.append(
                Advice(
                    id="",
                    title=f"关闭「{_title(comp)}」的持续动画",
                    category="animation",
                    priority=priority,
                    target_component_id=comp.id,
                    target_component_ids=[comp.id],
                    target_name=f"{comp.name}（{comp.id}）",
                    rationale=(
                        "持续动效使每次重绘增加固定耗时，并在内存模型中产生动画缓存增长；"
                        "稳态监视卡片优先保留数据刷新，不保留常驻装饰动画。"
                    ),
                    patches=patches,
                    expected_gain=(
                        f"预计每帧节省约 {saving:.2f} ms，本仿真时长内内存少增长约 {mem_saving:.2f} MB"
                    ),
                    estimated_frame_time_saving_ms=saving,
                    estimated_memory_saving_mb=mem_saving,
                    estimated_memory_growth_reduction_pp=growth_pp,
                )
            )
        if comp.props.get("gradient"):
            patches = [{"op": "set", "component_id": comp.id, "field": "props.gradient", "value": False}]
            _, saving, mem_saving, growth_pp, _ = estimate(patches)
            advice.append(
                Advice(
                    id="",
                    title=f"关闭「{_title(comp)}」的非必要渐变绘制",
                    category="visual",
                    priority="low",
                    target_component_id=comp.id,
                    target_component_ids=[comp.id],
                    target_name=f"{comp.name}（{comp.id}）",
                    rationale="渐变会增加每次重绘的绘制开销；低信息密度的静态装饰可用纯色替代。",
                    patches=patches,
                    expected_gain=f"预计每帧节省约 {saving:.2f} ms",
                    estimated_frame_time_saving_ms=saving,
                    estimated_memory_saving_mb=mem_saving,
                    estimated_memory_growth_reduction_pp=growth_pp,
                )
            )

    # 4) 告警防抖：同一参数上的多个告警组件合并为一条建议
    groups: dict[str, list[ComponentInstance]] = {}
    for comp in card.components:
        if comp.alarm is None or comp.binding is None:
            continue
        activity = evaluation.alarm_by_component.get(comp.id, {})
        switches = int(activity.get("switches", 0))
        if switches >= 2 and comp.alarm.debounce_samples < 3:
            groups.setdefault(comp.binding.param_id, []).append(comp)
    for param_id, comps in groups.items():
        patches = [
            {"op": "set", "component_id": c.id, "field": "alarm.debounce_samples", "value": 3}
            for c in comps
        ]
        reduction = sum(
            evaluation.alarm_by_component.get(c.id, {}).get("switches", 0) / duration for c in comps
        )
        names = "、".join(f"「{_title(c)}」" for c in comps)
        levels = "、".join(sorted({ALARM_LEVELS.get(c.alarm.level, {}).get("label", c.alarm.level) for c in comps if c.alarm}))
        advice.append(
            Advice(
                id="",
                title=f"为 {names} 设置 3 样本告警防抖",
                category="alarm",
                priority="high" if reduction >= 5.0 else "medium",
                target_component_id=comps[0].id,
                target_component_ids=[c.id for c in comps],
                target_name="、".join(f"{c.name}（{c.id}）" for c in comps),
                rationale=(
                    f"参数 {param_id} 的抖动场景让 {levels} 告警反复切换，当前合计约 {reduction:.1f} 次/秒；"
                    "连续多个样本确认后再切换可抑制噪声引起的闪烁。"
                ),
                patches=patches,
                expected_gain=f"预计消除抖动引起的频繁切换（当前合计约 {reduction:.1f} 次/秒）",
                estimated_frame_time_saving_ms=0.0,
                estimated_memory_saving_mb=0.0,
                estimated_memory_growth_reduction_pp=0.0,
                estimated_alarm_switch_reduction_per_s=reduction,
            )
        )

    advice.sort(key=_advice_id_sort_key)
    for idx, item in enumerate(advice, start=1):
        item.id = f"ADV-{idx:02d}"
    return advice


def category_label(category: str) -> str:
    return _CATEGORY_LABEL.get(category, category)
