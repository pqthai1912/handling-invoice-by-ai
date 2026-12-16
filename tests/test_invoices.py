from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Event

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import database, invoices, main
from app.extraction import ExtractionFailed, parse_invoice
from app.models import Base, ExtractionAttempt
from scripts.generate_samples import SAMPLES, make_pdf


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("INVOICE_DB", "sqlite")
    monkeypatch.setenv("INVOICE_DATA_DIR", str(tmp_path))
    database.get_engine.cache_clear()
    engine = database.get_engine()
    Base.metadata.create_all(engine)
    with TestClient(main.app) as client:
        yield client
    engine.dispose()
    database.get_engine.cache_clear()


def upload(client, data, filename="invoice.pdf"):
    return client.post("/invoices", files={"file": (filename, data, "application/pdf")})


def test_upload_extract_edit_and_approve(app_client):
    pdf = make_pdf(SAMPLES["clear"])
    uploaded = upload(app_client, pdf, "../northwind.pdf")
    assert uploaded.status_code == 201
    assert uploaded.json()["original_filename"] == "northwind.pdf"
    assert uploaded.json()["status"] == "uploaded"
    url = uploaded.headers["Location"]
    document = app_client.get(url + "/document")
    assert document.content == pdf
    assert document.headers["content-disposition"].startswith("inline")
    assert app_client.get(url + "/preview").content.startswith(b"\x89PNG")
    assert app_client.post(url + "/approve").status_code == 409

    extracted = app_client.post(url + "/extract").json()
    assert extracted["status"] == "needs_review"
    assert extracted["invoice_number"] == "000184"
    assert Decimal(extracted["total_amount"]) == Decimal("1350.00")
    proposal = extracted["attempts"][0]["raw_result"]
    assert proposal["fields"]["invoice_number"] == "000184"
    assert "Northwind Parts" in proposal["text"]

    edited = app_client.patch(url, json={"invoice_number": "000185", "tax_amount": None})
    assert edited.status_code == 200
    assert edited.json()["invoice_number"] == "000185"
    assert edited.json()["tax_amount"] is None

    approved = app_client.post(url + "/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["approved_at"]
    assert approved.json()["attempts"][0]["raw_result"] == proposal
    assert app_client.patch(url, json={"invoice_number": "change"}).status_code == 409
    assert app_client.post(url + "/extract").status_code == 409
    assert app_client.get("/invoices").json()[0]["invoice_number"] == "000185"
    assert app_client.get(url).json()["status"] == "approved"


@pytest.mark.parametrize(
    ("data", "expected"), [
        (b"", 422),
        (b"Not a PDF", 415),
        (b"%PDF-1.7\nBroken", 422),
        (b"x" * (invoices.MAX_PDF_BYTES + 1), 413),
        (b"x" * (invoices.MAX_PDF_BYTES + 65_537), 413),
        (make_pdf(("One",), ("Two",)), 422),
    ],
)
def test_rejected_upload_leaves_no_record_or_document(app_client, data, expected):
    assert upload(app_client, data).status_code == expected
    assert app_client.get("/invoices").json() == []
    assert not list((invoices.data_dir() / "uploads").glob("*.pdf"))


def test_approval_requires_fields_and_can_update_atomically(app_client):
    url = upload(app_client, make_pdf(("Vendor: Northwind Parts",))).headers["Location"]
    assert app_client.post(url + "/extract").json()["status"] == "needs_review"
    assert app_client.post(url + "/approve").status_code == 422
    assert app_client.get(url).json()["status"] == "needs_review"
    invalid = app_client.patch(url, json={"total_amount": "1.12345"})
    assert invalid.status_code == 422
    approved = app_client.post(url + "/approve", json={
        "invoice_number": "0001", "invoice_date": "2026-11-20", "currency": "USD", "total_amount": "0",
    })
    assert approved.status_code == 200
    assert approved.json()["invoice_number"] == "0001"
    assert approved.json()["status"] == "approved"


@pytest.mark.parametrize(
    ("sample", "expected"), [
        ("clear", {"vendor_name": "Northwind Parts", "invoice_number": "000184", "invoice_date": "2026-11-20",
          "currency": "USD", "subtotal": Decimal("1250"), "tax_amount": Decimal("100"), "total_amount": Decimal("1350")}),
        ("no-tax", {"vendor_name": "Harbor Records", "invoice_number": "000022", "invoice_date": "2026-12-01",
          "currency": "EUR", "subtotal": None, "tax_amount": None, "total_amount": Decimal("92.50")}),
        ("competing-totals", {"vendor_name": "Bridge Stationery", "invoice_number": "000790", "invoice_date": "2026-12-03",
          "currency": "VND", "subtotal": Decimal("100000"), "tax_amount": Decimal("10000"), "total_amount": Decimal("110000")}),
    ],
)
def test_native_extraction_samples(tmp_path, sample, expected):
    path = tmp_path / (sample + ".pdf")
    path.write_bytes(make_pdf(SAMPLES[sample]))
    result = invoices.extract_invoice(path)
    assert result.fields.model_dump(mode="json")["invoice_date"] == expected["invoice_date"]
    assert result.fields.model_dump(exclude={"invoice_date"}) == {key: value for key, value in expected.items() if key != "invoice_date"}


def test_vietnamese_terms_and_amounts():
    reading = (
        "Đơn vị bán hàng: Công ty Minh Việt\nSố hóa đơn: 0008\nNgày lập: 20/11/2026\n"
        "Đơn vị tiền tệ: VND\nCộng tiền hàng: 200.000\nVAT: 10%\nTổng tiền thanh toán: 220.000 ₫"
    )
    result = parse_invoice(reading)
    assert result.vendor_name == "Công ty Minh Việt"
    assert result.invoice_number == "0008"
    assert result.invoice_date.isoformat() == "2026-11-20"
    assert result.currency == "VND"
    assert result.tax_amount is None
    assert result.total_amount == Decimal("220000")


def test_failed_extraction_can_retry_without_overwriting_attempt(app_client, monkeypatch):
    url = upload(app_client, make_pdf(SAMPLES["clear"])).headers["Location"]
    real_extract = invoices.extract_invoice

    def fail_on_first_attempt(_source):
        raise ExtractionFailed("ocr_timeout")

    monkeypatch.setattr(invoices, "extract_invoice", fail_on_first_attempt)
    failed = app_client.post(url + "/extract").json()
    assert failed["status"] == "failed"
    assert failed["attempts"][0]["error_code"] == "ocr_timeout"
    monkeypatch.setattr(invoices, "extract_invoice", real_extract)

    retried = app_client.post(url + "/extract").json()
    assert retried["status"] == "needs_review"
    assert [attempt["status"] for attempt in retried["attempts"]] == ["succeeded", "failed"]


def test_concurrent_extraction_claims_only_one_worker(app_client, monkeypatch):
    url = upload(app_client, make_pdf(SAMPLES["clear"])).headers["Location"]
    real_extract = invoices.extract_invoice
    started = Event()
    release = Event()

    def hold_first_attempt(source):
        started.set()
        assert release.wait(timeout=8)
        return real_extract(source)

    monkeypatch.setattr(invoices, "extract_invoice", hold_first_attempt)

    with ThreadPoolExecutor() as workers:
        first = workers.submit(app_client.post, url + "/extract")
        try:
            assert started.wait(timeout=8)
            assert app_client.post(url + "/extract").status_code == 409
            assert app_client.get(url).json()["status"] == "processing"
        finally:
            release.set()
        assert first.result(timeout=8).json()["status"] == "needs_review"
    assert len(app_client.get(url).json()["attempts"]) == 1


def test_expired_attempt_can_retry_and_cannot_replace_new_result(app_client, monkeypatch):
    url = upload(app_client, make_pdf(SAMPLES["clear"])).headers["Location"]
    real_extract = invoices.extract_invoice
    started = Event()
    release = Event()

    def process(source):
        if not started.is_set():
            started.set()
            assert release.wait(timeout=8)
        return real_extract(source)

    monkeypatch.setattr(invoices, "extract_invoice", process)

    with ThreadPoolExecutor() as workers:
        first = workers.submit(app_client.post, url + "/extract")
        try:
            assert started.wait(timeout=8)
            with Session(database.get_engine()) as session:
                attempt = session.scalar(select(ExtractionAttempt))
                attempt.started_at = invoices.utcnow() - invoices.EXTRACTION_LEASE - timedelta(seconds=1)
                session.commit()
            assert app_client.post(url + "/extract").json()["status"] == "needs_review"
        finally:
            release.set()
        assert first.result(timeout=8).status_code == 409
    attempts = app_client.get(url).json()["attempts"]
    assert attempts[0]["status"] == "succeeded"
    assert attempts[1]["error_code"] == "interrupted"




def test_manual_correction_preserves_extracted_number(app_client):
    url = upload(app_client, make_pdf(SAMPLES["clear"])).headers["Location"]
    assert app_client.post(url + "/extract").status_code == 200
    assert app_client.patch(url, json={"invoice_number": "000185"}).status_code == 200
    saved = app_client.get(url).json()
    assert saved["invoice_number"] == "000185"
    assert saved["attempts"][0]["raw_result"]["fields"]["invoice_number"] == "000184"
