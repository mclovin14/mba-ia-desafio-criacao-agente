"""Modelo Gemini compartilhado pelos agentes, com espera em caso de limite de cota."""

from google.adk.models.google_llm import Gemini
from google.genai import types

from aurora.config import GEMINI_MODEL

# No Free Tier o limite é por minuto. Em 429 (ou erro transitório 5xx), o cliente
# espera e tenta de novo (~5s, 10s, 20s, 30s, 30s), o que cobre mais de uma janela.
# A repetição é só da chamada ao modelo: nenhuma tool é executada duas vezes.
RETRY = types.HttpRetryOptions(
    attempts=6,
    initial_delay=5.0,
    max_delay=30.0,
    exp_base=2.0,
)

MODELO = Gemini(model=GEMINI_MODEL, retry_options=RETRY)
