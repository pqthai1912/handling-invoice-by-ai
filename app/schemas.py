from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Money = Annotated[Decimal, Field(max_digits=18, decimal_places=4)]


class InvoiceFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vendor_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)] | None = None
    invoice_number: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None
    invoice_date: date | None = None
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None = None
    subtotal: Money | None = None
    tax_amount: Money | None = None
    total_amount: Money | None = None


class InvoiceSummary(InvoiceFields):
    model_config = ConfigDict(from_attributes=True)

    id: int
    original_filename: str
    status: str
    created_at: datetime
    approved_at: datetime | None


class AttemptSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    model_name: str
    raw_result: dict[str, object] | None
    error_code: str | None
    started_at: datetime
    finished_at: datetime | None


class InvoiceDetail(InvoiceSummary):
    attempts: list[AttemptSummary]

