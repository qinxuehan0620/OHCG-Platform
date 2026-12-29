"""领域常量：卡片尺寸、航天组件库、告警等级与调优阈值。

所有取值均来自《软件需求规格说明书》或为课程原型明确声明的实现假设。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SCHEMA_VERSION = "1.0.0"
SDK_VERSION = "API 12"
TEMPLATE_LIBRARY_VERSION = "1.0.0"
APP_NAME = "OHCG 调优与验证工作台"

MIN_CARD_FPS = 1
MAX_CARD_FPS = 10
DEFAULT_CARD_FPS = 5
MIN_INJECTION_FPS = 1
MAX_INJECTION_FPS = 30
DEFAULT_INJECTION_FPS = 30
DEFAULT_DURATION_SECONDS = 6.0
DEFAULT_SEED = 20261220
MAX_PROJECT_PARAMETERS = 200  # SRS P-09：单工程参数上限
MAX_PARAMETERS = 256  # 仿真器为 P-04 压力测试预留的扩展参数上限
MIN_PARAMETERS = 1
MAX_CARDS_PER_PROJECT = 10
MAX_COMPONENTS_PER_PROJECT = 12
MAX_COMPONENTS_PER_CARD = 12
MAX_COMPONENTS_P95 = 20  # SRS 表 4-1 的生成耗时度量条件

VERSION_PATTERN = r"^\d+\.\d+\.\d+$"
ID_PATTERN = r"^[a-z][a-z0-9_-]{1,39}$"


@dataclass(frozen=True)
class CardSize:
    """一种相对布局画布尺寸。坐标统一使用 0–100 的百分比。"""

    id: str
    label: str
    width: int
    height: int
    max_components: int
    form_dimension: str
    description: str


CARD_SIZES: dict[str, CardSize] = {
    "small": CardSize(
        id="small",
        label="小卡片 · 2×2",
        width=300,
        height=180,
        max_components=4,
        form_dimension="2*2",
        description="链路、存储、工作模式等状态摘要",
    ),
    "medium": CardSize(
        id="medium",
        label="中卡片 · 4×2",
        width=520,
        height=290,
        max_components=8,
        form_dimension="4*2",
        description="主指标与曲线并排的监视卡片",
    ),
    "large": CardSize(
        id="large",
        label="大卡片 · 4×4",
        width=680,
        height=380,
        max_components=12,
        form_dimension="4*4",
        description="多组件综合态势卡片",
    ),
}


@dataclass(frozen=True)
class ComponentMeta:
    """航天语义组件元数据，也是模板库目录的一部分。"""

    type: str
    label: str
    short: str
    category: str
    description: str
    default_width: float
    default_height: float
    default_props: dict[str, Any] = field(default_factory=dict)


COMPONENT_TYPES: dict[str, ComponentMeta] = {
    "telemetry_value": ComponentMeta(
        type="telemetry_value",
        label="数值面板",
        short="VAL",
        category="measurement",
        description="展示核心遥测参数的大号数值、单位与状态色",
        default_width=44,
        default_height=42,
        default_props={"title": "遥测数值", "animated": False, "gradient": False},
    ),
    "timeline_chart": ComponentMeta(
        type="timeline_chart",
        label="时序曲线",
        short="CURVE",
        category="measurement",
        description="按时间窗口绘制遥测趋势，支持降采样与历史点上限",
        default_width=92,
        default_height=54,
        default_props={
            "title": "趋势曲线",
            "history_points": 360,
            "downsample": False,
            "animated": False,
            "gradient": False,
        },
    ),
    "threshold_gauge": ComponentMeta(
        type="threshold_gauge",
        label="分级告警条",
        short="ALARM",
        category="alarm",
        description="按告警等级映射颜色，展示阈值位置与防抖后的状态",
        default_width=44,
        default_height=42,
        default_props={"title": "分级告警", "animated": False, "gradient": False},
    ),
    "attitude_indicator": ComponentMeta(
        type="attitude_indicator",
        label="姿态指示",
        short="ATT",
        category="spacecraft",
        description="以人工地平仪方式展示俯仰、横滚等姿态量",
        default_width=44,
        default_height=42,
        default_props={"title": "姿态指示", "animated": False, "gradient": False},
    ),
    "power_bus": ComponentMeta(
        type="power_bus",
        label="母线电源",
        short="PWR",
        category="spacecraft",
        description="组合展示母线电压、电流与供电健康状态",
        default_width=44,
        default_height=42,
        default_props={"title": "母线电源", "animated": False, "gradient": False},
    ),
    "link_status": ComponentMeta(
        type="link_status",
        label="链路状态",
        short="LINK",
        category="status",
        description="展示测控链路、信噪比与在线状态",
        default_width=29,
        default_height=88,
        default_props={"title": "链路状态", "animated": False, "gradient": False},
    ),
    "storage_status": ComponentMeta(
        type="storage_status",
        label="存储状态",
        short="SSD",
        category="status",
        description="展示星上存储占用、写入状态与余量",
        default_width=29,
        default_height=88,
        default_props={"title": "存储状态", "animated": False, "gradient": False},
    ),
    "mode_status": ComponentMeta(
        type="mode_status",
        label="工作模式",
        short="MODE",
        category="status",
        description="展示当前工作模式与任务阶段",
        default_width=30,
        default_height=88,
        default_props={"title": "工作模式", "animated": False, "gradient": False},
    ),
}

TIERS: dict[str, str] = {
    "high": "高优先级",
    "normal": "普通",
    "low": "低优先级",
}

ALARM_LEVELS: dict[str, dict[str, str]] = {
    "info": {"label": "提示", "color": "#4cc9f0"},
    "warning": {"label": "警告", "color": "#f5b942"},
    "critical": {"label": "严重", "color": "#ff5d73"},
}

ALARM_CONDITIONS: dict[str, str] = {
    "above": "高于上限",
    "below": "低于下限",
    "outside": "超出上下限",
}

SCENARIOS: dict[str, str] = {
    "normal": "正常遥测",
    "overlimit": "持续越限",
    "jitter": "阈值抖动",
}

STATES: dict[str, str] = {
    "draft": "草稿",
    "validated": "已校验",
    "validation_failed": "校验失败",
    "generated": "已生成",
    "tuned": "已调优",
    "archived": "已归档",
}

# 秦雪涵工作线的调优规则使用的“建议刷新上限”（单位：次/秒）。
# 高优先级普通指标默认 5 fps；高开销的曲线组件上限更低；低优先级状态类指标降到 1 fps。
RECOMMENDED_FPS: dict[str, dict[str, int]] = {
    "telemetry_value": {"high": 10, "normal": 5, "low": 1},
    "timeline_chart": {"high": 3, "normal": 2, "low": 1},
    "threshold_gauge": {"high": 10, "normal": 5, "low": 1},
    "attitude_indicator": {"high": 10, "normal": 5, "low": 1},
    "power_bus": {"high": 10, "normal": 5, "low": 1},
    "link_status": {"high": 4, "normal": 2, "low": 1},
    "storage_status": {"high": 4, "normal": 2, "low": 1},
    "mode_status": {"high": 4, "normal": 2, "low": 1},
}

# 仿真器的公开成本模型参数。它们对应“相对代价”，不是真机实测毫秒数。
COMPONENT_RENDER_COST_MS: dict[str, float] = {
    "telemetry_value": 10.08,
    "timeline_chart": 40.32,
    "threshold_gauge": 12.6,
    "attitude_indicator": 17.64,
    "power_bus": 16.8,
    "link_status": 5.04,
    "storage_status": 5.04,
    "mode_status": 5.04,
}
FRAME_BASE_COST_MS = 2.0
CHART_HISTORY_FREE_POINTS = 60
CHART_HISTORY_COST_PER_POINT_MS = 0.002
GRADIENT_COST_MS = 1.5
ANIMATION_COST_MS = 2.0

# 内存模型（SRS P-07 / A-03）。单位 MB，结果用于仿真验证，不用于宣称真机结论。
MEMORY_BASE_MB = 26.0
MEMORY_PER_COMPONENT_MB = 1.8
MEMORY_PER_HISTORY_POINT_MB = 0.02
ANIMATION_LEAK_MB_PER_SECOND = 0.6
ANIMATION_LEAK_CAP_MB_PER_COMPONENT = 16.0

# 验收容限。
ACCEPT_FPS_MIN = 30.0
ACCEPT_FRAME_TIME_MAX_MS = 16.0
ACCEPT_MEMORY_GROWTH_MAX_PCT = 10.0
