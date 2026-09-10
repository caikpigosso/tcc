# Roadmap

Status: 🔲 a fazer · 🔄 em andamento · ✅ concluído

## Fase 0 — Fundação (set/2026) ✅

- ✅ Estrutura do repositório, tooling, documentação base (ARCHITECTURE, DAG, SPECs, ADRs)
- ✅ Modelos SQLAlchemy + migration inicial (espelho do diagrama de classes)
- ✅ Criptografia AES-256-GCM de tokens (RNF01) com testes
- ✅ Autenticação JWT do dashboard (RNF04) com testes
- ✅ Esqueleto do grafo LangGraph com nós stub e testes de roteamento
- ✅ Roteador multi-LLM com interface e fallback (RNF02) com testes
- ✅ CI local (`make test` + `make lint` verdes)

## Fase 1 — Conversa por texto (RF01 texto, RF02) ✅

- ✅ Adaptadores reais: OpenAI, Anthropic, DeepSeek (HTTP direto, sem SDK)
- ✅ Webhook do WhatsApp (recebimento + verificação de assinatura HMAC)
- ✅ Cliente de envio de texto
- ✅ Nós `classificar_intencao`, `detectar_erro`, `gerar_resposta` com prompts reais
- ✅ Runner de turno: sessão, histórico, idempotência por `whatsapp_message_id`
- ✅ Persistência de `mensagens` e histórico por sessão
- 🔲 Teste ponta a ponta com número de teste da Meta

## Fase 2 — Dashboard (RF06) ✅

- ✅ API REST: auth, me, tokens, agendamentos, materiais, histórico
- ✅ Frontend: Login, Cadastro, Dashboard, Tokens, Agendamentos, Materiais, Histórico
- ✅ Validar o token no provedor antes de salvar (422 se recusado, 502 se não deu para conferir)
- 🔲 Fluxo completo verificado ponta a ponta: cadastrar token → usar na conversa

## Fase 3 — Áudio (RF01 áudio, RF03) ✅

- ✅ STT (ElevenLabs Scribe / Fish Audio)
- ✅ TTS (saída em OGG/Opus, o formato de mensagem de voz do WhatsApp)
- ✅ Download/upload de mídia no WhatsApp
- ✅ Nó `transcrever_traduzir` e política "correção em texto antes do áudio"
- 🔲 TTS com streaming (hoje a síntese é de uma vez só)

## Fase 4 — Proatividade (RF04) ✅

- ✅ Nó `extrair_agendamento` (data/hora em linguagem natural, fuso do aluno)
- ✅ Persistência da `SessaoEstudo` a partir do agendamento extraído
- ✅ APScheduler + job de disparo de sessões, com reserva por `UPDATE ... rowcount`
- ✅ Modo proativo no grafo
- ✅ Recorrência (diária/semanal) reagendada no fuso do aluno
- ✅ Preferência de áudio do aluno (§7) — coluna, API e controle no dashboard
- ✅ Job de expiração de sessão ociosa (§8) e de pendente atrasada além do teto

## Fase 5 — RAG (RF05) ✅

- ✅ Crawler + limpeza de HTML
- ✅ Provedor local de embeddings (`Qwen/Qwen3-Embedding-0.6B`, CPU) carregado no lifespan
- ✅ Embeddings assimétricos (consulta com instrução) + pgvector + busca por similaridade
- ✅ Nós `registrar_url` e `recuperar_contexto`
- ✅ Respeitar `robots.txt` no crawler, com cache por host (SPEC-RF05 §2)
- ✅ Confirmação imediata ao aluno, indexação em segundo plano (SPEC-RF05 §5)
- ✅ Avisar o aluno pelo WhatsApp quando uma URL falha, com o motivo real
- ✅ Indexação durável: placeholder antes do trabalho, retomada e desistência
- ✅ Limiar de similaridade calibrado com o modelo real (0,40 — ADR-005)
- ✅ Busca vetorial validada contra Postgres 16 + pgvector 0.8.6 real (`make test-pg`)

## Fase 6 — Qualidade e defesa

- ✅ Cobertura de testes ≥ 80% no backend (**88%** — `make coverage` falha abaixo disso)
- ✅ Teste de integração com o grafo real (`test_integracao_grafo.py`)
- ✅ Observabilidade: log estruturado em JSON, correlação por turno e métricas
- ✅ Métricas de desempenho do aluno no dashboard
- 🔲 Documentação final para a banca

## Índices

Revisados na migration `0004` contra as consultas que o código faz de fato:
`idx_sessoes_usuario` cobre a única FK que estava descoberta, e o
`idx_telefone_whatsapp` redundante (a coluna já é `UNIQUE`) foi removido.

Pendente de decisão: o índice **HNSW** de `materiais_contexto` convive mal com o
filtro `usuario_id`, de cardinalidade alta — o pgvector busca os vizinhos mais
próximos globalmente e só depois aplica o `WHERE`, o que pode devolver menos que
`k` resultados, ou nenhum, mesmo havendo material do aluno. Enquanto o volume for
pequeno o planejador prefere varredura sequencial (exata), então não há problema
prático hoje. Ao crescer, as saídas são `SET hnsw.iterative_scan = strict_order`
na conexão (pgvector ≥ 0.8) ou particionar por aluno; índice parcial não serve,
porque pressupõe poucos valores distintos no filtro.

## Dívidas conhecidas

- Cobertura baixa onde o código toca o mundo externo e o teste de unidade não
  alcança: `whatsapp/client.py` (52%), `main.py` (34%, quase todo o `lifespan`),
  `db/session.py` (60%). São os trechos que só um teste de integração real
  exercita — daí o item do número de teste da Meta continuar aberto.

- Colunas que hoje são improvisadas no campo `titulo` de `materiais_contexto`:
  `tentativas`, `motivo_erro` e `avisado_em`. Funciona, mas o rótulo é texto
  sem restrição — as colunas próprias tornariam a desistência imune a rótulo
  corrompido e o motivo consultável.
- Persistir `categoria_correcao`: o runner já tem o valor em mãos e o descarta.
  É o que destrava "onde eu erro mais" nas métricas.
- `frontend`: `npm audit` reporta vulnerabilidades cujo conserto exige atualização
  breaking do Vite — decisão pendente.
- Constantes de tempo dos jobs de material (`MATERIAL_RETOMADA_MINUTOS`,
  `MATERIAL_DESISTENCIA_HORAS`) ainda são de módulo; as de sessão já vivem em
  `config.py`, com validador que impede a expiração de comer sessões que o
  disparo ainda atenderia.
- `voice_id` (voz preferida do tutor): `TTSProvider.synthesize` já aceita, mas nada
  passa o valor — a coluna só vale a pena junto com o consumidor em `whatsapp/client.py`.
