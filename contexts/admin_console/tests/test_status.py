"""资料状态机单测。"""

from __future__ import annotations

import pytest

from contexts.admin_console.domain.constants import (
    STATUS_CHUNKED,
    STATUS_EMBEDDING,
    STATUS_PENDING_REVIEW,
    STATUS_PUBLISHED,
    STATUS_REJECTED,
)
from contexts.admin_console.domain.status import can_transition, ensure_transition
from shared.common.exception.base import ConflictException


def test_normal_flow_transitions_are_allowed():
    assert can_transition(STATUS_CHUNKED, STATUS_PENDING_REVIEW)
    assert can_transition(STATUS_PENDING_REVIEW, STATUS_EMBEDDING)
    assert can_transition(STATUS_EMBEDDING, STATUS_PUBLISHED)


def test_rejected_can_be_submitted_again():
    assert can_transition(STATUS_REJECTED, STATUS_PENDING_REVIEW)


def test_illegal_transition_raises_conflict():
    with pytest.raises(ConflictException):
        ensure_transition(STATUS_PUBLISHED, STATUS_PENDING_REVIEW)


def test_ensure_transition_is_silent_for_allowed_move():
    ensure_transition(STATUS_CHUNKED, STATUS_PENDING_REVIEW)
