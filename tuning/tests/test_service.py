"""应用服务层测试：预热、编辑分叉、校验/生成、调优闭环、回滚、产物读取。"""

from __future__ import annotations

import zipfile

import pytest

from ohcg.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
    RollbackError,
    ValidationFailedError,
)
from ohcg.service import OHCGService


def _card(service: OHCGService, card_id: str):
    card = service.project.card(card_id)
    assert card is not None
    return card


def test_bootstrapped_snapshot_is_ready(service: OHCGService):
    snap = service.snapshot()
    assert snap["active_card_id"] == "current-trend"
    assert snap["active_report_id"] and snap["active_report"]["status"] == "awaiting_writeback"
    assert snap["stats"] == {
        "card_count": 3,
        "component_count": 9,
        "parameter_count": 9,
        "max_cards": 10,
        "max_components": 12,
        "max_parameters": 200,
    }
    assert snap["server"]["python"].startswith("3.12")
    assert snap["generation_by_card"]["current-trend"]["version"] == "1.0.0"
    assert snap["generation_by_card"]["power-monitor"] is None
    assert snap["validation_by_card"]["current-trend"]["ok"] is True
    assert len(snap["validation_by_card"]) == 3
    assert _card(service, "current-trend").state == "generated"
    assert _card(service, "power-monitor").state == "draft"
    assert (service.data_dir / "state.json").exists()
    assert len(snap["reports"]) == 1

    meta = service.meta()
    assert meta["sdk_version"] == "API 12"
    assert len(meta["components"]) == 8
    assert len(meta["cards"]) == 3
    assert meta["defaults"]["duration_seconds"] == 6.0
    assert meta["limits"]["max_parameters"] == 200
    assert set(meta["scenarios"]) == {"normal", "overlimit", "jitter"}


def test_reset_demo_draft_and_ready(service: OHCGService):
    snap = service.reset_demo("draft")
    assert snap["active_report"] is None
    assert snap["reports"] == []
    assert all(card["state"] == "draft" for card in snap["project"]["cards"])
    assert snap["generation_by_card"] == {
        "power-monitor": None,
        "current-trend": None,
        "link-status": None,
    }
    assert not (service.outputs_dir / "ohcg-demo").exists()

    snap = service.reset_demo("ready")
    assert snap["active_report"]["status"] == "awaiting_writeback"
    assert snap["project"]["cards"][1]["state"] == "generated"
    with pytest.raises(InvalidInputError):
        service.reset_demo("banana")


def test_set_active_card(service: OHCGService):
    snap = service.set_active_card("power-monitor")
    assert snap["active_card_id"] == "power-monitor"
    assert snap["active_report_id"] is None  # 该卡尚无报告
    with pytest.raises(NotFoundError):
        service.set_active_card("nope")


def test_edit_forks_new_draft_and_keeps_old_artifact(service: OHCGService):
    report_id = service.snapshot()["active_report_id"]
    old_dir = service.outputs_dir / "ohcg-demo" / "current-trend" / "1.0.0"
    assert old_dir.exists()
    result = service.update_component(
        "current-trend",
        "comp-current-chart",
        {"props": {"title": "母线电流实时趋势"}},
    )
    snap = result["state"]
    card = _card(service, "current-trend")
    assert card.state == "draft" and card.version == "1.1.0"
    assert card.history[-1].action == "编辑并另存为新草稿"
    assert card.components[0].props["title"] == "母线电流实时趋势"
    assert snap["active_report"] is None
    assert report_id in service.reports  # 历史报告保留
    assert snap["generation_by_card"]["current-trend"] is None
    assert old_dir.exists() and (old_dir / "ohcg_generation_manifest.json").exists()
    assert snap["validation_by_card"]["current-trend"]["ok"] is True
    # 继续编辑不会重复 bump 版本
    service.update_component("current-trend", "comp-current-chart", {"refresh": {"fps": 8}})
    assert _card(service, "current-trend").version == "1.1.0"
    assert _card(service, "current-trend").state == "draft"


def test_edit_overlap_blocks_generate_then_fix(service: OHCGService):
    service.update_component("current-trend", "comp-current-gauge", {"y": 40})
    snap = service.snapshot()
    codes = {i["code"] for i in snap["validation_by_card"]["current-trend"]["issues"]}
    assert "LAYOUT_OVERLAP" in codes
    assert _card(service, "current-trend").version == "1.1.0"
    with pytest.raises(ValidationFailedError) as exc:
        service.generate_card("current-trend")
    assert exc.value.status == 422
    assert any(i["code"] == "LAYOUT_OVERLAP" for i in exc.value.issues)
    assert _card(service, "current-trend").state == "validation_failed"
    assert service.snapshot()["active_report"] is None

    # 修正失败状态：回到草稿，修正后生成
    service.update_component("current-trend", "comp-current-gauge", {"y": 62})
    assert _card(service, "current-trend").state == "draft"
    result = service.generate_card("current-trend")
    card = _card(service, "current-trend")
    assert card.state == "generated" and card.version == "1.1.0"
    assert result["generation"]["content_digest"]
    assert result["validation"]["ok"] is True
    assert result["state"]["generation_by_card"]["current-trend"]["version"] == "1.1.0"
    actions = [e.action for e in card.history]
    assert actions[-3:] == ["提交校验", "生成工程"] or actions[-2:] == ["提交校验", "生成工程"]


def test_analyze_from_draft_and_apply_to_completion(draft_service: OHCGService):
    service = draft_service
    assert _card(service, "power-monitor").state == "draft"
    out = service.analyze_card("power-monitor", {"duration_seconds": 6.0, "scenario": "jitter", "fps": 30, "param_count": 9})
    report = out["report"]
    assert report["status"] == "awaiting_writeback"
    assert report["baseline"]["parameters"] == 9
    assert report["baseline"]["memory_growth_pct"] > 10
    card = _card(service, "power-monitor")
    assert card.state == "generated" and card.version == "1.0.0"
    assert [e.action for e in card.history][-2:] == ["提交校验", "生成工程"]
    assert len(report["advice"]) >= 3

    ids = [a["id"] for a in report["advice"]]
    applied = service.apply_tuning("power-monitor", {"report_id": report["report_id"], "advice_ids": ids})
    completed = applied["report"]
    assert completed["status"] == "completed"
    assert completed["after_acceptance"]["passed"] is True
    assert completed["verdict"]["a03_passed"] is True
    assert _card(service, "power-monitor").state == "tuned"
    assert _card(service, "power-monitor").version == "1.1.0"
    assert applied["state"]["active_report"]["status"] == "completed"
    # 历史报告仍在，仅当前活动报告更新
    assert len(service.snapshot()["reports"]) == 1


def test_analyze_on_tuned_card_starts_new_cycle(service: OHCGService):
    snap = service.snapshot()
    rep = snap["active_report"]
    ids = [a["id"] for a in rep["advice"]]
    service.apply_tuning("current-trend", {"report_id": rep["report_id"], "advice_ids": ids})
    assert _card(service, "current-trend").state == "tuned"
    assert _card(service, "current-trend").version == "1.1.0"

    out = service.analyze_card("current-trend", {"duration_seconds": 6.0, "scenario": "jitter", "fps": 30, "param_count": 9})
    new_rep = out["report"]
    assert new_rep["report_id"] != rep["report_id"]
    assert new_rep["card"]["version_before"] == "1.1.0"
    assert new_rep["baseline_acceptance"]["passed"] is True
    assert new_rep["advice"] == []  # 已无可优化项
    assert new_rep["verdict"]["headline"].startswith("基准已满足 A-03")
    card = _card(service, "current-trend")
    assert card.state == "generated"
    assert card.history[-1].action == "继续调优"
    assert len(service.reports) == 2
    assert service.snapshot()["active_report"]["report_id"] == new_rep["report_id"]


def test_stale_report_and_invalid_selection(service: OHCGService):
    report = service.snapshot()["active_report"]
    rid = report["report_id"]
    with pytest.raises(InvalidInputError) as exc:
        service.apply_tuning("current-trend", {"report_id": rid, "advice_ids": []})
    assert exc.value.code == "NO_ADVICE_SELECTED"
    with pytest.raises(InvalidInputError) as exc2:
        service.apply_tuning("current-trend", {"report_id": rid, "advice_ids": ["ADV-404"]})
    assert exc2.value.code == "ADVICE_NOT_FOUND"
    with pytest.raises(NotFoundError):
        service.apply_tuning("current-trend", {"report_id": "RPT-404", "advice_ids": ["ADV-01"]})
    # 修改描述后旧报告失效，不能应用到新版本
    service.update_component("current-trend", "comp-current-chart", {"refresh": {"fps": 6}})
    with pytest.raises(ConflictError) as exc3:
        service.apply_tuning("current-trend", {"report_id": rid, "advice_ids": ["ADV-01"]})
    assert exc3.value.code == "REPORT_STALE"


def test_invalid_advice_rolls_back_in_service(service: OHCGService):
    report = service.snapshot()["active_report"]
    rid = report["report_id"]
    # 模拟被污染的建议：即使通过 API 提交，也必须在回写校验时回滚。
    original_values = []
    for adv in service.reports[rid]["advice"]:
        for patch in adv["patches"]:
            if patch["field"] == "refresh.fps":
                original_values.append((patch, patch["value"]))
                patch["value"] = 99
    assert original_values
    with pytest.raises(RollbackError) as exc:
        service.apply_tuning("current-trend", {"report_id": rid, "advice_ids": [report["advice"][0]["id"]]})
    assert exc.value.code == "WRITEBACK_ROLLED_BACK"
    card = _card(service, "current-trend")
    assert card.state == "generated" and card.version == "1.0.0"
    assert card.components[0].refresh.fps == 10
    assert card.history[-1].action == "回写失败，已回滚"
    assert service.reports[rid]["status"] == "awaiting_writeback"
    assert service.snapshot()["active_report_id"] == rid


def test_analyze_rejects_invalid_config(service: OHCGService):
    for bad in ({"fps": 0}, {"fps": 31}, {"scenario": "boom"}, {"duration_seconds": -1}, {"param_count": 999}):
        with pytest.raises(InvalidInputError) as exc:
            service.analyze_card("current-trend", bad)
        assert exc.value.code == "SIMULATION_CONFIG_INVALID"


def test_assembly_service_operations(draft_service: OHCGService):
    service = draft_service
    # 删除大曲线后腾出空间，自动布局加入新组件
    service.remove_component("current-trend", "comp-current-chart")
    added = service.add_component("current-trend", {"type": "telemetry_value"})
    comp_id = added["component_id"]
    assert comp_id == "comp-telemetry-value-1"
    assert added["state"]["project"]["cards"][1]["state"] == "draft"
    assert added["state"]["validation_by_card"]["current-trend"]["ok"] is True

    # 绑定参数并自动填充默认量程
    bound = service.bind_component("current-trend", comp_id, {"param_id": "BUS_VOLTAGE"})
    card = _card(service, "current-trend")
    comp = card.component(comp_id)
    assert comp is not None and comp.binding and comp.binding.range_min == 0 and comp.binding.range_max == 32
    assert bound["state"]["validation_by_card"]["current-trend"]["ok"] is True
    with pytest.raises(NotFoundError):
        service.bind_component("current-trend", comp_id, {"param_id": "NOPE"})

    # 告警配置、解绑自动清除告警
    service.update_component(
        "current-trend",
        comp_id,
        {"alarm": {"condition": "above", "lower": 0, "upper": 28, "level": "critical", "debounce_samples": 2}},
    )
    assert _card(service, "current-trend").component(comp_id).alarm is not None
    service.bind_component("current-trend", comp_id, {"param_id": None})
    assert _card(service, "current-trend").component(comp_id).alarm is None
    service.bind_component("current-trend", comp_id, {"param_id": "BUS_VOLTAGE"})

    # 对齐 / 层级 / 复制 / 删除
    service.align_component("current-trend", comp_id, "left")
    assert _card(service, "current-trend").component(comp_id).x == 4.0
    service.change_layer("current-trend", comp_id, "forward")
    dup = service.duplicate_component("current-trend", comp_id)
    assert dup["component_id"] in {c.id for c in _card(service, "current-trend").components}
    service.remove_component("current-trend", dup["component_id"])
    assert _card(service, "current-trend").component(dup["component_id"]) is None
    with pytest.raises(NotFoundError):
        service.remove_component("current-trend", "comp-does-not-exist")


def test_validate_endpoint_service_transitions(draft_service: OHCGService):
    service = draft_service
    out = service.validate_card("current-trend")
    assert _card(service, "current-trend").state == "validated"
    assert out["validation"]["ok"] is True
    # 已校验状态再次 validate 不改变状态
    service.validate_card("current-trend")
    assert _card(service, "current-trend").state == "validated"

    service.reset_demo("draft")
    service.update_component("current-trend", "comp-current-gauge", {"y": 40})
    out = service.validate_card("current-trend")
    assert out["validation"]["ok"] is False
    assert _card(service, "current-trend").state == "validation_failed"
    service.update_component("current-trend", "comp-current-gauge", {"y": 62})
    assert _card(service, "current-trend").state == "draft"
    service.validate_card("current-trend")
    assert _card(service, "current-trend").state == "validated"


def test_archive_card(service: OHCGService):
    report = service.snapshot()["active_report"]
    ids = [a["id"] for a in report["advice"]]
    service.apply_tuning("current-trend", {"report_id": report["report_id"], "advice_ids": ids})
    snap = service.archive_card("current-trend")
    assert _card(service, "current-trend").state == "archived"
    assert snap["project"]["cards"][1]["state"] == "archived"
    with pytest.raises(ConflictError) as exc:
        service.update_component("current-trend", "comp-current-chart", {"x": 5})
    assert exc.value.code == "CARD_ARCHIVED"
    with pytest.raises(ConflictError):
        service.analyze_card("current-trend", {})
    with pytest.raises(ConflictError):
        service.archive_card("current-trend")  # 已归档不可重复归档


def test_generated_tree_file_and_zip(service: OHCGService):
    tree = service.generated_tree("current-trend")
    assert tree["card_version"] == "1.0.0"
    assert len(tree["files"]) == 22
    assert any(f["path"] == "entry/src/main/ets/widget/pages/WidgetCard.ets" for f in tree["files"])
    assert tree["directory"] == "ohcg-demo/current-trend/1.0.0"

    item = service.generated_file("current-trend", "entry/src/main/ets/widget/pages/WidgetCard.ets")
    assert item["binary"] is False and "struct WidgetCard" in item["content"]
    binary = service.generated_file("current-trend", "AppScope/resources/base/media/app_icon.png")
    assert binary["binary"] is True and binary["content"] is None
    for bad in ("../state.json", "..\\state.json", "/etc/passwd", "entry/../../x"):
        with pytest.raises(InvalidInputError):
            service.generated_file("current-trend", bad)
    with pytest.raises(NotFoundError):
        service.generated_file("current-trend", "not-here.txt")
    with pytest.raises(NotFoundError):
        service.generated_tree("power-monitor")  # 未生成

    zip_path, filename = service.export_generated_zip("current-trend")
    assert filename == "ohcg-current-trend-1.0.0.zip"
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
    assert "entry/src/main/ets/widget/pages/WidgetCard.ets" in names
    assert "ohcg_generation_manifest.json" in names
    assert "AppScope/resources/base/media/app_icon.png" in names
    with pytest.raises(NotFoundError):
        service.export_generated_zip("power-monitor")
    with pytest.raises(NotFoundError):
        service.generated_tree("missing")


def test_state_persists_across_service_restart(service: OHCGService):
    report = service.snapshot()["active_report"]
    ids = [a["id"] for a in report["advice"]]
    service.apply_tuning("current-trend", {"report_id": report["report_id"], "advice_ids": ids})
    fresh = OHCGService(service.data_dir, auto_bootstrap=False)
    snap = fresh.snapshot()
    assert snap["active_report"]["status"] == "completed"
    assert snap["active_report"]["after_acceptance"]["passed"] is True
    assert _card(fresh, "current-trend").state == "tuned"
    assert _card(fresh, "current-trend").version == "1.1.0"
    # 生成物可由磁盘重新发现
    assert snap["generation_by_card"]["current-trend"]["version"] == "1.1.0"
    assert fresh.generated_tree("current-trend")["card_version"] == "1.1.0"


def test_post_writeback_evaluation_failure_restores_project_atomically(service: OHCGService, monkeypatch):
    """回写/生成后若复测异常，整个项目与持久化状态应恢复，不能留下半提交版本。"""

    import ohcg.service as service_module

    report = service.snapshot()["active_report"]
    ids = [a["id"] for a in report["advice"]]
    original_history = [event.action for event in service.project.card("current-trend").history]

    def boom(*args, **kwargs):
        raise RuntimeError("simulated post-write evaluation failure")

    monkeypatch.setattr(service_module, "evaluate_card", boom)
    with pytest.raises(RuntimeError):
        service.apply_tuning("current-trend", {"report_id": report["report_id"], "advice_ids": ids})

    snap = service.snapshot()
    card = _card(service, "current-trend")
    assert card.state == "generated" and card.version == "1.0.0"
    assert snap["active_report_id"] == report["report_id"]
    assert snap["active_report"]["status"] == "awaiting_writeback"
    assert [event.action for event in card.history] == original_history
    # 重新从磁盘加载也必须是回滚后的状态
    fresh = OHCGService(service.data_dir, auto_bootstrap=False)
    fresh_card = fresh.project.card("current-trend")
    assert fresh_card is not None and fresh_card.state == "generated" and fresh_card.version == "1.0.0"

    monkeypatch.undo()
    retried = service.apply_tuning("current-trend", {"report_id": report["report_id"], "advice_ids": ids})
    assert retried["report"]["status"] == "completed"
    assert retried["report"]["after_acceptance"]["passed"] is True
