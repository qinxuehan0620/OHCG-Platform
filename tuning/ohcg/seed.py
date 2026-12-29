"""演示工程种子：围绕 SRS 第 5 章的三张服务卡片构造可复现的基准工程。

三张卡片分别对应：
1. 母线电源监测（数值面板、温度、姿态与分级告警条）；
2. 电源电流趋势（时序曲线与阈值参考）；
3. 链路与工作状态（小卡片三状态组件）。

初始配置中刻意保留了高刷新率曲线、持续动画、过长历史缓冲与零防抖等
可调优点，使基准运行无法通过 A-03，而采纳建议后可通过。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .constants import DEFAULT_CARD_FPS
from .models import (
    AlarmRule,
    CardSpec,
    ComponentInstance,
    ParamBinding,
    Project,
    RefreshPolicy,
    TelemetryParam,
    StateEvent,
)

_TZ = timezone(timedelta(hours=8))


def _at() -> str:
    return datetime.now(_TZ).isoformat(timespec="seconds")


def demo_protocol() -> list[TelemetryParam]:
    return [
        TelemetryParam("BUS_VOLTAGE", "母线电压", "V", 0, 32, "电源", 1, None, 28.0),
        TelemetryParam("BAT_TEMP", "电池温度", "℃", -20, 60, "热控", 1, None, 45.0),
        TelemetryParam("ATT_PITCH", "俯仰角", "°", -90, 90, "姿态", 1),
        TelemetryParam("BUS_CURRENT", "母线电流", "A", 0, 20, "电源", 2, None, 15.0),
        TelemetryParam("CHARGER_CURRENT", "充电电流", "A", 0, 10, "电源", 2),
        TelemetryParam("LINK_SNR", "链路信噪比", "dB", 0, 30, "测控链路", 1, 8.0, None),
        TelemetryParam("STORAGE_USED", "存储占用", "%", 0, 100, "星务存储", 0, None, 85.0),
        TelemetryParam("WORK_MODE", "工作模式", "模式", 0, 5, "星务", 0),
        TelemetryParam("ATT_ROLL", "横滚角", "°", -180, 180, "姿态", 1),
    ]


def _binding(param: TelemetryParam) -> ParamBinding:
    return ParamBinding.from_param(param)


def _alarm(condition: str, lower: float | None, upper: float | None, level: str, debounce: int) -> AlarmRule:
    return AlarmRule(
        condition=condition,
        lower=lower,
        upper=upper,
        level=level,
        debounce_samples=debounce,
    )


def build_demo_project() -> Project:
    """返回三卡演示工程；初始状态为草稿。"""

    protocol = {p.param_id: p for p in demo_protocol()}
    now = _at()

    power = CardSpec(
        id="power-monitor",
        name="母线电源监测",
        size="medium",
        version="1.0.0",
        state="draft",
        components=[
            ComponentInstance(
                id="comp-voltage",
                type="telemetry_value",
                name="母线电压",
                x=4,
                y=4,
                w=44,
                h=42,
                z_index=0,
                props={"title": "母线电压", "animated": False, "gradient": False},
                binding=_binding(protocol["BUS_VOLTAGE"]),
                alarm=_alarm("above", 0.0, 28.0, "critical", 0),
                refresh=RefreshPolicy(fps=10, tier="high"),
            ),
            ComponentInstance(
                id="comp-temp",
                type="telemetry_value",
                name="电池温度",
                x=52,
                y=4,
                w=44,
                h=42,
                z_index=1,
                props={"title": "电池温度", "animated": False, "gradient": False},
                binding=_binding(protocol["BAT_TEMP"]),
                alarm=_alarm("above", -20.0, 45.0, "warning", 0),
                refresh=RefreshPolicy(fps=5, tier="normal"),
            ),
            ComponentInstance(
                id="comp-attitude",
                type="attitude_indicator",
                name="姿态指示",
                x=4,
                y=50,
                w=44,
                h=42,
                z_index=2,
                props={"title": "姿态指示", "animated": True, "gradient": False},
                binding=_binding(protocol["ATT_PITCH"]),
                alarm=None,
                refresh=RefreshPolicy(fps=5, tier="normal"),
            ),
            ComponentInstance(
                id="comp-alarm-bar",
                type="threshold_gauge",
                name="温度分级告警",
                x=52,
                y=50,
                w=44,
                h=42,
                z_index=3,
                props={"title": "温度分级告警", "animated": False, "gradient": True},
                binding=_binding(protocol["BAT_TEMP"]),
                alarm=_alarm("above", -20.0, 45.0, "warning", 0),
                refresh=RefreshPolicy(fps=5, tier="normal"),
            ),
        ],
    )
    current = CardSpec(
        id="current-trend",
        name="电源电流趋势",
        size="medium",
        version="1.0.0",
        state="draft",
        components=[
            ComponentInstance(
                id="comp-current-chart",
                type="timeline_chart",
                name="电源电流曲线",
                x=4,
                y=4,
                w=92,
                h=54,
                z_index=0,
                props={
                    "title": "电源电流趋势",
                    "history_points": 720,
                    "downsample": False,
                    "gradient": False,
                    "animated": True,
                },
                binding=_binding(protocol["BUS_CURRENT"]),
                alarm=_alarm("above", 0.0, 15.0, "critical", 0),
                refresh=RefreshPolicy(fps=10, tier="high"),
            ),
            ComponentInstance(
                id="comp-current-gauge",
                type="threshold_gauge",
                name="电流告警参考",
                x=4,
                y=62,
                w=92,
                h=32,
                z_index=1,
                props={"title": "电流阈值参考", "animated": False, "gradient": False},
                binding=_binding(protocol["BUS_CURRENT"]),
                alarm=_alarm("above", 0.0, 15.0, "warning", 0),
                refresh=RefreshPolicy(fps=5, tier="normal"),
            ),
        ],
    )
    status = CardSpec(
        id="link-status",
        name="链路与工作状态",
        size="small",
        version="1.0.0",
        state="draft",
        components=[
            ComponentInstance(
                id="comp-link",
                type="link_status",
                name="测控链路",
                x=4,
                y=4,
                w=29,
                h=88,
                z_index=0,
                props={"title": "测控链路", "animated": False, "gradient": False},
                binding=_binding(protocol["LINK_SNR"]),
                alarm=_alarm("below", 8.0, 30.0, "warning", 2),
                refresh=RefreshPolicy(fps=DEFAULT_CARD_FPS, tier="low"),
            ),
            ComponentInstance(
                id="comp-storage",
                type="storage_status",
                name="星上存储",
                x=35,
                y=4,
                w=30,
                h=88,
                z_index=1,
                props={"title": "星上存储", "animated": False, "gradient": False},
                binding=_binding(protocol["STORAGE_USED"]),
                alarm=_alarm("above", 0.0, 85.0, "warning", 2),
                refresh=RefreshPolicy(fps=DEFAULT_CARD_FPS, tier="low"),
            ),
            ComponentInstance(
                id="comp-mode",
                type="mode_status",
                name="工作模式",
                x=66,
                y=4,
                w=30,
                h=88,
                z_index=2,
                props={"title": "工作模式", "animated": False, "gradient": False},
                binding=_binding(protocol["WORK_MODE"]),
                alarm=None,
                refresh=RefreshPolicy(fps=DEFAULT_CARD_FPS, tier="low"),
            ),
        ],
    )

    return Project(
        id="ohcg-demo",
        name="航天地面终端演示工程",
        description="SRS 第 5 章三卡原型的可运行种子：母线电源、电流趋势与链路状态。",
        protocol=list(protocol.values()),
        cards=[power, current, status],
        created_at=now,
        updated_at=now,
    )


def initial_draft_event(card: CardSpec) -> StateEvent:
    return StateEvent(
        action="创建草稿",
        from_state="draft",
        to_state="draft",
        version=card.version,
        at=_at(),
        detail="演示种子载入",
    )
