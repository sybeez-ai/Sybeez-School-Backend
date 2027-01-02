"""Financial statements, Tally XML export, reconciliation, depreciation, PO lifecycle, and 80C certificates.

All monetary values are Decimal rupees rounded to 2 decimal places. Every journal posted
here is strictly balanced (sum(debit) == sum(credit) > 0) and uses the existing
Books.create_journal contract so Payroll and other modules stay 100% compatible.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated
from uuid import UUID, uuid4
from xml.sax.saxutils import escape

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from src.core.exceptions import AppError, NotFoundError
from src.db.models.books import (
    BookAsset,
    BookBankAccount,
    BookBankLine,
    BookPurchase,
    CautionDeposit,
    JournalEntry,
    JournalLine,
    LedgerAccount,
    SchoolBudget,
)
from src.db.models.fee import (
    FeeCategory,
    FeeInvoice,
    FeeInvoiceItem,
    FeeReceipt,
    Payment,
    PaymentAllocation,
    StudentFeeAccount,
)
from src.db.models.school import School
from src.db.models.student import Student
from src.db.models.user import User
from src.modules.finance.exports import rows_to_csv, rows_to_pdf
from src.modules.finance.permissions import assert_finance
from src.modules.finance.router import _svc
from src.modules.finance.service import FinanceService

router = APIRouter(tags=["finance-books-reports"])

EXTRA_ACCOUNTS = (
    ("1500", "Fixed assets", "ASSET"),
    ("1590", "Accumulated depreciation", "ASSET"),
    ("2100", "Caution deposits held", "LIABILITY"),
    ("5300", "Depreciation expense", "EXPENSE"),
)


def _money(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


class AccountCreateIn(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=2, max_length=160)
    account_type: str = Field(pattern="^(ASSET|LIABILITY|INCOME|EXPENSE|EQUITY)$")


class ReconcileLineIn(BaseModel):
    reference: str | None = Field(default=None, max_length=48)


class DepreciateAssetIn(BaseModel):
    rate_pct: Decimal = Field(default=Decimal("15"), gt=0, le=100)
    method: str = Field(default="SLM", pattern="^(SLM|WDV)$")
    entry_date: date | None = None
    narration: str | None = Field(default=None, max_length=300)


class PurchaseAdvanceIn(BaseModel):
    target_status: str = Field(pattern="^(BILLED|PAID)$")
    payment_account: str = Field(default="1010", pattern="^(1000|1010)$")
    entry_date: date | None = None
    reference: str | None = Field(default=None, max_length=64)


class CautionRefundIn(BaseModel):
    refund_date: date | None = None
    note: str | None = Field(default=None, max_length=240)


async def _ensure_extended_chart(svc: FinanceService) -> None:
    from src.modules.finance.books import Books

    books = Books(svc.db, svc.school_id, svc.user_id)
    await books.ensure_chart()
    existing = set(
        (
            await svc.db.execute(
                select(LedgerAccount.code).where(LedgerAccount.school_id == svc.school_id)
            )
        )
        .scalars()
        .all()
    )
    for code, name, kind in EXTRA_ACCOUNTS:
        if code not in existing:
            svc.db.add(
                LedgerAccount(
                    id=uuid4(),
                    school_id=svc.school_id,
                    code=code,
                    name=name,
                    account_type=kind,
                    active=True,
                )
            )
    await svc.db.flush()


async def _compute_trial_balance(
    svc: FinanceService, from_date: date | None = None, to_date: date | None = None
) -> dict:
    await _ensure_extended_chart(svc)
    accounts = (
        await svc.db.execute(
            select(LedgerAccount)
            .where(LedgerAccount.school_id == svc.school_id)
            .order_by(LedgerAccount.code)
        )
    ).scalars().all()

    stmt = (
        select(JournalLine, JournalEntry)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(
            JournalLine.school_id == svc.school_id,
            JournalEntry.status == "POSTED",
        )
    )
    if from_date:
        stmt = stmt.where(JournalEntry.entry_date >= from_date)
    if to_date:
        stmt = stmt.where(JournalEntry.entry_date <= to_date)
    lines = (await svc.db.execute(stmt)).all()

    sums: dict[UUID, tuple[Decimal, Decimal]] = {}
    for line, _entry in lines:
        d_prev, c_prev = sums.get(line.account_id, (Decimal("0.00"), Decimal("0.00")))
        sums[line.account_id] = (_money(d_prev + line.debit), _money(c_prev + line.credit))

    rows: list[dict] = []
    total_debit = Decimal("0.00")
    total_credit = Decimal("0.00")
    closing_debit_total = Decimal("0.00")
    closing_credit_total = Decimal("0.00")

    for acc in accounts:
        dr, cr = sums.get(acc.id, (Decimal("0.00"), Decimal("0.00")))
        net = _money(dr - cr)
        closing_dr = net if net > 0 else Decimal("0.00")
        closing_cr = -net if net < 0 else Decimal("0.00")
        total_debit = _money(total_debit + dr)
        total_credit = _money(total_credit + cr)
        closing_debit_total = _money(closing_debit_total + closing_dr)
        closing_credit_total = _money(closing_credit_total + closing_cr)
        rows.append(
            {
                "account_id": str(acc.id),
                "code": acc.code,
                "name": acc.name,
                "account_type": acc.account_type,
                "debit": str(dr),
                "credit": str(cr),
                "closing_debit": str(closing_dr),
                "closing_credit": str(closing_cr),
                "net_balance": str(net),
            }
        )

    return {
        "from_date": str(from_date) if from_date else None,
        "to_date": str(to_date) if to_date else None,
        "rows": rows,
        "total_debit": str(total_debit),
        "total_credit": str(total_credit),
        "closing_debit_total": str(closing_debit_total),
        "closing_credit_total": str(closing_credit_total),
        "balanced": total_debit == total_credit and closing_debit_total == closing_credit_total,
    }


def _export_table(title: str, rows: list[dict], columns: list[str], fmt: str, filename: str) -> Response:
    if fmt == "csv":
        return Response(
            content=rows_to_csv(rows, columns),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'},
        )
    if fmt == "pdf":
        return Response(
            content=rows_to_pdf(title, rows, columns),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}.pdf"'},
        )
    raise AppError("Unsupported export format", status_code=400)


@router.post("/accounts", status_code=201)
async def create_ledger_account(body: AccountCreateIn, svc: Annotated[FinanceService, Depends(_svc)]):
    assert_finance(svc.role, "expense.approve")
    await _ensure_extended_chart(svc)
    code = body.code.strip().upper()
    exists = (
        await svc.db.execute(
            select(LedgerAccount).where(
                LedgerAccount.school_id == svc.school_id, LedgerAccount.code == code
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        raise AppError(f"Ledger account {code} already exists", status_code=409)
    row = LedgerAccount(
        id=uuid4(),
        school_id=svc.school_id,
        code=code,
        name=body.name.strip(),
        account_type=body.account_type.upper(),
        active=True,
    )
    svc.db.add(row)
    await svc.db.commit()
    return {
        "id": str(row.id),
        "code": row.code,
        "name": row.name,
        "account_type": row.account_type,
        "active": row.active,
    }


@router.get("/books/cash-bank-summary")
async def cash_bank_summary(svc: Annotated[FinanceService, Depends(_svc)]):
    """Live Cash (1000) and Bank (1010 + BookBankAccount opening balances) reconciled from posted books."""
    assert_finance(svc.role, "dashboard.read")
    tb = await _compute_trial_balance(svc)
    by_code = {r["code"]: Decimal(r["net_balance"]) for r in tb["rows"]}
    banks = (
        await svc.db.execute(
            select(BookBankAccount).where(
                BookBankAccount.school_id == svc.school_id, BookBankAccount.active.is_(True)
            )
        )
    ).scalars().all()
    bank_opening = sum((_money(b.opening_balance) for b in banks), Decimal("0.00"))
    cash_ledger = _money(by_code.get("1000", Decimal("0.00")))
    bank_ledger = _money(by_code.get("1010", Decimal("0.00")))
    return {
        "cash_balance": str(cash_ledger),
        "bank_ledger_balance": str(bank_ledger),
        "bank_opening_balance": str(bank_opening),
        "bank_balance": str(_money(bank_opening + bank_ledger)),
        "total_liquid_balance": str(_money(cash_ledger + bank_opening + bank_ledger)),
        "bank_accounts_count": len(banks),
        "trial_balance_balanced": tb["balanced"],
    }


@router.get("/reports/trial-balance")
async def trial_balance(
    svc: Annotated[FinanceService, Depends(_svc)],
    from_date: date | None = None,
    to_date: date | None = None,
    format: str | None = Query(default=None, pattern="^(csv|pdf)$"),
):
    assert_finance(svc.role, "reports.read")
    data = await _compute_trial_balance(svc, from_date, to_date)
    if format:
        cols = ["code", "name", "account_type", "debit", "credit", "closing_debit", "closing_credit"]
        export_rows = list(data["rows"]) + [
            {
                "code": "TOTAL",
                "name": "Trial Balance Totals",
                "account_type": "BALANCED" if data["balanced"] else "UNBALANCED",
                "debit": data["total_debit"],
                "credit": data["total_credit"],
                "closing_debit": data["closing_debit_total"],
                "closing_credit": data["closing_credit_total"],
            }
        ]
        return _export_table("Trial Balance", export_rows, cols, format, "trial-balance")
    return data


@router.get("/reports/profit-and-loss")
async def profit_and_loss(
    svc: Annotated[FinanceService, Depends(_svc)],
    from_date: date | None = None,
    to_date: date | None = None,
    format: str | None = Query(default=None, pattern="^(csv|pdf)$"),
):
    assert_finance(svc.role, "reports.read")
    tb = await _compute_trial_balance(svc, from_date, to_date)
    income_rows: list[dict] = []
    expense_rows: list[dict] = []
    total_income = Decimal("0.00")
    total_expense = Decimal("0.00")

    for row in tb["rows"]:
        kind = row["account_type"]
        dr = Decimal(row["debit"])
        cr = Decimal(row["credit"])
        if kind == "INCOME":
            amt = _money(cr - dr)
            total_income = _money(total_income + amt)
            income_rows.append({"code": row["code"], "name": row["name"], "amount": str(amt)})
        elif kind == "EXPENSE":
            amt = _money(dr - cr)
            total_expense = _money(total_expense + amt)
            expense_rows.append({"code": row["code"], "name": row["name"], "amount": str(amt)})

    net_surplus = _money(total_income - total_expense)
    payload = {
        "from_date": tb["from_date"],
        "to_date": tb["to_date"],
        "income": income_rows,
        "expenses": expense_rows,
        "total_income": str(total_income),
        "total_expense": str(total_expense),
        "net_surplus": str(net_surplus),
    }
    if format:
        flat = (
            [{"section": "INCOME", **r} for r in income_rows]
            + [{"section": "EXPENSE", **r} for r in expense_rows]
            + [
                {"section": "SUMMARY", "code": "", "name": "Total Income", "amount": str(total_income)},
                {"section": "SUMMARY", "code": "", "name": "Total Expenses", "amount": str(total_expense)},
                {"section": "SUMMARY", "code": "", "name": "Net Surplus / (Deficit)", "amount": str(net_surplus)},
            ]
        )
        return _export_table(
            "Income & Expenditure Statement (P&L)", flat, ["section", "code", "name", "amount"], format, "profit-and-loss"
        )
    return payload


@router.get("/reports/balance-sheet")
async def balance_sheet(
    svc: Annotated[FinanceService, Depends(_svc)],
    as_of: date | None = None,
    format: str | None = Query(default=None, pattern="^(csv|pdf)$"),
):
    assert_finance(svc.role, "reports.read")
    tb = await _compute_trial_balance(svc, None, as_of)
    assets: list[dict] = []
    liabilities: list[dict] = []
    equity: list[dict] = []
    total_assets = Decimal("0.00")
    total_liabilities = Decimal("0.00")
    total_equity = Decimal("0.00")
    income_net = Decimal("0.00")
    expense_net = Decimal("0.00")

    for row in tb["rows"]:
        kind = row["account_type"]
        dr = Decimal(row["debit"])
        cr = Decimal(row["credit"])
        if kind == "ASSET":
            amt = _money(dr - cr)
            total_assets = _money(total_assets + amt)
            assets.append({"code": row["code"], "name": row["name"], "amount": str(amt)})
        elif kind == "LIABILITY":
            amt = _money(cr - dr)
            total_liabilities = _money(total_liabilities + amt)
            liabilities.append({"code": row["code"], "name": row["name"], "amount": str(amt)})
        elif kind == "EQUITY":
            amt = _money(cr - dr)
            total_equity = _money(total_equity + amt)
            equity.append({"code": row["code"], "name": row["name"], "amount": str(amt)})
        elif kind == "INCOME":
            income_net = _money(income_net + (cr - dr))
        elif kind == "EXPENSE":
            expense_net = _money(expense_net + (dr - cr))

    current_surplus = _money(income_net - expense_net)
    equity.append({"code": "RES", "name": "Current Period Surplus / (Deficit)", "amount": str(current_surplus)})
    total_equity = _money(total_equity + current_surplus)
    total_liabilities_and_equity = _money(total_liabilities + total_equity)

    payload = {
        "as_of": str(as_of) if as_of else str(date.today()),
        "assets": assets,
        "liabilities": liabilities,
        "equity": equity,
        "total_assets": str(total_assets),
        "total_liabilities": str(total_liabilities),
        "total_equity": str(total_equity),
        "total_liabilities_and_equity": str(total_liabilities_and_equity),
        "balanced": total_assets == total_liabilities_and_equity,
    }
    if format:
        flat = (
            [{"section": "ASSET", **r} for r in assets]
            + [{"section": "LIABILITY", **r} for r in liabilities]
            + [{"section": "EQUITY", **r} for r in equity]
            + [
                {"section": "TOTAL", "code": "", "name": "Total Assets", "amount": str(total_assets)},
                {
                    "section": "TOTAL",
                    "code": "",
                    "name": "Total Liabilities & Equity",
                    "amount": str(total_liabilities_and_equity),
                },
            ]
        )
        return _export_table("Balance Sheet", flat, ["section", "code", "name", "amount"], format, "balance-sheet")
    return payload


@router.get("/reports/ledger/{account_code}")
async def account_ledger(account_code: str, svc: Annotated[FinanceService, Depends(_svc)]):
    assert_finance(svc.role, "ledger.read")
    await _ensure_extended_chart(svc)
    acc = (
        await svc.db.execute(
            select(LedgerAccount).where(
                LedgerAccount.school_id == svc.school_id,
                LedgerAccount.code == account_code.strip().upper(),
            )
        )
    ).scalar_one_or_none()
    if acc is None:
        raise NotFoundError(f"Account {account_code} not found")
    rows = (
        await svc.db.execute(
            select(JournalLine, JournalEntry)
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .where(
                JournalLine.school_id == svc.school_id,
                JournalLine.account_id == acc.id,
                JournalEntry.status == "POSTED",
            )
            .order_by(JournalEntry.entry_date.asc(), JournalEntry.created_at.asc())
        )
    ).all()
    running = Decimal("0.00")
    entries: list[dict] = []
    for line, entry in rows:
        running = _money(running + line.debit - line.credit)
        entries.append(
            {
                "journal_id": str(entry.id),
                "entry_date": str(entry.entry_date),
                "reference": entry.reference or "",
                "narration": line.narration or entry.narration,
                "debit": str(_money(line.debit)),
                "credit": str(_money(line.credit)),
                "running_balance": str(running),
            }
        )
    return {
        "account": {"code": acc.code, "name": acc.name, "account_type": acc.account_type},
        "closing_balance": str(running),
        "entries": entries,
    }


@router.get("/exports/tally")
async def tally_export(svc: Annotated[FinanceService, Depends(_svc)]):
    """Export chart of accounts and posted journals in valid Tally Prime / Tally.ERP9 XML format."""
    assert_finance(svc.role, "reports.read")
    await _ensure_extended_chart(svc)
    school = await svc.db.get(School, svc.school_id)
    school_name = escape(school.name if school else "Sybeez School")

    accounts = (
        await svc.db.execute(
            select(LedgerAccount)
            .where(LedgerAccount.school_id == svc.school_id)
            .order_by(LedgerAccount.code)
        )
    ).scalars().all()
    acc_by_id = {a.id: a for a in accounts}

    entries = (
        await svc.db.execute(
            select(JournalEntry)
            .where(JournalEntry.school_id == svc.school_id, JournalEntry.status == "POSTED")
            .order_by(JournalEntry.entry_date.asc())
        )
    ).scalars().all()

    group_map = {
        "ASSET": "Current Assets",
        "LIABILITY": "Current Liabilities",
        "INCOME": "Direct Incomes",
        "EXPENSE": "Indirect Expenses",
        "EQUITY": "Capital Account",
    }

    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<ENVELOPE>",
        "<HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>",
        "<BODY><IMPORTDATA>",
        f"<REQUESTDESC><REPORTNAME>All Masters and Vouchers</REPORTNAME><STATICVARIABLES><SVCURRENTCOMPANY>{school_name}</SVCURRENTCOMPANY></STATICVARIABLES></REQUESTDESC>",
        "<REQUESTDATA>",
    ]

    for acc in accounts:
        parent = group_map.get(acc.account_type, "Primary")
        parts.append(
            f'<TALLYMESSAGE xmlns:UDF="TallyUDF"><LEDGER NAME="{escape(acc.name)}" ACTION="Create">'
            f"<NAME>{escape(acc.name)}</NAME><PARENT>{escape(parent)}</PARENT>"
            f"<ADDITIONALNAME>{escape(acc.code)}</ADDITIONALNAME></LEDGER></TALLYMESSAGE>"
        )

    for entry in entries:
        lines = (
            await svc.db.execute(select(JournalLine).where(JournalLine.entry_id == entry.id))
        ).scalars().all()
        vdate = entry.entry_date.strftime("%Y%m%d")
        narration = escape(entry.narration or "")
        vnum = escape(entry.reference or str(entry.id)[:8].upper())
        ledger_xml = []
        for line in lines:
            acc = acc_by_id.get(line.account_id)
            lname = escape(acc.name if acc else "Ledger")
            if line.debit > 0:
                ledger_xml.append(
                    f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{lname}</LEDGERNAME>"
                    f"<ISDEEMEDPOSITIVE>Yes</ISDEEMEDPOSITIVE><AMOUNT>-{_money(line.debit)}</AMOUNT></ALLLEDGERENTRIES.LIST>"
                )
            else:
                ledger_xml.append(
                    f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{lname}</LEDGERNAME>"
                    f"<ISDEEMEDPOSITIVE>No</ISDEEMEDPOSITIVE><AMOUNT>{_money(line.credit)}</AMOUNT></ALLLEDGERENTRIES.LIST>"
                )
        parts.append(
            f'<TALLYMESSAGE xmlns:UDF="TallyUDF"><VOUCHER VCHTYPE="Journal" ACTION="Create">'
            f"<DATE>{vdate}</DATE><VOUCHERTYPENAME>Journal</VOUCHERTYPENAME>"
            f"<VOUCHERNUMBER>{vnum}</VOUCHERNUMBER><NARRATION>{narration}</NARRATION>"
            f"{''.join(ledger_xml)}</VOUCHER></TALLYMESSAGE>"
        )

    parts.append("</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>")
    xml_body = "\n".join(parts)
    return Response(
        content=xml_body.encode("utf-8"),
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sybeez-tally-export.xml"'},
    )


@router.get("/budgets/vs-actual")
async def budgets_vs_actual(svc: Annotated[FinanceService, Depends(_svc)]):
    """Compare each school budget line against actual posted ledger debits for its account code."""
    assert_finance(svc.role, "reports.read")
    tb = await _compute_trial_balance(svc)
    debit_by_code = {r["code"]: Decimal(r["debit"]) for r in tb["rows"]}
    total_expense_debits = sum(
        (Decimal(r["debit"]) for r in tb["rows"] if r["account_type"] == "EXPENSE"), Decimal("0.00")
    )
    budgets = (
        await svc.db.execute(
            select(SchoolBudget)
            .where(SchoolBudget.school_id == svc.school_id)
            .order_by(SchoolBudget.year_label.desc(), SchoolBudget.name.asc())
        )
    ).scalars().all()
    out: list[dict] = []
    for b in budgets:
        budgeted = _money(b.amount)
        actual = _money(debit_by_code.get(b.account_code, Decimal("0.00"))) if b.account_code else _money(total_expense_debits)
        variance = _money(budgeted - actual)
        util = float((actual / budgeted * 100).quantize(Decimal("0.1"))) if budgeted > 0 else 0.0
        out.append(
            {
                "id": str(b.id),
                "name": b.name,
                "year_label": b.year_label,
                "account_code": b.account_code or "",
                "budgeted": str(budgeted),
                "actual": str(actual),
                "variance": str(variance),
                "utilization_pct": util,
                "over_budget": actual > budgeted,
            }
        )
    return out


@router.post("/bank-lines/{line_id}/reconcile")
async def reconcile_bank_line(
    line_id: UUID, body: ReconcileLineIn, svc: Annotated[FinanceService, Depends(_svc)]
):
    assert_finance(svc.role, "expense.approve")
    line = await svc.db.get(BookBankLine, line_id)
    if line is None or line.school_id != svc.school_id:
        raise NotFoundError("Bank statement line not found")
    ref = (body.reference or line.reference or "MATCHED").strip()
    if not ref.upper().startswith("REC:"):
        ref = f"REC:{ref}"[:64]
    line.reference = ref
    await svc.db.commit()
    return {
        "id": str(line.id),
        "bank_account_id": str(line.bank_account_id),
        "line_date": str(line.line_date),
        "description": line.description,
        "debit": str(_money(line.debit)),
        "credit": str(_money(line.credit)),
        "reference": line.reference,
        "reconciled": True,
    }


@router.post("/purchases/{purchase_id}/advance")
async def advance_purchase(
    purchase_id: UUID, body: PurchaseAdvanceIn, svc: Annotated[FinanceService, Depends(_svc)]
):
    """Advance procurement workflow: DRAFT (PO) -> BILLED (Dr 5200 / Cr 2000) -> PAID (Dr 2000 / Cr Bank/Cash)."""
    assert_finance(svc.role, "expense.approve")
    from src.modules.finance.books import Books, JournalIn, LineIn

    await _ensure_extended_chart(svc)
    po = await svc.db.get(BookPurchase, purchase_id)
    if po is None or po.school_id != svc.school_id:
        raise NotFoundError("Purchase order not found")

    books = Books(svc.db, svc.school_id, svc.user_id)
    amt = _money(po.amount)
    edate = body.entry_date or date.today()
    ref = body.reference or f"PO-{str(po.id)[:8].upper()}"

    if body.target_status == "BILLED":
        if po.status != "DRAFT":
            raise AppError(f"Cannot bill purchase in status {po.status}", status_code=422)
        journal = await books.create_journal(
            JournalIn(
                entry_date=edate,
                narration=f"Vendor bill booked: {po.narration or ref}",
                reference=ref,
                lines=[
                    LineIn(account_code="5200", debit=amt, credit=Decimal("0"), narration="Purchase expense"),
                    LineIn(account_code="2000", debit=Decimal("0"), credit=amt, narration="Vendor payable"),
                ],
                post=True,
            )
        )
        po.status = "BILLED"
        po.journal_entry_id = UUID(journal["id"])
    else:
        if po.status not in ("BILLED", "APPROVED", "DRAFT"):
            raise AppError(f"Cannot pay purchase in status {po.status}", status_code=422)
        debit_code = "2000" if po.status == "BILLED" else "5200"
        journal = await books.create_journal(
            JournalIn(
                entry_date=edate,
                narration=f"Vendor payment settled: {po.narration or ref}",
                reference=ref,
                lines=[
                    LineIn(account_code=debit_code, debit=amt, credit=Decimal("0"), narration="Settle vendor payable"),
                    LineIn(account_code=body.payment_account, debit=Decimal("0"), credit=amt, narration="Bank/Cash outflow"),
                ],
                post=True,
            )
        )
        po.status = "PAID"
        po.journal_entry_id = UUID(journal["id"])

    await svc.db.commit()
    return {
        "id": str(po.id),
        "status": po.status,
        "amount": str(amt),
        "journal_entry_id": str(po.journal_entry_id),
    }


@router.post("/assets/{asset_id}/depreciate")
async def depreciate_asset(
    asset_id: UUID, body: DepreciateAssetIn, svc: Annotated[FinanceService, Depends(_svc)]
):
    """Post periodic depreciation journal (Dr 5300 Depreciation Expense / Cr 1590 Accumulated Depreciation)."""
    assert_finance(svc.role, "expense.approve")
    from src.modules.finance.books import Books, JournalIn, LineIn

    await _ensure_extended_chart(svc)
    asset = await svc.db.get(BookAsset, asset_id)
    if asset is None or asset.school_id != svc.school_id:
        raise NotFoundError("Fixed asset not found")
    cost = _money(asset.cost)
    if cost <= 0:
        raise AppError("Asset cost must be greater than zero to depreciate", status_code=422)
    dep_amount = _money(cost * body.rate_pct / Decimal("100"))
    if dep_amount <= 0:
        raise AppError("Computed depreciation must be greater than zero", status_code=422)
    books = Books(svc.db, svc.school_id, svc.user_id)
    journal = await books.create_journal(
        JournalIn(
            entry_date=body.entry_date or date.today(),
            narration=body.narration or f"{body.method} Depreciation ({body.rate_pct}%) on {asset.name}",
            reference=f"DEP-{str(asset.id)[:8].upper()}",
            lines=[
                LineIn(account_code="5300", debit=dep_amount, credit=Decimal("0"), narration=f"Depreciation: {asset.name}"),
                LineIn(account_code="1590", debit=Decimal("0"), credit=dep_amount, narration=f"Accumulated dep: {asset.name}"),
            ],
            post=True,
        )
    )
    await svc.db.commit()
    return {
        "asset_id": str(asset.id),
        "asset_name": asset.name,
        "method": body.method,
        "rate_pct": str(body.rate_pct),
        "depreciation_amount": str(dep_amount),
        "net_book_value": str(_money(max(Decimal("0.00"), cost - dep_amount))),
        "journal_id": journal["id"],
    }


@router.post("/caution-deposits/{deposit_id}/refund")
async def refund_caution_deposit(
    deposit_id: UUID, body: CautionRefundIn, svc: Annotated[FinanceService, Depends(_svc)]
):
    """Mark a caution deposit REFUNDED and post balanced reversal (Dr 2100 Caution Deposits / Cr 1010 Bank)."""
    assert_finance(svc.role, "expense.approve")
    from src.modules.finance.books import Books, JournalIn, LineIn

    await _ensure_extended_chart(svc)
    dep = await svc.db.get(CautionDeposit, deposit_id)
    if dep is None or dep.school_id != svc.school_id:
        raise NotFoundError("Caution deposit not found")
    if dep.status == "REFUNDED":
        raise AppError("Caution deposit is already refunded", status_code=422)
    rdate = body.refund_date or date.today()
    amt = _money(dep.amount)
    books = Books(svc.db, svc.school_id, svc.user_id)
    journal = await books.create_journal(
        JournalIn(
            entry_date=rdate,
            narration=body.note or f"Caution deposit refund (student {str(dep.student_id)[:8]})",
            reference=f"CDEP-{str(dep.id)[:8].upper()}",
            lines=[
                LineIn(account_code="2100", debit=amt, credit=Decimal("0"), narration="Release caution deposit liability"),
                LineIn(account_code="1010", debit=Decimal("0"), credit=amt, narration="Bank payout"),
            ],
            post=True,
        )
    )
    dep.status = "REFUNDED"
    dep.refunded_on = rdate
    if body.note:
        dep.note = body.note
    await svc.db.commit()
    return {
        "id": str(dep.id),
        "status": dep.status,
        "refunded_on": str(rdate),
        "amount": str(amt),
        "journal_id": journal["id"],
    }


@router.get("/students/{student_id}/certificate-80c")
async def tuition_certificate_80c(
    student_id: UUID,
    svc: Annotated[FinanceService, Depends(_svc)],
    fy: str = Query(default="2026-27", min_length=4, max_length=16),
    format: str | None = Query(default=None, pattern="^(pdf)$"),
):
    """Section 80C tuition fee certificate for Indian income tax deduction."""
    assert_finance(svc.role, "reports.read")
    student = await svc.db.get(Student, student_id)
    if student is None or student.school_id != svc.school_id:
        raise NotFoundError("Student not found")
    user = await svc.db.get(User, student.user_id)
    school = await svc.db.get(School, svc.school_id)

    account = (
        await svc.db.execute(
            select(StudentFeeAccount).where(
                StudentFeeAccount.school_id == svc.school_id,
                StudentFeeAccount.student_id == student_id,
            )
        )
    ).scalar_one_or_none()

    receipt_rows: list[dict] = []
    eligible_total = Decimal("0.00")
    total_paid = Decimal("0.00")

    if account is not None:
        payments = (
            await svc.db.execute(
                select(Payment, FeeReceipt)
                .outerjoin(FeeReceipt, FeeReceipt.payment_id == Payment.id)
                .where(
                    Payment.school_id == svc.school_id,
                    Payment.student_fee_account_id == account.id,
                    Payment.status == "SUCCEEDED",
                )
                .order_by(Payment.paid_at.asc())
            )
        ).all()

        for pay, receipt in payments:
            if receipt and receipt.status != "ACTIVE":
                continue
            if receipt and receipt.fy_label and receipt.fy_label != fy:
                continue
            amt = _money(pay.amount)
            total_paid = _money(total_paid + amt)
            # Determine tuition share from allocated invoice items (fall back to full payment if tuition-only)
            allocs = (
                await svc.db.execute(
                    select(PaymentAllocation).where(PaymentAllocation.payment_id == pay.id)
                )
            ).scalars().all()
            tuition_amt = Decimal("0.00")
            if allocs:
                for alloc in allocs:
                    items = (
                        await svc.db.execute(
                            select(FeeInvoiceItem, FeeCategory)
                            .outerjoin(FeeCategory, FeeCategory.id == FeeInvoiceItem.fee_category_id)
                            .where(FeeInvoiceItem.invoice_id == alloc.invoice_id)
                        )
                    ).all()
                    inv_total = sum((_money(i.total_amount) for i, _c in items), Decimal("0.00"))
                    inv_tuition = sum(
                        (
                            _money(i.total_amount)
                            for i, c in items
                            if "tuition" in (i.description or "").lower()
                            or (c and "tuition" in (c.name or "").lower())
                        ),
                        Decimal("0.00"),
                    )
                    if inv_total > 0 and inv_tuition > 0:
                        tuition_amt = _money(tuition_amt + (alloc.amount * inv_tuition / inv_total))
                    elif inv_total > 0 and inv_tuition == 0:
                        # Non-tuition items only (e.g. transport / caution deposit)
                        tuition_amt = _money(tuition_amt)
                    else:
                        tuition_amt = _money(tuition_amt + alloc.amount)
            else:
                tuition_amt = amt

            eligible_total = _money(eligible_total + tuition_amt)
            receipt_rows.append(
                {
                    "receipt_number": receipt.receipt_number if receipt else pay.payment_number,
                    "paid_date": str(pay.paid_at.date()) if pay.paid_at else "",
                    "method": pay.method,
                    "total_paid": str(amt),
                    "eligible_tuition_80c": str(tuition_amt),
                }
            )

    payload = {
        "certificate_type": "Section 80C Tuition Fee Certificate",
        "financial_year": fy,
        "school_name": school.name if school else "School",
        "student_id": str(student.id),
        "student_name": user.full_name if user else "Student",
        "admission_no": student.admission_no or "",
        "total_paid": str(total_paid),
        "eligible_tuition_80c": str(eligible_total),
        "receipts": receipt_rows,
    }
    if format == "pdf":
        rows = list(receipt_rows) + [
            {
                "receipt_number": "TOTAL 80C ELIGIBLE",
                "paid_date": fy,
                "method": student.admission_no or "",
                "total_paid": str(total_paid),
                "eligible_tuition_80c": str(eligible_total),
            }
        ]
        return _export_table(
            f"Section 80C Tuition Fee Certificate - {payload['student_name']} (FY {fy})",
            rows,
            ["receipt_number", "paid_date", "method", "total_paid", "eligible_tuition_80c"],
            "pdf",
            f"certificate-80c-{student.admission_no or str(student.id)[:8]}-{fy}",
        )
    return payload
