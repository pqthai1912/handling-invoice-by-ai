from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from os import getenv, name as os_name
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
from unicodedata import normalize

from pypdfium2 import PdfDocument, PdfiumError

from app.schemas import InvoiceFields

PDF_LOCK = Lock()
TEXT_ENGINE = "PDFium + field rules v1"
OCR_ENGINE = "Windows OCR + field rules v1"
OCR_TIMEOUT_SECONDS = 30
MAX_TEXT_LENGTH = 60_000

FIELD_LABELS = {
    "vendor_name": ("vendor name", "vendor", "supplier", "seller", "nha cung cap", "don vi ban hang", "nguoi ban"),
    "invoice_number": ("invoice number", "invoice no.", "invoice no", "invoice #", "so hoa don"),
    "invoice_date": ("invoice date", "issue date", "date", "ngay hoa don", "ngay lap"),
    "currency": ("currency", "loai tien", "don vi tien te"),
    "subtotal": ("subtotal", "sub total", "net amount", "tien truoc thue", "cong tien hang"),
    "tax_amount": ("tax amount", "vat amount", "tax", "vat", "tien thue gtgt", "tien thue"),
    "total_amount": ("grand total", "invoice total", "total amount", "total", "tong tien thanh toan", "tong cong", "tong tien"),
}

PREFERRED_TOTAL_LABELS = {"grand total", "invoice total", "total amount", "tong tien thanh toan"}
CURRENCIES = re.compile(r"(?<![A-Z])(USD|VND|EUR|GBP|JPY|AUD|CAD|SGD|THB|KRW|CNY|CHF|HKD|INR)(?![A-Z])")
MONEY_TOKEN = re.compile(r"(?<!\d)[-−]?\d(?:[\d.,'’ \u00a0\u202f]*\d)?(?!\d)")


@dataclass(frozen=True)
class Extraction:
    model_name: str
    fields: InvoiceFields
    reading: str
    review_reason: str | None = None

    def snapshot(self) -> dict[str, object]:
        return {
            "fields": self.fields.model_dump(mode="json"),
            "text": self.reading,
            "review_reason": self.review_reason,
        }


class ExtractionFailed(Exception):
    def __init__(self, code: str, model_name: str = TEXT_ENGINE) -> None:
        super().__init__(code)
        self.code = code
        self.model_name = model_name


def validate_pdf(data: bytes) -> None:
    with PDF_LOCK, PdfDocument(data) as document:
        if len(document) != 1:
            raise ValueError("Upload a PDF with exactly one page.")


def extract_invoice(path: Path) -> Extraction:
    try:
        with PDF_LOCK, PdfDocument(path) as document, closing(document[0]) as page:
            with closing(page.get_textpage()) as text_page:
                reading = text_page.get_text_bounded().strip()[:MAX_TEXT_LENGTH]
            if reading:
                return Extraction(TEXT_ENGINE, parse_invoice(reading), reading)
            if os_name != "nt":
                return Extraction(TEXT_ENGINE, InvoiceFields(), "", "ocr_unavailable")
            image_bytes = render_page(page)
    except (PdfiumError, OSError, ValueError) as exc:
        raise ExtractionFailed("document_read_failed") from exc

    reading = read_windows_ocr(image_bytes)
    reason = None if reading else "no_readable_text"
    return Extraction(OCR_ENGINE, parse_invoice(reading), reading, reason)


def render_page(page) -> bytes:
    width, height = page.get_size()
    scale = min(2.5, 2300 / max(width, height, 1))
    output = BytesIO()
    with closing(page.render(scale=scale)) as bitmap:
        bitmap.to_pil().save(output, format="PNG")
    return output.getvalue()


def render_pdf(path: Path) -> bytes:
    with PDF_LOCK, PdfDocument(path) as document, closing(document[0]) as page:
        return render_page(page)


def read_windows_ocr(image_bytes: bytes) -> str:
    script = Path(__file__).with_name("windows_ocr.ps1")
    executable = Path(getenv("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        with TemporaryDirectory(prefix="invoice-text-") as temporary:
            image = Path(temporary) / "page.png"
            image.write_bytes(image_bytes)
            result = subprocess.run(
                [str(executable), "-NoProfile", "-NonInteractive", "-File", str(script), str(image)],
                capture_output=True,
                check=True,
                timeout=OCR_TIMEOUT_SECONDS,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
    except subprocess.TimeoutExpired as exc:
        raise ExtractionFailed("ocr_timeout", OCR_ENGINE) from exc
    except (subprocess.CalledProcessError, OSError) as exc:
        raise ExtractionFailed("ocr_unavailable", OCR_ENGINE) from exc
    return result.stdout.decode("utf-8-sig", errors="replace").strip()[:MAX_TEXT_LENGTH]


def normalize_label(value: str) -> str:
    value = normalize("NFC", value).lower().replace("đ", "d")
    return "".join(char for char in normalize("NFD", value) if not "\u0300" <= char <= "\u036f")


def get_field_values(reading: str) -> dict[str, str]:
    labels = sorted(
        ((alias, field) for field, aliases in FIELD_LABELS.items() for alias in aliases),
        key=lambda item: len(item[0]),
        reverse=True,
    )
    values: dict[str, str] = {}
    ranks: dict[str, int] = {}
    for line in reading.splitlines():
        current = normalize("NFC", line.strip())
        normalized = normalize_label(current)
        for alias, field in labels:
            match = re.match(re.escape(alias) + r"(?:\s*[:：=]\s*|\s+)(?=\S)", normalized)
            if match is None:
                continue
            rank = 2 if alias in PREFERRED_TOTAL_LABELS else 1
            if rank >= ranks.get(field, 0):
                values[field] = current[match.end():].strip()
                ranks[field] = rank
            break
    return values


def parse_date(value: str, currency: str | None) -> date | None:
    formats = ["%Y-%m-%d", "%Y/%m/%d", "%d.%m.%Y"]
    if currency == "USD":
        formats.extend(("%m/%d/%Y", "%d/%m/%Y", "%m-%d-%Y", "%d-%m-%Y"))
    else:
        formats.extend(("%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y"))
    for format_string in formats:
        try:
            return datetime.strptime(value, format_string).date()
        except ValueError:
            continue
    return None


def parse_currency(value: str) -> str | None:
    match = CURRENCIES.search(value.upper())
    if match:
        return match.group(1)
    for symbol, code in (("₫", "VND"), ("€", "EUR"), ("£", "GBP"), ("US$", "USD")):
        if symbol in value:
            return code
    return None


def parse_money(value: str) -> Decimal | None:
    if "%" in value:
        return None
    tokens = MONEY_TOKEN.findall(value)
    if len(tokens) != 1:
        return None
    raw = re.sub(r"['’\s]", "", tokens[0]).replace("−", "-")
    digits = raw.lstrip("-")
    if "," in digits and "." in digits:
        decimal_separator = "," if digits.rindex(",") > digits.rindex(".") else "."
        group_separator = "." if decimal_separator == "," else ","
        raw = raw.replace(group_separator, "").replace(decimal_separator, ".")
    elif "," in digits or "." in digits:
        separator = "," if "," in digits else "."
        groups = digits.split(separator)
        if len(groups[-1]) == 3 and all(len(group) == 3 for group in groups[1:]):
            raw = raw.replace(separator, "")
        elif len(groups) == 2:
            raw = raw.replace(separator, ".")
        else:
            return None
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        return None
    if amount.adjusted() > 13 or amount.as_tuple().exponent < -4:
        return None
    if "(" in value and ")" in value:
        return -abs(amount)
    return amount


def parse_invoice(reading: str) -> InvoiceFields:
    values = get_field_values(reading)
    currency = parse_currency(values.get("currency", ""))
    if currency is None:
        currency = parse_currency(values.get("total_amount", ""))
    return InvoiceFields(
        vendor_name=values.get("vendor_name", "")[:255] or None,
        invoice_number=values.get("invoice_number", "")[:100] or None,
        invoice_date=parse_date(values.get("invoice_date", ""), currency),
        currency=currency,
        subtotal=parse_money(values.get("subtotal", "")),
        tax_amount=parse_money(values.get("tax_amount", "")),
        total_amount=parse_money(values.get("total_amount", "")),
    )



