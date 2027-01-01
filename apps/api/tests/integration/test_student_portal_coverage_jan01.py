"""Student portal endpoints work for an enrolled student and deny other roles."""

import httpx
import pytest
from fastapi import Request

from src.core.database import get_db, tenant_from_request
from src.main import app
from src.modules.fees.tenant import apply_tenant
from tests.integration.online_tests_world import World, build_world


@pytest.fixture
async def portal(db_session):
    async def _get_db(req: Request):
        db_session.info["rls_tenant"] = tenant_from_request(req)
        await apply_tenant(db_session)
        try:
            yield db_session
            await db_session.commit()
        except Exception:
            await db_session.rollback()
            raise

    world: World = await build_world(db_session)
    await db_session.commit()
    app.dependency_overrides[get_db] = _get_db
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", headers={"Origin": "http://test"}
        ) as client:
            yield client, world
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/syllabus/mine/taught",
        "/api/v1/intelligence/me",
        "/api/v1/analytics/me",
        "/api/v1/timetable/today",
    ],
)
async def test_student_portal_reads(portal, path):
    api, world = portal
    response = await api.get(path, headers=world.students[0].h)
    assert response.status_code == 200, response.text
    if path.endswith("/taught"):
        assert response.json() == []


async def test_taught_topics_are_for_students_only(portal):
    api, world = portal
    response = await api.get("/api/v1/syllabus/mine/taught", headers=world.teacher.h)
    assert response.status_code == 403
