from os import getenv
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]


def data_dir() -> Path:
    configured = getenv("INVOICE_DATA_DIR")
    return Path(configured).resolve() if configured else PROJECT_DIR / ".local"

