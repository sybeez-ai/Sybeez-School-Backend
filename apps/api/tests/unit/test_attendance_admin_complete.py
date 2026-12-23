"""School-admin attendance: leave status, daily trend, marker roles, audit and exam/online-test split."""

from datetime import date
from uuid import uuid4

from fastapi.testclient import TestClient

from src.main import app
from src.modules.attendance.schemas import (
    AttendanceMarkItem,
    AttendanceMarkRequest,
    ClassDayStatusOut,
    RosterStudentOut,
    StudentRateOut,
)
from src.modules.attendance.service import (
    AttendanceService,
    _present_like,
    count_statuses,
    pick_marker_role,
    summarize_daily,
)
from src.modules.parent_messages.daily_summary import PHRASES as DAILY_TEXT
from src.shared.enums import AttendanceStatus

client = TestClient(app)


def test_leave_is_a_markable_status_that_does_not_lower_the_rate():
    assert AttendanceStatus.LEAVE.value == "LEAVE"
    item = AttendanceMarkItem(student_id=uuid4(), status="LEAVE", reason="Family wedding")
    assert item.status == AttendanceStatus.LEAVE
    assert _present_like("LEAVE")
    assert not _present_like("ABSENT")


def test_count_statuses_counts_each_status_and_skips_unmarked():
    counts = count_statuses(["PRESENT", "ABSENT", "LATE", "LEAVE", "EXCUSED", "HALF_DAY", None, "PRESENT"])
    assert counts["present"] == 2
    assert counts["absent"] == 1
    assert counts["late"] == 1
    assert counts["leave"] == 1
    assert counts["excused"] == 1
    assert counts["half_day"] == 1
    assert counts["total"] == 7
    assert counts["rate_percent"] == round(6 / 7 * 100, 1)
    assert count_statuses([])["rate_percent"] is None


def test_roster_summary_includes_leave():
    summary = AttendanceService(db=None)._count_statuses(["PRESENT", "LEAVE", "ABSENT", None])
    assert summary.leave == 1
    assert summary.unmarked == 1
    assert summary.rate_percent == round(2 / 3 * 100, 1)


def test_summarize_daily_groups_by_day_oldest_first():
    d1, d2 = date(2026, 11, 2), date(2026, 11, 3)
    out = summarize_daily([(d2, "ABSENT"), (d1, "PRESENT"), (d2, "PRESENT"), (d1, "LEAVE")])
    assert [r.attended_on for r in out] == [d1, d2]
    assert out[0].present == 1 and out[0].leave == 1 and out[0].rate_percent == 100.0
    assert out[1].absent == 1 and out[1].total == 2 and out[1].rate_percent == 50.0


def test_marker_role_prefers_admin_then_teacher():
    assert pick_marker_role(["TEACHER", "SCHOOL_ADMIN"]) == "SCHOOL_ADMIN"
    assert pick_marker_role(["TEACHER"]) == "TEACHER"
    assert pick_marker_role([]) is None
    assert pick_marker_role(["PARENT"]) == "PARENT"


def test_mark_request_accepts_an_edit_reason_for_past_days():
    body = AttendanceMarkRequest(
        class_id=uuid4(),
        attended_on=date(2026, 11, 2),
        marks=[{"student_id": str(uuid4()), "status": "PRESENT"}],
        edit_reason="Register corrected after the bus was late",
    )
    assert body.edit_reason.startswith("Register corrected")


def test_new_fields_default_safely():
    row = RosterStudentOut(student_id=uuid4(), full_name="A")
    assert row.marked_by_role is None and row.last_modified_at is None
    rate = StudentRateOut(
        student_id=uuid4(), student_name="A", class_name=None, present=1, absent=0, late=0,
        excused=0, half_day=0, total=1, rate_percent=100.0,
    )
    assert rate.leave == 0
    status = ClassDayStatusOut(class_id=uuid4(), class_name="5-A", attended_on=date(2026, 11, 2), enrolled=3, marked=0)
    assert status.rate_percent is None


def test_parent_daily_summary_knows_leave():
    assert "LEAVE" in DAILY_TEXT
    assert DAILY_TEXT["LEAVE"]["en"]


def test_new_attendance_routes_exist_and_need_auth():
    paths = client.get("/openapi.json").json()["paths"]
    for p in ("/api/v1/attendance/reports/daily", "/api/v1/attendance/classes/status", "/api/v1/attendance/audit"):
        assert p in paths, f"missing {p}"
    assert client.get("/api/v1/attendance/reports/daily?date_from=2026-11-01&date_to=2026-11-30").status_code == 401
    assert client.get("/api/v1/attendance/classes/status").status_code == 401
    assert client.get("/api/v1/attendance/audit").status_code == 401


def test_exam_hub_accepts_a_kind_filter():
    params = client.get("/openapi.json").json()["paths"]["/api/v1/exams/hub"]["get"]["parameters"]
    names = {p["name"] for p in params}
    assert {"tab", "kind"} <= names
    assert client.get("/api/v1/exams/hub?kind=online").status_code == 401
