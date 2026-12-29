"""Configurações e caminhos do Residencial Aurora."""

from pathlib import Path
import os

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")

APP_NAME = "residencial_aurora"
# O modelo vem do .env (GEMINI_MODEL). Este é o único ponto do código com um nome
# de modelo: o fallback usado quando a variável fica vazia, como no .env.example.
GEMINI_MODEL_PADRAO = "gemini-3.5-flash-lite"
GEMINI_MODEL = (os.getenv("GEMINI_MODEL") or "").strip() or GEMINI_MODEL_PADRAO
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
