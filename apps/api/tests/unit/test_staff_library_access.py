"""Verify Staff role has library read/write access (no separate Librarian login)."""

from src.modules.access.catalog import ROLE_PERMISSIONS
from src.modules.campus.service import LIBRARY_WRITERS
from src.shared.enums import UserRole


def test_staff_has_library_permissions_and_writer_role():
    perms = ROLE_PERMISSIONS[UserRole.STAFF]
    assert "library.read" in perms
    assert "library.write" in perms
    assert "calendar.read" in perms
    assert UserRole.STAFF in LIBRARY_WRITERS


def test_parent_has_calendar_read_permission():
    assert "calendar.read" in ROLE_PERMISSIONS[UserRole.PARENT]
