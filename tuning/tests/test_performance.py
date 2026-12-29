"""SRS 表 4-1 性能与规模验证（标记 performance）。

运行：``.venv\\Scripts\\python.exe -m pytest -m performance``

口径说明：SRS P-01/P-02 的度量条件写「128 参数、20 组件」，而 P-09 又规定单工程
最多 12 个组件，两处存在文档内部冲突。本测试对 12 组件（P-09 支持上限）执行完整
生成计时，并额外对 20 组件做校验耗时压力测试；不宣称 20 组件工程可生成。
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from ohcg.constants import SDK_VERSION
from ohcg.generator import GenerationController
from ohcg.metrics import evaluate_card
from ohcg.models import CardSpec, ComponentInstance, ParamBinding, RefreshPolicy
from ohcg.seed import build_demo_project
from ohcg.service import OHCGService
from ohcg.simulator import SimulationConfig, TelemetrySimulator, expand_protocol
from ohcg.templates import TemplateRepository
from ohcg.validation import validate_card, validate_project

pytestmark = pytest.mark.performance


def _protocol128():
    return expand_protocol(build_demo_project().protocol, 128)


def _grid_card(columns: int, rows: int, count: int, state: str = "draft") -> CardSpec:
    protocol = _protocol128()
    card = CardSpec(id="perf-card", name="性能基准卡片", size="large", state=state)
    cell_w = 22.0 if columns <= 4 else 17.0
    cell_h = 28.0 if rows <= 3 else 20.0
    x_step = (100.0 - 6.0) / columns
    y_step = (100.0 - 6.0) / rows
    for idx in range(count):
        row, col = divmod(idx, columns)
        param = protocol[idx]
        card.components.append(
            ComponentInstance(
                id=f"perf-{idx + 1:02d}",
                type="telemetry_value",
                name=f"指标 {idx + 1:02d}",
                x=3.0 + col * x_step,
                y=3.0 + row * y_step,
                w=cell_w,
                h=cell_h,
                z_index=idx,
                props={"title": f"指标 {idx + 1:02d}", "animated": False, "gradient": False},
                binding=ParamBinding.from_param(param),
                alarm=None,
                refresh=RefreshPolicy(fps=5, tier="normal"),
            )
        )
    return card


def test_p01_validation_latency_at_128_params():
    project = build_demo_project()
    project.protocol = _protocol128()
    card20 = _grid_card(5, 4, 20, state="draft")
    # 20 组件超出 P-09，但所有组件仍会被完整校验；计时验证单次完整校验 <1s。
    started = time.perf_counter()
    result = validate_card(card20, project.protocol)
    elapsed_ms = (time.perf_counter() - started) * 1000
    assert any(i.code == "CARD_COMPONENT_LIMIT" for i in result.issues)
    assert elapsed_ms < 1000.0, f"P-01 校验耗时 {elapsed_ms:.1f} ms 超过 1000 ms"
    assert result.elapsed_ms == pytest.approx(elapsed_ms, rel=0.4, abs=2.0)

    valid12 = _grid_card(4, 3, 12, state="validated")
    started = time.perf_counter()
    valid_result = validate_card(valid12, project.protocol)
    assert valid_result.ok, [i.to_dict() for i in valid_result.issues]
    assert (time.perf_counter() - started) * 1000 < 1000.0


def test_p02_generation_latency_128_params_12_components(tmp_path: Path):
    project = build_demo_project()
    project.protocol = _protocol128()
    card = _grid_card(4, 3, 12, state="validated")
    project.cards = [card]
    assert validate_project(project).ok, [i.to_dict() for i in validate_project(project).errors]
    controller = GenerationController(TemplateRepository(), tmp_path / "generated")
    started = time.perf_counter()
    result = controller.generate(project, card)
    elapsed_ms = (time.perf_counter() - started) * 1000
    assert result.component_count == 12
    assert result.template_hits == 12
    assert result.template_hit_rate == 1.0
    assert result.manifest["sdk_version"] == SDK_VERSION
    assert (result.directory / "entry/src/main/ets/widget/pages/WidgetCard.ets").is_file()
    assert elapsed_ms < 3000.0, f"P-02 生成耗时 {elapsed_ms:.1f} ms 超过 3000 ms"
    print(f"\n[P-02] 128 参数 / 12 组件生成耗时 {elapsed_ms:.1f} ms（阈值 3000 ms）")


def test_p04_injection_fps_capability_with_200_params():
    protocol = build_demo_project().protocol
    for fps in (1, 5, 15, 30):
        config = SimulationConfig(
            fps=fps,
            duration_seconds=1.0,
            scenario="normal",
            seed=20261220,
            param_count=200,
            realtime=False,
        )
        started = time.perf_counter()
        sim = TelemetrySimulator(protocol, config)
        result = sim.run()
        wall_ms = (time.perf_counter() - started) * 1000
        assert result.frames == fps
        assert result.parameters == 200 and result.subscribed_parameters == 200
        assert result.target_fps == fps
        assert result.effective_fps == pytest.approx(float(fps), rel=1e-6)
        assert wall_ms < 2000.0
        assert "values" not in result.to_dict()


def test_p04_realtime_injection_pacing():
    config = SimulationConfig(
        fps=20,
        duration_seconds=0.6,
        scenario="normal",
        seed=20261220,
        param_count=200,
        realtime=True,
    )
    result = TelemetrySimulator(build_demo_project().protocol, config).run()
    assert result.frames == 12
    assert result.realtime is True
    # 20 fps × 0.6 s：11 个间隔约 550 ms 挂钟。Windows 计时留宽容差。
    assert 350 <= result.wall_elapsed_ms <= 1800
    assert 12.0 <= result.effective_fps <= 26.0


def test_simulator_static_scenario_fast_path_throughput():
    """优化回归：200 参数/60 s@30 fps jitter 在加速时间轴上不构造逐帧对象，应远快于旧实现。"""

    config = SimulationConfig(
        fps=30,
        duration_seconds=60.0,
        scenario="jitter",
        seed=20261220,
        param_count=200,
        realtime=False,
    )
    started = time.perf_counter()
    result = TelemetrySimulator(build_demo_project().protocol, config).run()
    elapsed_ms = (time.perf_counter() - started) * 1000
    assert result.frames == 1800 and result.parameters == 200
    # 同机优化前约 308 ms；优化后约 3.5 ms。阈值留足跨机器余量，同时可捕获性能回退。
    assert elapsed_ms < 150.0, f"jitter 快速路径耗时 {elapsed_ms:.1f} ms，超过 150 ms 性能回归阈值"
    print(f"\n[优化回归] 200 参数/60 s@30 fps jitter 注入耗时 {elapsed_ms:.2f} ms（阈值 150 ms）")


def test_a03_after_tuning_passes_under_extended_soak():
    """在 8 小时、20 fps 注入的加速时间轴上验证调优后内存增长 ≤10%。"""

    import tempfile

    with tempfile.TemporaryDirectory() as td:
        service = OHCGService(Path(td), auto_bootstrap=True)
        report = service.snapshot()["active_report"]
        ids = [a["id"] for a in report["advice"]]
        service.apply_tuning("current-trend", {"report_id": report["report_id"], "advice_ids": ids})
        card = service.project.card("current-trend")
        assert card is not None
        config = SimulationConfig(fps=20, duration_seconds=28800.0, scenario="jitter", seed=20261220, param_count=9)
        started = time.perf_counter()
        evaluation = evaluate_card(card, service.project.protocol, config)
        wall = time.perf_counter() - started
        m = evaluation.metrics
        assert m.injection_frames == 576_000
        assert m.memory_growth_pct <= 10.0, f"8h 仿真内存增长 {m.memory_growth_pct:.2f}% 超过 10%"
        assert m.avg_frame_time_ms <= 16.0
        assert m.alarm_switches == 0
        # 功能/稳定性测试保留宽松的 60 s 防挂死阈值，避免在覆盖率插桩或机器繁忙时误报；
        # 优化前后耗时对比由 scripts/benchmark.py 单独锁定（直接运行约 0.86 s）。
        assert wall < 60.0, f"8h 加速 soak 耗时 {wall:.2f}s，超过 60s 防挂死阈值"
        print(
            f"\n[P-07 模型] 8h @20fps：注入 {m.injection_frames} 帧，加速耗时 {wall:.2f}s，"
            f"内存增长 {m.memory_growth_pct:.2f}%，平均帧耗时 {m.avg_frame_time_ms:.2f} ms"
        )


def test_p08_five_concurrent_clients_read_state(app):
    # 每个线程独立的 Flask test client；服务工作线程由 waitress 提供（本测试只验证状态读取线程安全）。
    def read_state(_):
        with app.test_client() as client:
            response = client.get("/api/state")
            return response.status_code, response.get_json()["project"]["id"]

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(read_state, range(5)))
    assert results == [(200, "ohcg-demo")] * 5


def test_p09_supported_scale_upper_boundary():
    project = build_demo_project()
    project.protocol = _protocol128()
    card = _grid_card(4, 3, 12, state="validated")
    project.cards = [card]
    assert len(project.protocol) == 128
    assert project.component_count() == 12
    assert len(project.cards) <= 3
    result = validate_project(project)
    assert result.ok, [i.to_dict() for i in result.errors]
