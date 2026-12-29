"""卡片描述对象的状态机（SRS 图 3-4）。

状态迁移与版本号绑定。调优回写由 TuningController 在通过校验后调用
``transition(..., "tuned")``；失败时恢复到上一快照并记录回滚事件。
"""

from __future__ import annotations

from collections import deque

from .errors import ConflictError
from .models import CardSpec, StateEvent
from .utils import now_iso

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"validated", "validation_failed"},
    "validation_failed": {"draft"},
    "validated": {"generated"},
    "generated": {"tuned"},
    "tuned": {"generated", "archived"},
    "archived": set(),
}


def can_transition(from_state: str, to_state: str) -> bool:
    return to_state in ALLOWED_TRANSITIONS.get(from_state, set())


def transition(
    card: CardSpec,
    to_state: str,
    action: str,
    *,
    detail: str = "",
    at: str | None = None,
) -> StateEvent:
    """执行一次合法状态迁移并记录事件；非法迁移抛 ConflictError。"""

    from_state = card.state
    if not can_transition(from_state, to_state):
        raise ConflictError(
            f"状态「{from_state}」不能通过「{action}」迁移到「{to_state}」",
            code="INVALID_STATE_TRANSITION",
            details={"from": from_state, "to": to_state, "action": action},
        )
    event = StateEvent(
        action=action,
        from_state=from_state,
        to_state=to_state,
        version=card.version,
        at=at or now_iso(),
        detail=detail,
    )
    card.state = to_state
    card.history.append(event)
    return event


def submit_validation(card: CardSpec, *, valid: bool, error_count: int = 0) -> StateEvent:
    """草稿提交校验：通过进入已校验，否则进入校验失败。"""

    if valid:
        return transition(card, "validated", "提交校验", detail=f"校验通过，错误 {error_count} 项")
    return transition(card, "validation_failed", "提交校验", detail=f"校验未通过，错误 {error_count} 项")


def revise_failed(card: CardSpec) -> StateEvent:
    """校验失败后修正：回到草稿。"""

    return transition(card, "draft", "修正后重新提交", detail="校验失败版本已修订，回到草稿")


def mark_generated(card: CardSpec, *, detail: str = "") -> StateEvent:
    return transition(card, "generated", "生成工程", detail=detail or "模板渲染与打包完成")


def mark_writeback(card: CardSpec, *, detail: str = "") -> StateEvent:
    return transition(card, "tuned", "参数回写", detail=detail or "调优参数已回写并复测")


def continue_tuning(card: CardSpec) -> StateEvent:
    """已调优对象继续调优：回到已生成状态（图 3-4 的回边）。"""

    return transition(card, "generated", "继续调优", detail="开始新一轮调优")


def archive(card: CardSpec) -> StateEvent:
    return transition(card, "archived", "归档", detail="描述定稿并归档")


def history_for_display(card: CardSpec, limit: int = 20) -> list[dict[str, str]]:
    """最近的状态迁移，按时间正序返回。"""

    return [event.to_dict() for event in deque(card.history, maxlen=limit)]
