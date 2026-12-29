"""性能优化回归：固定 checksum、快速路径一致性、清单摘要与模板缓存。

这些测试锁定优化前后对外行为不变，防止为了性能牺牲确定性或缓存正确性。
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from ohcg.errors import TemplateError
from ohcg.seed import demo_protocol
from ohcg.simulator import SimulationConfig, TelemetrySimulator
from ohcg.templates import TemplateRepository


# 优化前实现的 checksum 采样值；字节级兼容是“性能优化不改变结果”的硬约束。
LEGACY_CHECKSUMS = [
    ("normal", 30, 0.5, "683ce81f3307155ec21f0edf903c5e01149cb2ee7fe33eed14b4ff24d467b728"),
    ("normal", 1, 1.0, "bfc55d8a532e14102c8c2a76ded31be124c730e4ef8f1c8704aaa8b428b8444f"),
    ("overlimit", 30, 0.5, "40e7a3094e87e1e10546e317f451dabf90925666b9981e555a0573a68fbbd020"),
    ("overlimit", 1, 1.0, "008d16e214cbc7140a16541759eb7b0bca85be6295e1c56de42aaa47fe2cb486"),
    ("jitter", 30, 0.5, "0aaf5cea34c0288d54d2bcf5437f1d4a2b37f72a0f7b225341521b4a0c452bce"),
    ("jitter", 1, 1.0, "1af553afad7fecc9fb4f62f78b15e7502a60a0d7ecf35bf961d58ce43f276be7"),
]


@pytest.mark.parametrize(("scenario", "fps", "duration", "expected"), LEGACY_CHECKSUMS)
def test_fast_path_and_callback_path_preserve_legacy_checksum(scenario, fps, duration, expected):
    config = SimulationConfig(fps=fps, duration_seconds=duration, scenario=scenario, seed=20261220)
    fast = TelemetrySimulator(demo_protocol(), config).run()
    assert fast.checksum == expected
    assert fast.frames == max(1, round(duration * fps))

    seen: list[tuple[int, float, dict[str, float]]] = []
    callback = TelemetrySimulator(demo_protocol(), config).scan(
        on_frame=lambda frame: seen.append((frame.index, frame.timestamp_ms, dict(frame.values)))
    )
    assert callback.checksum == expected
    assert len(seen) == fast.frames
    # 回调路径构造的帧与公开 frame_at() 一致（偶数/奇数抖动、越限常量、时间戳）。
    reference = TelemetrySimulator(demo_protocol(), config)
    for index, timestamp, values in seen:
        frame = reference.frame_at(index)
        assert values == frame.values
        assert timestamp == frame.timestamp_ms


def test_fast_path_does_not_change_telemetry_values():
    jitter = TelemetrySimulator(
        demo_protocol(),
        SimulationConfig(fps=30, duration_seconds=0.4, scenario="jitter", seed=20261220),
    )
    even = jitter.frame_at(0).values
    odd = jitter.frame_at(1).values
    assert even["BUS_VOLTAGE"] > 28 > odd["BUS_VOLTAGE"]
    assert even["BAT_TEMP"] > 45 > odd["BAT_TEMP"]
    assert even["LINK_SNR"] > 8 > odd["LINK_SNR"]
    assert list(jitter.iter_frames())[:2] == [jitter.frame_at(0), jitter.frame_at(1)]

    over = TelemetrySimulator(
        demo_protocol(),
        SimulationConfig(fps=30, duration_seconds=0.4, scenario="overlimit", seed=20261220),
    )
    frames = list(over.iter_frames())
    assert all(frame.values == frames[0].values for frame in frames)  # 越限场景为稳定常量
    assert frames[0].values["BUS_VOLTAGE"] > 28


def test_generation_summary_is_compact_and_file_digests_match_disk(service):
    summary = service.snapshot()["generation_by_card"]["current-trend"]
    assert summary is not None
    # 状态快照不再内嵌整份 manifest（含 21 个文件哈希），只保留前端/验收所需摘要。
    assert "manifest" not in summary
    assert "generated_files" not in summary
    assert summary["version"] == "1.0.0"
    assert summary["generated_file_count"] == 22
    assert summary["compile_status"] == "not_verified_in_this_environment"

    tree = service.generated_tree("current-trend")
    directory = service.outputs_dir / tree["directory"]
    assert len(tree["files"]) == 22
    for item in tree["files"]:
        raw = (directory / item["path"]).read_bytes()
        assert item["bytes"] == len(raw), item["path"]
        assert item["sha256"] == hashlib.sha256(raw).hexdigest(), item["path"]


def test_template_repository_reuses_loaded_sources_and_whitelist_result():
    repo = TemplateRepository()
    first, reason1 = repo.get_component_template("telemetry_value", "medium")
    second, reason2 = repo.get_component_template("telemetry_value", "medium")
    assert first is not None and reason1 is None
    assert first is second and reason2 is None  # 缓存命中返回同一对象，避免重复读盘/哈希
    assert repo.verify_api_whitelist() is repo.verify_api_whitelist()
    missing1 = repo.get_component_template("not-a-component", "medium")
    missing2 = repo.get_component_template("not-a-component", "medium")
    assert missing1 == missing2 and missing1[0] is None


def test_template_cache_invalidates_when_source_changes(tmp_path: Path):
    lib = tmp_path / "lib"
    shutil.copytree(Path(__file__).resolve().parent.parent / "ohcg" / "template_library", lib)
    repo = TemplateRepository(lib)
    first, reason = repo.get_component_template("telemetry_value", "medium")
    assert first is not None and reason is None
    assert repo.verify_api_whitelist()["checked_templates"] == 8

    source_path = lib / "components" / "telemetry_value.ets.tmpl"
    source_path.write_text(source_path.read_text(encoding="utf-8") + "\n// cache invalidation probe\n", encoding="utf-8")
    second, reason2 = repo.get_component_template("telemetry_value", "medium")
    assert second is not None and reason2 is None
    assert second is not first
    assert second.sha256 != first.sha256
    assert repo.verify_api_whitelist()["ok"] is True

    source_path.write_text(source_path.read_text(encoding="utf-8") + "\nEvilNativeBridge()\n", encoding="utf-8")
    with pytest.raises(TemplateError) as exc:
        repo.verify_api_whitelist()
    assert exc.value.code == "API_WHITELIST_VIOLATION"


def test_manifest_cache_tracks_regenerated_version(service):
    # 优化引入按 mtime/size 的清单缓存；新版本生成后必须立刻看到新摘要，不能命中旧缓存。
    before = service.snapshot()["generation_by_card"]["current-trend"]
    assert before["version"] == "1.0.0"
    report = service.snapshot()["active_report"]
    ids = [item["id"] for item in report["advice"]]
    result = service.apply_tuning("current-trend", {"report_id": report["report_id"], "advice_ids": ids})
    after = result["state"]["generation_by_card"]["current-trend"]
    assert after["version"] == "1.1.0"
    assert after["content_digest"] != before["content_digest"]
    assert after["generated_file_count"] == 22
    tree = service.generated_tree("current-trend")
    assert tree["card_version"] == "1.1.0"
    assert tree["content_digest"] == after["content_digest"]
