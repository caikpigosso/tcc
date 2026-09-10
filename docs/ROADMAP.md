# Roadmap

Status: 🔲 a fazer · 🔄 em andamento · ✅ concluído

## Fase 0 — Fundação (set/2026) 🔄

- ✅ Estrutura do repositório, tooling, documentação base (ARCHITECTURE, DAG, SPECs, ADRs)
- ✅ Modelos SQLAlchemy + migration inicial (espelho do diagrama de classes)
- ✅ Criptografia AES-256-GCM de tokens (RNF01) com testes
- ✅ Autenticação JWT do dashboard (RNF04) com testes
- ✅ Esqueleto do grafo LangGraph com nós stub e testes de roteamento
- ✅ Roteador multi-LLM com interface e fallback (RNF02) com testes
- 🔲 CI local (`make test` + `make lint` verdes)

## Fase 1 — Conversa por texto (RF01 texto, RF02)

- 🔲 Adaptadores reais: OpenAI, Anthropic, DeepSeek
- 🔲 Webhook do WhatsApp (recebimento + verificação de assinatura)
- 🔲 Cliente de envio de texto
- 🔲 Nós `classificar_intencao`, `detectar_erro`, `gerar_resposta` com prompts reais
- 🔲 Persistência de `mensagens` e histórico por sessão
- 🔲 Teste ponta a ponta com número de teste da Meta

## Fase 2 — Dashboard (RF06)

- 🔲 API REST: auth, tokens, agendamentos, materiais, histórico
- 🔲 Frontend: Login, Cadastro, Dashboard, Tokens, Agendamentos, Materiais, Histórico
- 🔲 Fluxo completo: cadastrar token → usar na conversa

## Fase 3 — Áudio (RF01 áudio, RF03)

- 🔲 STT (ElevenLabs Scribe / Fish Audio)
- 🔲 TTS com streaming
- 🔲 Download/upload de mídia no WhatsApp
- 🔲 Nó `transcrever_traduzir` e política "correção em texto antes do áudio"

## Fase 4 — Proatividade (RF04)

- 🔲 Nó `extrair_agendamento` (data/hora em linguagem natural, fuso do aluno)
- 🔲 APScheduler + job de disparo de sessões
- 🔲 Modo proativo no grafo

## Fase 5 — RAG (RF05)

- 🔲 Crawler + limpeza de HTML
- 🔲 Embeddings + pgvector + busca por similaridade
- 🔲 Nós `registrar_url` e `recuperar_contexto`

## Fase 6 — Qualidade e defesa

- 🔲 Cobertura de testes ≥ 80% no backend
- 🔲 Observabilidade (LangSmith ou logs estruturados)
- 🔲 Métricas de desempenho do aluno no dashboard
- 🔲 Documentação final para a banca
