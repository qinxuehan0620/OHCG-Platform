"""同进程消融基准：在当前机器/电源状态下公平比较“旧写法”与“优化写法”。

为什么需要它：不同时间采样可能遇到系统电源模式变化（例如 Silent/节能档导致
CPU 降频），仅比较不同时刻的两个 JSON 会产生误导。本脚本在同一进程中交替
运行旧实现与新实现，并校验结果一致，用于证明算法级优化的真实收益。

运行：.venv\\Scripts\\python.exe scripts/ablation_benchmark.py
输出：artifacts/optimization_ablation.json
"""

from __future__ import annotations

import hashlib
import json
import math
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ohcg.generator import GenerationController  # noqa: E402
from ohcg.seed import demo_protocol  # noqa: E402
from ohcg.service import OHCGService  # noqa: E402
from ohcg.simulator import SimulationConfig, TelemetrySimulator, expand_protocol  # noqa: E402
from ohcg.templates import TemplateRepository  # noqa: E402
from ohcg.utils import sha256_bytes, sha256_text  # noqa: E402


def _median_ms(fn: Callable[[], Any], iterations: int, warmup: int = 2) -> tuple[float, Any]:
    for _ in range(warmup):
        fn()
    samples: list[float] = []
    last: Any = None
    for _ in range(iterations):
        started = time.perf_counter()
        last = fn()
        samples.append((time.perf_counter() - started) * 1000.0)
    return statistics.median(samples), last


def legacy_jitter_checksum(protocol: list, fps: int, duration: float, param_count: int) -> str:
    """还原优化前的 jitter 注入热循环（per-frame set + 属性读取 + _sample + f-string digest）。"""

    params = expand_protocol(protocol, param_count)
    plans = []
    for param in params:
        span = param.range_max - param.range_min
        if span <= 0:
            span = 1.0
        phase = int(sha256_text(param.param_id)[:8], 16) / 0xFFFFFFFF * math.tau
        plans.append((param, span, phase, param.decimals))
    subscribed_ids = [p.param_id for p in params]
    frame_count = max(1, int(round(duration * fps)))
    digest = hashlib.sha256()
    for index in range(frame_count):
        subscribed = set(subscribed_ids)
        values: dict[str, float] = {}
        for param, span, _phase, decimals in plans:
            if param.param_id not in subscribed:
                continue
            boundary = param.upper_limit if param.upper_limit is not None else (
                param.lower_limit if param.lower_limit is not None else param.range_min + span * 0.5
            )
            delta = span * 0.025
            value = boundary + (delta if index % 2 == 0 else -delta)
            places = max(0, min(4, int(decimals)))
            values[param.param_id] = round(value, places)
        digest.update(f"{index}|".encode("ascii"))
        for pid in subscribed_ids:
            digest.update(f"{pid}={values[pid]};".encode("utf-8"))
    return digest.hexdigest()


def _legacy_generation_summary(service: OHCGService, card) -> dict[str, Any] | None:
    # 复刻旧逻辑（含全量 rglob/read_bytes/sha256）：目录为 <outputs>/<project>/<card>/<version>。
    directory = service.outputs_dir / service.project.id / card.id / card.version
    manifest_path = directory / "ohcg_generation_manifest.json"
    if not manifest_path.exists():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    files = [
        {"path": p.relative_to(directory).as_posix(), "bytes": p.stat().st_size, "sha256": sha256_bytes(p.read_bytes())}
        for p in sorted(x for x in directory.rglob("*") if x.is_file())
    ]
    summary = {
        "project_id": service.project.id,
        "card_id": card.id,
        "card_version": card.version,
        "version": card.version,
        "directory": directory.relative_to(service.outputs_dir).as_posix(),
        "content_digest": str(manifest.get("content_digest", "")),
        "template_hits": int(manifest.get("template_hits", 0)),
        "component_count": int(manifest.get("component_count", 0)),
        "template_hit_rate": float(manifest.get("template_hit_rate", 1.0)),
        "fallback_components": manifest.get("fallback_components", []),
        "manifest": manifest,
        "generated_file_count": len(files),
    }
    return summary


def main() -> int:
    artifacts = ROOT / "artifacts"
    artifacts.mkdir(exist_ok=True)
    out_path = artifacts / "optimization_ablation.json"
    with tempfile.TemporaryDirectory(prefix="ohcg-ablation-") as tmp:
        service = OHCGService(Path(tmp) / "data", auto_bootstrap=True)
        report = service.snapshot()["active_report"]
        ids = [item["id"] for item in report["advice"]]
        service.apply_tuning("current-trend", {"report_id": report["report_id"], "advice_ids": ids})
        card = service.project.card("current-trend")
        assert card is not None
        protocol = demo_protocol()

        # A) 仿真器：旧热循环 vs 优化后的静态快速路径（200 参数、60 s@30 fps jitter）
        fps, duration, param_count = 30, 60.0, 200
        cfg = SimulationConfig(fps=fps, duration_seconds=duration, scenario="jitter", seed=20261220, param_count=param_count, realtime=False)
        legacy_checksum = legacy_jitter_checksum(protocol, fps, duration, param_count)
        new_checksum = TelemetrySimulator(protocol, cfg).run().checksum
        assert legacy_checksum == new_checksum
        legacy_sim_ms, _ = _median_ms(lambda: legacy_jitter_checksum(protocol, fps, duration, param_count), 2, warmup=1)
        new_sim_ms, _ = _median_ms(lambda: TelemetrySimulator(protocol, cfg).run(), 5, warmup=2)

        # B) 状态快照中的 generation_by_card：旧的全量哈希 vs 新缓存摘要
        legacy_snap_ms, legacy_payload = _median_ms(
            lambda: {
                "generation_by_card": {c.id: _legacy_generation_summary(service, c) for c in service.project.cards}
            },
            4,
            warmup=1,
        )
        for c in service.project.cards:
            service._generation_summary(c)  # 预热新摘要缓存
        new_snap_ms, new_payload = _median_ms(
            lambda: {"generation_by_card": {c.id: service._generation_summary(c) for c in service.project.cards}},
            80,
            warmup=5,
        )
        legacy_bytes = len(json.dumps(legacy_payload, ensure_ascii=False).encode("utf-8"))
        new_bytes = len(json.dumps(new_payload, ensure_ascii=False).encode("utf-8"))

        # B2) 完整 /api/state 快照：临时把摘要函数换回旧全量哈希实现，比较整体差异。
        new_summary_fn = service._generation_summary
        service._generation_summary = lambda card: _legacy_generation_summary(service, card)
        legacy_full_ms, legacy_full = _median_ms(service.snapshot, 4, warmup=1)
        service._generation_summary = new_summary_fn
        new_full_ms, new_full = _median_ms(service.snapshot, 80, warmup=5)
        legacy_full_bytes = len(json.dumps(legacy_full, ensure_ascii=False).encode("utf-8"))
        new_full_bytes = len(json.dumps(new_full, ensure_ascii=False).encode("utf-8"))

        # C) 生成：冷模板缓存（每次清空） vs 热模板缓存
        repo = TemplateRepository()
        generation = GenerationController(repo, Path(tmp) / "ablation-generated")
        output_root = Path(tmp) / "ablation-generated"

        def cold_generate() -> None:
            repo._base_source_cache.clear()
            repo._component_cache.clear()
            repo._whitelist_cache = None
            generation.generate(service.project, card, output_root=output_root)

        def warm_generate() -> None:
            generation.generate(service.project, card, output_root=output_root)

        cold_ms, _ = _median_ms(cold_generate, 8, warmup=2)
        warm_ms, _ = _median_ms(warm_generate, 8, warmup=2)

        result = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "python": platform.python_version(),
            "platform": platform.platform(),
            "note": "同一进程、同一电源状态下的旧写法 vs 优化写法；旧实现仅在基准脚本内复刻，不参与生产代码；checksum/结果一致性硬校验。",
            "simulator_200params_30fps_60s_jitter": {
                "legacy_ms": round(legacy_sim_ms, 2),
                "optimized_ms": round(new_sim_ms, 2),
                "speedup_x": round(legacy_sim_ms / new_sim_ms, 2) if new_sim_ms else None,
                "checksum_equal": legacy_checksum == new_checksum,
                "checksum": new_checksum,
            },
            "generation_summary_for_state_snapshot": {
                "legacy_ms": round(legacy_snap_ms, 3),
                "optimized_ms": round(new_snap_ms, 3),
                "speedup_x": round(legacy_snap_ms / new_snap_ms, 2) if new_snap_ms else None,
                "legacy_json_bytes": legacy_bytes,
                "optimized_json_bytes": new_bytes,
                "size_reduction_pct": round((1 - new_bytes / legacy_bytes) * 100, 1) if legacy_bytes else None,
            },
            "full_snapshot_with_legacy_generation_summary": {
                "legacy_ms": round(legacy_full_ms, 3),
                "optimized_ms": round(new_full_ms, 3),
                "speedup_x": round(legacy_full_ms / new_full_ms, 2) if new_full_ms else None,
                "legacy_json_bytes": legacy_full_bytes,
                "optimized_json_bytes": new_full_bytes,
                "size_reduction_pct": round((1 - new_full_bytes / legacy_full_bytes) * 100, 1) if legacy_full_bytes else None,
            },
            "generation_22_files_template_cache": {
                "cold_cache_ms": round(cold_ms, 2),
                "warm_cache_ms": round(warm_ms, 2),
                "speedup_x": round(cold_ms / warm_ms, 2) if warm_ms else None,
            },
        }
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print(f"\nwrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
