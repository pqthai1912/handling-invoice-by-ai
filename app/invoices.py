from datetime import UTC, datetime, timedelta
from pathlib import Path
import re
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from pypdfium2 import PdfiumError
from sqlalchemy import exists, or_, select, update
from sqlalchemy.orm import Session

from app.database import get_engine
from app.extraction import ExtractionFailed, extract_invoice, render_pdf, validate_pdf
from app.models import ExtractionAttempt, Invoice
from app.schemas import AttemptSummary, InvoiceDetail, InvoiceFields, InvoiceSummary
from app.settings import data_dir

router = APIRouter(prefix="/invoices", tags=["invoices"])
MAX_PDF_BYTES = 5 * 1024 * 1024
EXTRACTION_LEASE = timedelta(minutes=2)
REQUIRED_FIELDS = ("vendor_name", "invoice_number", "invoice_date", "currency", "total_amount")


def get_session():
    with Session(get_engine(), expire_on_commit=False) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def require_invoice(invoice_id: int, session: Session) -> Invoice:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(404, "Invoice not found.")
    return invoice


def require_document(invoice: Invoice) -> Path:
    key = invoice.storage_key
    if not re.fullmatch(r"[\w.-]+\.pdf", key):
        raise HTTPException(404, "Original PDF not found.")
    path = data_dir() / "uploads" / key
    if not path.is_file():
        raise HTTPException(404, "Original PDF not found.")
    return path


def invoice_detail(invoice: Invoice, session: Session) -> InvoiceDetail:
    attempts = session.scalars(
        select(ExtractionAttempt)
        .where(ExtractionAttempt.invoice_id == invoice.id)
        .order_by(ExtractionAttempt.id.desc())
    )
    return InvoiceDetail(
        **InvoiceSummary.model_validate(invoice).model_dump(),
        attempts=[AttemptSummary.model_validate(attempt) for attempt in attempts],
    )


@router.post("", response_model=InvoiceSummary, status_code=status.HTTP_201_CREATED)
def upload_invoice(
    response: Response,
    file: Annotated[UploadFile, File(description="Single-page PDF up to 5 MiB")],
    session: SessionDep,
) -> Invoice:
    data = file.file.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise HTTPException(413, "PDF exceeds 5 MiB.")
    if not data:
        raise HTTPException(422, "The upload is empty.")
    if not data.startswith(b"%PDF-"):
        raise HTTPException(415, "Upload a PDF document.")
    try:
        validate_pdf(data)
    except PdfiumError as exc:
        raise HTTPException(422, "The PDF is damaged or requires a password.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    original_name = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    original_name = "".join(char for char in original_name if char.isprintable()).strip()
    key = f"{uuid4().hex}.pdf"
    folder = data_dir() / "uploads"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / key
    invoice = Invoice(original_filename=original_name[:255] or "invoice.pdf", storage_key=key)
    try:
        with path.open("xb") as destination:
            destination.write(data)
    except FileExistsError:
        raise
    except OSError:
        path.unlink(missing_ok=True)
        raise

    try:
        session.add(invoice)
        session.flush()
        session.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise

    response.headers["Location"] = f"/invoices/{invoice.id}"
    return invoice


@router.get("", response_model=list[InvoiceSummary])
def list_invoices(
    session: SessionDep, before: Annotated[int | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[Invoice]:
    query = select(Invoice).order_by(Invoice.id.desc()).limit(limit)
    if before is not None:
        query = query.where(Invoice.id < before)
    return list(session.scalars(query))


@router.get("/{invoice_id}", response_model=InvoiceDetail)
def get_invoice(invoice_id: int, session: SessionDep) -> InvoiceDetail:
    return invoice_detail(require_invoice(invoice_id, session), session)


@router.get("/{invoice_id}/document")
def get_document(invoice_id: int, session: SessionDep) -> FileResponse:
    invoice = require_invoice(invoice_id, session)
    return FileResponse(
        require_document(invoice),
        filename=invoice.original_filename,
        media_type="application/pdf",
        content_disposition_type="inline",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/{invoice_id}/preview")
def get_preview(invoice_id: int, session: SessionDep) -> Response:
    path = require_document(require_invoice(invoice_id, session))
    try:
        preview = render_pdf(path)
    except (PdfiumError, OSError, ValueError) as exc:
        raise HTTPException(422, "The PDF preview could not be generated.") from exc
    return Response(preview, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/{invoice_id}/extract", response_model=InvoiceDetail)
def request_extraction(invoice_id: int, session: SessionDep) -> InvoiceDetail:
    source = require_document(require_invoice(invoice_id, session))
    now = utcnow()
    expired = exists().where(
        ExtractionAttempt.invoice_id == Invoice.id,
        ExtractionAttempt.status == "processing",
        ExtractionAttempt.started_at < now - EXTRACTION_LEASE,
    )
    claimed = session.execute(
        update(Invoice)
        .where(
            Invoice.id == invoice_id,
            or_(
                Invoice.status.in_(("uploaded", "failed")),
                (Invoice.status == "processing") & expired,
            ),
        )
        .values(status="processing")
    )
    if claimed.rowcount != 1:
        raise HTTPException(409, "Extraction is already running or this invoice is ready for review.")
    session.execute(
        update(ExtractionAttempt)
        .where(ExtractionAttempt.invoice_id == invoice_id, ExtractionAttempt.status == "processing")
        .values(status="failed", error_code="interrupted", finished_at=now)
    )
    attempt = ExtractionAttempt(
        invoice_id=invoice_id, status="processing", model_name="Local extraction", started_at=now,
    )
    session.add(attempt)
    session.commit()

    try:
        result = extract_invoice(source)
    except ExtractionFailed as exc:
        invoice_values = {"status": "failed"}
        attempt_values = {"status": "failed", "model_name": exc.model_name, "error_code": exc.code}
    else:
        invoice_values = {"status": "needs_review", **result.fields.model_dump()}
        attempt_values = {"status": "succeeded", "model_name": result.model_name, "raw_result": result.snapshot()}

    active_attempt = exists().where(ExtractionAttempt.id == attempt.id, ExtractionAttempt.status == "processing")
    finalized = session.execute(
        update(Invoice)
        .where(Invoice.id == invoice_id, Invoice.status == "processing", active_attempt)
        .values(**invoice_values)
    )
    if finalized.rowcount != 1:
        raise HTTPException(409, "This extraction has been superseded.")
    session.execute(
        update(ExtractionAttempt).where(ExtractionAttempt.id == attempt.id)
        .values(**attempt_values, finished_at=utcnow())
    )
    session.commit()
    return invoice_detail(require_invoice(invoice_id, session), session)


@router.patch("/{invoice_id}", response_model=InvoiceDetail)
def update_invoice(invoice_id: int, fields: InvoiceFields, session: SessionDep) -> InvoiceDetail:
    require_invoice(invoice_id, session)
    values = fields.model_dump(exclude_unset=True)
    if not values:
        raise HTTPException(422, "Provide at least one field to save.")
    updated = session.execute(
        update(Invoice).where(Invoice.id == invoice_id, Invoice.status == "needs_review").values(**values)
    )
    if updated.rowcount != 1:
        raise HTTPException(409, "Only invoices awaiting review can be edited.")
    session.commit()
    return invoice_detail(require_invoice(invoice_id, session), session)


@router.post("/{invoice_id}/approve", response_model=InvoiceDetail)
def approve_invoice(invoice_id: int, session: SessionDep, fields: InvoiceFields | None = None) -> InvoiceDetail:
    invoice = require_invoice(invoice_id, session)
    if invoice.status != "needs_review":
        raise HTTPException(409, "Only invoices awaiting review can be approved.")
    values = fields.model_dump(exclude_unset=True) if fields is not None else {}
    missing = [field for field in REQUIRED_FIELDS if values.get(field, getattr(invoice, field)) in (None, "")]
    if missing:
        raise HTTPException(422, f"Complete these fields before approving: {', '.join(missing)}.")
    # A concurrent partial edit must not clear a required field between validation and approval.
    required = [getattr(Invoice, field).is_not(None) for field in REQUIRED_FIELDS if field not in values]
    approved = session.execute(
        update(Invoice)
        .where(Invoice.id == invoice_id, Invoice.status == "needs_review", *required)
        .values(**values, status="approved", approved_at=utcnow())
    )
    if approved.rowcount != 1:
        raise HTTPException(409, "This invoice changed during approval. Reload it and try again.")
    session.commit()
    return invoice_detail(require_invoice(invoice_id, session), session)


