# Arquitetura do AILang

## 1. Visão geral

O AILang é composto por três partes que compartilham um mesmo banco de dados:

1. **Backend (FastAPI)** — expõe (a) o webhook do WhatsApp, (b) a API REST do dashboard e (c) o agendador de sessões proativas.
2. **Grafo de agentes (LangGraph)** — executa, a cada mensagem recebida, um fluxo com estado que interpreta a intenção do aluno, detecta e corrige erros, recupera contexto (RAG) e produz a resposta em texto e/ou áudio.
3. **Frontend (React)** — dashboard onde o aluno gerencia perfil, tokens de API, agendamentos, materiais de contexto e histórico.

```mermaid
flowchart LR
    WA[WhatsApp<br/>Meta Cloud API] -->|webhook| API[FastAPI]
    API --> G[Grafo LangGraph]
    G --> LLM[Roteador LLM<br/>OpenAI / Anthropic / DeepSeek]
    G --> VOZ[Voz<br/>STT / TTS]
    G --> RAG[RAG<br/>Qwen3-Embedding local + pgvector]
    G --> DB[(PostgreSQL)]
    API --> DB
    SCH[APScheduler] -->|sessão agendada| G
    SCH --> DB
    FE[Dashboard React] -->|REST + JWT| API
```

## 2. Componentes do backend (`backend/app/`)

| Módulo | Responsabilidade | Depende de |
|---|---|---|
| `main.py` | Cria a app FastAPI, registra routers, inicia o scheduler. | `api`, `whatsapp`, `scheduler` |
| `config.py` | Carrega variáveis de ambiente tipadas (pydantic-settings). | — |
| `db/` | Modelos SQLAlchemy, sessão, base. Espelha o diagrama de classes. | — |
| `auth/` | Hash de senha (bcrypt) e emissão/validação de JWT para o dashboard. | `db` |
| `crypto/` | AES-256-GCM para cifrar tokens de API do aluno (RNF01). | — |
| `llm/` | Interfaces `LLMProvider` / `EmbeddingProvider` + roteador com fallback. O provedor de embeddings padrão é **local** (`Qwen/Qwen3-Embedding-0.6B`, CPU) e não usa chave do aluno. | `crypto` (descriptografa a chave do aluno) |
| `voice/` | Interfaces `STTProvider` / `TTSProvider` + adaptadores ElevenLabs e Fish Audio. | `crypto` |
| `rag/` | Crawler de URL, chunking, geração de embeddings (modelo local, ADR-005), busca por similaridade em pgvector. | `llm`, `db` |
| `agents/` | Estado, nós e o grafo LangGraph. Sem I/O direto — recebe serviços por injeção. | `llm`, `voice`, `rag` |
| `whatsapp/` | Cliente de envio e handler do webhook de recebimento. | `agents`, `db` |
| `scheduler/` | Jobs cron: dispara sessões proativas no horário agendado (RF04). | `whatsapp`, `agents`, `db` |
| `api/` | Rotas REST do dashboard (auth, tokens, agendamentos, materiais, histórico). | `auth`, `crypto`, `db` |

### Princípios

- **Adaptadores nas bordas.** SDKs externos só são chamados dentro de `llm/providers/`, `voice/`, `whatsapp/client.py` e `rag/crawler.py`. O resto do sistema conversa com interfaces abstratas — isso é o que torna o framework agnóstico (RNF02).
- **Nós puros.** Cada nó do grafo é `f(state) -> dict` e recebe os serviços via `RunnableConfig`. Facilita teste unitário sem rede.
- **Segredo só em memória.** Tokens do aluno são descriptografados no início do request e descartados no fim. Nunca em log, nunca em cache.

## 3. Fluxo de uma mensagem recebida

1. Meta envia POST ao `/webhook/whatsapp`.
2. `whatsapp/webhook.py` valida assinatura, identifica o aluno pelo telefone, persiste a `Mensagem` bruta.
3. Se for áudio, baixa a mídia e chama `voice.stt` → texto.
4. Monta o `AgentState` (histórico da sessão, contexto RAG relevante, perfil do aluno) e invoca o grafo (`agents/graph.py`).
5. O grafo produz `respostas: list[Resposta]` (texto de correção, texto/áudio da continuação, etc. — ver `DAG.md`).
6. `whatsapp/client.py` envia cada resposta em ordem. Áudio passa antes por `voice.tts`.
7. Tudo é persistido em `mensagens`; se o grafo detectou intenção de agendamento, `scheduler` registra o job.

## 4. Fluxo de uma sessão proativa (RF04)

1. `scheduler/jobs.py` roda a cada minuto e busca `sessoes_estudo` com `status='pendente'` e `data_agendada <= now`.
2. Para cada uma, monta um `AgentState` com `modo='proativo'` e o tópico/material associado e invoca o grafo.
3. O grafo gera a saudação inicial → `whatsapp/client.py` envia → sessão vira `em_andamento`.

## 5. Modelo de dados

Espelha o diagrama de classes do projeto. Tabelas: `usuarios`, `configuracoes_api`, `sessoes_estudo`, `mensagens`, `materiais_contexto` (com coluna `vetor_embedding vector(1024)`, dimensão do `Qwen3-Embedding-0.6B` — ADR-005). DDL completa em `backend/alembic/versions/`.

```mermaid
erDiagram
    usuarios ||--|| configuracoes_api : possui
    usuarios ||--o{ sessoes_estudo : agenda
    usuarios ||--o{ materiais_contexto : fornece
    sessoes_estudo ||--o{ mensagens : contem
```

## 6. Segurança

- Tokens de API: AES-256-GCM, chave mestra em `AILANG_MASTER_KEY` (32 bytes, base64), nonce único por registro (ADR-003).
- Senhas: bcrypt.
- Dashboard: JWT de curta duração (60 min) em header `Authorization: Bearer`.
- Webhook: validação de `X-Hub-Signature-256` com `WHATSAPP_APP_SECRET`.
- Nunca logar payloads contendo tokens ou conteúdo de mensagens em produção.

## 7. Requisitos não funcionais → onde são atendidos

| RNF | Mecanismo |
|---|---|
| RNF01 Criptografia | `crypto/aes.py` + coluna `*_criptografado` |
| RNF02 Agnóstico de LLM | `llm/base.py` + `llm/router.py` |
| RNF03 Baixa latência de áudio | Streaming no TTS; STT assíncrono; envio de correção em texto antes do áudio |
| RNF04 Controle de acesso | `auth/` + dependência `get_current_user` em todas as rotas |
