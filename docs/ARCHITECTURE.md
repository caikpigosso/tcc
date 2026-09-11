# Arquitetura do AILang

## 1. Visão geral

**Evolução em desenho, ainda não implementada:** a [ADR-010](adr/ADR-010-multiplos-agentes-e-roteador.md)
propõe agentes de estudo com histórico/idioma próprios e um roteador no mesmo
WhatsApp. O fluxo e o modelo abaixo não representam essa evolução como entregue.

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
    G --> MEM[Memória de sessão<br/>resumo + pgvector]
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
| `memoria/` | Resumo de sessão encerrada, seu embedding e a busca sobre os resumos (ADR-009). Mesmo espaço vetorial do `rag/`, tabela separada. | `llm`, `db` |
| `agents/` | Estado e grafo LangGraph; nós usam serviços injetados. Runner, memória e confirmação de entrega acessam o banco. | `llm`, `voice`, `rag`, `memoria`, `db` |
| `whatsapp/` | Cliente de envio e handler do webhook de recebimento. | `agents`, `db` |
| `scheduler/` | Jobs cron: dispara sessões proativas no horário agendado (RF04), retoma materiais travados (RF05) e resumos de sessão pendentes (ADR-009). | `whatsapp`, `agents`, `rag`, `memoria`, `db` |
| `api/` | Rotas REST do dashboard (auth, tokens, agendamentos, materiais, histórico). | `auth`, `crypto`, `db` |

### Princípios

- **Adaptadores nas bordas.** SDKs externos só são chamados dentro de `llm/providers/`, `voice/`, `whatsapp/client.py` e `rag/crawler.py`. O resto do sistema conversa com interfaces abstratas — isso é o que torna o framework agnóstico (RNF02).
- **Nós puros.** Cada nó do grafo é `f(state) -> dict` e recebe os serviços via `RunnableConfig`. Facilita teste unitário sem rede.
- **Segredo só em memória.** Tokens do aluno são descriptografados no início do request e descartados no fim. Nunca em log, nunca em cache.

## 3. Fluxo de uma mensagem recebida

1. Meta envia POST ao `/webhook/whatsapp`.
2. `whatsapp/webhook.py` valida assinatura e identifica o aluno pelo telefone.
3. Se for áudio, baixa a mídia e chama `voice.stt` → texto.
4. O runner persiste a entrada aceita, monta o `AgentState` (histórico da sessão, contexto do mesmo dia, resumos das sessões anteriores, contexto RAG relevante, perfil do aluno) e invoca o grafo (`agents/graph.py`).
5. O grafo produz `respostas: list[Resposta]` (texto de correção, texto/áudio da continuação, etc. — ver `DAG.md`).
6. `whatsapp/client.py` envia cada resposta em ordem. Áudio passa antes por `voice.tts`.
7. Cada envio com ID confirmado chama `agents/delivery.py` para persistir a resposta com o tipo efetivo: `texto` quando o TTS falha e a alternativa escrita funciona; `audio` quando a síntese e o envio de áudio funcionam. Respostas ainda não confirmadas não são gravadas como enviadas. Agendamentos são persistidos pelo runner. O mesmo contrato de confirmação é usado pelo webhook e pelo scheduler, nos canais Meta e QR.

A confirmação representa aceitação do transporte, não entrega/leitura no aparelho. Não há transação distribuída entre WhatsApp e banco nem reenvio automático de uma saída perdida. Áudios legados sem ID permanecem no banco, mas não são tratados como áudios confirmados pelo contexto/RF03. Ver [diagnóstico e capacidades de voz](VOZ.md).

### Política de ensino bilíngue

O tutor recebe também contexto parcial das outras sessões do mesmo dia local,
limitado a 60 mensagens/12.000 caracteres e separado do histórico recente. Isso permite
retomar assuntos após o encerramento de uma sessão sem misturar dados de outros alunos.
Correções antigas e saídas sem confirmação não entram nesse bloco. Os dias anteriores
chegam como resumo, não como transcrição, em blocos próprios que começam onde esse
recorte do dia termina ([ADR-009](adr/ADR-009-memoria-de-sessao.md)). O filtro de idioma
do avaliador usa Lingua offline sobre a citação proposta, não apenas instruções ao LLM.
Limites e contratos estão em [DAG](DAG.md) e [RF02](specs/SPEC-RF02-correcao-pedagogica.md).

O tutor usa `idioma_materno` para orientar e explicar, introduzindo `idioma_alvo` em exemplos e exercícios curtos. A dificuldade é adaptada ao histórico recente, sem classificação CEFR ou currículo persistente. Correções textuais são enviadas antes da continuação e entram no contexto do tutor. STT e TTS do diálogo usam detecção automática para permitir alternância de idiomas, inclusive nas sessões proativas. A transcrição textual não permite diagnosticar pronúncia. Regras e limites de validação estão nos SPECs RF01–RF03.

### Evolução aprovada: voz por idioma e agente

O modo bilíngue configurável permite ao mesmo agente alternar os dois idiomas com perfis independentes de provedor, modelo e voz. O runner captura preferências e idiomas antes do primeiro `await`, tanto no webhook quanto no scheduler. O envelope estruturado é validado contra a política de tutor, apoio ou correção; cada segmento resolve o perfil salvo e é enviado e confirmado individualmente. A migração `0006` adiciona preferências JSON e metadados nullable sem alterar chaves. O painel `/voz` usa GET/PUT `/api/v1/voz` e GET `/api/v1/voz/catalogo`. Sem configuração ativa, permanece o legado; não há troca silenciosa de voz após falha. Contratos e limites: [ADR-008](adr/ADR-008-voz-bilingue-configuravel.md) e [Voz](VOZ.md).

## 4. Fluxo de uma sessão proativa (RF04)

1. `scheduler/jobs.py` roda a cada minuto e busca `sessoes_estudo` com `status='pendente'` e `data_agendada <= now`.
2. Para cada uma, monta um `AgentState` com `modo='proativo'` e o tópico/material associado e invoca o grafo.
3. O job reserva a sessão como `em_andamento`; o grafo gera a saudação e `whatsapp/client.py` envia, confirmando cada mensagem conforme RF01.

O lifespan injeta o cliente do canal configurado: Cloud API no modo Meta e conexão QR no modo QR. Sem cliente QR disponível, o ciclo de disparo aguarda sem reservar sessões e sem usar a Meta como alternativa. O reconhecimento de conexão deve ocorrer também após reinício, sem exigir uma nova mensagem do aluno. Um pedido por prazo relativo só entra nessa fila quando o ramo de agendamento cria a sessão pendente; uma promessa textual do tutor não cria timer.

## 5. Modelo de dados

Espelha o diagrama de classes do projeto. Tabelas: `usuarios`, `configuracoes_api`, `sessoes_estudo`, `mensagens`, `materiais_contexto` e `memorias_sessao` — as duas últimas com coluna `vetor_embedding vector(1024)`, dimensão do `Qwen3-Embedding-0.6B` (ADR-005). DDL completa em `backend/alembic/versions/`.

`memorias_sessao` guarda uma linha por sessão encerrada (ADR-009): o resumo em prosa e seu embedding. A restrição de unicidade em `sessao_id` é o que garante que reprocessar um resumo substitua a linha em vez de duplicá-la, e é também o caminho de volta do resumo para a transcrição literal.

```mermaid
erDiagram
    usuarios ||--|| configuracoes_api : possui
    usuarios ||--o{ sessoes_estudo : agenda
    usuarios ||--o{ materiais_contexto : fornece
    usuarios ||--o{ memorias_sessao : acumula
    sessoes_estudo ||--o{ mensagens : contem
    sessoes_estudo ||--o| memorias_sessao : resume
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
| RNF03 Baixa latência de áudio | STT/TTS assíncronos; correção em texto antes do áudio. A síntese atual recebe o binário completo, sem streaming de saída. Metas de latência exigem medição. |
| RNF04 Controle de acesso | `auth/` + dependência `get_current_user` em todas as rotas |
