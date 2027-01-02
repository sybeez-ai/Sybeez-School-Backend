"""The exam hub can list written exams and online tests separately."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

from src.modules.exams import hub as hub_module
from src.modules.exams.hub import ExamHubService


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _Db:
    def __init__(self):
        self.queries = []

    async def execute(self, stmt):
        table = stmt.get_final_froms()[0].name
        self.queries.append(table)
        return _Result([SimpleNamespace(kind="written" if table == "exams" else "online", id=uuid4())])


def _run(kind):
    db = _Db()
    service = ExamHubService(db)

    async def fake_item(row, now):
        return SimpleNamespace(kind=row.kind, live_status="scheduled", starts_at=None)

    service._written_item = fake_item
    service._online_item = fake_item
    out = asyncio.run(service.list_hub(uuid4(), kind=kind))
    return db.queries, out


def test_kind_online_skips_written_exams(monkeypatch):
    monkeypatch.setattr(hub_module, "ExamHubListOut", lambda items, counts: SimpleNamespace(items=items, counts=counts))
    queries, out = _run("online")
    assert queries == ["online_tests"]
    assert {i.kind for i in out.items} == {"online"}
    assert out.counts["upcoming"] == 1


def test_kind_written_skips_online_tests(monkeypatch):
    monkeypatch.setattr(hub_module, "ExamHubListOut", lambda items, counts: SimpleNamespace(items=items, counts=counts))
    queries, out = _run("written")
    assert queries == ["exams"]
    assert {i.kind for i in out.items} == {"written"}


def test_no_kind_lists_both(monkeypatch):
    monkeypatch.setattr(hub_module, "ExamHubListOut", lambda items, counts: SimpleNamespace(items=items, counts=counts))
    queries, out = _run(None)
    assert sorted(queries) == ["exams", "online_tests"]
    assert out.counts["upcoming"] == 2
