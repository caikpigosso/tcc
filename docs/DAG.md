# DAG — Grafo de agentes (LangGraph)

Este documento descreve o grafo executado a cada turno de conversa. Implementação em `backend/app/agents/graph.py`; nós em `backend/app/agents/nodes/`.

## 1. Estado (`AgentState`)

```python
class AgentState(TypedDict):
    # entrada
    usuario_id: str
    sessao_id: str
    idioma_alvo: str              # ex.: "en", "es"
    idioma_materno: str           # ex.: "pt-BR"
    modo: Literal["reativo", "proativo"]
    mensagem_texto: str           # texto do aluno (já transcrito se era áudio)
    mensagem_era_audio: bool
    historico: list[Turno]        # últimos N turnos da sessão
    ultimo_audio_agente: str | None   # transcrição do último áudio enviado (p/ RF03)

    # produzido pelos nós
    intencao: Intencao | None     # conversar | agendar | nao_entendi | enviar_url | encerrar
    agendamento: Agendamento | None
    url_enviada: str | None
    contexto_rag: list[str]
    tem_erro: bool
    correcao: str | None
    resposta_texto: str | None
    resposta_em_audio: bool

    # saída
    respostas: list[Resposta]     # o que será enviado ao WhatsApp, em ordem
```

## 2. Grafo

```mermaid
flowchart TD
    START([START]) --> INT[classificar_intencao]

    INT -->|agendar| AGD[extrair_agendamento]
    INT -->|nao_entendi| TRD[transcrever_traduzir]
    INT -->|enviar_url| URL[registrar_url]
    INT -->|encerrar| ENC[encerrar_sessao]
    INT -->|conversar| DET[detectar_erro]

    DET -->|tem_erro| COR[gerar_correcao]
    DET -->|sem_erro| RAGN[recuperar_contexto]
    COR --> RAGN

    RAGN --> RESP[gerar_resposta]
    RESP --> FMT[formatar_saida]

    AGD --> FMT
    TRD --> FMT
    URL --> FMT
    ENC --> FMT

    FMT --> END([END])
```

Modo **proativo** (sessão agendada disparada pelo scheduler) entra direto em `recuperar_contexto` → `gerar_resposta` → `formatar_saida`, com `mensagem_texto=""`.

## 3. Nós

| Nó | Arquivo | Entrada lida | Saída escrita | Usa LLM? | RF |
|---|---|---|---|---|---|
| `classificar_intencao` | `nodes/intent.py` | `mensagem_texto`, `historico`, `ultimo_audio_agente` | `intencao`, `url_enviada` | Sim (modelo rápido/barato) | RF01, RF03, RF04, RF05 |
| `extrair_agendamento` | `nodes/scheduling.py` | `mensagem_texto` | `agendamento`, `resposta_texto` | Sim (extração estruturada) | RF04 |
| `transcrever_traduzir` | `nodes/fallback.py` | `ultimo_audio_agente`, `idioma_materno` | `resposta_texto` | Sim (tradução) | RF03 |
| `registrar_url` | `nodes/materials.py` | `url_enviada` | `resposta_texto` | Não (delega ao RAG **em segundo plano**) | RF05 |
| `encerrar_sessao` | `nodes/session.py` | — | `resposta_texto` | Não | — |
| `detectar_erro` | `nodes/correction.py` | `mensagem_texto`, `idioma_alvo` | `tem_erro`, `correcao` | Sim (modelo forte) | RF02 |
| `gerar_correcao` | `nodes/correction.py` | `correcao` | (formata) | Não | RF02 |
| `recuperar_contexto` | `nodes/rag_retrieve.py` | `mensagem_texto`, `usuario_id` | `contexto_rag` | Não (embedding + pgvector) | RF05 |
| `gerar_resposta` | `nodes/responder.py` | `historico`, `contexto_rag`, `correcao`, `modo` | `resposta_texto`, `resposta_em_audio` | Sim (modelo forte) | RF01 |
| `formatar_saida` | `nodes/output.py` | tudo acima | `respostas` | Não | RF01, RF02 |

## 4. Regras de roteamento

- `classificar_intencao` retorna uma de: `conversar`, `agendar`, `nao_entendi`, `enviar_url`, `encerrar`.
  - `nao_entendi` só é válido se `ultimo_audio_agente` existir; caso contrário cai em `conversar`.
  - Se a mensagem contém uma URL http(s) e nada mais relevante → `enviar_url`.
- `detectar_erro` → `tem_erro=True` quando o LLM identifica erro gramatical, ortográfico ou construção não nativa. Mensagens muito curtas (≤ 2 palavras) ou só emoji nunca disparam correção.
- `formatar_saida` monta `respostas` **nesta ordem**: (1) correção em texto, se houver; (2) resposta principal — em áudio se `resposta_em_audio`, senão texto; (3) confirmação de agendamento/URL, se houver.

## 5. Política de modelos (roteador `llm/router.py`)

| Tarefa | Perfil | Exemplo de modelo |
|---|---|---|
| Classificar intenção, extrair agendamento | `rapido` | DeepSeek-chat, GPT-4o-mini |
| Detectar erro, gerar resposta, traduzir | `forte` | Anthropic (Sonnet), GPT-4o |
| Embeddings | `embedding` | **local**: `Qwen/Qwen3-Embedding-0.6B` em CPU (1024 dims, sem chave do aluno — ADR-005) |

O perfil é escolhido pelo nó; o provedor concreto é decidido pelo roteador com base nos tokens que o aluno cadastrou e na ordem de preferência em `config.py`. Falha → fallback para o próximo provedor disponível. O perfil `embedding` é a exceção: roda localmente e não depende de chave.

## 6. Checkpointing e memória

- Checkpointer: `PostgresSaver` do LangGraph (mesmo banco), `thread_id = sessao_id`. Permite retomar um turno interrompido e inspecionar estado para debug.
- Memória de longo prazo do aluno (nível, erros recorrentes) **não** está no estado do grafo — é lida de `usuarios`/`mensagens` ao montar o `AgentState`.

## 7. Testabilidade

Cada nó é uma função pura sobre o estado que recebe os serviços (`LLMRouter`, `RAGService`, ...) via `config["configurable"]`. Nos testes, injetam-se dublês. `tests/test_agents_graph.py` compila o grafo com stubs e verifica os caminhos da tabela acima.
