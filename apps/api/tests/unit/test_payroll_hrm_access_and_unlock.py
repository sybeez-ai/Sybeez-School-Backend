"""Unit tests for payroll unlock state transition and HR/payroll read access rules."""

import pytest

from src.modules.hr.access import HR_ADMIN_ROLES, PAYROLL_READ_ROLES
from src.modules.payroll.calc import approval_transition
from src.shared.enums import UserRole


def test_unlock_transition_requires_locked_and_approver():
    assert (
        approval_transition(
            status="LOCKED",
            action="UNLOCK",
            actor_id="approver-1",
            submitter_id="prep-1",
            actor_can_approve=True,
        )
        == "PAID"
    )

    with pytest.raises(ValueError, match="Only a locked run"):
        approval_transition(
            status="PAID",
            action="UNLOCK",
            actor_id="approver-1",
            submitter_id="prep-1",
            actor_can_approve=True,
        )

    with pytest.raises(ValueError, match="cannot unlock"):
        approval_transition(
            status="LOCKED",
            action="UNLOCK",
            actor_id="prep-1",
            submitter_id="prep-1",
            actor_can_approve=False,
        )


def test_payroll_read_roles_are_distinct_from_hr_write_roles():
    assert UserRole.PAYROLL_ADMIN in PAYROLL_READ_ROLES
    assert UserRole.PAYROLL_APPROVER in PAYROLL_READ_ROLES
    assert UserRole.PAYROLL_ADMIN not in HR_ADMIN_ROLES
    assert UserRole.PAYROLL_APPROVER not in HR_ADMIN_ROLES
