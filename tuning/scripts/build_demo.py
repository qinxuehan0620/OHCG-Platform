"""生成可提交的演示证据：基准分析、调优报告、生成工程与基准数据。

运行：
    .venv\\Scripts\\python.exe scripts/build_demo.py

本脚本使用临时数据目录走一遍真实服务流程，不修改项目 data/ 下的交互状态。
"""

from __future__ import annotations

import json
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ohcg import __version__  # noqa: E402
from ohcg.constants import SDK_VERSION  # noqa: E402
from ohcg.generator import GenerationController  # noqa: E402
from ohcg.service import OHCGService  # noqa: E402
from ohcg.simulator import SimulationConfig, TelemetrySimulator, expand_protocol  # noqa: E402
from ohcg.templates import TemplateRepository  # noqa: E402
from ohcg.utils import now_iso  # noqa: E402
from ohcg.validation import validate_card  # noqa: E402

ARTIFACTS = ROOT / "artifacts"


def main() -> int:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    print("=" * 68)
    print("OHCG 演示证据生成 · Python", platform.python_version(), "· SDK", SDK_VERSION)
    print("=" * 68)

    with tempfile.TemporaryDirectory(prefix="ohcg-demo-") as tmp:
        service = OHCGService(Path(tmp) / "data", auto_bootstrap=True)
        snap = service.snapshot()
        card_id = snap["active_card_id"]
        baseline_report = snap["active_report"]
        assert baseline_report is not None

        baseline_md = service.export_report(baseline_report["report_id"], "md")[0]
        (ARTIFACTS / "baseline_analysis.md").write_text(baseline_md, encoding="utf-8")
        print(f"[1/6] 基准分析已生成：{baseline_report['report_id']}（{len(baseline_report['advice'])} 条建议）")

        advice_ids = [a["id"] for a in baseline_report["advice"]]
        t0 = time.perf_counter()
        result = service.apply_tuning(
            card_id,
            {"report_id": baseline_report["report_id"], "advice_ids": advice_ids},
        )
        apply_ms = (time.perf_counter() - t0) * 1000
        completed = result["report"]
        assert completed["status"] == "completed"
        print(f"[2/6] 采纳 {len(advice_ids)} 条建议并回写复测：{apply_ms:.1f} ms")

        md = service.export_report(completed["report_id"], "md")[0]
        js = service.export_report(completed["report_id"], "json")[0]
        (ARTIFACTS / "demo_report.md").write_text(md, encoding="utf-8")
        (ARTIFACTS / "demo_report.json").write_text(js, encoding="utf-8")
        print(f"[3/6] 调优报告已导出：artifacts/demo_report.md / .json（{len(md)} 字符）")

        zip_path, zip_name = service.export_generated_zip(card_id)
        target_zip = ARTIFACTS / zip_name
        shutil.copyfile(zip_path, target_zip)
        generated = service._load_generation(service.project.card(card_id))
        assert generated is not None
        project_dir = ARTIFACTS / "generated_project"
        if project_dir.exists():
            shutil.rmtree(project_dir)
        shutil.copytree(generated.directory, project_dir)
        print(f"[4/6] 生成工程已归档：artifacts/generated_project/（{len(generated.files)} 文件）；{target_zip.name}")

        # 代表性运行指标（快速档；完整 8h 稳定性模型见 tests/test_performance.py）。
        perf: dict[str, object] = {
            "generated_at": now_iso(),
            "ohcg_version": __version__,
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "os": platform.platform(),
            "sdk_version": SDK_VERSION,
            "template_library_version": TemplateRepository().version,
            "careful_note": "下列数据来自确定性仿真与加速时间轴，不是 DevEco 真机实测。",
        }

        # P-01 / P-02：演示卡片与 128 参数规模
        protocol128 = expand_protocol(service.project.protocol, 128)
        card = service.project.card(card_id)
        assert card is not None
        t0 = time.perf_counter()
        validation = validate_card(card, protocol128)
        validation_ms = (time.perf_counter() - t0) * 1000
        perf["P-01_demo_card_128_params_validation_ms"] = round(validation_ms, 3)
        perf["P-01_ok"] = validation.ok

        t0 = time.perf_counter()
        controller = GenerationController(TemplateRepository())
        gen = controller.generate(service.project, card, output_root=Path(tmp) / "perf-generated")
        generation_ms = (time.perf_counter() - t0) * 1000
        perf["P-02_demo_card_generation_ms"] = round(generation_ms, 3)
        perf["P-02_template_hits"] = f"{gen.template_hits}/{gen.component_count}"

        # P-04：1–30 fps 与 200 参数
        injection: dict[str, object] = {}
        for fps in (1, 10, 20, 30):
            cfg = SimulationConfig(
                fps=fps,
                duration_seconds=1.0,
                scenario="normal",
                seed=20261220,
                param_count=200,
                realtime=False,
            )
            result_inj = TelemetrySimulator(service.project.protocol, cfg).run()
            injection[f"{fps}_fps"] = {
                "frames": result_inj.frames,
                "effective_fps": round(result_inj.effective_fps, 3),
                "parameters": result_inj.parameters,
            }
        perf["P-04_injection"] = injection

        # A-03 调优前后摘要
        perf["tuning_baseline"] = {
            k: completed["baseline"][k]
            for k in (
                "render_fps",
                "avg_frame_time_ms",
                "p95_frame_time_ms",
                "dropped_frames",
                "memory_growth_pct",
                "alarm_switches_per_second",
            )
        }
        perf["tuning_after"] = {
            k: completed["after"][k]
            for k in (
                "render_fps",
                "avg_frame_time_ms",
                "p95_frame_time_ms",
                "dropped_frames",
                "memory_growth_pct",
                "alarm_switches_per_second",
            )
        }
        perf["tuning_verdict"] = completed["verdict"]
        perf["sample_pipeline_ms"] = round(apply_ms, 2)
        (ARTIFACTS / "benchmark_summary.json").write_text(
            json.dumps(perf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print("[5/6] 指标摘要已写入：artifacts/benchmark_summary.json")

        print("[6/6] 完成。判定摘要：")
        print("      " + completed["verdict"]["headline"])
        print("=" * 68)
        print("提示：在 VS Code 的“OHCG: 运行全部测试”任务中可复现完整测试；")
        print("      “OHCG: 启动 Web 原型”后访问 http://127.0.0.1:5000 查看交互工作台。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
