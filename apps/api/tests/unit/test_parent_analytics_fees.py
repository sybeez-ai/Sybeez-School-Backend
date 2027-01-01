"""Unit tests for parent analytics fee visibility enforcement."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from src.shared.enums import UserRole
from src.modules.analytics.router import _visible_analytics
from src.modules.features.service import Access


class _DummyAnalytics:
    def __init__(self, fees_outstanding: float | None):
        self.fees_outstanding = fees_outstanding

    def model_copy(self, update: dict):
        return _DummyAnalytics(update.get("fees_outstanding", self.fees_outstanding))


@pytest.mark.asyncio
async def test_parent_analytics_hides_fees_when_fees_feature_disabled():
    user = SimpleNamespace(id=uuid4(), school_id=uuid4(), role=UserRole.PARENT)
    data = _DummyAnalytics(fees_outstanding=125000.0)
    with patch("src.modules.features.service.access_for", new=AsyncMock(return_value=Access(False, "school"))):
        out = await _visible_analytics(AsyncMock(), user, data)
    assert out.fees_outstanding is None


@pytest.mark.asyncio
async def test_parent_analytics_keeps_fees_when_fees_feature_enabled():
    user = SimpleNamespace(id=uuid4(), school_id=uuid4(), role=UserRole.PARENT)
    data = _DummyAnalytics(fees_outstanding=125000.0)
    with patch("src.modules.features.service.access_for", new=AsyncMock(return_value=Access(True))):
        out = await _visible_analytics(AsyncMock(), user, data)
    assert out.fees_outstanding == 125000.0
