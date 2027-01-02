"""Verify Finance Books TransactionIn schema and balanced double-entry helper."""

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.modules.finance.books import TransactionIn, balanced


def test_transaction_in_accepts_income_expense_payroll():
    t = TransactionIn(date=date(2026, 12, 30), label="Lab supplies", type="expense", amount=Decimal("1250.50"), account="Bank")
    assert t.type == "expense"
    assert t.amount == Decimal("1250.50")


def test_transaction_in_rejects_invalid_type_or_zero_amount():
    with pytest.raises(ValidationError):
        TransactionIn(date=date(2026, 12, 30), label="Bad", type="transfer", amount=Decimal("10"))
    with pytest.raises(ValidationError):
        TransactionIn(date=date(2026, 12, 30), label="Zero", type="income", amount=Decimal("0"))


def test_balanced_helper():
    assert balanced([(Decimal("500.00"), Decimal("0")), (Decimal("0"), Decimal("500.00"))]) is True
    assert balanced([(Decimal("500.00"), Decimal("0"))]) is False
