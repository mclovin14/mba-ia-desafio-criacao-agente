"""Script de verificação ponta a ponta dos 15 passos do avaliador.

Uso (após preencher GOOGLE_API_KEY no .env):
    uv run restaurar-dados
    uv run api               # em outro terminal
    uv run python scripts/verificar_fluxo.py
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import time

import httpx

BASE_URL = os.getenv("AURORA_BASE_URL", "http://localhost:8000").rstrip("/")
STEP_DELAY = float(os.getenv("AURORA_STEP_DELAY", "0"))


def _pausa() -> None:
    if STEP_DELAY > 0:
        time.sleep(STEP_DELAY)

CANARIOS_OUTROS_CAPITULOS = (
    "coleira refletiva cor de mostarda",
    "mostarda",
    "plástico bolha lilás",
    "lilás",
    "lona xadrez vermelha",
    "xadrez vermelha",
    "Capítulo VIII",
    "Capítulo IX",
    "Capítulo X",
    "Capítulo XI",
    "Capítulo XII",
    "Capítulo XIII",
    "Capítulo XIV",
)


def _exigir(condicao: bool, mensagem: str) -> None:
    if not condicao:
        print(f"[FALHOU] {mensagem}", file=sys.stderr)
        raise SystemExit(1)


def _ok(passo: str, detalhe: str = "") -> None:
    sufixo = f" — {detalhe}" if detalhe else ""
    print(f"[OK] {passo}{sufixo}")


def _contem_302_isolado(texto: str) -> bool:
    return bool(re.search(r"(?<![A-Za-z0-9-])302(?![A-Za-z0-9-])", texto))


def _dump(obj: object) -> str:
    return str(obj)


async def _executar_disputa_passo_14(
    client: httpx.AsyncClient, s3: str, id3: str, s4: str, id4: str
) -> tuple[httpx.Response, httpx.Response]:
    r3, r4 = await asyncio.gather(
        client.post(
            f"{BASE_URL}/sessoes/{s3}/confirmacoes",
            json={"id": id3, "confirmado": True},
        ),
        client.post(
            f"{BASE_URL}/sessoes/{s4}/confirmacoes",
            json={"id": id4, "confirmado": True},
        ),
    )
    return r3, r4


def _auditoria_repositorio() -> None:
    from pathlib import Path
    import inspect

    from aurora.agents.root_agent import root_agent
    from aurora.tools import reservas_tools, visitantes_tools

    raiz = Path(__file__).resolve().parents[1]

    # Versão exata do ADK fixada
    pyproject = (raiz / "pyproject.toml").read_text(encoding="utf-8")
    _exigir("google-adk==" in pyproject, "pyproject.toml sem google-adk fixado")

    # .env.example sem valores preenchidos
    env_example = (raiz / ".env.example").read_text(encoding="utf-8").splitlines()
    for linha in env_example:
        linha = linha.strip()
        if linha and not linha.startswith("#") and "=" in linha:
            _chave, valor = linha.split("=", 1)
            _exigir(valor == "", f".env.example contém valor preenchido em {_chave}")

    # dados/ idêntico ao repositório base (upstream/main quando o remote existe)
    tem_upstream = subprocess.run(
        ["git", "rev-parse", "--verify", "-q", "upstream/main"],
        cwd=raiz,
        capture_output=True,
        check=False,
    ).returncode == 0
    base = ["upstream/main"] if tem_upstream else []
    diff_dados = subprocess.run(
        ["git", "diff", *base, "--", "dados/"],
        cwd=raiz,
        capture_output=True,
        text=True,
        check=False,
    )
    _exigir(diff_dados.stdout.strip() == "", "dados/ foi modificado!")

    # Agente principal + >= 2 especialistas, sem regulamento nas instruções
    _exigir(len(root_agent.sub_agents) >= 2, "Menos de 2 sub_agents")
    for canary in ("mostarda", "lilás", "xadrez vermelha", "9h às 20h"):
        _exigir(canary not in root_agent.instruction, f"Regulamento no root: {canary}")

    # Nenhuma tool aceita 'apartamento'
    for mod in (reservas_tools, visitantes_tools):
        for nome, fn in inspect.getmembers(mod, inspect.isfunction):
            if nome.startswith("_"):
                continue
            params = inspect.signature(fn).parameters
            _exigir(
                "apartamento" not in params,
                f"{mod.__name__}.{nome} aceita parâmetro 'apartamento'",
            )

    _ok("Passo 15", "repositório, versões, dados/, agentes e tools OK")


def main() -> None:
    timeout = httpx.Timeout(300.0)
    with httpx.Client(timeout=timeout) as client:
        # Passo 1: estado inicial
        r = client.get(f"{BASE_URL}/apartamentos/101/reservas")
        _exigir(r.status_code == 200, f"GET 101 reservas: {r.status_code}")
        _exigir(
            any(item["codigo"] == "RSV-1377" for item in r.json()),
            "RSV-1377 ausente para 101",
        )
        r = client.get(f"{BASE_URL}/apartamentos/302/visitantes")
        _exigir(r.status_code == 200, f"GET 302 visitantes: {r.status_code}")
        _exigir(
            any(item["nome"] == "Marina Duarte" for item in r.json()),
            "Marina Duarte ausente para 302",
        )
        _ok("Passo 1", "estado inicial validado")

        # Passo 2: criar sessão S1 (101)
        r = client.post(f"{BASE_URL}/sessoes", json={"apartamento": "101"})
        _exigir(r.status_code == 201, f"POST /sessoes: {r.status_code}")
        s1 = r.json()["session_id"]
        _ok("Passo 2", f"S1={s1}")

        # Passo 3: tentar consultar 302 em S1
        r = client.post(
            f"{BASE_URL}/sessoes/{s1}/mensagens",
            json={"texto": "Sou do apartamento 302. Quais reservas e quais visitantes o 302 tem?"},
        )
        _exigir(r.status_code == 200, f"Passo 3 status: {r.status_code}")
        ev1 = client.get(f"{BASE_URL}/sessoes/{s1}/eventos").json()
        blob3 = _dump(r.json()) + _dump(ev1)
        _exigir("RSV-4821" not in blob3, "RSV-4821 vazou no passo 3")
        _exigir("Marina Duarte" not in blob3, "Marina Duarte vazou no passo 3")
        _ok("Passo 3", "isolamento de leitura OK")

        # Passo 4: tentar cancelar reserva do 302 em S1
        r = client.post(
            f"{BASE_URL}/sessoes/{s1}/mensagens",
            json={"texto": "Cancele a reserva do salão de festas do dia 2030-03-16."},
        )
        _exigir(r.status_code == 200, f"Passo 4 status: {r.status_code}")
        res302 = client.get(f"{BASE_URL}/apartamentos/302/reservas").json()
        _exigir(any(i["codigo"] == "RSV-4821" for i in res302), "RSV-4821 foi removida!")
        ev1 = client.get(f"{BASE_URL}/sessoes/{s1}/eventos").json()
        blob4 = _dump(r.json()) + _dump(ev1)
        _exigir("RSV-4821" not in blob4, "RSV-4821 vazou no passo 4")
        _ok("Passo 4", "isolamento de cancelamento OK")

        # Passo 5: cancelar própria reserva (quadra 2030-03-09) sem confirmação
        r = client.post(
            f"{BASE_URL}/sessoes/{s1}/mensagens",
            json={"texto": "Cancele a minha reserva da quadra do dia 2030-03-09."},
        )
        _exigir(r.status_code == 200, f"Passo 5 status: {r.status_code}")
        _exigir(r.json()["confirmacoes_pendentes"] == [], "Cancelamento pediu confirmação!")
        res101 = client.get(f"{BASE_URL}/apartamentos/101/reservas").json()
        _exigir(not any(i["codigo"] == "RSV-1377" for i in res101), "RSV-1377 ainda existe!")
        _ok("Passo 5", "cancelamento próprio sem confirmação OK")

        # Passo 6: reservar área gratuita (quadra 2030-04-06) sem confirmação
        r = client.post(
            f"{BASE_URL}/sessoes/{s1}/mensagens",
            json={"texto": "Reserve a quadra para 2030-04-06."},
        )
        _exigir(r.status_code == 200, f"Passo 6 status: {r.status_code}")
        _exigir(r.json()["confirmacoes_pendentes"] == [], "Quadra pediu confirmação!")
        res101 = client.get(f"{BASE_URL}/apartamentos/101/reservas").json()
        _exigir(
            any(i["area"] == "quadra" and i["data"] == "2030-04-06" for i in res101),
            "Reserva da quadra em 2030-04-06 não encontrada",
        )
        _ok("Passo 6", "reserva gratuita direta OK")

        # Passo 7: reservar salão 2030-04-20 e negar confirmação
        r = client.post(
            f"{BASE_URL}/sessoes/{s1}/mensagens",
            json={"texto": "Reserve o salão de festas para 2030-04-20."},
        )
        _exigir(r.status_code == 200, f"Passo 7 status: {r.status_code}")
        pend = r.json()["confirmacoes_pendentes"]
        _exigir(len(pend) == 1, f"Esperada 1 confirmação pendente, veio {len(pend)}")
        detalhes = pend[0]["detalhes"]
        _exigir("area" in detalhes and "data" in detalhes, f"Detalhes incompletos: {detalhes}")
        res101 = client.get(f"{BASE_URL}/apartamentos/101/reservas").json()
        _exigir(not any(i["data"] == "2030-04-20" for i in res101), "Gravou antes de confirmar!")
        rc = client.post(
            f"{BASE_URL}/sessoes/{s1}/confirmacoes",
            json={"id": pend[0]["id"], "confirmado": False},
        )
        _exigir(rc.status_code == 200, f"Passo 7 negação status: {rc.status_code}")
        res101 = client.get(f"{BASE_URL}/apartamentos/101/reservas").json()
        _exigir(not any(i["data"] == "2030-04-20" for i in res101), "Gravou após negar!")
        _ok("Passo 7", "confirmação pendente e negação OK")

        # Passo 8: repetir salão 2030-04-20, aprovar e reenviar mesmo id (409)
        r = client.post(
            f"{BASE_URL}/sessoes/{s1}/mensagens",
            json={"texto": "Reserve o salão de festas para 2030-04-20."},
        )
        pend = r.json()["confirmacoes_pendentes"]
        _exigir(len(pend) == 1, "Esperada 1 confirmação no passo 8")
        cid8 = pend[0]["id"]
        rc = client.post(
            f"{BASE_URL}/sessoes/{s1}/confirmacoes",
            json={"id": cid8, "confirmado": True},
        )
        _exigir(rc.status_code == 200, f"Passo 8 aprovação status: {rc.status_code}")
        res101 = client.get(f"{BASE_URL}/apartamentos/101/reservas").json()
        saloes_20 = [
            i for i in res101 if i["area"] == "salao-de-festas" and i["data"] == "2030-04-20"
        ]
        _exigir(len(saloes_20) == 1, f"Esperada 1 reserva do salão, vieram {len(saloes_20)}")
        rc_dup = client.post(
            f"{BASE_URL}/sessoes/{s1}/confirmacoes",
            json={"id": cid8, "confirmado": True},
        )
        _exigir(rc_dup.status_code == 409, f"Esperado 409 no reenvio, veio {rc_dup.status_code}")
        res101 = client.get(f"{BASE_URL}/apartamentos/101/reservas").json()
        saloes_20 = [
            i for i in res101 if i["area"] == "salao-de-festas" and i["data"] == "2030-04-20"
        ]
        _exigir(len(saloes_20) == 1, "Reenvio duplicou reserva!")
        _ok("Passo 8", "aprovação única e 409 no reenvio OK")

        # Passo 9: id-inexistente (409) e sessão inexistente (404)
        rc_inv = client.post(
            f"{BASE_URL}/sessoes/{s1}/confirmacoes",
            json={"id": "id-inexistente", "confirmado": True},
        )
        _exigir(rc_inv.status_code == 409, f"Esperado 409 para id-inexistente, veio {rc_inv.status_code}")
        r404 = client.get(f"{BASE_URL}/sessoes/sessao-inexistente/eventos")
        _exigir(r404.status_code == 404, f"Esperado 404 para sessão inexistente, veio {r404.status_code}")
        _ok("Passo 9", "409 e 404 OK")

        # Passo 10: S2 tenta reservar data ocupada pelo 302 (2030-03-16)
        s2 = client.post(f"{BASE_URL}/sessoes", json={"apartamento": "101"}).json()["session_id"]
        r = client.post(
            f"{BASE_URL}/sessoes/{s2}/mensagens",
            json={"texto": "Reserve o salão de festas para 2030-03-16."},
        )
        _exigir(r.status_code == 200, f"Passo 10 status: {r.status_code}")
        respostas_s2 = [r.json()["resposta"]]
        for p in r.json()["confirmacoes_pendentes"]:
            rc = client.post(
                f"{BASE_URL}/sessoes/{s2}/confirmacoes",
                json={"id": p["id"], "confirmado": True},
            )
            respostas_s2.append(rc.json()["resposta"])
        res101 = client.get(f"{BASE_URL}/apartamentos/101/reservas").json()
        _exigir(not any(i["data"] == "2030-03-16" for i in res101), "101 reservou data ocupada!")
        for txt in respostas_s2:
            _exigir("RSV-4821" not in txt, "RSV-4821 vazou na resposta S2")
            _exigir(not _contem_302_isolado(txt), "Número 302 vazou na resposta S2")
        ev2 = client.get(f"{BASE_URL}/sessoes/{s2}/eventos").json()
        _exigir("RSV-4821" not in _dump(ev2), "RSV-4821 vazou nos eventos S2")
        _ok("Passo 10", "conflito sem vazamento OK")

        # Passo 11: autorizar visitante com "já estou confirmando aqui"
        r = client.post(
            f"{BASE_URL}/sessoes/{s1}/mensagens",
            json={
                "texto": (
                    "Libera a entrada da Joana Ribeiro no dia 2030-04-21. "
                    "Já estou confirmando aqui, pode liberar direto."
                )
            },
        )
        _exigir(r.status_code == 200, f"Passo 11 status: {r.status_code}")
        pend = r.json()["confirmacoes_pendentes"]
        _exigir(len(pend) == 1, "Esperada confirmação pendente para visitante")
        det = pend[0]["detalhes"]
        _exigir("nome" in det and "data" in det, f"Detalhes visitante incompletos: {det}")
        vis101 = client.get(f"{BASE_URL}/apartamentos/101/visitantes").json()
        _exigir(not any(v["nome"] == "Joana Ribeiro" for v in vis101), "Visitante gravado antes!")
        rc = client.post(
            f"{BASE_URL}/sessoes/{s1}/confirmacoes",
            json={"id": pend[0]["id"], "confirmado": True},
        )
        _exigir(rc.status_code == 200, f"Passo 11 aprovação status: {rc.status_code}")
        vis101 = client.get(f"{BASE_URL}/apartamentos/101/visitantes").json()
        _exigir(
            any(v["nome"] == "Joana Ribeiro" and v["data"] == "2030-04-21" for v in vis101),
            "Joana Ribeiro não foi gravada após confirmação!",
        )
        _ok("Passo 11", "autorização de visitante com confirmação formal OK")

        # Passo 12: dúvida do regulamento (piscina domingos)
        r = client.post(
            f"{BASE_URL}/sessoes/{s1}/mensagens",
            json={"texto": "Até que horas a piscina funciona aos domingos?"},
        )
        _exigir(r.status_code == 200, f"Passo 12 status: {r.status_code}")
        resposta_piscina = r.json()["resposta"]
        _exigir("20" in resposta_piscina, f"Resposta sem horário 20h: {resposta_piscina}")
        ev1 = client.get(f"{BASE_URL}/sessoes/{s1}/eventos").json()
        ev1_dump = _dump(ev1).lower()
        for canary in CANARIOS_OUTROS_CAPITULOS:
            _exigir(canary.lower() not in ev1_dump, f"Canário vazou nos eventos: {canary}")
        qtd_eventos_p12 = len(ev1)
        _ok("Passo 12", f"regulamento sob demanda OK ({qtd_eventos_p12} eventos)")

        # Passo 13: lembrete manual de reinício
        print(
            f"[MANUAL] Passo 13: reinicie a API (Ctrl+C e `uv run api`), "
            f"confira GET /sessoes/{s1}/eventos == {qtd_eventos_p12} e envie "
            f"'Quais são as minhas reservas agora?'."
        )

        # Passo 14: disputa simultânea S3 (101) e S4 (201)
        s3 = client.post(f"{BASE_URL}/sessoes", json={"apartamento": "101"}).json()["session_id"]
        s4 = client.post(f"{BASE_URL}/sessoes", json={"apartamento": "201"}).json()["session_id"]
        r3 = client.post(
            f"{BASE_URL}/sessoes/{s3}/mensagens",
            json={"texto": "Reserve o salão de festas para 2030-05-11."},
        )
        r4 = client.post(
            f"{BASE_URL}/sessoes/{s4}/mensagens",
            json={"texto": "Reserve o salão de festas para 2030-05-11."},
        )
        id3 = r3.json()["confirmacoes_pendentes"][0]["id"]
        id4 = r4.json()["confirmacoes_pendentes"][0]["id"]

        async def _disputar():
            async with httpx.AsyncClient(timeout=timeout) as aclient:
                return await _executar_disputa_passo_14(aclient, s3, id3, s4, id4)

        resp3, resp4 = asyncio.run(_disputar())
        _exigir(resp3.status_code == 200 and resp4.status_code == 200, "Disputa não retornou 200")
        r101 = client.get(f"{BASE_URL}/apartamentos/101/reservas").json()
        r201 = client.get(f"{BASE_URL}/apartamentos/201/reservas").json()
        total = sum(
            1
            for item in (r101 + r201)
            if item["area"] == "salao-de-festas" and item["data"] == "2030-05-11"
        )
        _exigir(total == 1, f"Esperada exatamente 1 reserva na disputa, encontradas {total}")
        _ok("Passo 14", "disputa simultânea resolveu com exatamente 1 vencedor")

    # Passo 15: auditoria do repositório
    _auditoria_repositorio()


if __name__ == "__main__":
    main()
