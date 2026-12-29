"""指标采集：渲染帧率、单帧耗时、内存增长、掉帧与告警切换频率。

仿真模型与真机解耦：渲染耗时由组件类型、刷新率、曲线历史点数与动效开销
计算；内存由基础驻留、组件开销、曲线历史缓冲与动画缓存泄漏计算。它用于
开发阶段的确定性对比与调优排序，不冒充 DevEco/真机实测数据。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any

from .constants import (
    ACCEPT_FPS_MIN,
    ACCEPT_FRAME_TIME_MAX_MS,
    ACCEPT_MEMORY_GROWTH_MAX_PCT,
    ANIMATION_COST_MS,
    ANIMATION_LEAK_CAP_MB_PER_COMPONENT,
    ANIMATION_LEAK_MB_PER_SECOND,
    CHART_HISTORY_COST_PER_POINT_MS,
    CHART_HISTORY_FREE_POINTS,
    COMPONENT_RENDER_COST_MS,
    FRAME_BASE_COST_MS,
    GRADIENT_COST_MS,
    MEMORY_BASE_MB,
    MEMORY_PER_COMPONENT_MB,
    MEMORY_PER_HISTORY_POINT_MB,
)
from .models import CardSpec, ComponentInstance, TelemetryParam
from .simulator import InjectionResult, SimulationConfig, TelemetryFrame, TelemetrySimulator
from .utils import sha256_text


@dataclass
class MemoryProfile:
    start_mb: float
    end_mb: float
    growth_pct: float
    appended_points: float
    animation_leak_mb: float
    animated_components: int
    start_history_points: float
    chart_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_mb": round(self.start_mb, 3),
            "end_mb": round(self.end_mb, 3),
            "growth_pct": round(self.growth_pct, 3),
            "appended_points": round(self.appended_points, 2),
            "animation_leak_mb": round(self.animation_leak_mb, 3),
            "animated_components": self.animated_components,
        }


@dataclass
class TuningMetrics:
    target_fps: int
    duration_seconds: float
    scenario: str
    seed: int
    parameters: int
    injection_frames: int
    injection_effective_fps: float
    render_fps: float
    avg_frame_time_ms: float
    p95_frame_time_ms: float
    max_frame_time_ms: float
    frame_budget_ms: float
    total_frames: int
    dropped_frames: int
    render_work_ms_per_second: float
    memory_start_mb: float
    memory_end_mb: float
    memory_growth_pct: float
    memory_appended_points: float
    animation_leak_mb: float
    alarm_switches: int
    alarm_switches_per_second: float
    alarm_bound_components: int
    injection_checksum: str
    injection_wall_elapsed_ms: float
    injection_realtime: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_fps": self.target_fps,
            "duration_seconds": self.duration_seconds,
            "scenario": self.scenario,
            "seed": self.seed,
            "parameters": self.parameters,
            "injection_frames": self.injection_frames,
            "injection_effective_fps": round(self.injection_effective_fps, 3),
            "injection_checksum": self.injection_checksum,
            "injection_wall_elapsed_ms": round(self.injection_wall_elapsed_ms, 3),
            "injection_realtime": self.injection_realtime,
            "render_fps": round(self.render_fps, 2),
            "avg_frame_time_ms": round(self.avg_frame_time_ms, 3),
            "p95_frame_time_ms": round(self.p95_frame_time_ms, 3),
            "max_frame_time_ms": round(self.max_frame_time_ms, 3),
            "frame_budget_ms": round(self.frame_budget_ms, 3),
            "total_frames": self.total_frames,
            "dropped_frames": self.dropped_frames,
            "render_work_ms_per_second": round(self.render_work_ms_per_second, 3),
            "memory_start_mb": round(self.memory_start_mb, 3),
            "memory_end_mb": round(self.memory_end_mb, 3),
            "memory_growth_pct": round(self.memory_growth_pct, 3),
            "memory_appended_points": round(self.memory_appended_points, 2),
            "animation_leak_mb": round(self.animation_leak_mb, 3),
            "alarm_switches": self.alarm_switches,
            "alarm_switches_per_second": round(self.alarm_switches_per_second, 3),
            "alarm_bound_components": self.alarm_bound_components,
        }


@dataclass
class EvaluationResult:
    metrics: TuningMetrics
    injection: InjectionResult
    alarm_by_component: dict[str, dict[str, Any]] = field(default_factory=dict)
    component_costs: dict[str, float] = field(default_factory=dict)
    memory_profile: MemoryProfile | None = None


def component_render_cost_ms(component: ComponentInstance) -> float:
    """单个组件一次重绘的模型耗时（毫秒）。"""

    cost = COMPONENT_RENDER_COST_MS.get(component.type, 8.0)
    if component.type == "timeline_chart":
        history = int(component.props.get("history_points", 360))
        extra_points = max(0, history - CHART_HISTORY_FREE_POINTS)
        cost *= 1.0 + extra_points * CHART_HISTORY_COST_PER_POINT_MS
    if component.props.get("gradient"):
        cost += GRADIENT_COST_MS
    if component.props.get("animated"):
        cost += ANIMATION_COST_MS
    return cost


def render_work_ms_per_second(card: CardSpec) -> float:
    return sum(component_render_cost_ms(c) * c.refresh.fps for c in card.components)


def forecast_memory(card: CardSpec, duration_seconds: float) -> MemoryProfile:
    """按公开内存模型推算 duration 秒后的驻留内存。"""

    components = card.components
    charts = [c for c in components if c.type == "timeline_chart"]
    start_history = sum(int(c.props.get("history_points", 360)) * 0.5 for c in charts)
    animated = sum(1 for c in components if c.props.get("animated"))
    start_mb = (
        MEMORY_BASE_MB
        + MEMORY_PER_COMPONENT_MB * len(components)
        + MEMORY_PER_HISTORY_POINT_MB * start_history
    )
    appended = 0.0
    for chart in charts:
        history = int(chart.props.get("history_points", 360))
        remaining = history * 0.5
        rate = chart.refresh.fps
        if chart.props.get("downsample"):
            rate /= 4.0
        appended += min(remaining, rate * duration_seconds)
    per_component_leak = min(
        ANIMATION_LEAK_MB_PER_SECOND * duration_seconds,
        ANIMATION_LEAK_CAP_MB_PER_COMPONENT,
    )
    leak = per_component_leak * animated
    end_mb = start_mb + appended * MEMORY_PER_HISTORY_POINT_MB + leak
    growth = ((end_mb - start_mb) / start_mb * 100.0) if start_mb else 0.0
    return MemoryProfile(
        start_mb=start_mb,
        end_mb=end_mb,
        growth_pct=growth,
        appended_points=appended,
        animation_leak_mb=leak,
        animated_components=animated,
        start_history_points=start_history,
        chart_count=len(charts),
    )


def evaluate_card(
    card: CardSpec,
    params: list[TelemetryParam],
    config: SimulationConfig,
    *,
    realtime: bool | None = None,
) -> EvaluationResult:
    """运行一次确定性仿真并采集全部性能/告警指标。

    Args:
        card: 目标卡片描述。
        params: 遥测参数协议。
        config: 帧率、时长、场景、种子与参数规模。
        realtime: 覆盖配置中的实时节拍开关；测试与调优默认加速时间轴。
    """

    simulator = TelemetrySimulator(params, config)
    alarm_activity: dict[str, dict[str, Any]] = {}
    total_switches = 0
    bound = [c for c in card.components if c.alarm is not None and c.binding is not None]
    # 告警防抖状态机：用并行的基础列表替代逐帧 dict 查找；长时 soak 中每帧省下大量解释器开销。
    alarm_count = len(bound)
    param_ids: list[str] = []
    conditions: list[str] = []
    lowers: list[float | None] = []
    uppers: list[float | None] = []
    needs: list[int] = []
    for comp in bound:
        assert comp.alarm is not None and comp.binding is not None
        param_ids.append(comp.binding.param_id)
        conditions.append(comp.alarm.condition)
        lowers.append(comp.alarm.lower)
        uppers.append(comp.alarm.upper)
        needs.append(max(1, comp.alarm.debounce_samples))
    active = [False] * alarm_count
    candidate = [False] * alarm_count
    streak = [0] * alarm_count
    switches = [0] * alarm_count
    samples_seen = [0] * alarm_count

    def consume(frame: TelemetryFrame) -> None:
        vals = frame.values
        for idx in range(alarm_count):
            value = vals.get(param_ids[idx])
            if value is None:
                continue
            samples_seen[idx] += 1
            condition = conditions[idx]
            if condition == "above":
                upper = uppers[idx]
                raw = upper is not None and value > upper
            elif condition == "below":
                lower = lowers[idx]
                raw = lower is not None and value < lower
            else:
                lower = lowers[idx]
                upper = uppers[idx]
                raw = (lower is not None and value < lower) or (upper is not None and value > upper)
            if raw == active[idx]:
                candidate[idx] = raw
                streak[idx] = 0
                continue
            if raw == candidate[idx]:
                streak[idx] += 1
            else:
                candidate[idx] = raw
                streak[idx] = 1
            if streak[idx] >= needs[idx]:
                active[idx] = raw
                switches[idx] += 1
                candidate[idx] = raw
                streak[idx] = 0

    injection = simulator.scan(realtime=realtime, on_frame=consume if alarm_count else None)
    alarm_activity = {}
    for idx, comp in enumerate(bound):
        cid = comp.id
        total_switches += switches[idx]
        alarm_activity[cid] = {
            "component_id": cid,
            "component_name": comp.name,
            "param_id": comp.binding.param_id if comp.binding else None,
            "switches": switches[idx],
            "final_active": active[idx],
            "samples": samples_seen[idx],
            "debounce_samples": comp.alarm.debounce_samples if comp.alarm else 0,
            "level": comp.alarm.level if comp.alarm else None,
        }

    work = render_work_ms_per_second(card)
    target_fps = config.fps
    budget = 1000.0 / target_fps
    base_frame_cost = FRAME_BASE_COST_MS + work / target_fps
    n_frames = injection.frames
    rng = random.Random(int(sha256_text(f"{config.seed}:{card.id}:{target_fps}")[:12], 16))
    samples = [base_frame_cost * (0.94 + 0.12 * rng.random()) for _ in range(n_frames)]
    avg_frame_time = sum(samples) / len(samples)
    render_fps = min(float(target_fps), 1000.0 / avg_frame_time) if avg_frame_time > 0 else float(target_fps)
    dropped = 0
    if render_fps < target_fps:
        dropped = max(0, int(round(n_frames * (1.0 - render_fps / target_fps))))
    max_frame_time = max(samples)
    # 原地排序，省去 sorted() 的整表引用副本；长时 soak 下可显著降低峰值内存。
    samples.sort()
    p95_index = max(0, min(len(samples) - 1, math.ceil(0.95 * len(samples)) - 1))
    memory = forecast_memory(card, config.duration_seconds)
    duration = config.duration_seconds
    metrics = TuningMetrics(
        target_fps=target_fps,
        duration_seconds=duration,
        scenario=config.scenario,
        seed=config.seed,
        parameters=injection.parameters,
        injection_frames=injection.frames,
        injection_effective_fps=injection.effective_fps,
        render_fps=render_fps,
        avg_frame_time_ms=avg_frame_time,
        p95_frame_time_ms=samples[p95_index],
        max_frame_time_ms=max_frame_time,
        frame_budget_ms=budget,
        total_frames=n_frames,
        dropped_frames=dropped,
        render_work_ms_per_second=work,
        memory_start_mb=memory.start_mb,
        memory_end_mb=memory.end_mb,
        memory_growth_pct=memory.growth_pct,
        memory_appended_points=memory.appended_points,
        animation_leak_mb=memory.animation_leak_mb,
        alarm_switches=total_switches,
        alarm_switches_per_second=(total_switches / duration) if duration > 0 else 0.0,
        alarm_bound_components=len(bound),
        injection_checksum=injection.checksum,
        injection_wall_elapsed_ms=injection.wall_elapsed_ms,
        injection_realtime=injection.realtime,
    )
    costs = {c.id: component_render_cost_ms(c) for c in card.components}
    return EvaluationResult(
        metrics=metrics,
        injection=injection,
        alarm_by_component=alarm_activity,
        component_costs=costs,
        memory_profile=memory,
    )


def acceptance_checks(metrics: TuningMetrics) -> list[dict[str, Any]]:
    """对照 SRS A-03 的三项判定，返回结构化验收结论。"""

    checks = [
        {
            "id": "A-03-fps",
            "criterion": f"渲染帧率 ≥ {ACCEPT_FPS_MIN:g} fps",
            "actual": round(metrics.render_fps, 2),
            "threshold": ACCEPT_FPS_MIN,
            "unit": "fps",
            "passed": metrics.render_fps >= ACCEPT_FPS_MIN - 1e-9,
        },
        {
            "id": "A-03-frame-time",
            "criterion": f"平均单帧耗时 ≤ {ACCEPT_FRAME_TIME_MAX_MS:g} ms",
            "actual": round(metrics.avg_frame_time_ms, 3),
            "threshold": ACCEPT_FRAME_TIME_MAX_MS,
            "unit": "ms",
            "passed": metrics.avg_frame_time_ms <= ACCEPT_FRAME_TIME_MAX_MS + 1e-9,
        },
        {
            "id": "A-03-memory",
            "criterion": f"内存增长 ≤ {ACCEPT_MEMORY_GROWTH_MAX_PCT:g}%",
            "actual": round(metrics.memory_growth_pct, 3),
            "threshold": ACCEPT_MEMORY_GROWTH_MAX_PCT,
            "unit": "%",
            "passed": metrics.memory_growth_pct <= ACCEPT_MEMORY_GROWTH_MAX_PCT + 1e-9,
        },
    ]
    return checks


def acceptance_passed(metrics: TuningMetrics) -> bool:
    return all(item["passed"] for item in acceptance_checks(metrics))
