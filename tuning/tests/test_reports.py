"""调优报告结构、对比、Markdown 导出与脱敏测试。"""

from __future__ import annotations

import json
from pathlib import Path

from ohcg.reports import report_to_json, report_to_markdown
from ohcg.service import OHCGService


def _complete_report(service: OHCGService) -> dict:
    snapshot = service.snapshot()
    report = snapshot["active_report"]
    ids = [a["id"] for a in report["advice"]]
    result = service.apply_tuning(snapshot["active_card_id"], {"report_id": report["report_id"], "advice_ids": ids})
    return result["report"]


def test_baseline_report_shape(service: OHCGService):
    report = service.snapshot()["active_report"]
    assert report["status"] == "awaiting_writeback"
    assert report["completed_at"] is None
    assert report["after"] is None and report["after_acceptance"] is None and report["comparison"] is None
    assert report["card"]["version_before"] == "1.0.0"
    assert report["card"]["version_after"] is None
    assert report["baseline_acceptance"]["passed"] is False
    assert report["verdict"]["a03_passed"] is None
    assert len(report["advice"]) == 4
    assert report["artifacts"]["baseline"]["version"] == "1.0.0"
    assert report["artifacts"]["after"] is None
    assert report["transparency"]["real_device_verified"] is False
    assert report["transparency"]["execution_mode"] == "deterministic_accelerated_model"

    md = report_to_markdown(report)
    assert "# 调优报告 · 电源电流趋势" in md
    assert "等待应用建议" in md
    assert "当前仅有基准结果，尚未回写建议" in md
    assert "| 渲染帧率 (fps) | 27.72 | — |" in md
    assert "{{" not in md
    parsed = json.loads(report_to_json(report))
    assert parsed["report_id"] == report["report_id"]


def test_completed_report_comparison_and_verdict(service: OHCGService):
    report = _complete_report(service)
    assert report["status"] == "completed"
    assert report["completed_at"]
    assert report["after"] is not None
    assert report["after_acceptance"]["passed"] is True
    assert report["card"]["version_after"] == "1.1.0"
    assert report["card"]["state_after"] == "tuned"
    assert report["verdict"]["a03_passed"] is True
    assert report["verdict"]["improved"] is True
    assert "A-03 通过" in report["verdict"]["headline"]
    assert report["artifacts"]["after"]["version"] == "1.1.0"
    assert report["artifacts"]["after"]["content_digest"] != report["artifacts"]["baseline"]["content_digest"]
    assert report["artifacts"]["after"]["template_hits"] == 2
    assert len(report["applied_advice_ids"]) == 4
    assert len(report["applied_advices"]) == 4
    assert report["applied_advices"][0]["patches"]

    comp = report["comparison"]
    assert comp["render_fps_delta"] > 0
    assert comp["avg_frame_time_reduction_ms"] > 20
    assert comp["avg_frame_time_reduction_pct"] > 50
    assert comp["memory_growth_reduction_pp"] > 12
    assert comp["alarm_switches_reduction"] == 360
    assert comp["dropped_frames_reduction"] == 14
    assert report["after"]["alarm_switches"] == 0
    assert report["after"]["dropped_frames"] == 0
    assert report["after"]["render_fps"] == 30.0
    assert report["after"]["avg_frame_time_ms"] < 16
    assert report["after"]["memory_growth_pct"] < 10

    md = report_to_markdown(report)
    assert "已完成回写复测" in md
    assert "**复测总体结论：A-03 通过。**" in md
    assert "ADV-01" in md and "ADV-04" in md
    assert "27.72" in md and "30.00" in md
    assert "36.069" in md and "8.645" in md
    assert "1.0.0" in md and "1.1.0" in md
    assert "真机实测：`否`" in md
    assert "数据脱敏" in md
    assert "{{" not in md
    # 历史追踪：末尾包含状态迁移
    assert "已生成 → 已调优" in md


def test_report_contains_no_raw_telemetry_payload(service: OHCGService):
    report = _complete_report(service)
    raw = json.dumps(report, ensure_ascii=False)
    # 不存逐帧 values 数组或原始采样值字段；仅保留统计、参数编号与状态。
    assert '"values"' not in raw
    assert '"raw_values"' not in raw
    assert '"frames_data"' not in raw
    assert "frame_values" not in raw
    # 报告允许出现参数编号（用作追溯），但不包含具体遥测时间序列。
    assert report["baseline"]["injection_checksum"]
    assert len(report["baseline"]["injection_checksum"]) == 64
    assert "injection_frames" in report["baseline"]


def test_export_report_formats_and_errors(service: OHCGService, tmp_path: Path):
    report = service.snapshot()["active_report"]
    rid = report["report_id"]
    content_md, mimetype_md, filename_md = service.export_report(rid, "md")
    assert filename_md.endswith(".md") and "current-trend" in filename_md
    assert "text/markdown" in mimetype_md
    assert content_md.startswith("# 调优报告")
    content_json, mimetype_json, filename_json = service.export_report(rid, "json")
    assert filename_json.endswith(".json") and "application/json" in mimetype_json
    assert json.loads(content_json)["report_id"] == rid
    target = tmp_path / filename_md
    target.write_text(content_md, encoding="utf-8")
    assert target.stat().st_size > 1000
    import pytest
    from ohcg.errors import InvalidInputError, NotFoundError

    with pytest.raises(InvalidInputError):
        service.export_report(rid, "pdf")
    with pytest.raises(NotFoundError):
        service.export_report("RPT-NOT-EXIST", "md")
