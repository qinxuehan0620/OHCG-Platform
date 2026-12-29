"""Flask API 集成测试：完整调优闭环、装配、校验错误与安全边界。"""

from __future__ import annotations

import io
import json
import zipfile


def _state(client) -> dict:
    response = client.get("/api/state")
    assert response.status_code == 200
    return response.get_json()


def test_health_meta_and_index(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.get_json()
    assert body["status"] == "ok" and body["version"] == "1.0.0"
    assert body["python"].startswith("3.12")

    meta = client.get("/api/meta")
    assert meta.status_code == 200
    data = meta.get_json()
    assert len(data["components"]) == 8
    assert data["template_library"]["version"] == "1.0.0"
    assert data["defaults"]["fps"] == 30

    index = client.get("/")
    assert index.status_code == 200
    html = index.get_data(as_text=True)
    assert "OHCG" in html
    assert "text/html" in index.headers["Content-Type"]


def test_full_tuning_loop_over_http(client):
    snap = _state(client)
    assert snap["active_card_id"] == "current-trend"
    report = snap["active_report"]
    assert report["status"] == "awaiting_writeback"
    rid = report["report_id"]
    ids = [a["id"] for a in report["advice"]]
    assert len(ids) == 4

    tree_before = client.get("/api/cards/current-trend/generated")
    assert tree_before.status_code == 200
    assert tree_before.get_json()["card_version"] == "1.0.0"
    file_resp = client.get("/api/cards/current-trend/generated/file", query_string={"path": "OHCG_GENERATION_NOTES.md"})
    assert file_resp.status_code == 200
    assert "模板命中" in file_resp.get_json()["content"]

    apply_resp = client.post(
        "/api/cards/current-trend/tuning/apply",
        json={"report_id": rid, "advice_ids": ids},
    )
    assert apply_resp.status_code == 200, apply_resp.get_data(as_text=True)
    payload = apply_resp.get_json()
    completed = payload["report"]
    assert completed["status"] == "completed"
    assert completed["verdict"]["a03_passed"] is True
    assert completed["verdict"]["improved"] is True
    assert completed["after_acceptance"]["passed"] is True
    assert completed["card"]["version_after"] == "1.1.0"
    assert completed["comparison"]["avg_frame_time_reduction_ms"] > 0
    assert payload["state"]["active_report"]["report_id"] == rid
    assert payload["state"]["project"]["cards"][1]["state"] == "tuned"

    # 复测后的工程树与 zip 为新版本
    tree_after = client.get("/api/cards/current-trend/generated").get_json()
    assert tree_after["card_version"] == "1.1.0"
    assert tree_after["content_digest"] == completed["artifacts"]["after"]["content_digest"]
    zip_resp = client.get("/api/cards/current-trend/export")
    assert zip_resp.status_code == 200
    assert zip_resp.headers["Content-Type"] == "application/zip"
    assert "ohcg-current-trend-1.1.0.zip" in zip_resp.headers["Content-Disposition"]
    with zipfile.ZipFile(io.BytesIO(zip_resp.data)) as zf:
        names = set(zf.namelist())
    assert "entry/src/main/ets/widget/pages/WidgetCard.ets" in names
    assert "ohcg_generation_manifest.json" in names

    # 报告导出 md / json
    md = client.get(f"/api/reports/{rid}/export?format=md")
    assert md.status_code == 200 and "text/markdown" in md.headers["Content-Type"]
    md_text = md.get_data(as_text=True)
    assert "# 调优报告 · 电源电流趋势" in md_text
    assert "A-03 通过" in md_text and "ADV-01" in md_text
    js = client.get(f"/api/reports/{rid}/export?format=json")
    assert js.status_code == 200 and "application/json" in js.headers["Content-Type"]
    assert json.loads(js.data)["status"] == "completed"

    # 重复回写被拒绝
    again = client.post("/api/cards/current-trend/tuning/apply", json={"report_id": rid, "advice_ids": ids})
    assert again.status_code == 409
    assert again.get_json()["error"]["code"] == "REPORT_ALREADY_COMPLETED"


def test_analyze_from_draft_over_http(client):
    client.post("/api/reset", json={"mode": "draft"})
    resp = client.post(
        "/api/cards/power-monitor/tuning/analyze",
        json={"fps": 30, "duration_seconds": 6.0, "scenario": "jitter", "seed": 20261220, "param_count": 9},
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    data = resp.get_json()
    assert data["report"]["status"] == "awaiting_writeback"
    assert data["state"]["active_card_id"] == "power-monitor"
    assert data["state"]["project"]["cards"][0]["state"] == "generated"
    assert data["report"]["baseline_acceptance"]["passed"] is False
    assert data["report"]["baseline"]["memory_growth_pct"] > 10


def test_simulation_config_and_error_responses(client):
    bad = client.post("/api/cards/current-trend/tuning/analyze", json={"fps": 60})
    assert bad.status_code == 422
    err = bad.get_json()["error"]
    assert err["code"] == "SIMULATION_CONFIG_INVALID"
    assert "帧率" in err["message"]

    unknown = client.get("/api/cards/does-not-exist/generated")
    assert unknown.status_code == 404
    assert unknown.get_json()["error"]["code"] == "CARD_NOT_FOUND"

    unknown_api = client.get("/api/unknown")
    assert unknown_api.status_code == 404
    assert unknown_api.get_json()["error"]["code"] == "NOT_FOUND"

    not_json = client.post("/api/cards/current-trend/tuning/analyze", data="[1,2,3]", content_type="application/json")
    assert not_json.status_code == 422
    assert not_json.get_json()["error"]["code"] == "JSON_BODY_INVALID"

    empty_apply = client.post("/api/cards/current-trend/tuning/apply", json={"report_id": "x", "advice_ids": []})
    assert empty_apply.status_code == 422
    assert empty_apply.get_json()["error"]["code"] == "NO_ADVICE_SELECTED"


def test_generated_file_path_traversal_is_blocked(client):
    response = client.get("/api/cards/current-trend/generated/file", query_string={"path": "../state.json"})
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "PATH_TRAVERSAL"
    response = client.get("/api/cards/current-trend/generated/file", query_string={"path": "/etc/passwd"})
    assert response.status_code == 422
    response = client.get("/api/cards/current-trend/generated/file")
    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "PATH_REQUIRED"
    missing = client.get("/api/cards/current-trend/generated/file", query_string={"path": "nope.txt"})
    assert missing.status_code == 404


def test_assembly_edit_api_flow(client):
    client.post("/api/reset", json={"mode": "draft"})
    # power-monitor 现有 4 个组件已占满，先移除右下告警条再添加数值面板
    removed = client.delete("/api/cards/power-monitor/components/comp-alarm-bar")
    assert removed.status_code == 200
    added = client.post("/api/cards/power-monitor/components", json={"type": "telemetry_value"})
    assert added.status_code == 201, added.get_data(as_text=True)
    comp_id = added.get_json()["component_id"]
    assert comp_id == "comp-telemetry-value-1"

    bound = client.post(
        f"/api/cards/power-monitor/components/{comp_id}/bind",
        json={"param_id": "BUS_VOLTAGE"},
    )
    assert bound.status_code == 200
    comp = next(c for c in bound.get_json()["state"]["project"]["cards"][0]["components"] if c["id"] == comp_id)
    assert comp["binding"]["range_min"] == 0 and comp["binding"]["range_max"] == 32
    assert comp["binding"]["unit"] == "V"

    updated = client.put(
        f"/api/cards/power-monitor/components/{comp_id}",
        json={"name": "备用电压", "props": {"title": "备用母线电压"}, "refresh": {"fps": 10, "tier": "high"}},
    )
    assert updated.status_code == 200
    state = updated.get_json()["state"]
    assert state["project"]["cards"][0]["state"] == "draft"
    assert state["validation_by_card"]["power-monitor"]["ok"] is True

    alarm_update = client.put(
        f"/api/cards/power-monitor/components/{comp_id}",
        json={"alarm": {"condition": "above", "lower": 0, "upper": 28, "level": "critical", "debounce_samples": 3}},
    )
    assert alarm_update.status_code == 200
    aligned = client.post(f"/api/cards/power-monitor/components/{comp_id}/align", json={"mode": "right"})
    assert aligned.status_code == 200
    layer = client.post(f"/api/cards/power-monitor/components/{comp_id}/layer", json={"direction": "backward"})
    assert layer.status_code == 200
    dup = client.post(f"/api/cards/power-monitor/components/{comp_id}/duplicate")
    assert dup.status_code == 201
    dup_id = dup.get_json()["component_id"]
    assert dup_id != comp_id
    # 复制后可能重叠，验证会即时报错；删除副本恢复
    after_dup = dup.get_json()["state"]
    assert after_dup["validation_by_card"]["power-monitor"]["ok"] is False
    removed_dup = client.delete(f"/api/cards/power-monitor/components/{dup_id}")
    assert removed_dup.status_code == 200

    generated = client.post("/api/cards/power-monitor/generate")
    assert generated.status_code == 200, generated.get_data(as_text=True)
    card = generated.get_json()["state"]["project"]["cards"][0]
    assert card["state"] == "generated" and card["version"] == "1.0.0"
    assert generated.get_json()["generation"]["template_hits"] == 4
    assert generated.get_json()["generation"]["component_count"] == 4


def test_validation_failure_over_http_and_fix(client):
    client.post("/api/reset", json={"mode": "draft"})
    bad = client.put("/api/cards/current-trend/components/comp-current-gauge", json={"y": 40})
    assert bad.status_code == 200
    issues = bad.get_json()["state"]["validation_by_card"]["current-trend"]["issues"]
    assert any(i["code"] == "LAYOUT_OVERLAP" for i in issues)
    failed = client.post("/api/cards/current-trend/generate")
    assert failed.status_code == 422
    err = failed.get_json()["error"]
    assert err["code"] == "VALIDATION_FAILED"
    assert any(i["code"] == "LAYOUT_OVERLAP" for i in err["details"]["issues"])
    assert _state(client)["project"]["cards"][1]["state"] == "validation_failed"
    assert _state(client)["active_report"] is None

    fixed = client.put("/api/cards/current-trend/components/comp-current-gauge", json={"y": 62})
    assert fixed.status_code == 200
    assert fixed.get_json()["state"]["project"]["cards"][1]["state"] == "draft"
    ok = client.post("/api/cards/current-trend/generate")
    assert ok.status_code == 200
    assert ok.get_json()["state"]["project"]["cards"][1]["state"] == "generated"
    assert ok.get_json()["generation"]["content_digest"]


def test_reset_restores_ready_and_draft(client):
    ready = client.post("/api/reset", json={"mode": "ready"})
    assert ready.status_code == 200
    data = ready.get_json()
    assert data["active_card_id"] == "current-trend"
    assert data["active_report"]["status"] == "awaiting_writeback"
    draft = client.post("/api/reset", json={"mode": "draft"})
    assert draft.status_code == 200
    assert draft.get_json()["active_report"] is None
    bad = client.post("/api/reset", json={"mode": "bogus"})
    assert bad.status_code == 422
