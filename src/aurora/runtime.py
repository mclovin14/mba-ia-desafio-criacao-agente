"""Runtime ADK: Runner, SqliteSessionService, confirmações HITL e retomada."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from google.adk.flows.llm_flows.functions import (
    REQUEST_CONFIRMATION_FUNCTION_CALL_NAME,
)
from google.adk.runners import Runner
from google.adk.sessions.session import Session
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types

from aurora.agents.root_agent import aurora_app
from aurora.config import APP_NAME, SESSION_DB_PATH


@dataclass
class PendingConfirmation:
    id: str
    acao: str
    detalhes: dict[str, Any]
    invocation_id: str
    payload: dict[str, Any]


class SessionNotFoundError(Exception):
    """Lançada quando a sessão solicitada não existe."""


class ConfirmationNotPendingError(Exception):
    """Lançada quando o id de confirmação não está pendente na sessão."""


def _preparar_sqlite_wal(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=15.0)
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA busy_timeout = 15000;")
    finally:
        conn.close()


def extrair_confirmacoes_pendentes(session: Session) -> dict[str, PendingConfirmation]:
    """Deriva as confirmações pendentes exclusivamente dos eventos persistidos na sessão."""
    pendentes: dict[str, PendingConfirmation] = {}

    for event in session.events:
        content = getattr(event, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            fc = getattr(part, "function_call", None)
            if (
                fc
                and fc.name == REQUEST_CONFIRMATION_FUNCTION_CALL_NAME
                and fc.id
            ):
                args = fc.args or {}
                orig = (
                    args.get("originalFunctionCall")
                    or args.get("original_function_call")
                    or {}
                )
                tc = (
                    args.get("toolConfirmation")
                    or args.get("tool_confirmation")
                    or {}
                )
                tc_payload = tc.get("payload") or {}
                if not isinstance(tc_payload, dict):
                    tc_payload = {}

                orig_name = orig.get("name") or tc_payload.get("acao") or "acao"
                orig_args = orig.get("args") or {}

                detalhes = tc_payload.get("detalhes")
                if not isinstance(detalhes, dict) or not detalhes:
                    detalhes = dict(orig_args) if isinstance(orig_args, dict) else {}

                pendentes[fc.id] = PendingConfirmation(
                    id=fc.id,
                    acao=str(tc_payload.get("acao") or orig_name),
                    detalhes=detalhes,
                    invocation_id=event.invocation_id,
                    payload=tc_payload,
                )

            fr = getattr(part, "function_response", None)
            if (
                fr
                and fr.name == REQUEST_CONFIRMATION_FUNCTION_CALL_NAME
                and fr.id
            ):
                pendentes.pop(fr.id, None)

    return pendentes


def extrair_texto_resposta(eventos_turno: list[Any]) -> str:
    """Extrai o texto final do modelo a partir dos eventos emitidos no turno."""
    textos_finais: list[str] = []
    textos_modelo: list[str] = []

    for event in eventos_turno:
        content = getattr(event, "content", None)
        if not content or getattr(content, "role", None) != "model":
            continue
        partes_texto = [
            part.text.strip()
            for part in (getattr(content, "parts", None) or [])
            if getattr(part, "text", None)
            and not getattr(part, "thought", False)
            and part.text.strip()
        ]
        if not partes_texto:
            continue
        bloco = "\n".join(partes_texto)
        textos_modelo.append(bloco)
        is_final = getattr(event, "is_final_response", None)
        if callable(is_final) and is_final():
            textos_finais.append(bloco)

    if textos_finais:
        return "\n".join(textos_finais)
    if textos_modelo:
        return textos_modelo[-1]
    return ""


def _serializar_pendentes(
    pendentes: dict[str, PendingConfirmation],
) -> list[dict[str, Any]]:
    return [
        {
            "id": p.id,
            "acao": p.acao,
            "detalhes": p.detalhes,
        }
        for p in pendentes.values()
    ]


class AuroraRuntime:
    """Gerencia sessões persistidas, execução do ADK Runner e confirmações HITL."""

    def __init__(self, session_db_path: Path | None = None, app=None) -> None:
        self.session_db_path = (session_db_path or SESSION_DB_PATH).resolve()
        _preparar_sqlite_wal(self.session_db_path)
        self.app = app or aurora_app
        self.session_service = SqliteSessionService(db_path=str(self.session_db_path))
        self.runner = Runner(
            app=self.app,
            session_service=self.session_service,
        )
        self._session_locks: dict[str, asyncio.Lock] = {}

    def _get_session_lock(self, session_id: str) -> asyncio.Lock:
        lock = self._session_locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[session_id] = lock
        return lock

    async def criar_sessao(self, apartamento: str) -> str:
        session_id = str(uuid.uuid4())
        await self.session_service.create_session(
            app_name=APP_NAME,
            user_id=session_id,
            session_id=session_id,
            state={"apartamento": apartamento.strip()},
        )
        return session_id

    async def obter_sessao(self, session_id: str) -> Session | None:
        return await self.session_service.get_session(
            app_name=APP_NAME,
            user_id=session_id,
            session_id=session_id,
        )

    async def enviar_mensagem(self, session_id: str, texto: str) -> dict[str, Any]:
        lock = self._get_session_lock(session_id)
        async with lock:
            sessao = await self.obter_sessao(session_id)
            if sessao is None:
                raise SessionNotFoundError(f"Sessão não encontrada: {session_id}")

            mensagem = types.Content(
                role="user",
                parts=[types.Part(text=texto)],
            )
            eventos_turno: list[Any] = []
            async for event in self.runner.run_async(
                user_id=session_id,
                session_id=session_id,
                new_message=mensagem,
            ):
                eventos_turno.append(event)

            sessao_atualizada = await self.obter_sessao(session_id)
            pendentes = (
                extrair_confirmacoes_pendentes(sessao_atualizada)
                if sessao_atualizada is not None
                else {}
            )
            return {
                "resposta": extrair_texto_resposta(eventos_turno),
                "confirmacoes_pendentes": _serializar_pendentes(pendentes),
            }

    async def responder_confirmacao(
        self, session_id: str, confirmation_id: str, confirmado: bool
    ) -> dict[str, Any]:
        lock = self._get_session_lock(session_id)
        async with lock:
            sessao = await self.obter_sessao(session_id)
            if sessao is None:
                raise SessionNotFoundError(f"Sessão não encontrada: {session_id}")

            pendentes = extrair_confirmacoes_pendentes(sessao)
            pendente = pendentes.get(confirmation_id)
            if pendente is None:
                raise ConfirmationNotPendingError(
                    "Não existe confirmação pendente com esse id nesta sessão."
                )

            # Formato validado diretamente em ToolConfirmation.from_response_dict
            # (ConfigDict extra='forbid'): apenas confirmed/payload/hint são aceitos.
            confirmation_content = types.Content(
                role="user",
                parts=[
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=pendente.id,
                            name=REQUEST_CONFIRMATION_FUNCTION_CALL_NAME,
                            response={
                                "confirmed": bool(confirmado),
                                "payload": pendente.payload,
                            },
                        )
                    )
                ],
            )
            eventos_turno: list[Any] = []
            async for event in self.runner.run_async(
                user_id=session_id,
                session_id=session_id,
                invocation_id=pendente.invocation_id,
                new_message=confirmation_content,
            ):
                eventos_turno.append(event)

            sessao_atualizada = await self.obter_sessao(session_id)
            novas_pendentes = (
                extrair_confirmacoes_pendentes(sessao_atualizada)
                if sessao_atualizada is not None
                else {}
            )
            return {
                "resposta": extrair_texto_resposta(eventos_turno),
                "confirmacoes_pendentes": _serializar_pendentes(novas_pendentes),
            }

    async def listar_eventos(self, session_id: str) -> list[dict[str, Any]]:
        sessao = await self.obter_sessao(session_id)
        if sessao is None:
            raise SessionNotFoundError(f"Sessão não encontrada: {session_id}")
        return [
            event.model_dump(mode="json", exclude_none=True)
            for event in sessao.events
        ]
