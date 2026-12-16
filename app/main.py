import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.database import DatabaseConfigurationError, get_engine
from app.invoices import MAX_PDF_BYTES, router

app = FastAPI(title="Invoice AI Review")
logger = logging.getLogger(__name__)
static_dir = Path(__file__).with_name("static")
app.mount("/static", StaticFiles(directory=static_dir), name="static")
app.include_router(router)


@app.middleware("http")
async def limit_upload_request(request: Request, call_next):
    if request.method == "POST" and request.url.path == "/invoices":
        content_length = request.headers.get("content-length", "")
        if content_length.isdecimal() and int(content_length) > MAX_PDF_BYTES + 64 * 1024:
            return JSONResponse({"detail": "PDF exceeds 5 MiB."}, status_code=413)
    return await call_next(request)


@app.exception_handler(DatabaseConfigurationError)
@app.exception_handler(SQLAlchemyError)
async def database_unavailable(_request: Request, exc: Exception) -> JSONResponse:
    logger.warning("Invoice database unavailable (%s)", type(exc).__name__)
    return JSONResponse({"detail": "Invoice database is unavailable."}, status_code=503)


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    return FileResponse(static_dir / "index.html")


@app.get("/review/{invoice_id}", include_in_schema=False)
def review_page(invoice_id: int) -> FileResponse:
    if invoice_id < 1:
        raise HTTPException(404, "Invoice not found.")
    return FileResponse(static_dir / "index.html")


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/db", responses={503: {"description": "Database unavailable"}})
def database_health_check(response: Response) -> dict[str, str]:
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except (DatabaseConfigurationError, SQLAlchemyError) as exc:
        logger.warning("Database health check failed (%s)", type(exc).__name__)
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unavailable"}
    return {"status": "ok"}

