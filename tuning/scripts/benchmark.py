"""后端热路径基准：可重复测量，不依赖外部服务。

用法：
    .venv\\Scripts\\python.exe scripts/benchmark.py --label before
    .venv\\Scripts\\python.exe scripts/benchmark.py --label after

结果写入 artifacts/optimization_<label>.json，用于记录绝对耗时采样。
注意：不同时刻的绝对耗时受主机电源档位/磁盘缓存影响；算法级“旧写法 vs 新写法”
的公平对比请用 scripts/ablation_benchmark.py（同进程、同负载）。
测试使用临时数据目录；不会修改 data/ 下的交互状态。
"""

from __future__ import annotations

import argparse
import json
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

from ohcg.service import OHCGService  # noqa: E402
from ohcg.simulator import SimulationConfig, TelemetrySimulator, expand_protocol  # noqa: E402
from ohcg.metrics import evaluate_card  # noqa: E402
from ohcg.validation import validate_card  # noqa: E402
from ohcg.web import create_app  # noqa: E402


def _measure(fn: Callable[[], Any], iterations: int, warmup: int = 2) -> dict[str, Any]:
    for _ in range(warmup):
        fn()
    samples: list[float] = []
    for _ in range(iterations):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000.0)
    ordered = sorted(samples)
    return {
        "iterations": iterations,
        "median_ms": round(statistics.median(samples), 3),
        "mean_ms": round(statistics.fmean(samples), 3),
        "p95_ms": round(ordered[max(0, int(len(ordered) * 0.95) - 1)], 3),
        "min_ms": round(ordered[0], 3),
        "max_ms": round(ordered[-1], 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="before")
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    artifact_dir = ROOT / "artifacts"
    artifact_dir.mkdir(exist_ok=True)
    out_path = Path(args.output) if args.output else artifact_dir / f"optimization_{args.label}.json"

    with tempfile.TemporaryDirectory(prefix="ohcg-bench-") as tmp:
        data_dir = Path(tmp) / "data"
        service = OHCGService(data_dir, auto_bootstrap=True)
        baseline_report = service.snapshot()["active_report"]
        ids = [item["id"] for item in baseline_report["advice"]]
        service.apply_tuning("current-trend", {"report_id": baseline_report["report_id"], "advice_ids": ids})
        tuned_card = service.project.card("current-trend")
        assert tuned_card is not None

        # 1) 状态快照（装配每改一个字段，前端都要取一次）
        snapshot_result = _measure(service.snapshot, 60, warmup=3)
        snapshot_size = len(json.dumps(service.snapshot(), ensure_ascii=False).encode("utf-8"))

        # 2) Flask /api/state 全链路（含 JSON 序列化 + HTTP）
        app = create_app(data_dir=data_dir, auto_bootstrap=False, testing=True)
        client = app.test_client()

        def api_state() -> None:
            response = client.get("/api/state")
            assert response.status_code == 200
            response.close()

        api_state_result = _measure(api_state, 40, warmup=2)
        api_state_size = len(client.get("/api/state").data)

        # 3) 生成引擎（22 文件渲染/校验/打包；每次覆盖同版本目录）
        perf_output = Path(tmp) / "generated"
        gen_iter = {"n": 0}

        def run_generate() -> None:
            gen_iter["n"] += 1
            result = service.generation.generate(
                service.project,
                tuned_card,
                output_root=perf_output / str(gen_iter["n"]),
            )
            assert len(result.files) == 22

        generate_result = _measure(run_generate, 12, warmup=2)

        # 4) 20 组件/128 参数校验（P-01 压力口径）
        protocol128 = expand_protocol(service.project.protocol, 128)
        big_card = service.project.card("power-monitor")
        assert big_card is not None
        big_card = big_card.clone()
        big_card.components = []
        from ohcg.models import ComponentInstance, ParamBinding, RefreshPolicy

        base = service.project.card("current-trend").components[0]
        assert base is not None
        for idx in range(20):
            clone = ComponentInstance.from_dict(base.to_dict())
            clone.id = f"perf-{idx:02d}"
            clone.x = 2 + (idx % 5) * 19
            clone.y = 2 + (idx // 5) * 23
            clone.w = 17
            clone.h = 20
            clone.binding = ParamBinding.from_param(protocol128[idx])
            clone.refresh = RefreshPolicy(fps=5, tier="normal")
            clone.alarm = None
            big_card.components.append(clone)
        validate_result = _measure(lambda: validate_card(big_card, protocol128), 500, warmup=10)

        # 5) 仿真器吞吐：200 参数、60 秒 @30 fps、jitter（不触发渲染侧）
        def sim_run() -> None:
            cfg = SimulationConfig(
                fps=30,
                duration_seconds=60.0,
                scenario="jitter",
                seed=20261220,
                param_count=200,
                realtime=False,
            )
            result = TelemetrySimulator(service.project.protocol, cfg).run()
            assert result.frames == 1800 and result.parameters == 200

        sim_result = _measure(sim_run, 2, warmup=1)

        # 6) 8h @20 fps 调优后 soak（P-07 模型：576,000 帧 + 告警/指标）
        soak_cfg = SimulationConfig(
            fps=20,
            duration_seconds=28800.0,
            scenario="jitter",
            seed=20261220,
            param_count=9,
            realtime=False,
        )
        started = time.perf_counter()
        soak_eval = evaluate_card(tuned_card, service.project.protocol, soak_cfg)
        soak_wall = (time.perf_counter() - started) * 1000.0
        soak = {
            "wall_ms": round(soak_wall, 2),
            "frames": soak_eval.metrics.injection_frames,
            "render_fps": soak_eval.metrics.render_fps,
            "avg_frame_time_ms": round(soak_eval.metrics.avg_frame_time_ms, 3),
            "memory_growth_pct": round(soak_eval.metrics.memory_growth_pct, 3),
            "alarm_switches": soak_eval.metrics.alarm_switches,
            "checksum": soak_eval.injection.checksum,
        }

        result_payload = {
            "label": args.label,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "python": platform.python_version(),
            "platform": platform.platform(),
            "note": "同一机器、同一临时数据目录配置下的可重复实测；不影响演示 data/。",
            "snapshot": {**snapshot_result, "json_bytes": snapshot_size},
            "api_state": {**api_state_result, "response_bytes": api_state_size},
            "generate_22_files": generate_result,
            "validate_20comp_128params": validate_result,
            "simulate_200params_30fps_60s_jitter": sim_result,
            "soak_8h_20fps": soak,
        }
        out_path.write_text(json.dumps(result_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result_payload, ensure_ascii=False, indent=2))
        print(f"\nwrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
