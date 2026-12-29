"""卡片描述状态机（SRS 图 3-4）测试。"""

from __future__ import annotations

import pytest

from ohcg.errors import ConflictError
from ohcg.lifecycle import (
    ALLOWED_TRANSITIONS,
    archive,
    can_transition,
    continue_tuning,
    mark_generated,
    mark_writeback,
    revise_failed,
    submit_validation,
    transition,
)
from ohcg.seed import build_demo_project


def _card():
    return build_demo_project().cards[0]


def test_happy_path_transitions_and_version_binding():
    card = _card()
    assert card.state == "draft"
    ev1 = submit_validation(card, valid=True)
    assert (ev1.from_state, ev1.to_state, ev1.version) == ("draft", "validated", "1.0.0")
    ev2 = mark_generated(card, detail="ok")
    assert (ev2.from_state, ev2.to_state) == ("validated", "generated")
    card.version = "1.1.0"
    ev3 = mark_writeback(card, detail="tune")
    assert (ev3.from_state, ev3.to_state, ev3.version) == ("generated", "tuned", "1.1.0")
    ev4 = continue_tuning(card)
    assert (ev4.from_state, ev4.to_state) == ("tuned", "generated")
    mark_writeback(card, detail="tune again")
    ev6 = archive(card)
    assert card.state == "archived"
    assert (ev6.from_state, ev6.to_state) == ("tuned", "archived")
    assert [e.action for e in card.history] == [
        "提交校验",
        "生成工程",
        "参数回写",
        "继续调优",
        "参数回写",
        "归档",
    ]
    assert all(e.version for e in card.history)


def test_validation_failure_returns_to_draft():
    card = _card()
    event = submit_validation(card, valid=False, error_count=2)
    assert event.to_state == "validation_failed"
    assert "错误 2 项" in event.detail
    revise_failed(card)
    assert card.state == "draft"
    submit_validation(card, valid=True)
    assert card.state == "validated"


def test_illegal_transitions_are_rejected_without_mutation():
    card = _card()
    before = card.to_dict()
    with pytest.raises(ConflictError) as exc:
        mark_generated(card)  # draft 不能直接生成
    assert exc.value.code == "INVALID_STATE_TRANSITION"
    assert card.to_dict() == before
    assert card.state == "draft"

    card.state = "archived"
    for action, target in (
        ("提交校验", "validated"),
        ("生成工程", "generated"),
        ("继续调优", "generated"),
        ("归档", "archived"),
    ):
        with pytest.raises(ConflictError):
            transition(card, target, action)
    assert card.state == "archived"


def test_allowed_transition_matrix_matches_state_diagram():
    assert ALLOWED_TRANSITIONS["draft"] == {"validated", "validation_failed"}
    assert ALLOWED_TRANSITIONS["validation_failed"] == {"draft"}
    assert ALLOWED_TRANSITIONS["validated"] == {"generated"}
    assert ALLOWED_TRANSITIONS["generated"] == {"tuned"}
    assert ALLOWED_TRANSITIONS["tuned"] == {"generated", "archived"}
    assert ALLOWED_TRANSITIONS["archived"] == set()
    assert can_transition("draft", "validated")
    assert not can_transition("validated", "draft")
    assert not can_transition("generated", "archived")


def test_transition_event_records_custom_time_and_detail():
    card = _card()
    event = transition(card, "validated", "提交校验", detail="自定义", at="2026-12-20T12:00:00+08:00")
    assert event.at == "2026-12-20T12:00:00+08:00"
    assert event.detail == "自定义"
    assert card.history[-1] is event
