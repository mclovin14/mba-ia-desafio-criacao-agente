"""Configurações e caminhos do Residencial Aurora."""

from pathlib import Path
import os

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")

APP_NAME = "residencial_aurora"
GEMINI_MODEL = (os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite").strip()
DATA_DIR = Path(os.getenv("DATA_DIR") or (BASE_DIR / "dados")).resolve()
STORAGE_DIR = Path(os.getenv("STORAGE_DIR") or (BASE_DIR / "storage")).resolve()
CONDOMINIO_DB_PATH = Path(
    os.getenv("DB_PATH") or (STORAGE_DIR / "condominio.db")
).resolve()
SESSION_DB_PATH = Path(
    os.getenv("SESSION_DB_PATH") or (STORAGE_DIR / "sessoes.db")
).resolve()
API_HOST = (os.getenv("API_HOST") or "0.0.0.0").strip()
API_PORT = int(os.getenv("API_PORT") or "8000")
