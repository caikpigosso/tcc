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

## Extensão de RF01/RF06 — Voz bilíngue configurável

Implementação do [ADR-008](adr/ADR-008-voz-bilingue-configuravel.md) entregue no código; ativação exige migração `0006` e atualização do backend/frontend. Não implica implantação no ambiente ativo.

- ✅ Persistência de dois perfis por aluno (materno/alvo); migração aditiva preserva chaves e idiomas.
- ✅ API autenticada e seção **Voz e idiomas**: idiomas, perfis e política de tutor, apoio e correção.
- ✅ Mesmo agente alterna segmentos ordenados com os perfis salvos no webhook e scheduler.
- ✅ Tipo efetivo por confirmação; fallback escrito parcial sem troca silenciosa de provedor ou duplicação.
- ✅ Testes de persistência, isolamento, roteamento, interface e envio com provedores simulados.
- 🔲 Avaliação acústica real nos dois idiomas com crédito disponível; habilitação de efeitos expressivos somente após essa validação. Controles permanecem desativados e assim identificados no painel.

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

## Extensão de RF01/RF02 — Memória de sessão

Desenho aprovado em [ADR-009](adr/ADR-009-memoria-de-sessao.md); nada implementado
ainda. Três entregas independentes, em ordem de custo — parar em qualquer uma
delas deixa o sistema coerente.

**1. `categoria_correcao` persistida** (sem vetor, sem módulo novo)

- 🔲 Migration `0007`: coluna `mensagens.categoria_correcao`
- 🔲 `Resposta` carrega a categoria; `nodes/output.py` a preenche e `agents/delivery.py` a grava
- 🔲 Agregação por janela de tempo → métrica "onde eu erro mais" no dashboard e linha compacta no prompt do tutor

**2. Resumo de sessão e carry-over** (continuidade entre dias)

- 🔲 Migration `0007`: tabela `memorias_sessao` (`sessao_id` único, `status`, `tentativas`)
- 🔲 Placeholder `pendente` gravado **na mesma transação** que fecha a sessão, nos três pontos de fechamento
- 🔲 `memoria/resumo.py` e `memoria/servico.py`; geração em `TarefasEmSegundoPlano`, com as chaves do próprio aluno
- 🔲 Job `resumir_sessoes_pendentes` (retomada por `tentativas`, desistência por `criado_em`)
- 🔲 `carregar_recentes` no prompt do tutor, em bloco próprio e **excluindo as sessões de hoje** (que já chegam por `carregar_memoria_dia`)

**3. Busca semântica sobre os resumos** (vetor)

- 🔲 Coluna `vetor_embedding vector(1024)` + índice HNSW em `memorias_sessao`
- 🔲 `MemoriaService.buscar` e consulta em `nodes/rag_retrieve.py`, em bloco separado do material do RF05
- 🔲 **Recalibrar o limiar de similaridade** sobre resumos reais: o 0,40 do ADR-005 foi medido sobre páginas web, não sobre resumos de aula — mesma distribuição vetorial, distribuição de documento diferente

Pendências registradas de saída: política de retenção dos resumos (hoje crescem
sem teto, uma linha por sessão) e visibilidade no painel de aluno cujo resumo
falhou por falta de chave válida.

## Extensão de RF01/RF04/RF06 — Agentes de estudo independentes

Desenho em revisão em [ADR-010](adr/ADR-010-multiplos-agentes-e-roteador.md):
vários agentes no mesmo número de WhatsApp, com roteador, convites, voz, material
e memória isolados por aluno e agente. Quatro entregas em ordem de dependência —
cada uma pressupõe a anterior, ao contrário das do ADR-009.

**1. Entidades e cadastro** ✅

- ✅ `db/agent_models.py`: `AgenteEstudo`, `RoteamentoConversa`, `ConviteEstudo`, `AgenteMaterial`, `MemoriaSessao`
- ✅ Migration `0007`: as tabelas acima, aditiva, com agente legado por aluno; sessões e materiais existentes migram sem duplicar
- ✅ `api/agents.py` e rotas `/agentes` autenticadas, restritas ao proprietário; agendamento passa a exigir agente ativo
- ✅ `agents/identity.py`: identidades padrão (professor legado e roteador) criadas sob demanda, sem disparar contato
- ✅ Testes de isolamento entre proprietários e de identidades padrão (`test_agentes_api.py`, `test_agent_selection.py`)

**2. Execução por agente** (roteamento e convites)

- ✅ `agents/routing_selection.py`: seleção determinística por nome, identificador ou idioma; citação, hipótese e negação não transferem
- 🔲 Runner, scheduler e webhook resolvem o **destino ativo** antes do turno; hoje só resolvem o agente legado
- 🔲 Memória, voz e material filtrados por `(usuario_id, agente_id)` em todas as consultas
- 🔲 Convites duráveis: aceite, recusa e expiração
- 🔲 Testes de concorrência, convite duplicado e ausência de vazamento de contexto entre agentes

**3. Painel de agentes** (RF06)

- ✅ Página `/agentes`: lista, cadastro e arquivamento, reusando `Card` e os tokens visuais existentes
- 🔲 Filtros de histórico, agenda e materiais por agente
- 🔲 Destino ativo e convite atual visíveis no painel

**4. Regressão e verificação**

- ✅ `make test` e `make lint` verdes
- 🔲 Aplicar a `0007` em banco real com histórico e conferir que nada é perdido ou relabelado
- 🔲 Verificação do fluxo por HTTP e navegador — o build verde não cobre o comportamento visual
- 🔲 Atualizar `ARCHITECTURE.md`, `DAG.md` e as instruções de migração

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
  É o que destrava "onde eu erro mais" nas métricas. Endereçado pela entrega 1 da
  extensão de memória de sessão (ADR-009).
- `frontend`: `npm audit` reporta vulnerabilidades cujo conserto exige atualização
  breaking do Vite — decisão pendente.
- Constantes de tempo dos jobs de material (`MATERIAL_RETOMADA_MINUTOS`,
  `MATERIAL_DESISTENCIA_HORAS`) ainda são de módulo; as de sessão já vivem em
  `config.py`, com validador que impede a expiração de comer sessões que o
  disparo ainda atenderia.
- Configuração de voz ainda não chega ao consumidor: `TTSProvider.synthesize`
  aceita `voice_id`, mas o painel não o configura. A extensão do ADR-008 cobre
  modelo e voz por idioma, com persistência e aplicação no envio na mesma entrega.
