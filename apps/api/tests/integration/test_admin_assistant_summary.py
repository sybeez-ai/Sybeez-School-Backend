"""Exact counts for the school-admin AI assistant (no page-length under-counting)."""

from datetime import date
from uuid import uuid4

from src.db.models import AcademicYear, Attendance, ClassRoom, Enrollment, Grade, Student, User

URL = "/api/v1/admin/assistant/summary"


async def _student(db, school_id, status="ACTIVE"):
    user = User(id=uuid4(), email=f"st-{uuid4().hex[:10]}@example.test", full_name="IT Student")
    db.add(user)
    await db.flush()
    student = Student(id=uuid4(), school_id=school_id, user_id=user.id, status=status)
    db.add(student)
    await db.flush()
    return student


async def test_summary_counts_every_student_not_one_page(api, db_session, hr_world):
    school_id = hr_world.admin_a.school_id
    year = AcademicYear(
        id=uuid4(), school_id=school_id, name="2026-27", starts_on=date(2026, 6, 1), ends_on=date(2027, 3, 31)
    )
    grade = Grade(id=uuid4(), school_id=school_id, name="Grade 8", level=8)
    db_session.add_all([year, grade])
    await db_session.flush()
    room = ClassRoom(id=uuid4(), school_id=school_id, grade_id=grade.id, academic_year_id=year.id, name="Grade 8", section="A")
    db_session.add(room)
    await db_session.flush()

    today = date.today()
    enrolled = []
    for _ in range(23):  # more than the 20-row default page
        st = await _student(db_session, school_id)
        db_session.add(
            Enrollment(id=uuid4(), school_id=school_id, student_id=st.id, academic_year_id=year.id, grade_id=grade.id, class_id=room.id)
        )
        enrolled.append(st)
    await _student(db_session, school_id)  # active, no class
    await _student(db_session, school_id, status="LEFT")
    await db_session.flush()
    db_session.add(Attendance(id=uuid4(), school_id=school_id, student_id=enrolled[0].id, class_id=room.id, attended_on=today, status="PRESENT"))
    db_session.add(Attendance(id=uuid4(), school_id=school_id, student_id=enrolled[1].id, class_id=room.id, attended_on=today, status="ABSENT"))
    await db_session.flush()

    res = await api.get(URL, headers=hr_world.admin_a.headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["students"]["total"] == 25
    assert body["students"]["active"] == 24
    assert body["students"]["by_status"] == {"ACTIVE": 24, "LEFT": 1}
    assert body["students_without_class"] == 1
    assert body["classes"] == 1
    assert body["students_by_class"][0]["students"] == 23
    assert body["students_by_class"][0]["grade_name"] == "Grade 8"
    assert body["attendance_today"]["marked"] == 2
    assert body["attendance_today"]["classes_marked"] == 1
    assert body["attendance_today"]["by_status"] == {"PRESENT": 1, "ABSENT": 1}
    assert body["teachers"]["total"] == 2  # hr_world has two teachers in school A


async def test_summary_is_scoped_and_admin_only(api, db_session, hr_world):
    await _student(db_session, hr_world.admin_a.school_id)
    other = (await api.get(URL, headers=hr_world.admin_b.headers)).json()
    assert other["students"]["total"] == 0
    assert (await api.get(URL, headers=hr_world.teacher_a.headers)).status_code == 403
    assert (await api.get(URL, headers=hr_world.student_a.headers)).status_code == 403
