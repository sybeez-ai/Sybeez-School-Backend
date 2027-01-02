"""Teachers cannot start in-app chats with parents; parent messaging is WhatsApp only."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from src.core.exceptions import ForbiddenError
from src.modules.communication.service import CommunicationService
from src.shared.enums import UserRole


class _ScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value

    def scalars(self):
        return self

    def all(self):
        return self._value if isinstance(self._value, list) else []


@pytest.mark.asyncio
async def test_teacher_cannot_message_parent_in_app():
    school_id = uuid4()
    teacher_uid = uuid4()
    parent_uid = uuid4()
    teacher = SimpleNamespace(id=uuid4(), user_id=teacher_uid)
    parent = SimpleNamespace(id=uuid4(), user_id=parent_uid)

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_ScalarResult(teacher), _ScalarResult(parent)])

    svc = CommunicationService(db)
    with patch("src.modules.communication.service.teacher_class_ids", new=AsyncMock(return_value={uuid4()})):
        with pytest.raises(ForbiddenError) as exc:
            await svc._assert_can_message(
                school_id, teacher_uid, UserRole.TEACHER.value, parent_uid, None
            )
    assert exc.value.code == "parent_chat_on_hold"


@pytest.mark.asyncio
async def test_teacher_contacts_exclude_parents():
    school_id = uuid4()
    teacher_uid = uuid4()
    student_uid = uuid4()
    class_id = uuid4()
    student_id = uuid4()
    teacher = SimpleNamespace(id=uuid4(), user_id=teacher_uid)
    enr = SimpleNamespace(student_id=student_id, class_id=class_id)
    student = SimpleNamespace(id=student_id, user_id=student_uid)
    classroom = SimpleNamespace(id=class_id, name="Grade 8-A")

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[_ScalarResult(teacher), _ScalarResult([enr])])
    db.get = AsyncMock(side_effect=[student, classroom])

    svc = CommunicationService(db)
    svc._user_name = AsyncMock(return_value="Arjun Student")
    with patch("src.modules.communication.service.teacher_class_ids", new=AsyncMock(return_value={class_id})):
        contacts = await svc.list_message_contacts(school_id, teacher_uid, UserRole.TEACHER.value)

    assert len(contacts) == 1
    assert contacts[0].role == "STUDENT"
    assert contacts[0].user_id == student_uid
