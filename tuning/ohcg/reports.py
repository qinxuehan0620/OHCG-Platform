"""调优报告：分析态报告、回写复测报告与 Markdown 导出（SRS UC-06、C-07）。"""

from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime
from typing import Any

from .advisor import Advice, category_label
from .constants import (
    ACCEPT_FPS_MIN,
    ACCEPT_FRAME_TIME_MAX_MS,
    ACCEPT_MEMORY_GROWTH_MAX_PCT,
    CARD_SIZES,
    SCENARIOS,
    STATES,
)
from .generator import GenerationResult
from .metrics import EvaluationResult, TuningMetrics, acceptance_checks
from .models import CardSpec, Project
from .simulator import SimulationConfig
from .utils import now_iso


def new_report_id() -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"RPT-{stamp}-{uuid.uuid4().hex[:6].upper()}"


def _acceptance(metrics: TuningMetrics) -> dict[str, Any]:
    checks = acceptance_checks(metrics)
    return {"passed": all(c["passed"] for c in checks), "checks": checks}


def _artifact_summary(generation: GenerationResult | None) -> dict[str, Any] | None:
    if generation is None:
        return None
    return {
        "version": generation.card_version,
        "directory": generation.relative_directory,
        "content_digest": generation.content_digest,
        "template_hits": generation.template_hits,
        "component_count": generation.component_count,
        "template_hit_rate": generation.template_hit_rate,
        "fallback_components": generation.manifest.get("fallback_components", []),
        "generated_file_count": len(generation.files),
        "compile_status": generation.manifest.get("compile_status", "not_verified_in_this_environment"),
    }


def build_baseline_report(
    *,
    report_id: str,
    project: Project,
    card: CardSpec,
    config: SimulationConfig,
    evaluation: EvaluationResult,
    advice: list[Advice],
    generation: GenerationResult | None = None,
) -> dict[str, Any]:
    """创建基准分析报告（status=awaiting_writeback）。"""

    baseline_metrics = evaluation.metrics.to_dict()
    baseline_acceptance = _acceptance(evaluation.metrics)
    if baseline_acceptance["passed"]:
        headline = "基准已满足 A-03，可按需继续优化"
    else:
        headline = "基准未通过 A-03，等待应用建议后复测"
    return {
        "report_id": report_id,
        "status": "awaiting_writeback",
        "title": f"调优报告 · {card.name}",
        "created_at": now_iso(),
        "completed_at": None,
        "project": {
            "id": project.id,
            "name": project.name,
            "sdk_version": "API 12",
        },
        "card": {
            "id": card.id,
            "name": card.name,
            "size": card.size,
            "size_label": CARD_SIZES[card.size].label if card.size in CARD_SIZES else card.size,
            "version_before": card.version,
            "version_after": None,
            "state_before": card.state,
            "state_before_label": STATES.get(card.state, card.state),
            "state_after": None,
            "state_after_label": None,
        },
        "simulation": {
            **config.to_dict(),
            "scenario_label": SCENARIOS.get(config.scenario, config.scenario),
            "fps": config.fps,
            "duration_seconds": config.duration_seconds,
            "param_count": config.param_count,
            "realtime": config.realtime,
        },
        "baseline": baseline_metrics,
        "baseline_acceptance": baseline_acceptance,
        "after": None,
        "after_acceptance": None,
        "comparison": None,
        "advice": [a.to_dict() for a in advice],
        "applied_advice_ids": [],
        "applied_advices": [],
        "verdict": {
            "a03_passed": None,
            "improved": None,
            "headline": headline,
            "baseline_passed": baseline_acceptance["passed"],
        },
        "artifacts": {"baseline": _artifact_summary(generation), "after": None},
        "trace": {
            "state_before": card.state,
            "state_after": card.state,
            "history_version_after": card.version,
        },
        "transparency": {
            "execution_mode": "deterministic_accelerated_model"
            if not config.realtime
            else "realtime_simulated_injection_model",
            "real_device_verified": False,
            "model": "OHCG 仿真成本/内存/告警防抖模型；不是 DevEco 真机实测",
            "thresholds": {
                "fps_min": ACCEPT_FPS_MIN,
                "frame_time_max_ms": ACCEPT_FRAME_TIME_MAX_MS,
                "memory_growth_max_pct": ACCEPT_MEMORY_GROWTH_MAX_PCT,
            },
            "redaction": "报告不记录原始遥测值，仅记录参数编号、统计与状态；符合 C-07。",
            "notes": [
                "调优建议的单项预计收益由同一模型估算，多项建议的效果可能重叠，最终以复测为准。",
                "仿真验证用于开发阶段排序与回归；验收阶段仍需在 OpenHarmony 平板上以相同规模校准。",
            ],
        },
    }


def complete_report(
    report: dict[str, Any],
    *,
    card_after: CardSpec,
    after_evaluation: EvaluationResult,
    applied_advices: list[Advice],
    after_generation: GenerationResult | None = None,
) -> dict[str, Any]:
    """在回写并复测后补全报告，返回新对象（不修改入参）。"""

    result = copy.deepcopy(report)
    before_dict = result["baseline"]
    after_dict = after_evaluation.metrics.to_dict()
    # 使用结构化字段计算差值，避免反序列化整个 dataclass。
    comparison = _comparison_from_dicts(before_dict, after_dict)
    after_acceptance = _acceptance(after_evaluation.metrics)
    improved = (
        after_dict["avg_frame_time_ms"] < before_dict["avg_frame_time_ms"] - 1e-9
        or after_dict["render_fps"] > before_dict["render_fps"] + 1e-9
        or after_dict["memory_growth_pct"] < before_dict["memory_growth_pct"] - 1e-9
        or after_dict["alarm_switches"] < before_dict["alarm_switches"]
    )
    result.update(
        {
            "status": "completed",
            "completed_at": now_iso(),
            "after": after_dict,
            "after_acceptance": after_acceptance,
            "comparison": comparison,
            "applied_advice_ids": [a.id for a in applied_advices],
            "applied_advices": [a.to_dict() for a in applied_advices],
            "card": {
                **result["card"],
                "version_after": card_after.version,
                "state_after": card_after.state,
                "state_after_label": STATES.get(card_after.state, card_after.state),
            },
            "trace": {
                "state_before": result["card"].get("state_before", "generated"),
                "state_after": card_after.state,
                "history_version_after": card_after.version,
                "history_tail": [e.to_dict() for e in card_after.history[-4:]],
            },
            "artifacts": {"baseline": result["artifacts"].get("baseline"), "after": _artifact_summary(after_generation)},
            "verdict": {
                "a03_passed": after_acceptance["passed"],
                "improved": improved,
                "baseline_passed": result["baseline_acceptance"]["passed"],
                "headline": (
                    "A-03 通过："
                    if after_acceptance["passed"]
                    else "A-03 未通过："
                )
                + f"帧率 {before_dict['render_fps']:.2f} → {after_dict['render_fps']:.2f} fps，"
                + f"单帧 {before_dict['avg_frame_time_ms']:.2f} → {after_dict['avg_frame_time_ms']:.2f} ms，"
                + f"内存增长 {before_dict['memory_growth_pct']:.2f}% → {after_dict['memory_growth_pct']:.2f}%，"
                + f"告警切换 {before_dict['alarm_switches_per_second']:.1f} → {after_dict['alarm_switches_per_second']:.1f} 次/秒",
            },
        }
    )
    return result


def _comparison_from_dicts(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    frame_reduction = before["avg_frame_time_ms"] - after["avg_frame_time_ms"]
    frame_pct = frame_reduction / before["avg_frame_time_ms"] * 100.0 if before["avg_frame_time_ms"] else 0.0
    return {
        "render_fps_delta": round(after["render_fps"] - before["render_fps"], 2),
        "render_fps_delta_pct": round(
            ((after["render_fps"] - before["render_fps"]) / before["render_fps"] * 100.0)
            if before["render_fps"]
            else 0.0,
            2,
        ),
        "avg_frame_time_reduction_ms": round(frame_reduction, 3),
        "avg_frame_time_reduction_pct": round(frame_pct, 2),
        "dropped_frames_reduction": before["dropped_frames"] - after["dropped_frames"],
        "memory_growth_delta_pp": round(after["memory_growth_pct"] - before["memory_growth_pct"], 3),
        "memory_growth_reduction_pp": round(before["memory_growth_pct"] - after["memory_growth_pct"], 3),
        "memory_end_reduction_mb": round(before["memory_end_mb"] - after["memory_end_mb"], 3),
        "alarm_switches_reduction": before["alarm_switches"] - after["alarm_switches"],
        "alarm_switches_per_second_reduction": round(
            before["alarm_switches_per_second"] - after["alarm_switches_per_second"], 3
        ),
        "render_work_reduction_ms_per_second": round(
            before["render_work_ms_per_second"] - after["render_work_ms_per_second"], 3
        ),
    }


def report_to_json(report: dict[str, Any], *, indent: int = 2) -> str:
    return json.dumps(report, ensure_ascii=False, indent=indent) + "\n"


def _fmt(value: Any, places: int = 2) -> str:
    if isinstance(value, bool):
        return "通过" if value else "未通过"
    if isinstance(value, (int, float)):
        return f"{value:.{places}f}"
    return str(value)


def report_to_markdown(report: dict[str, Any]) -> str:
    """生成可直接提交/归档的中文 Markdown 调优报告。"""

    baseline = report["baseline"]
    after = report.get("after")
    comp = report.get("comparison")
    sim = report["simulation"]
    card = report["card"]
    artifacts = report.get("artifacts", {})
    lines: list[str] = []
    lines.append(f"# {report['title']}")
    lines.append("")
    lines.append(f"- 报告编号：`{report['report_id']}`")
    lines.append(f"- 状态：**{'已完成回写复测' if report['status'] == 'completed' else '等待应用建议'}**")
    lines.append(f"- 工程：{report['project']['name']}（`{report['project']['id']}`）")
    lines.append(f"- 卡片：{card['name']}（`{card['id']}`，{card.get('size_label', card['size'])}）")
    lines.append(f"- 生成时间：{report['created_at']}；完成时间：{report.get('completed_at') or '—'}")
    lines.append("")
    lines.append("> **判定摘要**：" + report["verdict"]["headline"])
    lines.append("")
    lines.append("## 1. 仿真配置与口径")
    lines.append("")
    lines.append("| 项 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 场景 | {sim.get('scenario_label', sim['scenario'])}（`{sim['scenario']}`） |")
    lines.append(f"| 目标/注入帧率 | {sim['fps']} fps（1–30 fps 可调） |")
    lines.append(f"| 仿真时长 | {sim['duration_seconds']:g} s |")
    lines.append(f"| 参数规模 | {baseline['parameters']} 个（单进程支持 ≥200） |")
    lines.append(f"| 随机种子 | {sim['seed']} |")
    lines.append(f"| 执行方式 | {'实时节拍注入 + 性能模型' if sim.get('realtime') else '确定性加速时间轴 + 性能模型'} |")
    lines.append("| 验收阈值 | A-03：渲染帧率 ≥30 fps、平均单帧耗时 ≤16 ms、内存增长 ≤10% |")
    lines.append("")
    lines.append("## 2. 调优前后指标对比")
    lines.append("")
    lines.append("| 指标 | 基准（调优前） | 复测（调优后） | 变化 |")
    lines.append("| --- | ---: | ---: | ---: |")
    lines.append(f"| 渲染帧率 (fps) | {_fmt(baseline['render_fps'])} | {_fmt(after['render_fps']) if after else '—'} | {('%+.2f' % comp['render_fps_delta']) if comp else '—'} |")
    lines.append(f"| 平均单帧耗时 (ms) | {_fmt(baseline['avg_frame_time_ms'], 3)} | {_fmt(after['avg_frame_time_ms'], 3) if after else '—'} | {('%+.3f' % -comp['avg_frame_time_reduction_ms']) if comp else '—'} |")
    lines.append(f"| P95 单帧耗时 (ms) | {_fmt(baseline['p95_frame_time_ms'], 3)} | {_fmt(after['p95_frame_time_ms'], 3) if after else '—'} | — |")
    after_drop = f"{after['dropped_frames']} / {after['total_frames']}" if after else "—"
    lines.append(f"| 掉帧数 (帧) | {baseline['dropped_frames']} / {baseline['total_frames']} | {after_drop} | {('%+d' % -comp['dropped_frames_reduction']) if comp else '—'} |")
    lines.append(f"| 内存增长 (%) | {_fmt(baseline['memory_growth_pct'], 3)} | {_fmt(after['memory_growth_pct'], 3) if after else '—'} | {('%+.3f pp' % -comp['memory_growth_reduction_pp']) if comp else '—'} |")
    lines.append(f"| 告警切换 (次/秒) | {_fmt(baseline['alarm_switches_per_second'], 2)} | {_fmt(after['alarm_switches_per_second'], 2) if after else '—'} | {('%+.2f' % -comp['alarm_switches_per_second_reduction']) if comp else '—'} |")
    lines.append(f"| 渲染负载 (ms/s) | {_fmt(baseline['render_work_ms_per_second'], 1)} | {_fmt(after['render_work_ms_per_second'], 1) if after else '—'} | {('%+.1f' % -comp['render_work_reduction_ms_per_second']) if comp else '—'} |")
    lines.append("")
    lines.append("> 负号表示指标下降。内存增长为相对仿真开始时驻留内存的比例；原始遥测值与内存快照不落盘。")
    lines.append("")
    lines.append("## 3. A-03 验收判定")
    lines.append("")
    lines.append("| A-03 子项 | 判定标准 | 基准实测 | 复测结果 | 结论 |")
    lines.append("| --- | --- | ---: | ---: | --- |")
    checks_after = {c["id"]: c for c in (report.get("after_acceptance") or {}).get("checks", [])}
    for check in report["baseline_acceptance"]["checks"]:
        after_check = checks_after.get(check["id"])
        after_val = _fmt(after_check["actual"], 3 if check["unit"] == "ms" else 2) + f" {check['unit']}" if after_check else "—"
        result_text = ("✅ 通过" if after_check["passed"] else "❌ 未通过") if after_check else "待复测"
        lines.append(
            f"| {check['id']} | {check['criterion']} | {_fmt(check['actual'], 3 if check['unit'] == 'ms' else 2)} {check['unit']} | {after_val} | {result_text} |"
        )
    lines.append("")
    if report.get("after_acceptance"):
        lines.append(f"**复测总体结论：{'A-03 通过' if report['after_acceptance']['passed'] else 'A-03 未通过'}。**")
    else:
        lines.append("**当前仅有基准结果，尚未回写建议，复测待执行。**")
    lines.append("")
    lines.append("## 4. 调优建议与回写")
    lines.append("")
    if report.get("applied_advices"):
        lines.append("本次采纳并回写的建议如下：")
        lines.append("")
        lines.append("| 编号 | 类别 | 建议 | 作用对象 | 预计收益 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for adv in report["applied_advices"]:
            lines.append(
                f"| {adv['id']} | {category_label(adv['category'])} | {adv['title']} | {adv['target_name']} | {adv['expected_gain']} |"
            )
    else:
        lines.append("当前报告为基准分析，列出了全部候选建议，尚未选择回写：")
        lines.append("")
        lines.append("| 编号 | 类别 | 建议 | 优先 | 预计收益 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for adv in report.get("advice", []):
            lines.append(
                f"| {adv['id']} | {category_label(adv['category'])} | {adv['title']} | {adv['priority']} | {adv['expected_gain']} |"
            )
    lines.append("")
    lines.append("## 5. 生成产物与模板命中")
    lines.append("")
    for label, key in (("基准工程", "baseline"), ("复测工程", "after")):
        art = artifacts.get(key)
        if not art:
            continue
        lines.append(f"- **{label}**：版本 `{art['version']}`，目录 `{art['directory']}`")
        lines.append(f"  - 模板命中 {art['template_hits']}/{art['component_count']}（{art['template_hit_rate'] * 100:.1f}%），生成文件 {art['generated_file_count']} 个")
        lines.append(f"  - 内容校验值：`{art['content_digest']}`")
        if art.get("fallback_components"):
            lines.append(f"  - 回退组件：{len(art['fallback_components'])} 个（见生成清单）")
    lines.append("")
    lines.append("## 6. 版本与状态轨迹")
    lines.append("")
    lines.append(f"- 描述版本：`{card['version_before']}` → `{card.get('version_after') or '（待回写）'}`")
    lines.append(
        f"- 生命周期状态：`{card.get('state_before_label', card.get('state_before', '—'))}` → "
        f"`{card.get('state_after_label') or '（待回写）'}`"
    )
    history = (report.get("trace") or {}).get("history_tail") or []
    if history:
        lines.append("")
        lines.append("| 版本 | 动作 | 迁移 | 时间 |")
        lines.append("| --- | --- | --- | --- |")
        for ev in history:
            lines.append(
                f"| {ev['version']} | {ev['action']} | {STATES.get(ev['from'], ev['from'])} → {STATES.get(ev['to'], ev['to'])} | {ev['at']} |"
            )
    lines.append("")
    lines.append("## 7. 口径、限制与可追溯性")
    lines.append("")
    transparency = report.get("transparency", {})
    lines.append(f"- 执行模式：`{transparency.get('execution_mode', '')}`；真机实测：`{'是' if transparency.get('real_device_verified') else '否'}`。")
    lines.append(f"- 模型说明：{transparency.get('model', '')}。")
    lines.append(f"- 数据脱敏：{transparency.get('redaction', '')}")
    for note in transparency.get("notes", []):
        lines.append(f"- {note}")
    lines.append("- 生成工程仅完成结构与模板校验；本环境没有 DevEco Studio 与 API 12 SDK，未执行真机编译、签名与安装。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("OHCG · 面向航天地面终端的 OpenHarmony 服务卡片生成与调优平台 · 秦雪涵工作线原型")
    lines.append("")
    return "\n".join(lines)
