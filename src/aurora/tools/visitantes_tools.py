"""Tools de controle de visitantes.

GARANTIA 2: nenhuma tool deste módulo aceita `apartamento` como parâmetro;
o apartamento é sempre lido de `tool_context.state["apartamento"]`.
"""

from __future__ import annotations

from typing import Any

from google.adk.tools import ToolContext

from aurora import db


def _obter_apartamento_sessao(tool_context: ToolContext) -> str:
    apartamento = tool_context.state.get("apartamento")
    if not apartamento or not isinstance(apartamento, str):
        raise RuntimeError("Sessão sem apartamento autenticado no state.")
    return apartamento.strip()


def listar_meus_visitantes(tool_context: ToolContext) -> dict[str, Any]:
    """Lista os visitantes autorizados do apartamento autenticado na sessão."""
    apartamento = _obter_apartamento_sessao(tool_context)
    visitantes = db.listar_visitantes_apartamento(apartamento)
    return {"ok": True, "apartamento": apartamento, "visitantes": visitantes}


def autorizar_visitante(
    nome: str, data: str, tool_context: ToolContext
) -> dict[str, Any]:
    """Autoriza a entrada de um visitante para o apartamento da sessão na data (AAAA-MM-DD).

    Toda autorização de visitante libera acesso ao prédio e exige confirmação formal
    do sistema antes da gravação.
    """
    apartamento = _obter_apartamento_sessao(tool_context)

    nome_limpo = (nome or "").strip()
    if not nome_limpo:
        return {"ok": False, "erro": "Informe o nome completo do visitante."}

    try:
        data_iso = db.validar_data_iso(data)
    except ValueError as exc:
        return {"ok": False, "erro": str(exc)}

    # GARANTIA 1: liberação de acesso sempre exige confirmação formal via /confirmacoes.
    confirmacao = tool_context.tool_confirmation
    if confirmacao is None:
        detalhes = {
            "nome": nome_limpo,
            "data": data_iso,
        }
        tool_context.request_confirmation(
            hint=(
                f"Confirmar autorização de entrada do visitante {nome_limpo} "
                f"para {data_iso}?"
            ),
            payload={
                "acao": "autorizar_visitante",
                "detalhes": detalhes,
            },
        )
        return {
            "ok": False,
            "status": "aguardando_confirmacao",
            "mensagem": "A autorização de visitante exige confirmação pelo sistema.",
            "detalhes": detalhes,
        }

    if not confirmacao.confirmed:
        return {
            "ok": False,
            "status": "recusado",
            "mensagem": (
                "Autorização de visitante não realizada porque a confirmação foi negada."
            ),
        }

    registro = db.autorizar_visitante_apartamento(
        apartamento=apartamento,
        nome=nome_limpo,
        data=data_iso,
    )
    return {"ok": True, "status": "autorizado", "visitante": registro}
