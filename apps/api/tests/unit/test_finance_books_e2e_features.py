"""Unit tests for finance portal RBAC, books statements, Tally export, 80C certificate, and settings race fix."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.core.exceptions import ForbiddenError
from src.main import app
from src.modules.access.catalog import permissions_for as catalog_permissions
from src.modules.finance.permissions import assert_finance, bind_finance_permissions
from src.shared.enums import UserRole

client = TestClient(app)


def test_auditor_is_strictly_read_only():
    bind_finance_permissions(UserRole.AUDITOR.value, None)
    for read_action in ("reports.read", "ledger.read", "dashboard.read", "audit.read"):
        assert_finance(UserRole.AUDITOR.value, read_action)
    for write_action in (
        "collect",
        "day_close.submit",
        "day_close.verify",
        "expense.write",
        "expense.approve",
        "approve",
        "refund.request",
        "concession.request",
        "fy.write",
        "branches.write",
    ):
        with pytest.raises(ForbiddenError):
            assert_finance(UserRole.AUDITOR.value, write_action)


def test_cashier_only_collects_and_day_closes():
    bind_finance_permissions(UserRole.CASHIER.value, None)
    for allowed in ("collect", "cheque.deposit", "day_close.submit", "reports.read", "ledger.read", "dashboard.read"):
        assert_finance(UserRole.CASHIER.value, allowed)
    for denied in (
        "expense.write",
        "expense.approve",
        "refund.request",
        "approve",
        "day_close.verify",
        "concession.request",
        "concession_rule.write",
        "fy.write",
        "audit.read",
        "reminders.run",
    ):
        with pytest.raises(ForbiddenError):
            assert_finance(UserRole.CASHIER.value, denied)


def test_finance_and_accountant_have_full_finance_actions():
    for role in (UserRole.ACCOUNTANT.value, UserRole.FINANCE.value):
        bind_finance_permissions(role, None)
        for action in (
            "collect",
            "day_close.submit",
            "day_close.verify",
            "expense.write",
            "expense.approve",
            "approve",
            "refund.request",
            "concession.request",
            "audit.read",
        ):
            assert_finance(role, action)


def test_finance_roles_can_read_academic_years():
    for role in (UserRole.ACCOUNTANT, UserRole.FINANCE, UserRole.CASHIER, UserRole.AUDITOR):
        assert "academic_years.read" in catalog_permissions(role.value)


def test_books_reports_endpoints_registered_and_auth_protected():
    paths = client.get("/openapi.json").json()["paths"]
    expected = (
        "/api/v1/finance/books/cash-bank-summary",
        "/api/v1/finance/reports/trial-balance",
        "/api/v1/finance/reports/profit-and-loss",
        "/api/v1/finance/reports/balance-sheet",
        "/api/v1/finance/reports/ledger/{account_code}",
        "/api/v1/finance/exports/tally",
        "/api/v1/finance/budgets/vs-actual",
        "/api/v1/finance/bank-lines/{line_id}/reconcile",
        "/api/v1/finance/purchases/{purchase_id}/advance",
        "/api/v1/finance/assets/{asset_id}/depreciate",
        "/api/v1/finance/caution-deposits/{deposit_id}/refund",
        "/api/v1/finance/students/{student_id}/certificate-80c",
    )
    for path in expected:
        assert path in paths, f"Missing OpenAPI route {path}"

    for get_path in (
        "/api/v1/finance/books/cash-bank-summary",
        "/api/v1/finance/reports/trial-balance",
        "/api/v1/finance/reports/profit-and-loss",
        "/api/v1/finance/reports/balance-sheet",
        "/api/v1/finance/exports/tally",
        "/api/v1/finance/budgets/vs-actual",
    ):
        assert client.get(get_path).status_code == 401
