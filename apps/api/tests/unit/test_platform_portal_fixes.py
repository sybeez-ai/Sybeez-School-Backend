"""Unit tests for Platform portal fixes: staff revoke, suspended school login, dashboard metrics."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from src.core.exceptions import ForbiddenError
from src.modules.auth.service import AuthService
from src.modules.platform.staff_service import StaffService
from src.shared.enums import MembershipStatus


@pytest.mark.asyncio
async def test_staff_revoke_disables_user_and_revokes_tokens():
    staff_id = uuid4()
    user_id = uuid4()
    staff = SimpleNamespace(id=staff_id, user_id=user_id, status="ACTIVE")
    user = SimpleNamespace(id=user_id, email="sales@sybeez.ai", is_active=True)
    tok1 = SimpleNamespace(user_id=user_id, revoked=False)

    db = MagicMock()
    res_staff = MagicMock()
    res_staff.scalar_one_or_none.return_value = staff
    res_user = MagicMock()
    res_user.scalar_one.return_value = user
    res_tokens = MagicMock()
    res_tokens.scalars.return_value.all.return_value = [tok1]
    db.execute = AsyncMock(side_effect=[res_staff, res_user, res_tokens])
    db.flush = AsyncMock()

    svc = StaffService(db)
    svc._audit = AsyncMock()
    actor = SimpleNamespace(id=uuid4(), email="platform.admin@sybeez.ai")

    out = await svc.revoke(actor, staff_id)
    assert out.status == "REVOKED"
    assert user.is_active is False
    assert tok1.revoked is True


@pytest.mark.asyncio
async def test_suspended_school_blocks_login_memberships():
    school_id = uuid4()
    user_id = uuid4()
    membership = SimpleNamespace(
        id=uuid4(), user_id=user_id, school_id=school_id, role="school_admin", status=MembershipStatus.ACTIVE.value
    )
    suspended_school = SimpleNamespace(id=school_id, status="SUSPENDED")

    db = MagicMock()
    db.get = AsyncMock(return_value=suspended_school)
    svc = AuthService(db)
    svc.repo = MagicMock()
    svc.repo.list_memberships = AsyncMock(return_value=[membership])

    with pytest.raises(ForbiddenError, match="suspended"):
        await svc._active_memberships(user_id)


@pytest.mark.asyncio
async def test_active_school_allows_login_memberships():
    school_id = uuid4()
    user_id = uuid4()
    membership = SimpleNamespace(
        id=uuid4(), user_id=user_id, school_id=school_id, role="school_admin", status=MembershipStatus.ACTIVE.value
    )
    active_school = SimpleNamespace(id=school_id, status="ACTIVE")

    db = MagicMock()
    db.get = AsyncMock(return_value=active_school)
    svc = AuthService(db)
    svc.repo = MagicMock()
    svc.repo.list_memberships = AsyncMock(return_value=[membership])

    out = await svc._active_memberships(user_id)
    assert len(out) == 1
    assert out[0].school_id == school_id
