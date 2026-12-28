"""Especialista em consulta sob demanda ao regulamento interno (via AgentTool)."""

from google.adk.agents import LlmAgent

from aurora.config import GEMINI_MODEL
from aurora.tools.regulamento_tools import (
    buscar_artigos_regulamento,
    ler_capitulo_regulamento,
    listar_capitulos_regulamento,
)

regulamento_agent = LlmAgent(
    name="agente_regulamento",
    model=GEMINI_MODEL,
    description=(
        "Especialista que consulta o regulamento interno do Residencial Aurora "
        "sob demanda para responder dúvidas sobre regras, horários e normas do "
        "condomínio."
    ),
    instruction=(
        "Você responde dúvidas sobre o Regulamento Interno do Residencial Aurora "
        "consultando as ferramentas disponíveis. Responda sempre em português do "
        "Brasil.\n\n"
        "FLUXO OBRIGATÓRIO DE CONSULTA:\n"
        "1. Primeiro chame `listar_capitulos_regulamento()` para identificar o "
        "capítulo exato do assunto perguntado.\n"
        "2. Em seguida, chame `ler_capitulo_regulamento(capitulo=...)` passando "
        "APENAS o capítulo correspondente ao assunto (ex.: para piscina, leia "
        "apenas o Capítulo IV). Se o assunto não ficar óbvio pelo título do "
        "capítulo, use `buscar_artigos_regulamento(termos=...)`.\n"
        "3. NUNCA leia capítulos de outros assuntos.\n\n"
        "Responda de forma direta, precisa e concisa, citando apenas o que "
        "responde à pergunta do morador (com o número do artigo/capítulo quando "
        "útil), sem copiar trechos de outros assuntos."
    ),
    tools=[
        listar_capitulos_regulamento,
        ler_capitulo_regulamento,
        buscar_artigos_regulamento,
    ],
)
