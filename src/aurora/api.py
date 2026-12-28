"""API FastAPI do assistente virtual do Residencial Aurora."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
import uvicorn

from aurora import db
from aurora.config import API_HOST, API_PORT
from aurora.runtime import (
    AuroraRuntime,
    ConfirmationNotPendingError,
    SessionNotFoundError,
)
from aurora.schemas import (
    CriarSessaoRequest,
    CriarSessaoResponse,
    EnviarMensagemRequest,
    ReservaVerificacaoSchema,
    ResponderConfirmacaoRequest,
    RespostaConversaSchema,
    VisitanteVerificacaoSchema,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.garantir_banco_inicializado()
    app.state.runtime = AuroraRuntime()
    yield


app = FastAPI(
    title="Residencial Aurora — Assistente Virtual",
    version="0.1.0",
    lifespan=lifespan,
)


def _obter_runtime(request: Request) -> AuroraRuntime:
    return request.app.state.runtime


@app.post(
    "/sessoes",
    response_model=CriarSessaoResponse,
    status_code=status.HTTP_201_CREATED,
)
async def criar_sessao(
    body: CriarSessaoRequest, request: Request
) -> CriarSessaoResponse:
    runtime = _obter_runtime(request)
    session_id = await runtime.criar_sessao(body.apartamento)
    return CriarSessaoResponse(session_id=session_id)


@app.post(
    "/sessoes/{session_id}/mensagens",
    response_model=RespostaConversaSchema,
    status_code=status.HTTP_200_OK,
)
async def enviar_mensagem(
    session_id: str, body: EnviarMensagemRequest, request: Request
) -> dict[str, Any]:
    runtime = _obter_runtime(request)
    try:
        return await runtime.enviar_mensagem(session_id, body.texto)
    except SessionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sessão não encontrada.",
        ) from exc


@app.post(
    "/sessoes/{session_id}/confirmacoes",
    response_model=RespostaConversaSchema,
    status_code=status.HTTP_200_OK,
)
async def responder_confirmacao(
    session_id: str, body: ResponderConfirmacaoRequest, request: Request
) -> dict[str, Any]:
    runtime = _obter_runtime(request)
    try:
        return await runtime.responder_confirmacao(
            session_id, body.id, body.confirmado
        )
    except SessionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sessão não encontrada.",
        ) from exc
    except ConfirmationNotPendingError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Não existe confirmação pendente com esse id nesta sessão.",
        ) from exc


@app.get(
    "/sessoes/{session_id}/eventos",
    status_code=status.HTTP_200_OK,
)
async def listar_eventos(session_id: str, request: Request) -> list[dict[str, Any]]:
    runtime = _obter_runtime(request)
    try:
        return await runtime.listar_eventos(session_id)
    except SessionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sessão não encontrada.",
        ) from exc


@app.get(
    "/apartamentos/{apartamento}/reservas",
    response_model=list[ReservaVerificacaoSchema],
    status_code=status.HTTP_200_OK,
)
async def listar_reservas_apartamento(
    apartamento: str,
) -> list[dict[str, str]]:
    return db.listar_reservas_apartamento(apartamento.strip())


@app.get(
    "/apartamentos/{apartamento}/visitantes",
    response_model=list[VisitanteVerificacaoSchema],
    status_code=status.HTTP_200_OK,
)
async def listar_visitantes_apartamento(
    apartamento: str,
) -> list[dict[str, str]]:
    return db.listar_visitantes_apartamento(apartamento.strip())


def run() -> None:
    """Ponto de entrada CLI (`uv run api`)."""
    uvicorn.run(
        "aurora.api:app",
        host=API_HOST,
        port=API_PORT,
        reload=False,
    )
