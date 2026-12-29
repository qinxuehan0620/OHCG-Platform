"""OHCG 一体化调优桥：在 Node 统一服务与秦雪涵 Python 调优内核之间做契约转换。

输入（stdin JSON）：
  {"action":"analyze|apply", "projectId":"...", "projectName":"...", "spec":{editor CardSpec},
   "dict":{editor ParamDict}, "cardIndex":0, "config":{...}, "adviceIds":["ADV-01", ...]}
输出（stdout JSON）：基线/建议/复测指标，以及 apply 时映射回编辑器契约的 tuned spec。
只使用 Python 标准库 + 自带 ohcg 内核，不需要 Flask / 虚拟环境。
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ohcg.advisor import generate_advice  # noqa: E402
from ohcg.constants import COMPONENT_TYPES, MAX_CARDS_PER_PROJECT, MAX_COMPONENTS_PER_PROJECT  # noqa: E402
from ohcg.metrics import acceptance_checks, acceptance_passed, evaluate_card  # noqa: E402
from ohcg.models import (  # noqa: E402
    AlarmRule,
    CardSpec,
    ComponentInstance,
    ParamBinding,
    RefreshPolicy,
    TelemetryParam,
)
from ohcg.simulator import SimulationConfig  # noqa: E402
from ohcg.tuning import TuningController  # noqa: E402
from ohcg.utils import bump_version  # noqa: E402
from ohcg.validation import validate_card  # noqa: E402

# 屈晓然编辑器的 8 类组件 → 秦雪涵调优内核的组件类型。
# 映射保持语义：仪表/告警灯/告警条按“分级告警条”模型评估（含重绘成本与其动态效果），
# 曲线按 timeline_chart 评估，状态/指令按状态类评估，文本/数值按数值面板评估。
TYPE_TO_TUNING: dict[str, str] = {
    "valuePanel": "telemetry_value",
    "gaugeDashboard": "threshold_gauge",
    "alarmLamp": "threshold_gauge",
    "alarmBar": "threshold_gauge",
    "timelineCurve": "timeline_chart",
    "commandButton": "mode_status",
    "statusItem": "link_status",
    "textFallback": "telemetry_value",
    # 兼容沈思琦生成器原生类型（直接提交时也能调优）
    "gauge": "threshold_gauge",
    "alarmLight": "threshold_gauge",
    "timeSeries": "timeline_chart",
    "attitude": "attitude_indicator",
    "statusList": "link_status",
    "text": "telemetry_value",
    "structure": "telemetry_value",
}

# 编辑器当前没有显式动画/历史点属性；为其“动态预览”的仪表与曲线建立可调优的默认模型。
# 这些值会随调优结果写入组件的 props，下一次分析继续沿用（编辑器会原样保留未知字段）。
DEFAULT_TUNING_PROPS: dict[str, dict[str, Any]] = {
    "gaugeDashboard": {"animated": True, "gradient": True},
    "alarmBar": {"animated": False, "gradient": True},
    "timelineCurve": {"history_points": 720, "downsample": False, "animated": True, "gradient": True},
}
TUNING_PROP_KEYS = ("history_points", "downsample", "animated", "gradient")

CARD_SIZE_TO_TUNING = {"2x2": "small", "2x4": "medium", "4x4": "large", "small": "small", "medium": "medium", "large": "large"}


def _error(code: str, message: str, details: Any = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": False, "error": {"code": code, "message": message}}
    if details is not None:
        payload["error"]["details"] = details
    return payload


def _to_config(raw: dict[str, Any] | None) -> SimulationConfig:
    raw = raw or {}
    return SimulationConfig(
        fps=int(raw.get("fps", 30)),
        duration_seconds=float(raw.get("duration_seconds", raw.get("durationSeconds", 6.0))),
        scenario=str(raw.get("scenario", "jitter")),
        seed=int(raw.get("seed", 20261220)),
        realtime=False,
    )


def _protocol_from_editor(dictionary: dict[str, Any]) -> list[TelemetryParam]:
    result: list[TelemetryParam] = []
    for item in dictionary.get("params", []):
        if not isinstance(item, dict):
            continue
        rng = item.get("range") or {}
        result.append(
            TelemetryParam(
                param_id=str(item.get("paramId", "")).strip(),
                name=str(item.get("name", "")).strip() or str(item.get("paramId", "")),
                unit=str(item.get("unit", "")),
                range_min=float(rng.get("min", 0.0)),
                range_max=float(rng.get("max", 100.0)),
                group=str(item.get("group", "通用")),
                decimals=1,
            )
        )
    return result


def _editor_alarm_to_python(alarm: dict[str, Any] | None, fps: int) -> AlarmRule | None:
    if not isinstance(alarm, dict):
        return None
    level_number = int(alarm.get("level", 2))
    level = {1: "info", 2: "warning", 3: "critical", 4: "critical"}.get(level_number, "warning")
    debounce_ms = float(alarm.get("debounceMs", 0) or 0)
    debounce_samples = max(0, int(round(debounce_ms * max(1, fps) / 1000.0)))
    return AlarmRule(
        condition="outside",
        lower=float(alarm["low"]),
        upper=float(alarm["high"]),
        level=level,
        debounce_samples=debounce_samples,
    )


def _editor_card_to_python(spec: dict[str, Any], dictionary: dict[str, Any], card_index: int, project_id: str, project_name: str) -> tuple[CardSpec, list[TelemetryParam]]:
    cards = spec.get("cards") or []
    if not isinstance(cards, list) or not 1 <= len(cards) <= MAX_CARDS_PER_PROJECT:
        raise ValueError(f"卡片数量必须为 1 至 {MAX_CARDS_PER_PROJECT} 张")
    if not isinstance(card_index, int) or card_index < 0 or card_index >= len(cards):
        raise ValueError(f"cardIndex 越界：{card_index}")
    if sum(len(c.get("components") or []) for c in cards) > MAX_COMPONENTS_PER_PROJECT:
        raise ValueError(f"单工程组件总数不能超过 {MAX_COMPONENTS_PER_PROJECT}（P-09）")
    raw_card = cards[card_index]
    params_by_id = {p.param_id: p for p in _protocol_from_editor(dictionary)}
    comps: list[ComponentInstance] = []
    for index, raw in enumerate(raw_card.get("components") or []):
        editor_type = str(raw.get("type", ""))
        if editor_type not in TYPE_TO_TUNING:
            raise ValueError(f"未知组件类型：{editor_type}")
        binding_raw = raw.get("binding") or {}
        param_id = str(binding_raw.get("paramId", ""))
        param = params_by_id.get(param_id)
        if param is None:
            raise ValueError(f"组件 {raw.get('id')} 绑定了不存在的参数 {param_id}")
        refresh_level = int(binding_raw.get("refreshLevel", 5))
        py_type = TYPE_TO_TUNING[editor_type]
        props = dict(COMPONENT_TYPES[py_type].default_props)
        props.update(DEFAULT_TUNING_PROPS.get(editor_type, {}))
        props.update(raw.get("props") or {})
        props["title"] = param.name
        rect = raw.get("rect") or {}
        # 编辑器 rect 是 0..1；Python 模型是 0..100 百分比坐标。
        x = round(float(rect.get("x", 0)) * 100, 4)
        y = round(float(rect.get("y", 0)) * 100, 4)
        w = round(float(rect.get("w", 1)) * 100, 4)
        h = round(float(rect.get("h", 1)) * 100, 4)
        alarm = _editor_alarm_to_python(raw.get("alarm"), refresh_level)
        # 编辑器 alarm 只有越界（outside）语义；Python 模型将 low/high 映射为 lower/upper。
        if alarm is not None:
            # 编辑器没有“当前值”字段；由仿真器按量程中点/限值抖动产生数据。
            pass
        comps.append(
            ComponentInstance(
                id=str(raw.get("id", f"c{index + 1}")),
                type=py_type,
                name=param.name,
                x=x,
                y=y,
                w=w,
                h=h,
                z_index=index,
                props=props,
                binding=ParamBinding.from_param(param),
                alarm=alarm,
                refresh=RefreshPolicy(fps=max(1, min(10, refresh_level))),
            )
        )
    version = str(spec.get("specVersion", "1.0.0"))
    card = CardSpec(
        id=f"card-{card_index + 1}",
        name=str(raw_card.get("name") or project_name or "卡片"),
        size=CARD_SIZE_TO_TUNING.get(str(raw_card.get("size", "2x4")), "medium"),
        version=version,
        state="generated",
        components=comps,
    )
    return card, list(params_by_id.values())


def _python_card_to_editor(editor_spec: dict[str, Any], card_index: int, py_card: CardSpec) -> dict[str, Any]:
    """把调优后的 Python 描述映射回编辑器契约，保留编辑器的所有原字段。"""

    tuned = copy.deepcopy(editor_spec)
    if card_index >= len(tuned.get("cards", [])):
        raise ValueError("cardIndex 越界")
    py_by_id = {c.id: c for c in py_card.components}
    for raw in tuned["cards"][card_index].get("components", []):
        py = py_by_id.get(str(raw.get("id")))
        if py is None:
            continue
        binding = raw.setdefault("binding", {})
        binding["refreshLevel"] = max(1, min(10, int(py.refresh.fps)))
        if isinstance(raw.get("alarm"), dict) and py.alarm is not None:
            raw["alarm"]["debounceMs"] = int(round(py.alarm.debounce_samples * 1000.0 / max(1, py.refresh.fps)))
        # 编辑器暂不暴露动画/历史点/降采样开关，但保留在组件 props 中，保证回写可重复应用。
        raw_props = raw.get("props") if isinstance(raw.get("props"), dict) else {}
        merged = dict(raw_props)
        for key in TUNING_PROP_KEYS:
            if key in py.props:
                merged[key] = py.props[key]
        if merged:
            raw["props"] = merged
    tuned["specVersion"] = py_card.version
    return tuned


def _evaluation_payload(card: CardSpec, params: list[TelemetryParam], config: SimulationConfig) -> dict[str, Any]:
    evaluation = evaluate_card(card, params, config, realtime=False)
    return {
        "metrics": evaluation.metrics.to_dict(),
        "acceptance": {"passed": acceptance_passed(evaluation.metrics), "checks": acceptance_checks(evaluation.metrics)},
    }


def handle(request: dict[str, Any]) -> dict[str, Any]:
    action = str(request.get("action", ""))
    spec = request.get("spec")
    dictionary = request.get("dict") or request.get("dictionary")
    if not isinstance(spec, dict) or not isinstance(dictionary, dict):
        return _error("INVALID_REQUEST", "必须提供编辑器 spec 与 dict")
    card_index = int(request.get("cardIndex", 0))
    project_id = str(request.get("projectId", "integration-project"))
    project_name = str(request.get("projectName", "OHCG 工程"))
    try:
        config = _to_config(request.get("config"))
        card, params = _editor_card_to_python(spec, dictionary, card_index, project_id, project_name)
    except (ValueError, TypeError, KeyError) as exc:
        return _error("BRIDGE_INPUT_INVALID", f"集成输入无法映射到调优内核：{exc}")
    if not params:
        return _error("EMPTY_DICTIONARY", "参数字典为空，无法仿真")
    validation = validate_card(card, params, project_component_count=len(card.components))
    if not validation.ok:
        return _error("TUNING_VALIDATION_FAILED", "调优内核校验未通过", [i.to_dict() for i in validation.issues])

    controller = TuningController()
    outcome = controller.analyze(card, params, config)
    baseline_eval = outcome.evaluation
    baseline_payload = {
        "metrics": baseline_eval.metrics.to_dict(),
        "acceptance": {"passed": acceptance_passed(baseline_eval.metrics), "checks": acceptance_checks(baseline_eval.metrics)},
    }
    common = {
        "ok": True,
        "action": action,
        "projectId": project_id,
        "cardIndex": card_index,
        "simulation": {
            "fps": config.fps,
            "duration_seconds": config.duration_seconds,
            "scenario": config.scenario,
            "seed": config.seed,
        },
        "baseline": baseline_payload,
        "advice": [a.to_dict() for a in outcome.advice],
        "transparency": "指标来自秦雪涵调优内核的确定性仿真模型，不是真机实测；真机验收需在 OpenHarmony 设备复测。",
    }
    if action == "analyze":
        return common
    if action != "apply":
        return _error("UNKNOWN_ACTION", f"不支持的 action：{action}")
    advice_ids = request.get("adviceIds") or []
    if not isinstance(advice_ids, list) or not advice_ids:
        return _error("NO_ADVICE_SELECTED", "请至少选择一条调优建议")
    by_id = {a.id: a for a in outcome.advice}
    unknown = [aid for aid in advice_ids if aid not in by_id]
    if unknown:
        return _error("ADVICE_NOT_FOUND", f"建议不存在：{', '.join(map(str, unknown))}")
    selected = [by_id[aid] for aid in advice_ids]
    try:
        outcome_write = controller.write_back(card, params, selected, project_component_count=len(card.components))
    except Exception as exc:  # RollbackError 或校验异常统一转成 JSON 错误
        return _error("WRITEBACK_FAILED", str(exc), getattr(exc, "issues", None))
    tuned = outcome_write.after
    after_eval = evaluate_card(tuned, params, config, realtime=False)
    tuned_editor_spec = _python_card_to_editor(spec, card_index, tuned)
    changed = {
        raw_id: {"before": by_id[raw_id].patches, "after": None}
        for raw_id in advice_ids
    }
    # 给出实际回写后的组件差异（编辑器可直接显示）。
    before_by_id = {c.id: c for c in card.components}
    after_by_id = {c.id: c for c in tuned.components}
    delta: list[dict[str, Any]] = []
    for cid, before in before_by_id.items():
        after = after_by_id.get(cid)
        if after is None:
            continue
        if before.refresh.fps != after.refresh.fps:
            delta.append({"componentId": cid, "field": "refreshLevel", "before": before.refresh.fps, "after": after.refresh.fps})
        if (before.alarm.debounce_samples if before.alarm else None) != (after.alarm.debounce_samples if after.alarm else None):
            delta.append(
                {
                    "componentId": cid,
                    "field": "alarm.debounceMs",
                    "before": int(round((before.alarm.debounce_samples if before.alarm else 0) * 1000 / max(1, before.refresh.fps))),
                    "after": int(round((after.alarm.debounce_samples if after.alarm else 0) * 1000 / max(1, after.refresh.fps))),
                }
            )
        for key in TUNING_PROP_KEYS:
            if before.props.get(key) != after.props.get(key):
                delta.append({"componentId": cid, "field": f"props.{key}", "before": before.props.get(key), "after": after.props.get(key)})
    verdict = {
        "baseline_passed": acceptance_passed(baseline_eval.metrics),
        "after_passed": acceptance_passed(after_eval.metrics),
        "improved": (not acceptance_passed(baseline_eval.metrics)) and acceptance_passed(after_eval.metrics),
        "headline": (
            f"A-03 {'通过' if acceptance_passed(after_eval.metrics) else '未通过'}："
            f"帧率 {baseline_eval.metrics.render_fps:.2f} → {after_eval.metrics.render_fps:.2f} fps，"
            f"单帧 {baseline_eval.metrics.avg_frame_time_ms:.2f} → {after_eval.metrics.avg_frame_time_ms:.2f} ms，"
            f"内存增长 {baseline_eval.metrics.memory_growth_pct:.2f}% → {after_eval.metrics.memory_growth_pct:.2f}%"
        ),
    }
    return {
        **common,
        "selectedAdviceIds": advice_ids,
        "appliedAdvices": [a.to_dict() for a in selected],
        "appliedIds": selected and [a.id for a in selected],
        "after": {"metrics": after_eval.metrics.to_dict(), "acceptance": {"passed": acceptance_passed(after_eval.metrics), "checks": acceptance_checks(after_eval.metrics)}},
        "verdict": verdict,
        "delta": delta,
        "spec": tuned_editor_spec,
        "versionBefore": card.version,
        "versionAfter": tuned.version,
        "changed": changed,
    }


def main() -> int:
    try:
        request = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        print(json.dumps(_error("INVALID_JSON", f"stdin 不是合法 JSON：{exc}"), ensure_ascii=False))
        return 2
    try:
        response = handle(request)
    except Exception as exc:  # 最外层兜底：Node 端总是得到合法 JSON
        print(json.dumps(_error("TUNING_INTERNAL_ERROR", f"{type(exc).__name__}: {exc}"), ensure_ascii=False))
        return 1
    print(json.dumps(response, ensure_ascii=False))
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
