"""分析模型中的实体类与可序列化的卡片描述（CardSpec）。

对应 SRS 图 3-3：卡片描述、遥测参数、组件模板、告警规则、刷新策略与状态记录。
控制器分别位于 ``assembly.py``、``generator.py``、``tuning.py``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .constants import (
    COMPONENT_TYPES,
    DEFAULT_CARD_FPS,
    SDK_VERSION,
    STATES,
)
from .utils import (
    as_float,
    as_int,
    as_optional_float,
    is_valid_id,
    parse_semver,
    sha256_json,
)


@dataclass
class TelemetryParam:
    """遥测参数（分析类图中的「遥测参数」实体）。

    参数字典由遥测协议表解析得到。本参考实现内置一份覆盖电源、姿态、
    链路与存储的演示协议；也可通过 JSON 扩展。
    """

    param_id: str
    name: str
    unit: str = ""
    range_min: float = 0.0
    range_max: float = 100.0
    group: str = "通用"
    decimals: int = 1
    lower_limit: float | None = None
    upper_limit: float | None = None

    def __post_init__(self) -> None:
        self.param_id = str(self.param_id)
        self.name = str(self.name)
        self.unit = str(self.unit)
        self.group = str(self.group)
        self.range_min = float(self.range_min)
        self.range_max = float(self.range_max)
        self.decimals = as_int(self.decimals, "decimals")
        if self.lower_limit is not None:
            self.lower_limit = float(self.lower_limit)
        if self.upper_limit is not None:
            self.upper_limit = float(self.upper_limit)

    def span(self) -> float:
        return self.range_max - self.range_min

    def is_out_of_limit(self, value: float) -> bool:
        """分析类图方法：越限判定。"""

        if self.lower_limit is not None and value < self.lower_limit:
            return True
        if self.upper_limit is not None and value > self.upper_limit:
            return True
        return False

    def format_value(self, value: float | None) -> str:
        """分析类图方法：格式化。缺失值用双横线表示，避免误读为 0。"""

        if value is None:
            return "--"
        places = max(0, min(4, self.decimals))
        return f"{value:.{places}f}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "param_id": self.param_id,
            "name": self.name,
            "unit": self.unit,
            "range_min": self.range_min,
            "range_max": self.range_max,
            "group": self.group,
            "decimals": self.decimals,
            "lower_limit": self.lower_limit,
            "upper_limit": self.upper_limit,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TelemetryParam":
        return cls(
            param_id=str(data.get("param_id", "")).strip(),
            name=str(data.get("name", "")).strip(),
            unit=str(data.get("unit", "")).strip(),
            range_min=as_float(data.get("range_min", 0), "range_min"),
            range_max=as_float(data.get("range_max", 100), "range_max"),
            group=str(data.get("group", "通用")).strip() or "通用",
            decimals=as_int(data.get("decimals", 1), "decimals"),
            lower_limit=as_optional_float(data.get("lower_limit"), "lower_limit"),
            upper_limit=as_optional_float(data.get("upper_limit"), "upper_limit"),
        )


@dataclass
class ParamBinding:
    """组件对遥测参数的绑定，允许覆盖字典中的单位、量程与小数位。"""

    param_id: str
    unit: str = ""
    range_min: float = 0.0
    range_max: float = 100.0
    decimals: int = 1

    @classmethod
    def from_param(cls, param: TelemetryParam) -> "ParamBinding":
        return cls(
            param_id=param.param_id,
            unit=param.unit,
            range_min=param.range_min,
            range_max=param.range_max,
            decimals=param.decimals,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "param_id": self.param_id,
            "unit": self.unit,
            "range_min": self.range_min,
            "range_max": self.range_max,
            "decimals": self.decimals,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ParamBinding":
        return cls(
            param_id=str(data.get("param_id", "")).strip(),
            unit=str(data.get("unit", "")),
            range_min=as_float(data.get("range_min", 0), "binding.range_min"),
            range_max=as_float(data.get("range_max", 100), "binding.range_max"),
            decimals=as_int(data.get("decimals", 1), "binding.decimals"),
        )


@dataclass
class AlarmRule:
    """分级告警规则，含上下限、触发条件、等级与防抖样本数。"""

    condition: str = "above"
    lower: float | None = None
    upper: float | None = None
    level: str = "warning"
    debounce_samples: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "condition": self.condition,
            "lower": self.lower,
            "upper": self.upper,
            "level": self.level,
            "debounce_samples": self.debounce_samples,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AlarmRule":
        return cls(
            condition=str(data.get("condition", "above")),
            lower=as_optional_float(data.get("lower"), "alarm.lower"),
            upper=as_optional_float(data.get("upper"), "alarm.upper"),
            level=str(data.get("level", "warning")),
            debounce_samples=as_int(data.get("debounce_samples", 0), "alarm.debounce_samples"),
        )


@dataclass
class RefreshPolicy:
    """组件级刷新策略：1–10 fps，按高/普通/低优先级配置。"""

    fps: int = DEFAULT_CARD_FPS
    tier: str = "normal"

    def __post_init__(self) -> None:
        self.fps = as_int(self.fps, "refresh.fps")
        self.tier = str(self.tier)

    def to_dict(self) -> dict[str, Any]:
        return {"fps": self.fps, "tier": self.tier}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RefreshPolicy":
        return cls(
            fps=as_int(data.get("fps", DEFAULT_CARD_FPS), "refresh.fps"),
            tier=str(data.get("tier", "normal")),
        )


@dataclass
class ComponentInstance:
    """组件实例：引用组件类型/模板，携带相对布局、绑定、告警与刷新策略。"""

    id: str
    type: str
    name: str
    x: float
    y: float
    w: float
    h: float
    z_index: int = 0
    props: dict[str, Any] = field(default_factory=dict)
    binding: ParamBinding | None = None
    alarm: AlarmRule | None = None
    refresh: RefreshPolicy = field(default_factory=RefreshPolicy)

    def __post_init__(self) -> None:
        self.id = str(self.id)
        self.type = str(self.type)
        self.name = str(self.name)
        self.x = float(self.x)
        self.y = float(self.y)
        self.w = float(self.w)
        self.h = float(self.h)
        self.z_index = as_int(self.z_index, "z_index")

    @property
    def template_ref(self) -> str:
        """分析类图中的「引用一个组件模板」关系。"""

        return f"{self.type}@{self.props.get('_template_version', '1.0.0')}"

    def rect(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.x + self.w, self.y + self.h)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "name": self.name,
            "x": round(self.x, 3),
            "y": round(self.y, 3),
            "w": round(self.w, 3),
            "h": round(self.h, 3),
            "z_index": self.z_index,
            "props": dict(self.props),
            "binding": self.binding.to_dict() if self.binding else None,
            "alarm": self.alarm.to_dict() if self.alarm else None,
            "refresh": self.refresh.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ComponentInstance":
        component_type = str(data.get("type", ""))
        defaults = dict(COMPONENT_TYPES.get(component_type).default_props) if component_type in COMPONENT_TYPES else {}
        props = {**defaults, **(data.get("props") or {})}
        binding_raw = data.get("binding")
        alarm_raw = data.get("alarm")
        return cls(
            id=str(data.get("id", "")),
            type=component_type,
            name=str(data.get("name", "")).strip(),
            x=as_float(data.get("x", 0), "x"),
            y=as_float(data.get("y", 0), "y"),
            w=as_float(data.get("w", 10), "w"),
            h=as_float(data.get("h", 10), "h"),
            z_index=as_int(data.get("z_index", 0), "z_index"),
            props=props,
            binding=ParamBinding.from_dict(binding_raw) if binding_raw else None,
            alarm=AlarmRule.from_dict(alarm_raw) if alarm_raw else None,
            refresh=RefreshPolicy.from_dict(data.get("refresh") or {}),
        )


@dataclass
class StateEvent:
    """一次状态迁移或版本事件；用于验证「每个状态转换均绑定描述版本号」。"""

    action: str
    from_state: str
    to_state: str
    version: str
    at: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "from": self.from_state,
            "to": self.to_state,
            "version": self.version,
            "at": self.at,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StateEvent":
        return cls(
            action=str(data.get("action", "")),
            from_state=str(data.get("from", "")),
            to_state=str(data.get("to", "")),
            version=str(data.get("version", "")),
            at=str(data.get("at", "")),
            detail=str(data.get("detail", "")),
        )


@dataclass
class CardSpec:
    """卡片描述：生成与调优的唯一输入（SRS 术语表）。"""

    id: str
    name: str
    size: str
    version: str = "1.0.0"
    state: str = "draft"
    components: list[ComponentInstance] = field(default_factory=list)
    history: list[StateEvent] = field(default_factory=list)

    def __post_init__(self) -> None:
        parse_semver(self.version)
        if self.state not in STATES:
            raise ValueError(f"非法状态：{self.state!r}")

    def component(self, component_id: str) -> ComponentInstance | None:
        return next((c for c in self.components if c.id == component_id), None)

    def next_z_index(self) -> int:
        return max((c.z_index for c in self.components), default=-1) + 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "size": self.size,
            "version": self.version,
            "state": self.state,
            "components": [c.to_dict() for c in self.components],
            "history": [e.to_dict() for e in self.history],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CardSpec":
        return cls(
            id=str(data.get("id", "")),
            name=str(data.get("name", "")).strip(),
            size=str(data.get("size", "medium")),
            version=str(data.get("version", "1.0.0")),
            state=str(data.get("state", "draft")),
            components=[ComponentInstance.from_dict(c) for c in data.get("components", [])],
            history=[StateEvent.from_dict(e) for e in data.get("history", [])],
        )

    def clone(self) -> "CardSpec":
        return CardSpec.from_dict(self.to_dict())

    def content_digest(self) -> str:
        """仅对描述内容求哈希，不含历史与可变状态。"""

        payload = {
            "id": self.id,
            "name": self.name,
            "size": self.size,
            "version": self.version,
            "components": [c.to_dict() for c in self.components],
        }
        return sha256_json(payload)


@dataclass
class Project:
    """工程聚合根，包含一份遥测协议和多张卡片，数量约束由 constants 定义。"""

    id: str
    name: str
    description: str
    protocol: list[TelemetryParam]
    cards: list[CardSpec]
    created_at: str
    updated_at: str

    def card(self, card_id: str) -> CardSpec | None:
        return next((c for c in self.cards if c.id == card_id), None)

    def param(self, param_id: str) -> TelemetryParam | None:
        return next((p for p in self.protocol if p.param_id == param_id), None)

    def component_count(self) -> int:
        return sum(len(c.components) for c in self.cards)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "protocol": [p.to_dict() for p in self.protocol],
            "cards": [c.to_dict() for c in self.cards],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "sdk_version": SDK_VERSION,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Project":
        return cls(
            id=str(data.get("id", "")),
            name=str(data.get("name", "")).strip(),
            description=str(data.get("description", "")).strip(),
            protocol=[TelemetryParam.from_dict(p) for p in data.get("protocol", [])],
            cards=[CardSpec.from_dict(c) for c in data.get("cards", [])],
            created_at=str(data.get("created_at", "")),
            updated_at=str(data.get("updated_at", "")),
        )

    def clone(self) -> "Project":
        return Project.from_dict(self.to_dict())


def validate_identifier(value: str, label: str = "标识") -> None:
    if not is_valid_id(value):
        raise ValueError(f"{label} 需为 2–40 位小写字母、数字、连字符或下划线，且以字母开头：{value!r}")
