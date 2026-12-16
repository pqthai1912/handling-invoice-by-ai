# Invoice OCR and review

A local FastAPI workbench for PDF invoices. The extractor reads embedded text with PDFium and uses Windows OCR for scans. Review fields against the document, correct errors and approve the invoice. SQLAlchemy stores invoice state and extraction attempts in SQLite or MySQL.

## Local demo on Windows

Run these commands in PowerShell with Python 3.12 and Windows OCR language support.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m scripts.generate_samples
.\scripts\start-local.ps1
```

Open http://127.0.0.1:8011 and upload `.local/samples/clear.pdf`. Select **Extract fields**, verify all seven fields against the PDF and keep the correct invoice number 000184 before approving. Use synthetic files and keep the service on loopback.

## Verification

Run `.\.venv\Scripts\python.exe -m pytest -q`. Tests cover PDF validation, field parsing, concurrent claims, retries and approval. The [Vietnamese guide](README.vi.md) covers MySQL, migrations and troubleshooting. Keep credentials in an untracked .env file.
