"""Input validation and money formatting. Money is integer cents internally; never floats, never rounded."""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

CURRENCIES = {"USD", "EUR", "GBP", "SGD", "HKD", "CNY"}  # all have 2 minor digits
MAX_AMOUNT = Decimal("1000000000.00")  # larger single amounts are almost always typos
CENT = Decimal("0.01")
RESERVED_PREFIX = "reversal-of-"  # system-generated ids for reversal entries


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


def check_currency(v: str) -> str:
    if v not in CURRENCIES:
        raise ValueError(f"unknown currency; allowed: {', '.join(sorted(CURRENCIES))}")
    return v


def format_minor(minor: int) -> str:
    sign = "-" if minor < 0 else ""
    return f"{sign}{abs(minor) // 100}.{abs(minor) % 100:02d}"


class EntryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")  # e.g. a smuggled firm_id is rejected

    client_ref: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    type: Literal["deposit", "withdrawal", "fee"]
    amount: Decimal
    currency: str
    effective_date: date
    external_id: str = Field(min_length=1, max_length=128)

    @field_validator("amount", mode="before")
    @classmethod
    def _no_bool(cls, v: Any) -> Any:
        if isinstance(v, bool):
            raise ValueError("amount must be a number")
        return v

    @field_validator("amount")
    @classmethod
    def _amount(cls, v: Decimal) -> Decimal:
        if not v.is_finite():
            raise ValueError("amount must be a finite number")
        if v <= 0:
            raise ValueError("amount must be greater than 0 (direction comes from type)")
        try:
            if v != v.quantize(CENT):
                raise ValueError("amount must have at most 2 decimal places (never rounded)")
        except InvalidOperation:
            raise ValueError("amount is too large")
        if v > MAX_AMOUNT:
            raise ValueError("amount exceeds the 1,000,000,000.00 single-entry limit")
        return v

    @field_validator("external_id")
    @classmethod
    def _not_reserved(cls, v: str) -> str:
        if v.startswith(RESERVED_PREFIX):
            raise ValueError(f"external_id prefix {RESERVED_PREFIX!r} is reserved for reversals")
        return v

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        return check_currency(v)

    @field_validator("effective_date")
    @classmethod
    def _not_future(cls, v: date) -> date:
        if v > utc_today():
            raise ValueError("effective_date cannot be in the future")
        return v

    @property
    def amount_minor(self) -> int:
        return int(self.amount * 100)


class ImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[Any] = Field(max_length=5000)


class ClosePeriodIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    through: date


class ReconcileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currency: str
    custodian_balance: Decimal  # may be negative; never rounded
    as_of: date | None = None

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str) -> str:
        return check_currency(v)

    @field_validator("custodian_balance")
    @classmethod
    def _balance(cls, v: Decimal) -> Decimal:
        if not v.is_finite() or abs(v) > MAX_AMOUNT * 1000:
            raise ValueError("custodian_balance out of range")
        if v != v.quantize(CENT):
            raise ValueError("custodian_balance must have at most 2 decimal places (never rounded)")
        return v


class ReverseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=500)


def entry_out(e) -> dict:
    return {
        "id": e.id,
        "client_ref": e.client_ref,
        "type": e.type,
        "amount": format_minor(e.amount_minor),
        "currency": e.currency,
        "effective_date": e.effective_date.isoformat(),
        "external_id": e.external_id,
        "reverses_id": e.reverses_id,
        "reason": e.reason,
        "possible_duplicate_of": e.possible_duplicate_of,
        "created_by": e.created_by,
        "created_at": e.created_at.isoformat() + "Z",
    }
