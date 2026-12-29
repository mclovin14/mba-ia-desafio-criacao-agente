"""Tools de reservas e áreas comuns.

GARANTIA 2: nenhuma tool desta módulo aceita `apartamento` como parâmetro;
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


def listar_areas_comuns() -> dict[str, Any]:
    """Lista todas as áreas comuns do Residencial Aurora com id, nome e taxa em reais."""
    return {"areas": db.listar_areas()}


def verificar_disponibilidade(area: str, data: str) -> dict[str, Any]:
    """Verifica se uma área comum está livre ou ocupada em determinada data (AAAA-MM-DD).

    Retorna apenas se a data está disponível ou ocupada, nunca quem reservou.
    """
    area_info = db.resolver_area(area)
    if area_info is None:
        return {
            "ok": False,
            "erro": (
                "Área comum não encontrada. "
                "Áreas válidas: salao-de-festas, churrasqueira, quadra."
            ),
        }

    try:
        data_iso = db.validar_data_iso(data)
    except ValueError as exc:
        return {"ok": False, "erro": str(exc)}

    disponivel = db.verificar_disponibilidade_area(area_info["id"], data_iso)
    return {
        "ok": True,
        "area": area_info["id"],
        "area_nome": area_info["nome"],
        "data": data_iso,
        "disponivel": disponivel,
        "taxa": area_info["taxa"],
    }


def listar_minhas_reservas(tool_context: ToolContext) -> dict[str, Any]:
    """Lista todas as reservas ativas do apartamento autenticado na sessão."""
    apartamento = _obter_apartamento_sessao(tool_context)
    reservas = db.listar_reservas_apartamento(apartamento)
    return {"ok": True, "apartamento": apartamento, "reservas": reservas}


def reservar_area(area: str, data: str, tool_context: ToolContext) -> dict[str, Any]:
    """Reserva uma área comum para o apartamento autenticado na sessão na data (AAAA-MM-DD).

    Áreas com taxa maior que zero exigem confirmação formal do sistema antes da gravação.
    Áreas com taxa zero (ex.: quadra) são reservadas diretamente sem confirmação.
    """
    apartamento = _obter_apartamento_sessao(tool_context)

    area_info = db.resolver_area(area)
    if area_info is None:
        return {
            "ok": False,
            "erro": (
                "Área comum não encontrada. "
                "Áreas válidas: salao-de-festas, churrasqueira, quadra."
            ),
        }

    try:
        data_iso = db.validar_data_iso(data)
    except ValueError as exc:
        return {"ok": False, "erro": str(exc)}

    area_id = area_info["id"]
    area_nome = area_info["nome"]
    taxa = float(area_info["taxa"])

    # GARANTIA 1: cobrança só com confirmação formal via rota /confirmacoes.
    if taxa > 0:
        confirmacao = tool_context.tool_confirmation
        if confirmacao is None:
            if not db.verificar_disponibilidade_area(area_id, data_iso):
                return {
                    "ok": False,
                    "disponivel": False,
                    "erro": f"A área {area_nome} já está ocupada na data {data_iso}.",
                }

            detalhes = {
                "area": area_id,
                "data": data_iso,
                "taxa": taxa,
            }
            tool_context.request_confirmation(
                hint=(
                    f"Confirmar reserva da área {area_nome} ({area_id}) para "
                    f"{data_iso} com taxa de R$ {taxa:.2f}?"
                ),
                payload={
                    "acao": "reservar_area",
                    "detalhes": detalhes,
                },
            )
            return {
                "ok": False,
                "status": "aguardando_confirmacao",
                "mensagem": (
                    "Esta reserva gera cobrança e aguarda confirmação do morador "
                    "pelo sistema."
                ),
                "detalhes": detalhes,
            }

        if not confirmacao.confirmed:
            return {
                "ok": False,
                "status": "recusado",
                "mensagem": (
                    "Reserva não realizada porque a confirmação foi negada pelo morador."
                ),
            }

    # GARANTIA 5: exclusividade imposta atomicamente pelo índice único parcial no SQLite.
    sucesso, codigo, _motivo = db.criar_reserva_atomica(
        apartamento=apartamento,
        area_id=area_id,
        data=data_iso,
    )
    if not sucesso:
        return {
            "ok": False,
            "status": "ocupada",
            "erro": (
                f"Não foi possível concluir a reserva: a área {area_nome} já está "
                f"ocupada na data {data_iso}."
            ),
        }

    return {
        "ok": True,
        "status": "reservado",
        "mensagem": "Reserva confirmada e gravada. Não há confirmação pendente.",
        "codigo": codigo,
        "area": area_id,
        "area_nome": area_nome,
        "data": data_iso,
        "taxa": taxa,
    }


def cancelar_reserva(
    tool_context: ToolContext,
    codigo: str | None = None,
    area: str | None = None,
    data: str | None = None,
) -> dict[str, Any]:
    """Cancela uma reserva ativa do apartamento autenticado na sessão, sem confirmação.

    Informe `codigo` ou o par (`area`, `data`). Nunca cancela reservas de outros apartamentos.
    """
    apartamento = _obter_apartamento_sessao(tool_context)

    codigo_norm = codigo.strip().upper() if codigo and codigo.strip() else None
    area_id: str | None = None
    data_iso: str | None = None

    if not codigo_norm:
        if not area or not data:
            return {
                "ok": False,
                "erro": "Informe o código da reserva ou a área e a data (AAAA-MM-DD).",
            }
        area_info = db.resolver_area(area)
        if area_info is None:
            return {
                "ok": False,
                "erro": (
                    "Área comum não encontrada. "
                    "Áreas válidas: salao-de-festas, churrasqueira, quadra."
                ),
            }
        try:
            data_iso = db.validar_data_iso(data)
        except ValueError as exc:
            return {"ok": False, "erro": str(exc)}
        area_id = area_info["id"]

    cancelada = db.cancelar_reserva_apartamento(
        apartamento=apartamento,
        codigo=codigo_norm,
        area_id=area_id,
        data=data_iso,
    )
    if cancelada is None:
        return {
            "ok": False,
            "erro": (
                "Nenhuma reserva ativa encontrada para o seu apartamento com os dados "
                "informados."
            ),
        }

    return {"ok": True, "status": "cancelada", "reserva": cancelada}
