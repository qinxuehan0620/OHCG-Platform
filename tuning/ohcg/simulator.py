"""仿真遥测注入器（SRS F-10、P-04、UC-06 步骤 1–2）。

支持 1–30 fps、不少于 200 个参数、正常/越限/抖动三类场景，以及按订阅关系
过滤。默认使用确定性的加速时间轴（不等待挂钟）；``realtime=True`` 时按目标
帧间隔真实节拍发放，用于演示和 P-04 注入节拍验证。

原始遥测值只存在于内存帧对象中；运行摘要只保留帧数、帧率、参数规模与
内容校验值，不写入报告，符合 C-07 的脱敏要求。
"""

from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator

from .constants import (
    DEFAULT_DURATION_SECONDS,
    DEFAULT_INJECTION_FPS,
    DEFAULT_SEED,
    MAX_INJECTION_FPS,
    MAX_PARAMETERS,
    MIN_INJECTION_FPS,
    MIN_PARAMETERS,
    SCENARIOS,
)
from .models import TelemetryParam
from .utils import as_float, as_int, sha256_text


@dataclass
class SimulationConfig:
    """一次仿真/调优运行的参数。``fps`` 同时作为目标刷新帧率与遥测注入帧率。"""

    fps: int = DEFAULT_INJECTION_FPS
    duration_seconds: float = DEFAULT_DURATION_SECONDS
    scenario: str = "jitter"
    seed: int = DEFAULT_SEED
    param_count: int | None = None
    realtime: bool = False

    def __post_init__(self) -> None:
        self.fps = as_int(self.fps, "fps")
        self.duration_seconds = as_float(self.duration_seconds, "duration_seconds")
        self.scenario = str(self.scenario)
        self.seed = as_int(self.seed, "seed")
        if self.param_count is not None:
            self.param_count = as_int(self.param_count, "param_count")
        self.realtime = bool(self.realtime)
        if not (MIN_INJECTION_FPS <= self.fps <= MAX_INJECTION_FPS):
            raise ValueError(f"仿真帧率需在 {MIN_INJECTION_FPS}–{MAX_INJECTION_FPS} fps 之间")
        if not math.isfinite(self.duration_seconds) or not (0.05 <= self.duration_seconds <= 28800.0):
            raise ValueError("仿真时长需在 0.05–28800 秒之间（8 小时上限）")
        if self.scenario not in SCENARIOS:
            raise ValueError(f"未知仿真场景：{self.scenario}")
        if self.param_count is not None and not (MIN_PARAMETERS <= self.param_count <= MAX_PARAMETERS):
            raise ValueError(f"参数规模需在 {MIN_PARAMETERS}–{MAX_PARAMETERS} 之间")

    def to_dict(self) -> dict[str, Any]:
        return {
            "fps": self.fps,
            "duration_seconds": self.duration_seconds,
            "scenario": self.scenario,
            "seed": self.seed,
            "param_count": self.param_count,
            "realtime": self.realtime,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "SimulationConfig":
        data = data or {}
        return cls(
            fps=data.get("fps", DEFAULT_INJECTION_FPS),
            duration_seconds=data.get("duration_seconds", DEFAULT_DURATION_SECONDS),
            scenario=data.get("scenario", "jitter"),
            seed=data.get("seed", DEFAULT_SEED),
            param_count=data.get("param_count"),
            realtime=bool(data.get("realtime", False)),
        )


@dataclass
class TelemetryFrame:
    index: int
    timestamp_ms: float
    values: dict[str, float]


@dataclass
class InjectionResult:
    frames: int
    target_fps: int
    effective_fps: float
    duration_seconds: float
    parameters: int
    subscribed_parameters: int
    scenario: str
    seed: int
    checksum: str
    wall_elapsed_ms: float
    realtime: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "frames": self.frames,
            "target_fps": self.target_fps,
            "effective_fps": round(self.effective_fps, 3),
            "duration_seconds": self.duration_seconds,
            "parameters": self.parameters,
            "subscribed_parameters": self.subscribed_parameters,
            "scenario": self.scenario,
            "seed": self.seed,
            "checksum": self.checksum,
            "wall_elapsed_ms": round(self.wall_elapsed_ms, 3),
            "realtime": self.realtime,
        }


def expand_protocol(params: Iterable[TelemetryParam], param_count: int | None) -> list[TelemetryParam]:
    """将参数字典扩展到指定规模；超过协议表的部分生成合成参数用于压力测试。"""

    base = list(params)
    if param_count is None:
        return base
    if param_count <= len(base):
        return base[:param_count]
    result = base[:]
    for idx in range(len(base), param_count):
        result.append(
            TelemetryParam(
                param_id=f"SIM_{idx + 1:03d}",
                name=f"仿真扩展参数 {idx + 1:03d}",
                unit="",
                range_min=0.0,
                range_max=100.0,
                group="仿真扩展",
                decimals=2,
                lower_limit=20.0,
                upper_limit=80.0,
            )
        )
    return result


class TelemetrySimulator:
    """按配置生成遥测帧流；不负责渲染，也不持久化原始值。"""

    def __init__(
        self,
        params: Iterable[TelemetryParam],
        config: SimulationConfig,
        *,
        subscribed_ids: Iterable[str] | None = None,
    ) -> None:
        self.config = config
        self.params = expand_protocol(params, config.param_count)
        self.param_map = {p.param_id: p for p in self.params}
        if subscribed_ids is None:
            self.subscribed_ids = [p.param_id for p in self.params]
        else:
            wanted = list(dict.fromkeys(subscribed_ids))
            self.subscribed_ids = [pid for pid in wanted if pid in self.param_map]
        self.frame_count = max(1, int(round(config.duration_seconds * config.fps)))
        self._scenario = config.scenario
        self._plans = [self._plan_for(p) for p in self.params]
        subscribed = set(self.subscribed_ids)
        self._active_plans = [plan for plan in self._plans if plan[0] in subscribed]
        self._digest_prefixes = {pid: f"{pid}=".encode("utf-8") for pid in self.subscribed_ids}
        self._static_values: tuple[dict[str, float], ...] = ()
        self._static_tails: tuple[bytes, ...] = ()
        self._normal_plans: list[tuple[str, float, float, float, int]] = []
        self._prepare_scenario_plans()

    def _plan_for(self, param: TelemetryParam) -> tuple[Any, ...]:
        span = param.range_max - param.range_min
        if span <= 0:
            span = 1.0
        phase = int(sha256_text(param.param_id)[:8], 16) / 0xFFFFFFFF * math.tau
        places = max(0, min(4, int(param.decimals)))
        # 把每个参数的三种场景常量一次性算好：热循环里不再重复取属性、min/max、round。
        if param.upper_limit is not None:
            over_value = param.upper_limit + span * 0.08
            boundary = param.upper_limit
        elif param.lower_limit is not None:
            over_value = param.lower_limit - span * 0.08
            boundary = param.lower_limit
        else:
            over_value = param.range_min + span * 0.95
            boundary = param.range_min + span * 0.5
        delta = span * 0.025
        return (
            param.param_id,
            param.range_min,
            span,
            phase,
            places,
            round(over_value, places),
            round(boundary + delta, places),
            round(boundary - delta, places),
        )

    def _tail_from_values(self, values: dict[str, float]) -> bytes:
        """按旧实现的字节顺序生成单帧订阅值尾部，保证 checksum 向后兼容。"""

        prefixes = self._digest_prefixes
        return b"".join(
            prefixes[pid] + str(values[pid]).encode("utf-8") + b";"
            for pid in self.subscribed_ids
        )

    def _prepare_scenario_plans(self) -> None:
        scenario = self._scenario
        if scenario == "jitter":
            even = {plan[0]: plan[6] for plan in self._active_plans}
            odd = {plan[0]: plan[7] for plan in self._active_plans}
            self._static_values = (even, odd)
            self._static_tails = (self._tail_from_values(even), self._tail_from_values(odd))
        elif scenario == "overlimit":
            values = {plan[0]: plan[5] for plan in self._active_plans}
            self._static_values = (values,)
            self._static_tails = (self._tail_from_values(values),)
        else:
            # normal 场景保留逐帧正弦相位；固定常量在初始化时提取。
            self._normal_plans = [
                (plan[0], plan[1], plan[2], plan[3], plan[4])
                for plan in self._active_plans
            ]

    def _normal_values(self, index: int) -> dict[str, float]:
        seconds = index / self.config.fps
        values: dict[str, float] = {}
        sine = math.sin
        for pid, range_min, span, phase, places in self._normal_plans:
            # 与旧实现完全一致的表达式顺序，避免浮点末位/checksum 漂移。
            value = range_min + span * (0.45 + 0.12 * sine(phase + seconds * 1.7))
            values[pid] = round(value, places)
        return values

    def _tail_for(self, index: int, values: dict[str, float]) -> bytes:
        scenario = self._scenario
        if scenario == "jitter":
            return self._static_tails[index & 1]
        if scenario == "overlimit":
            return self._static_tails[0]
        prefixes = self._digest_prefixes
        return b"".join(
            prefixes[pid] + str(values[pid]).encode("utf-8") + b";"
            for pid in self.subscribed_ids
        )

    def frame_at(self, index: int) -> TelemetryFrame:
        if index < 0 or index >= self.frame_count:
            raise IndexError("遥测帧序号越界")
        scenario = self._scenario
        if scenario == "jitter":
            values = dict(self._static_values[index & 1])
        elif scenario == "overlimit":
            values = dict(self._static_values[0])
        else:
            values = self._normal_values(index)
        return TelemetryFrame(
            index=index,
            timestamp_ms=round(index * 1000.0 / self.config.fps, 3),
            values=values,
        )

    def iter_frames(self, *, realtime: bool | None = None) -> Iterator[TelemetryFrame]:
        use_realtime = self.config.realtime if realtime is None else realtime
        interval = 1.0 / self.config.fps
        origin = time.perf_counter()
        for index in range(self.frame_count):
            if use_realtime:
                target = origin + index * interval
                delay = target - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
            yield self.frame_at(index)

    def scan(
        self,
        *,
        realtime: bool | None = None,
        on_frame: Callable[[TelemetryFrame], None] | None = None,
    ) -> InjectionResult:
        """消费帧流并返回脱敏摘要；可选回调用于告警防抖状态机。"""

        use_realtime = self.config.realtime if realtime is None else realtime
        digest = hashlib.sha256()
        started = time.perf_counter()
        frame_count = self.frame_count
        fps = self.config.fps
        scenario = self._scenario
        static_scenario = scenario in ("jitter", "overlimit")
        first_ts: float | None = None
        last_ts: float | None = None
        pipe = b"|"
        update = digest.update

        if use_realtime:
            interval = 1.0 / fps
            origin = started
            for index in range(frame_count):
                delay = origin + index * interval - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                now = time.perf_counter()
                if first_ts is None:
                    first_ts = now
                last_ts = now
                if static_scenario:
                    if on_frame is not None:
                        values = dict(self._static_values[index & 1] if scenario == "jitter" else self._static_values[0])
                        on_frame(TelemetryFrame(index, round(index * 1000.0 / fps, 3), values))
                    update(str(index).encode("ascii"))
                    update(pipe)
                    update(self._static_tails[index & 1] if scenario == "jitter" else self._static_tails[0])
                else:
                    values = self._normal_values(index)
                    if on_frame is not None:
                        on_frame(TelemetryFrame(index, round(index * 1000.0 / fps, 3), values))
                    update(str(index).encode("ascii"))
                    update(pipe)
                    update(self._tail_for(index, values))
        elif static_scenario and on_frame is None:
            # 快速路径：固定场景不必逐帧构造 TelemetryFrame/dict；只更新 checksum。
            if scenario == "jitter":
                even_tail, odd_tail = self._static_tails
                for index in range(frame_count):
                    update(str(index).encode("ascii"))
                    update(pipe)
                    update(even_tail if not index & 1 else odd_tail)
            else:
                tail = self._static_tails[0]
                for index in range(frame_count):
                    update(str(index).encode("ascii"))
                    update(pipe)
                    update(tail)
        else:
            for index in range(frame_count):
                if static_scenario:
                    values = dict(self._static_values[index & 1] if scenario == "jitter" else self._static_values[0])
                    tail = self._static_tails[index & 1] if scenario == "jitter" else self._static_tails[0]
                else:
                    values = self._normal_values(index)
                    tail = self._tail_for(index, values)
                if on_frame is not None:
                    on_frame(TelemetryFrame(index, round(index * 1000.0 / fps, 3), values))
                update(str(index).encode("ascii"))
                update(pipe)
                update(tail)

        frames = frame_count
        elapsed = time.perf_counter() - started
        if use_realtime and first_ts is not None and last_ts is not None and last_ts > first_ts:
            effective = (frames - 1) / (last_ts - first_ts)
        else:
            effective = frames / self.config.duration_seconds if self.config.duration_seconds > 0 else float(self.config.fps)
        return InjectionResult(
            frames=frames,
            target_fps=self.config.fps,
            effective_fps=float(effective),
            duration_seconds=self.config.duration_seconds,
            parameters=len(self.params),
            subscribed_parameters=len(self.subscribed_ids),
            scenario=self.config.scenario,
            seed=self.config.seed,
            checksum=digest.hexdigest(),
            wall_elapsed_ms=elapsed * 1000.0,
            realtime=use_realtime,
        )

    def run(self, *, realtime: bool | None = None) -> InjectionResult:
        return self.scan(realtime=realtime)
