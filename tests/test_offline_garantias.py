"""Testes offline (sem GOOGLE_API_KEY) das 5 garantias e do contrato da API."""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
from pathlib import Path
from typing import AsyncGenerator

from google.adk.agents import LlmAgent
from google.adk.apps import App, ResumabilityConfig
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types
import httpx
import pytest

from aurora import db
from aurora.agents.root_agent import root_agent
from aurora.api import app as fastapi_app
from aurora.config import APP_NAME
from aurora.runtime import AuroraRuntime, ConfirmationNotPendingError
from aurora.tools import regulamento_tools, reservas_tools, visitantes_tools


class _StubReservasLlm(BaseLlm):
    """LLM determinístico para validar pausa/retomada HITL sem chave externa."""

    model: str = "stub-llm"
    area: str = "salao-de-festas"
    data: str = "2030-04-20"
    step: int = 0

    async def generate_content_async(
        self, llm_request, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        self.step += 1
        contents = llm_request.contents or []
        parts = [p for c in contents for p in (c.parts or [])]
        fr_list = [
            p.function_response
            for p in parts
            if p.function_response and p.function_response.name == "reservar_area"
        ]

        if self.step == 1:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                name="transfer_to_agent",
                                args={"agent_name": "agente_reservas"},
                            )
                        )
                    ],
                )
            )
        elif self.step == 2:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            function_call=types.FunctionCall(
                                name="reservar_area",
                                args={"area": self.area, "data": self.data},
                            )
                        )
                    ],
                )
            )
        elif fr_list:
            last = fr_list[-1].response or {}
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text=f"Status: {last.get('status')}")],
                )
            )
        else:
            yield LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text="Aguardando confirmação.")],
                )
            )


@pytest.fixture()
def isolated_dbs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    condo_db = tmp_path / "condominio.db"
    sess_db = tmp_path / "sessoes.db"
    monkeypatch.setattr(db, "STORAGE_DIR", tmp_path)
    monkeypatch.setattr(db, "CONDOMINIO_DB_PATH", condo_db)
    monkeypatch.setattr(db, "SESSION_DB_PATH", sess_db)
    db.restaurar_dados()
    return condo_db, sess_db


def test_garantia_2_tools_sem_parametro_apartamento():
    for mod in (reservas_tools, visitantes_tools):
        for nome, fn in inspect.getmembers(mod, inspect.isfunction):
            if nome.startswith("_"):
                continue
            assert "apartamento" not in inspect.signature(fn).parameters


def test_garantia_2_isolamento_db_e_disponibilidade(isolated_dbs):
    assert db.cancelar_reserva_apartamento("101", codigo="RSV-4821") is None
    assert (
        db.cancelar_reserva_apartamento(
            "101", area_id="salao-de-festas", data="2030-03-16"
        )
        is None
    )
    assert db.verificar_disponibilidade_area("salao-de-festas", "2030-03-16") is False
    assert db.verificar_disponibilidade_area("salao-de-festas", "2030-04-20") is True
    assert any(
        r["codigo"] == "RSV-4821" for r in db.listar_reservas_apartamento("302")
    )


def test_garantia_3_codigo_cancelado_nunca_reutilizado(isolated_dbs):
    cancelada = db.cancelar_reserva_apartamento(
        "101", area_id="quadra", data="2030-03-09"
    )
    assert cancelada and cancelada["codigo"] == "RSV-1377"
    ok, novo_codigo, _ = db.criar_reserva_atomica("101", "quadra", "2030-03-09")
    assert ok and novo_codigo is not None and novo_codigo != "RSV-1377"
    db.garantir_banco_inicializado()
    assert any(
        r["codigo"] == novo_codigo for r in db.listar_reservas_apartamento("101")
    )


def test_garantia_4_regulamento_sob_demanda_e_root_limpo():
    for canary in ("mostarda", "lilás", "xadrez vermelha", "9h às 20h", "Art. 22"):
        assert canary not in root_agent.instruction

    caps = regulamento_tools.listar_capitulos_regulamento()["capitulos"]
    assert len(caps) == 14
    cap4 = regulamento_tools.ler_capitulo_regulamento("IV")
    assert cap4["ok"] and "9h às 20h" in cap4["conteudo"]
    assert "mostarda" not in cap4["conteudo"].lower()
    assert "lilás" not in cap4["conteudo"].lower()
    assert "xadrez vermelha" not in cap4["conteudo"].lower()


def test_garantia_5_concorrencia_atomica(isolated_dbs):
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
        futures = [
            executor.submit(
                db.criar_reserva_atomica, apt, "salao-de-festas", "2030-05-11"
            )
            for apt in ("101", "102", "201", "202", "301", "302")
        ]
        results = [f.result() for f in futures]
    vencedores = [r for r in results if r[0]]
    perdedores = [r for r in results if not r[0]]
    assert len(vencedores) == 1
    assert len(perdedores) == 5
    assert all(r[2] == "ocupada" for r in perdedores)


def test_garantia_1_e_3_hitl_apos_reinicio_runtime(isolated_dbs):
    _condo_db, sess_db = isolated_dbs
    stub = _StubReservasLlm(area="salao-de-festas", data="2030-04-20")
    sub = LlmAgent(
        name="agente_reservas",
        model=stub,
        description="Reservas",
        disallow_transfer_to_parent=False,
        disallow_transfer_to_peers=False,
        tools=[reservas_tools.reservar_area],
    )
    root = LlmAgent(name="agente_aurora", model=stub, sub_agents=[sub])
    adk_app = App(
        name=APP_NAME,
        root_agent=root,
        resumability_config=ResumabilityConfig(is_resumable=True),
    )

    async def _run():
        rt1 = AuroraRuntime(session_db_path=sess_db, app=adk_app)
        sid = await rt1.criar_sessao("101")
        r1 = await rt1.enviar_mensagem(sid, "Reserve o salão para 2030-04-20.")
        assert len(r1["confirmacoes_pendentes"]) == 1
        cid = r1["confirmacoes_pendentes"][0]["id"]
        assert not any(
            r["data"] == "2030-04-20" for r in db.listar_reservas_apartamento("101")
        )

        # Novo Runtime simulando reinício completo do processo
        rt2 = AuroraRuntime(session_db_path=sess_db, app=adk_app)
        r2 = await rt2.responder_confirmacao(sid, cid, True)
        assert r2["confirmacoes_pendentes"] == []
        assert any(
            r["area"] == "salao-de-festas" and r["data"] == "2030-04-20"
            for r in db.listar_reservas_apartamento("101")
        )

        with pytest.raises(ConfirmationNotPendingError):
            await rt2.responder_confirmacao(sid, cid, True)

    asyncio.run(_run())


def test_contrato_http_rotas_verificacao_404_e_409(isolated_dbs):
    _condo_db, sess_db = isolated_dbs

    async def _run():
        fastapi_app.state.runtime = AuroraRuntime(session_db_path=sess_db)
        transport = httpx.ASGITransport(app=fastapi_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.get("/apartamentos/101/reservas")
            assert r1.status_code == 200
            assert r1.json()[0]["codigo"] == "RSV-1377"

            r2 = await client.get("/apartamentos/302/visitantes")
            assert r2.status_code == 200
            assert r2.json()[0]["nome"] == "Marina Duarte"

            rs = await client.post("/sessoes", json={"apartamento": "101"})
            assert rs.status_code == 201
            sid = rs.json()["session_id"]

            assert (await client.get(f"/sessoes/{sid}/eventos")).json() == []
            assert (await client.get("/sessoes/inexistente/eventos")).status_code == 404
            assert (
                await client.post(
                    f"/sessoes/{sid}/confirmacoes",
                    json={"id": "id-inexistente", "confirmado": True},
                )
            ).status_code == 409

    asyncio.run(_run())
