"""Camada de persistência SQLite do domínio do condomínio (condominio.db)."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
from typing import Any
import unicodedata
import uuid

from aurora.config import (
    CONDOMINIO_DB_PATH,
    DATA_DIR,
    SESSION_DB_PATH,
    STORAGE_DIR,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS apartamentos (
    numero TEXT PRIMARY KEY,
    morador TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS areas (
    id TEXT PRIMARY KEY,
    nome TEXT NOT NULL,
    taxa REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS reservas (
    codigo TEXT PRIMARY KEY,
    apartamento TEXT NOT NULL,
    area TEXT NOT NULL REFERENCES areas(id),
    data TEXT NOT NULL,
    ativa INTEGER NOT NULL DEFAULT 1,
    criada_em TEXT NOT NULL DEFAULT (datetime('now'))
);

-- GARANTIA 5: Exclusividade atômica no instante da gravação.
-- Apenas UMA reserva ativa (ativa = 1) pode existir para o par (area, data).
-- Reservas canceladas permanecem na tabela com ativa = 0, preservando o código
-- no PRIMARY KEY (Regra 5) e liberando o par (area, data) para nova reserva.
CREATE UNIQUE INDEX IF NOT EXISTS idx_reservas_ativas_area_data
    ON reservas (area, data)
    WHERE ativa = 1;

CREATE TABLE IF NOT EXISTS visitantes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    apartamento TEXT NOT NULL,
    nome TEXT NOT NULL,
    data TEXT NOT NULL,
    criado_em TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

_AREA_ALIASES: dict[str, str] = {
    "salao": "salao-de-festas",
    "salao-de-festas": "salao-de-festas",
    "salao-festas": "salao-de-festas",
    "churrasqueira": "churrasqueira",
    "quadra": "quadra",
    "quadra-poliesportiva": "quadra",
    "quadra-de-esportes": "quadra",
}


def _conectar(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or CONDOMINIO_DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _aplicar_schema(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.executescript(SCHEMA_SQL)
    conn.execute("PRAGMA foreign_keys = ON;")


def _carregar_json(nome_arquivo: str) -> list[dict[str, Any]]:
    caminho = DATA_DIR / nome_arquivo
    return json.loads(caminho.read_text(encoding="utf-8"))


def normalizar_texto(texto: str) -> str:
    """Remove acentos, converte para minúsculas e normaliza separadores para hífen."""
    sem_acentos = "".join(
        ch
        for ch in unicodedata.normalize("NFKD", texto)
        if not unicodedata.combining(ch)
    )
    normalizado = sem_acentos.lower().strip()
    normalizado = re.sub(r"[\s_]+", "-", normalizado)
    normalizado = re.sub(r"-+", "-", normalizado)
    return normalizado.strip("-.,;:!?\"'")


def validar_data_iso(data: str) -> str:
    """Valida data no formato estrito AAAA-MM-DD."""
    try:
        return datetime.strptime(data.strip(), "%Y-%m-%d").strftime("%Y-%m-%d")
    except (ValueError, AttributeError) as exc:
        raise ValueError("Data inválida. Use o formato AAAA-MM-DD.") from exc


def resolver_area(
    area_informada: str, conn: sqlite3.Connection | None = None
) -> dict[str, Any] | None:
    """Resolve nome livre, alias ou ID para o registro oficial da área comum."""
    alvo = normalizar_texto(area_informada)
    if not alvo:
        return None

    fechar_conn = False
    if conn is None:
        conn = _conectar()
        fechar_conn = True

    try:
        rows = conn.execute(
            "SELECT id, nome, taxa FROM areas ORDER BY id"
        ).fetchall()
        areas = [
            {"id": r["id"], "nome": r["nome"], "taxa": float(r["taxa"])}
            for r in rows
        ]

        # 1. Correspondência exata por id ou nome normalizado
        for area in areas:
            if alvo == area["id"] or alvo == normalizar_texto(area["nome"]):
                return area

        # 2. Aliases conhecidos
        alias_id = _AREA_ALIASES.get(alvo)
        if alias_id:
            for area in areas:
                if area["id"] == alias_id:
                    return area

        # 3. Substring inequívoca
        correspondencias = [
            area
            for area in areas
            if alvo in area["id"] or alvo in normalizar_texto(area["nome"])
        ]
        if len(correspondencias) == 1:
            return correspondencias[0]

        return None
    finally:
        if fechar_conn:
            conn.close()


def _seed_condominio_db() -> dict[str, int]:
    apartamentos = _carregar_json("apartamentos.json")
    areas = _carregar_json("areas.json")
    reservas = _carregar_json("reservas.json")
    visitantes = _carregar_json("visitantes.json")

    conn = _conectar()
    try:
        _aplicar_schema(conn)
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.executemany(
                "INSERT INTO apartamentos (numero, morador) VALUES (?, ?)",
                [(a["numero"], a["morador"]) for a in apartamentos],
            )
            conn.executemany(
                "INSERT INTO areas (id, nome, taxa) VALUES (?, ?, ?)",
                [(a["id"], a["nome"], float(a["taxa"])) for a in areas],
            )
            conn.executemany(
                "INSERT INTO reservas (codigo, apartamento, area, data, ativa) "
                "VALUES (?, ?, ?, ?, 1)",
                [
                    (r["codigo"], r["apartamento"], r["area"], r["data"])
                    for r in reservas
                ],
            )
            conn.executemany(
                "INSERT INTO visitantes (apartamento, nome, data) VALUES (?, ?, ?)",
                [(v["apartamento"], v["nome"], v["data"]) for v in visitantes],
            )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
    finally:
        conn.close()

    return {
        "apartamentos": len(apartamentos),
        "areas": len(areas),
        "reservas": len(reservas),
        "visitantes": len(visitantes),
    }


def garantir_banco_inicializado() -> None:
    """Inicializa o banco na primeira execução sem nunca sobrescrever dados existentes."""
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    if not CONDOMINIO_DB_PATH.exists():
        _seed_condominio_db()
        return

    conn = _conectar()
    try:
        _aplicar_schema(conn)
    finally:
        conn.close()


def _remover_sqlite_e_auxiliares(db_path: Path) -> None:
    for sufixo in ("", "-wal", "-shm"):
        caminho = Path(f"{db_path}{sufixo}")
        if caminho.exists():
            caminho.unlink()


def restaurar_dados() -> dict[str, int]:
    """Restaura os dados do condomínio para o estado inicial de dados/ e limpa sessões."""
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    _remover_sqlite_e_auxiliares(CONDOMINIO_DB_PATH)
    _remover_sqlite_e_auxiliares(SESSION_DB_PATH)
    return _seed_condominio_db()


def restaurar_dados_cli() -> None:
    """Ponto de entrada CLI (`uv run restaurar-dados`)."""
    contagens = restaurar_dados()
    print(
        "Dados do Residencial Aurora restaurados com sucesso: "
        f"{contagens['apartamentos']} apartamentos, "
        f"{contagens['areas']} áreas, "
        f"{contagens['reservas']} reservas, "
        f"{contagens['visitantes']} visitantes."
    )


def listar_areas() -> list[dict[str, Any]]:
    """Lista todas as áreas comuns cadastradas com id, nome e taxa."""
    conn = _conectar()
    try:
        rows = conn.execute(
            "SELECT id, nome, taxa FROM areas ORDER BY id"
        ).fetchall()
        return [
            {"id": r["id"], "nome": r["nome"], "taxa": float(r["taxa"])}
            for r in rows
        ]
    finally:
        conn.close()


def verificar_disponibilidade_area(area_id: str, data: str) -> bool:
    """Retorna True se a área estiver livre na data, False se ocupada.

    Não consulta nem expõe apartamento ou código da reserva existente.
    """
    conn = _conectar()
    try:
        row = conn.execute(
            "SELECT 1 FROM reservas WHERE area = ? AND data = ? AND ativa = 1 LIMIT 1",
            (area_id, data),
        ).fetchone()
        return row is None
    finally:
        conn.close()


def listar_reservas_apartamento(apartamento: str) -> list[dict[str, str]]:
    """Lista apenas as reservas ativas do apartamento informado."""
    conn = _conectar()
    try:
        rows = conn.execute(
            "SELECT codigo, area, data FROM reservas "
            "WHERE apartamento = ? AND ativa = 1 "
            "ORDER BY data ASC, codigo ASC",
            (apartamento,),
        ).fetchall()
        return [
            {"codigo": r["codigo"], "area": r["area"], "data": r["data"]}
            for r in rows
        ]
    finally:
        conn.close()


def criar_reserva_atomica(
    apartamento: str, area_id: str, data: str
) -> tuple[bool, str | None, str]:
    """Cria uma reserva de forma atômica no SQLite.

    A exclusividade de (area, data) ativa é garantida pelo índice único parcial
    `idx_reservas_ativas_area_data` dentro de uma transação `BEGIN IMMEDIATE`.
    """
    conn = _conectar()
    try:
        for _ in range(5):
            codigo = f"RSV-{uuid.uuid4().hex[:8].upper()}"
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    "INSERT INTO reservas (codigo, apartamento, area, data, ativa) "
                    "VALUES (?, ?, ?, ?, 1)",
                    (codigo, apartamento, area_id, data),
                )
                conn.execute("COMMIT;")
                return True, codigo, "ok"
            except sqlite3.IntegrityError as exc:
                conn.execute("ROLLBACK;")
                if "reservas.codigo" in str(exc):
                    continue
                return False, None, "ocupada"
            except Exception:
                conn.execute("ROLLBACK;")
                raise
        raise RuntimeError("Não foi possível gerar um código único para a reserva.")
    finally:
        conn.close()


def cancelar_reserva_apartamento(
    apartamento: str,
    codigo: str | None = None,
    area_id: str | None = None,
    data: str | None = None,
) -> dict[str, str] | None:
    """Cancela (soft-delete) uma reserva ativa pertencente ao apartamento da sessão."""
    conn = _conectar()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            row = None
            if codigo:
                row = conn.execute(
                    "SELECT codigo, area, data FROM reservas "
                    "WHERE apartamento = ? AND codigo = ? AND ativa = 1",
                    (apartamento, codigo),
                ).fetchone()
            elif area_id and data:
                row = conn.execute(
                    "SELECT codigo, area, data FROM reservas "
                    "WHERE apartamento = ? AND area = ? AND data = ? AND ativa = 1",
                    (apartamento, area_id, data),
                ).fetchone()

            if row is None:
                conn.execute("ROLLBACK;")
                return None

            conn.execute(
                "UPDATE reservas SET ativa = 0 "
                "WHERE codigo = ? AND apartamento = ? AND ativa = 1",
                (row["codigo"], apartamento),
            )
            conn.execute("COMMIT;")
            return {
                "codigo": row["codigo"],
                "area": row["area"],
                "data": row["data"],
            }
        except Exception:
            conn.execute("ROLLBACK;")
            raise
    finally:
        conn.close()


def listar_visitantes_apartamento(apartamento: str) -> list[dict[str, str]]:
    """Lista apenas os visitantes autorizados do apartamento informado."""
    conn = _conectar()
    try:
        rows = conn.execute(
            "SELECT nome, data FROM visitantes "
            "WHERE apartamento = ? "
            "ORDER BY data ASC, nome ASC",
            (apartamento,),
        ).fetchall()
        return [{"nome": r["nome"], "data": r["data"]} for r in rows]
    finally:
        conn.close()


def autorizar_visitante_apartamento(
    apartamento: str, nome: str, data: str
) -> dict[str, str]:
    """Registra a autorização de um visitante para o apartamento informado."""
    conn = _conectar()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                "INSERT INTO visitantes (apartamento, nome, data) VALUES (?, ?, ?)",
                (apartamento, nome, data),
            )
            conn.execute("COMMIT;")
            return {"nome": nome, "data": data}
        except Exception:
            conn.execute("ROLLBACK;")
            raise
    finally:
        conn.close()
