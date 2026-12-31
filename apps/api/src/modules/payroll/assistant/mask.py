"""Hide bank account numbers and PAN before they reach the model, the browser, or the audit log."""

from __future__ import annotations

import re

_PAN = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b", re.IGNORECASE)
_ACCOUNT = re.compile(r"\b\d{9,18}\b")
_SENSITIVE_KEYS = {
    "pan",
    "account_number",
    "account",
    "bank_account",
    "beneficiary_account_number",
    "bene_acc_no",
}
# Signed download links are capability URLs. Digit runs inside them are not account numbers.
_CLEARTEXT_KEYS = {"url", "route"}


def mask_pan(value: str) -> str:
    text = (value or "").strip().upper()
    if len(text) <= 4:
        return "****"
    return ("*" * (len(text) - 4)) + text[-4:]


def mask_account(value: str) -> str:
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    if len(digits) <= 4:
        return "****"
    return ("*" * (len(digits) - 4)) + digits[-4:]


# Canonical UUIDs are record identifiers. Their final segment can contain digits
# that look like a bank account number, because hyphens are regex word boundaries.
_UUID = re.compile(
    r"(?<![\w-])([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?![\w-])"
)


def redact_text(value: str) -> str:
    parts = _UUID.split(value or "")
    # Capturing split alternates ordinary text (even indexes) and UUIDs (odd indexes).
    for index in range(0, len(parts), 2):
        text = _PAN.sub(lambda match: mask_pan(match.group(0)), parts[index])
        parts[index] = _ACCOUNT.sub(lambda match: mask_account(match.group(0)), text)
    return "".join(parts)


def mask_payload(value):
    if isinstance(value, dict):
        masked = {}
        for key, item in value.items():
            name = str(key).lower()
            if name in _CLEARTEXT_KEYS:
                masked[key] = item
            elif name in _SENSITIVE_KEYS and isinstance(item, str):
                masked[key] = mask_pan(item) if name == "pan" else mask_account(item)
            else:
                masked[key] = mask_payload(item)
        return masked
    if isinstance(value, list):
        return [mask_payload(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value
