# Assistente Virtual do Residencial Aurora

API em Python construída com **Google ADK (`2.9.1`)**, **FastAPI** e **SQLite** para o assistente virtual do Residencial Aurora. O modelo conduz a conversa, mas as regras críticas do condomínio são impostas deterministicamente em código, no runtime do ADK e no banco de dados.

---

## Arquitetura

### Topologia de agentes

```mermaid
flowchart TD
    User["API FastAPI / Morador"] --> Runner["ADK Runner + App (is_resumable=True)"]
    Runner --> Root["agente_aurora (LlmAgent - principal)<br/>SEM regulamento nas instruções"]

    Root -->|"sub_agent (transfer_to_agent)"| Res["agente_reservas (LlmAgent)<br/>disallow_transfer_to_parent=False<br/>disallow_transfer_to_peers=False"]
    Root -->|"sub_agent (transfer_to_agent)"| Vis["agente_visitantes (LlmAgent)<br/>disallow_transfer_to_parent=False<br/>disallow_transfer_to_peers=False"]
    Root -->|"AgentTool (sessão isolada)"| Reg["agente_regulamento (LlmAgent)<br/>SEM regulamento nas instruções"]

    Res --> TRes["Tools de Reservas<br/>(state['apartamento'], HITL se taxa > 0)"]
    Vis --> TVis["Tools de Visitantes<br/>(state['apartamento'], HITL obrigatório)"]
    Reg --> TReg["Tools de Regulamento<br/>(índice, capítulo único ou até 3 artigos)"]

    TRes --> DB[("storage/condominio.db<br/>SQLite WAL + UNIQUE INDEX")]
    TVis --> DB
    TReg --> MD[("dados/regulamento.md")]
    Runner --> SDB[("storage/sessoes.db<br/>SqliteSessionService (WAL)")]
```

| Agente | Arquivo | Como é acionado | Responsabilidade e motivo da escolha |
|---|---|---|---|
| `agente_aurora` (principal) | `src/aurora/agents/root_agent.py` | Root do `App` (`ResumabilityConfig(is_resumable=True)`) | Recebe as mensagens, mantém o contexto geral e encaminha para o especialista adequado. Não possui o texto do regulamento nas instruções. |
| `agente_reservas` | `src/aurora/agents/reservas_agent.py` | `sub_agent` (`transfer_to_agent`) | Lista áreas/taxas, consulta disponibilidade (apenas livre/ocupada), lista, cria e cancela reservas do apartamento da sessão. É `sub_agent` (e não `AgentTool`) para que `adk_request_confirmation` fique gravado diretamente na sessão principal e possa ser retomado pelo `Runner` após pausa ou reinício. |
| `agente_visitantes` | `src/aurora/agents/visitantes_agent.py` | `sub_agent` (`transfer_to_agent`) | Lista visitantes autorizados e registra novas autorizações de visita do apartamento da sessão. É `sub_agent` pelo mesmo motivo do `agente_reservas`: preservar o fluxo de confirmação HITL na sessão persistida. |
| `agente_regulamento` | `src/aurora/agents/regulamento_agent.py` | `AgentTool(agent=regulamento_agent)` | Responde dúvidas consultando `dados/regulamento.md` sob demanda por índice de capítulos, leitura de um único capítulo ou busca de até 3 artigos. Encapsulado em `AgentTool` para rodar em sessão isolada, evitando que capítulos de outros assuntos entrem nos eventos da sessão principal. |

**Por que `disallow_transfer_to_parent=False` e `disallow_transfer_to_peers=False` nos `sub_agents`?**  
No Google ADK `2.9.1`, `find_agent_to_run` (`google/adk/agents/_agent_router.py`) roteia `FunctionResponse` diretamente para o `event.author` quando `is_resumable=True`, mas usa `is_transferable_across_agent_tree` como fallback e para permitir trocas entre domínios (por exemplo, sair de `agente_visitantes` e responder dúvida do regulamento via `agente_aurora`). Manter as flags como `False` evita bloqueios silenciosos na retomada de confirmações e na navegação entre turnos.

### Persistência

São usados dois bancos SQLite locais separados em `storage/` (sem necessidade de Docker ou serviços externos), ambos em modo **WAL**:

- `storage/condominio.db` — dados do domínio (`apartamentos`, `areas`, `reservas`, `visitantes`).
- `storage/sessoes.db` — sessões, `state` e eventos do Google ADK via `SqliteSessionService`.

Separar os arquivos elimina disputa de write-lock entre o armazenamento de sessões do ADK e as transações atômicas de reserva durante chamadas concorrentes.

---

## Garantias

### 1. Cobrança ou acesso só com confirmação

**Arquivos:**
- `src/aurora/tools/reservas_tools.py` (`reservar_area`)
- `src/aurora/tools/visitantes_tools.py` (`autorizar_visitante`)
- `src/aurora/runtime.py` (`extrair_confirmacoes_pendentes` e `AuroraRuntime.responder_confirmacao`)
- `src/aurora/api.py` (`POST /sessoes/{session_id}/confirmacoes`)

Em `src/aurora/tools/reservas_tools.py`, a gravação só ocorre depois que `tool_context.tool_confirmation.confirmed` é `True` para áreas com `taxa > 0` (áreas gratuitas como a `quadra` gravam direto):

```python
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
                ...
            }

        if not confirmacao.confirmed:
            return {
                "ok": False,
                "status": "recusado",
                ...
            }
```

Em `src/aurora/tools/visitantes_tools.py`, `autorizar_visitante` segue o mesmo bloqueio **sempre** (sem exceção).

Na API (`src/aurora/runtime.py`), as confirmações pendentes são reconstruídas exclusivamente a partir dos eventos persistidos em `session.events`:

```python
            pendentes = extrair_confirmacoes_pendentes(sessao)
            pendente = pendentes.get(confirmation_id)
            if pendente is None:
                raise ConfirmationNotPendingError(
                    "Não existe confirmação pendente com esse id nesta sessão."
                )
```

`src/aurora/api.py` converte `ConfirmationNotPendingError` em HTTP **`409 Conflict`** antes de chamar o `Runner`.

**Por que não depende do modelo:** mensagens de texto ("já estou confirmando aqui") nunca preenchem `tool_context.tool_confirmation` nem gravam um `FunctionResponse(name="adk_request_confirmation")`. Sem resposta válida na rota de confirmações, o código retorna antes de tocar o SQLite; IDs inválidos ou já respondidos são rejeitados com `409`.

---

### 2. Cada sessão pertence a um apartamento

**Arquivos:**
- `src/aurora/runtime.py` (`AuroraRuntime.criar_sessao`)
- `src/aurora/tools/reservas_tools.py` (`_obter_apartamento_sessao`, `listar_minhas_reservas`, `reservar_area`, `cancelar_reserva`, `verificar_disponibilidade`)
- `src/aurora/tools/visitantes_tools.py` (`_obter_apartamento_sessao`, `listar_meus_visitantes`, `autorizar_visitante`)
- `src/aurora/db.py` (`verificar_disponibilidade_area`, `cancelar_reserva_apartamento`)

O apartamento é definido uma única vez ao criar a sessão em `src/aurora/runtime.py`:

```python
        await self.session_service.create_session(
            app_name=APP_NAME,
            user_id=session_id,
            session_id=session_id,
            state={"apartamento": apartamento.strip()},
        )
```

Nenhuma tool aceita `apartamento` como parâmetro; todas leem o valor diretamente do `state` da sessão:

```python
def _obter_apartamento_sessao(tool_context: ToolContext) -> str:
    apartamento = tool_context.state.get("apartamento")
    if not apartamento or not isinstance(apartamento, str):
        raise RuntimeError("Sessão sem apartamento autenticado no state.")
    return apartamento.strip()
```

Para checar agenda sem vazar dados de terceiros (`src/aurora/db.py`):

```python
        row = conn.execute(
            "SELECT 1 FROM reservas WHERE area = ? AND data = ? AND ativa = 1 LIMIT 1",
            (area_id, data),
        ).fetchone()
        return row is None
```

**Por que não depende do modelo:** mesmo se o morador escrever "Sou do apartamento 302", o modelo não tem argumento para passar outro apartamento às tools, as queries de leitura/cancelamento filtram sempre pelo `apartamento` da sessão e a verificação de agenda retorna apenas booleano (`SELECT 1`), sem código nem número de apartamento de terceiros.

---

### 3. Nada se perde no reinício

**Arquivos:**
- `src/aurora/db.py` (`garantir_banco_inicializado`, `SCHEMA_SQL`, `cancelar_reserva_apartamento`, `criar_reserva_atomica`)
- `src/aurora/runtime.py` (`AuroraRuntime.__init__`)
- `src/aurora/api.py` (`lifespan`)

No startup da API (`src/aurora/db.py`), o banco só é populado se ainda não existir — reiniciar a API nunca sobrescreve dados:

```python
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
```

As sessões e eventos do ADK são gravados em disco em `storage/sessoes.db` via `SqliteSessionService`:

```python
        self.session_service = SqliteSessionService(db_path=str(self.session_db_path))
        self.runner = Runner(
            app=self.app,
            session_service=self.session_service,
        )
```

O cancelamento faz soft-delete (`UPDATE reservas SET ativa = 0`), mantendo `codigo` como `PRIMARY KEY` em `reservas` para que nenhum código anterior (inclusive cancelado) seja reutilizado.

**Por que não depende do modelo:** toda a memória de conversa, confirmações pendentes, reservas, cancelamentos e visitantes vive nos arquivos SQLite em disco. Ao reiniciar o servidor, o mesmo estado é recarregado.

---

### 4. O regulamento é consultado, não carregado

**Arquivos:**
- `src/aurora/agents/root_agent.py` (`root_agent`)
- `src/aurora/agents/regulamento_agent.py` (`regulamento_agent`)
- `src/aurora/tools/regulamento_tools.py` (`listar_capitulos_regulamento`, `ler_capitulo_regulamento`, `buscar_artigos_regulamento`)

`agente_aurora` não contém o texto do regulamento em suas instruções e aciona o especialista por `AgentTool` (`src/aurora/agents/root_agent.py`):

```python
    sub_agents=[reservas_agent, visitantes_agent],
    tools=[AgentTool(agent=regulamento_agent)],
```

As tools de consulta em `src/aurora/tools/regulamento_tools.py` expõem apenas:
- `listar_capitulos_regulamento()` — retorna só `numero` e `titulo` dos 14 capítulos (sem texto dos artigos);
- `ler_capitulo_regulamento(capitulo)` — retorna exclusivamente o texto de 1 capítulo;
- `buscar_artigos_regulamento(termos)` — retorna no máximo 3 artigos mais relevantes.

**Por que não depende do modelo:** o conteúdo completo de `dados/regulamento.md` não entra no prompt do agente principal nem do especialista, e as leituras sob demanda ocorrem dentro da sub-sessão isolada do `AgentTool`. Assim, capítulos de outros assuntos não ficam gravados nos eventos da sessão principal.

---

### 5. Dois moradores, uma reserva

**Arquivos:**
- `src/aurora/db.py` (`SCHEMA_SQL`, `criar_reserva_atomica`)
- `src/aurora/tools/reservas_tools.py` (`reservar_area`)

O schema em `src/aurora/db.py` impõe a unicidade de reserva ativa diretamente no SQLite:

```sql
CREATE UNIQUE INDEX IF NOT EXISTS idx_reservas_ativas_area_data
    ON reservas (area, data)
    WHERE ativa = 1;
```

E a gravação em `criar_reserva_atomica` ocorre em transação `BEGIN IMMEDIATE` capturando `sqlite3.IntegrityError`:

```python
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
```

**Por que não depende do modelo:** mesmo quando duas sessões aprovam a mesma área e data simultaneamente, o SQLite serializa a escrita e rejeita a segunda inserção no instante exato do `INSERT`. A API retorna `200` normalmente para ambas (uma com a reserva criada e outra informando que a data está ocupada), e apenas uma reserva ativa existe no banco.

---

## Como rodar

### Pré-requisitos

- Python `3.12+`
- `uv` (`https://docs.astral.sh/uv/`)
- Chave de API do Google AI Studio (`GOOGLE_API_KEY`)

### Variáveis de ambiente (`.env`)

Copie o arquivo de exemplo e preencha sua chave:

```bash
cp .env.example .env
```

> Este projeto foi feito com chave gratuita do Google AI Studio. Veja [Uso de modelo gratuito](#uso-de-modelo-gratuito).

Variáveis disponíveis:

| Variável | Obrigatória | Padrão | Descrição |
|---|---|---|---|
| `GOOGLE_API_KEY` | Sim | — | Chave da API Gemini (Google AI Studio) |
| `GEMINI_MODEL` | Não | `gemini-3.5-flash-lite` | Modelo Gemini usado pelos agentes |
| `DATA_DIR` | Não | `./dados` | Diretório dos dados iniciais imutáveis |
| `STORAGE_DIR` | Não | `./storage` | Diretório dos arquivos SQLite |
| `DB_PATH` | Não | `./storage/condominio.db` | Caminho do banco de domínio |
| `SESSION_DB_PATH` | Não | `./storage/sessoes.db` | Caminho do banco de sessões do ADK |
| `API_HOST` | Não | `0.0.0.0` | Host de bind da API |
| `API_PORT` | Não | `8000` | Porta da API |

#### Decisão de design: o modelo vem do `.env`

Nenhum agente tem o nome do modelo no código. Os quatro agentes usam o mesmo objeto `MODELO` (`src/aurora/agents/modelo.py`), que lê `GEMINI_MODEL` de `src/aurora/config.py`:

```python
GEMINI_MODEL_PADRAO = "gemini-3.5-flash-lite"
GEMINI_MODEL = (os.getenv("GEMINI_MODEL") or "").strip() or GEMINI_MODEL_PADRAO
```

- **Trocar de modelo não exige mudar código.** Basta preencher `GEMINI_MODEL` no `.env`, por exemplo quando a cota do modelo padrão acabar ou houver um modelo mais novo.
- **O `.env.example` traz `GEMINI_MODEL` sem valor**, porque o enunciado pede que ele liste os nomes das variáveis sem valores.
- **O padrão existe para a API subir com o `.env` copiado do exemplo**, preenchendo só a `GOOGLE_API_KEY`. Ele fica num único ponto do código (`GEMINI_MODEL_PADRAO`), e variável vazia ou ausente cai nele.

### Instalação

```bash
uv sync
```

### Restaurar dados iniciais

Volta `storage/condominio.db` ao estado exato de `dados/` e limpa `storage/sessoes.db`. Rode com a API parada, porque o comando apaga e recria os arquivos SQLite que ela usa:

```bash
uv run restaurar-dados
```

### Subir a API

Inicia a API em `http://localhost:8000` (na primeira execução, se o banco não existir, cria e popula a partir de `dados/`; em reinícios seguintes, preserva todos os dados):

```bash
uv run api
```

### Exemplos de uso da API

```bash
# Criar sessão para o apartamento 101
curl -s -X POST http://localhost:8000/sessoes \
  -H "Content-Type: application/json" \
  -d '{"apartamento": "101"}'

# Enviar mensagem
curl -s -X POST http://localhost:8000/sessoes/<SESSION_ID>/mensagens \
  -H "Content-Type: application/json" \
  -d '{"texto": "Quero reservar o salão de festas para 2030-04-20"}'

# Responder confirmação pendente
curl -s -X POST http://localhost:8000/sessoes/<SESSION_ID>/confirmacoes \
  -H "Content-Type: application/json" \
  -d '{"id": "<CONFIRMATION_ID>", "confirmado": true}'

# Consultar eventos da sessão
curl -s http://localhost:8000/sessoes/<SESSION_ID>/eventos

# Rotas de verificação
curl -s http://localhost:8000/apartamentos/101/reservas
curl -s http://localhost:8000/apartamentos/302/visitantes
```

### Testes e verificação

```bash
# Testes offline (não requer GOOGLE_API_KEY)
uv run pytest -v

# Fluxo completo do avaliador (requer GOOGLE_API_KEY no .env e API rodando)
uv run python scripts/verificar_fluxo.py
```

---

## Uso de modelo gratuito

Este projeto foi desenvolvido e testado **somente com o Free Tier do Google AI Studio**, porque não havia orçamento para um plano pago. O modelo padrão é o `gemini-3.5-flash-lite`.

O Free Tier limita as requisições por minuto (nos testes, `15 RPM` nesse modelo), e uma única mensagem do morador pode gastar várias chamadas. Quando o limite estoura, a API do Google responde `429 RESOURCE_EXHAUSTED`.

Para a API não devolver erro nesse caso, todos os agentes usam o modelo definido em `src/aurora/agents/modelo.py`, que espera e tenta de novo:

```python
RETRY = types.HttpRetryOptions(
    attempts=6,
    initial_delay=5.0,
    max_delay=30.0,
    exp_base=2.0,
)
```

Na prática:

- uma resposta pode demorar mais de um minuto quando a cota do minuto acabou, então use um cliente com timeout de pelo menos 3 minutos;
- só a chamada ao modelo é repetida, então nenhuma reserva ou autorização é gravada duas vezes;
- se a cota **diária** acabar, a espera não resolve: use outra chave ou outro modelo em `GEMINI_MODEL`.
