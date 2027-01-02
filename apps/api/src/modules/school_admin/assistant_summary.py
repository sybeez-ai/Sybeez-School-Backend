"""Exact school counts for the school-admin AI assistant.

The assistant used to count rows in one page of a list endpoint, which under-counted
(a page holds 20 students). Every number here is a COUNT(*) in the database, scoped to
the caller's school.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    Announcement,
    Attendance,
    ClassRoom,
    Enrollment,
    Exam,
    FeeInvoice,
    Grade,
    OnlineTest,
    Parent,
    Student,
    Teacher,
)
from src.shared.enums import EnrollmentStatus, PersonStatus


class ClassCount(BaseModel):
    class_id: UUID
    class_name: str
    section: str | None
    grade_name: str | None
    students: int


class PeopleCounts(BaseModel):
    total: int
    active: int
    by_status: dict[str, int]


class AttendanceToday(BaseModel):
    date: date
    classes_total: int
    classes_marked: int
    marked: int
    by_status: dict[str, int]


class AssistantSummary(BaseModel):
    generated_at: datetime
    students: PeopleCounts
    students_by_class: list[ClassCount]
    students_without_class: int
    teachers: PeopleCounts
    parents: PeopleCounts
    classes: int
    grades: int
    attendance_today: AttendanceToday
    exams_upcoming: int
    online_tests_upcoming: int
    notices: dict[str, int]
    fee_outstanding: str


async def _status_counts(db: AsyncSession, model, school_id: UUID) -> PeopleCounts:
    rows = (
        await db.execute(
            select(model.status, func.count()).where(model.school_id == school_id).group_by(model.status)
        )
    ).all()
    by_status = {str(status): int(count) for status, count in rows}
    return PeopleCounts(
        total=sum(by_status.values()),
        active=by_status.get(PersonStatus.ACTIVE.value, 0),
        by_status=by_status,
    )


async def build_assistant_summary(db: AsyncSession, school_id: UUID, today: date | None = None) -> AssistantSummary:
    today = today or date.today()
    now = datetime.now(UTC)
    students = await _status_counts(db, Student, school_id)
    teachers = await _status_counts(db, Teacher, school_id)
    parents = await _status_counts(db, Parent, school_id)

    active_enrollment = (
        select(Enrollment.class_id, func.count(func.distinct(Enrollment.student_id)).label("n"))
        .join(Student, Student.id == Enrollment.student_id)
        .where(
            Enrollment.school_id == school_id,
            Enrollment.status == EnrollmentStatus.ACTIVE.value,
            Student.status == PersonStatus.ACTIVE.value,
        )
        .group_by(Enrollment.class_id)
        .subquery()
    )
    class_rows = (
        await db.execute(
            select(ClassRoom.id, ClassRoom.name, ClassRoom.section, Grade.name, func.coalesce(active_enrollment.c.n, 0))
            .outerjoin(Grade, Grade.id == ClassRoom.grade_id)
            .outerjoin(active_enrollment, active_enrollment.c.class_id == ClassRoom.id)
            .where(ClassRoom.school_id == school_id)
            .order_by(ClassRoom.name, ClassRoom.section)
        )
    ).all()
    by_class = [
        ClassCount(class_id=cid, class_name=name, section=section, grade_name=grade, students=int(n))
        for cid, name, section, grade, n in class_rows
    ]
    enrolled_active = await db.scalar(
        select(func.count(func.distinct(Enrollment.student_id)))
        .join(Student, Student.id == Enrollment.student_id)
        .where(
            Enrollment.school_id == school_id,
            Enrollment.status == EnrollmentStatus.ACTIVE.value,
            Student.status == PersonStatus.ACTIVE.value,
        )
    )
    grades = await db.scalar(select(func.count()).select_from(Grade).where(Grade.school_id == school_id))

    att_rows = (
        await db.execute(
            select(Attendance.status, func.count())
            .where(Attendance.school_id == school_id, Attendance.attended_on == today)
            .group_by(Attendance.status)
        )
    ).all()
    att_by_status = {str(s): int(n) for s, n in att_rows}
    classes_marked = await db.scalar(
        select(func.count(func.distinct(Attendance.class_id))).where(
            Attendance.school_id == school_id, Attendance.attended_on == today
        )
    )

    exams_upcoming = await db.scalar(
        select(func.count())
        .select_from(Exam)
        .where(
            Exam.school_id == school_id,
            Exam.status.in_(("DRAFT", "SCHEDULED", "ONGOING")),
            (Exam.starts_on >= today) | (Exam.scheduled_at >= now),
        )
    )
    tests_upcoming = await db.scalar(
        select(func.count())
        .select_from(OnlineTest)
        .where(OnlineTest.school_id == school_id, OnlineTest.opens_at >= now)
    )
    notice_rows = (
        await db.execute(
            select(Announcement.status, func.count())
            .where(Announcement.school_id == school_id)
            .group_by(Announcement.status)
        )
    ).all()
    outstanding = await db.scalar(
        select(func.coalesce(func.sum(FeeInvoice.balance_amount), 0)).where(
            FeeInvoice.school_id == school_id, FeeInvoice.status != "CANCELLED"
        )
    )
    return AssistantSummary(
        generated_at=now,
        students=students,
        students_by_class=by_class,
        students_without_class=max(0, students.active - int(enrolled_active or 0)),
        teachers=teachers,
        parents=parents,
        classes=len(by_class),
        grades=int(grades or 0),
        attendance_today=AttendanceToday(
            date=today,
            classes_total=len(by_class),
            classes_marked=int(classes_marked or 0),
            marked=sum(att_by_status.values()),
            by_status=att_by_status,
        ),
        exams_upcoming=int(exams_upcoming or 0),
        online_tests_upcoming=int(tests_upcoming or 0),
        notices={str(s): int(n) for s, n in notice_rows},
        fee_outstanding=str(Decimal(outstanding or 0)),
    )
