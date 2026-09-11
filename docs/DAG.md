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
    preferencia_audio: bool
    configuracao_voz: ConfiguracaoVoz | None  # snapshot imutável do turno
    voz_configuracao_invalida: bool
    historico: list[Turno]        # últimos N turnos da sessão
    memoria_dia: list[Turno]      # outras sessões do mesmo dia local, contexto parcial
    ultimo_audio_agente: str | None   # transcrição do último áudio enviado (p/ RF03)

    # produzido pelos nós
    intencao: Intencao | None     # conversar | agendar | nao_entendi | enviar_url | encerrar
    agendamento: Agendamento | None
    url_enviada: str | None
    contexto_rag: list[str]
    tem_erro: bool
    correcao: Correcao | None
    correcao_texto: str | None
    resposta_texto: str | None
    resposta_em_audio: bool
    respostas_segmentadas: list[Resposta] | None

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
| `transcrever_traduzir` | `nodes/fallback.py`, `nodes/fallback_segments.py` | `ultimo_audio_agente`, idiomas, configuração | `resposta_texto` ou `respostas_segmentadas` | Sim (tradução) | RF03 |
| `registrar_url` | `nodes/materials.py` | `url_enviada` | `resposta_texto` | Não (delega ao RAG **em segundo plano**) | RF05 |
| `encerrar_sessao` | `nodes/session.py` | — | `resposta_texto` | Não | — |
| `detectar_erro` | `nodes/correction.py` | `mensagem_texto`, `idioma_alvo`, `idioma_materno`, `historico` | `tem_erro`, `correcao` | Sim (modelo forte) | RF02 |
| `gerar_correcao` | `nodes/correction.py` | `correcao`, `idioma_materno` | `correcao_texto` | Não | RF02 |
| `recuperar_contexto` | `nodes/rag_retrieve.py` | `mensagem_texto`, `usuario_id` | `contexto_rag`, `memorias_similares` | Não (embedding + pgvector) | RF05, ADR-009 |
| `gerar_resposta` | `nodes/responder.py` | `historico`, `memoria_dia`, `contexto_rag`, `memorias_recentes`, `memorias_similares`, `correcao_texto`, idiomas, `modo`, configuração | `resposta_texto`/`resposta_em_audio` ou `respostas_segmentadas` | Sim (modelo forte) | RF01 |
| `formatar_saida` | `nodes/output.py` | tudo acima | `respostas` | Sim, apenas para adaptar apoio ainda não segmentado no modo configurado | RF01, RF02 |

## 4. Regras de roteamento

- `classificar_intencao` retorna uma de: `conversar`, `agendar`, `nao_entendi`, `enviar_url`, `encerrar`.
  - Sinais de horário, prazo relativo e pedido de retorno habilitam a classificação de agendamento pelo LLM rápido. Uma duração mencionada em conversa não é confirmação de agenda; o ramo `agendar` precisa produzir o objeto de agendamento para o runner persistir uma sessão pendente.
  - `nao_entendi` só é válido se `ultimo_audio_agente` existir; caso contrário cai em `conversar`. Uma confirmação curta após a oferta de tradução também entra nesse ramo, antes das heurísticas gerais.
  - `agents/help_request.py` distingue ajuda atual de negação, menção, futuro ou condição. “Depois traduzimos se precisar” continua em `conversar`; “não entendi, traduz” e “se puder, traduz” continuam sendo ajuda atual. Intenção e tradução usam a mesma decisão.
  - Se a mensagem contém uma URL http(s) e nada mais relevante → `enviar_url`.
- `detectar_erro` → `tem_erro=True` quando o LLM identifica erro gramatical, ortográfico ou construção não nativa. Mensagens muito curtas (≤ 2 palavras) ou só emoji nunca disparam correção.
- O detector usa quatro turnos de contexto e pede que o LLM analise somente a mensagem atual no idioma alvo. Saídas inválidas, trechos originais ausentes da mensagem atual ou alegações de pronúncia sem evidência acústica são descartados. Diferenças tipográficas e espaços são normalizados na comparação do trecho. Limites de palavra são exigidos nas extremidades alfanuméricas, não após pontuação: uma frase citada que termina em ponto continua válida em STT sem espaço antes da próxima frase (`swords.I`).
- Antes de aceitar o feedback, `agents/language.py` rejeita trechos identificados localmente como maternos com confiança ≥ 0,8 entre os dois idiomas do aluno. A verificação é sobre a citação proposta, não a mensagem mista inteira. Mudanças apenas de espaços também não geram correção. Esse filtro estatístico é conservador, não uma prova de idioma para trechos ambíguos.
- `agents/memory.py` recupera até 60 mensagens/12.000 caracteres de outras sessões do mesmo dia no fuso do aluno (UTC se inválido), sem registros futuros, correções ou saídas do agente sem ID confirmado. O bloco `memoria_dia` chega apenas ao tutor, separado do histórico recente; não dispara comandos antigos nem muda o último áudio de RF03. É contexto parcial, não memória ilimitada de dias anteriores. A consulta é isolada por usuário e não modifica registros legados.
- `gerar_resposta` usa o idioma efetivo da política como base da conversa (materno no padrão bilíngue), responde ao conteúdo sem repetir a correção e reserva explicações gramaticais para pedidos do aluno. Exercícios são opcionais. A dificuldade acompanha a compreensão demonstrada no histórico; o bloco de correção atual também entra no contexto do tutor.
- `agents/conversation_language.py` reconhece pedidos explícitos de idioma em português/inglês na mensagem atual e nos turnos do aluno do histórico disponível. Só restringe a política bilíngue do tutor, sem alterar a configuração salva ou as políticas de apoio/correção. Um pedido mais recente substitui o anterior; explicação pontual explicitamente no materno libera o tutor bilíngue no turno atual. Não persiste escolha fora da janela carregada, nem lê comandos de outras sessões ou das falas do tutor.
- Quando há entrada do aluno, a mensagem final `user` contém JSON com `mensagem_aluno` e `correcao_preparada`, inclusive `null` quando não há feedback preparado. Assim, o tutor recebe explicitamente a ausência de correção, em vez de reavaliar a frase sem esse contexto. `null` não comprova acerto gramatical: também pode resultar da guarda de custo ou de uma avaliação inválida. O bloco não é uma mensagem `assistant` final, evitando prefill incompatível com provedores.
- No modo de voz configurado, o histórico `assistant` também usa o envelope `segmentos`, preservando o texto literal e convertendo o idioma registrado para `materno`/`alvo` (variantes regionais usam a língua base). Sem idioma conhecido, fora do par ou não permitido para a resposta atual, a fala antiga entra como dado `resposta_anterior_do_tutor`, não como exemplo de saída. O modo legado mantém texto livre. Essa serialização ocorre apenas no pedido ao LLM: não reescreve o banco nem as mensagens do painel. A uniformidade evita exemplos livres quando a geração exige JSON e exemplos maternos quando o aluno pediu imersão no alvo.
- `formatar_saida` monta `respostas` **nesta ordem**: (1) correção em texto, se houver; (2) resposta principal — em áudio se `resposta_em_audio`, senão texto; (3) confirmação de agendamento/URL, se houver.
- No modo configurado, o tutor retorna segmentos `materno`/`alvo` em vez de texto misto. `segments.py` valida estrutura, limites e política e resolve o perfil de cada idioma. `formatar_saida` mantém a ordem; adapta confirmações de apoio à política com uma chamada adicional ao LLM, mas não reescreve citações protegidas do RF03. A política de correção escolhe a língua da explicação, sem traduzir o trecho original/corrigido. Estrutura válida não garante idioma semântico correto ou fidelidade factual da prosa gerada.
- O runner captura configuração, idiomas e preferência de áudio antes do primeiro `await`. Webhook e scheduler sintetizam cada segmento com provedor/modelo/voz resolvidos, sem fallback silencioso de provedor. Só o callback de envio confirmado grava idioma, origem e tipo efetivo. Efeitos expressivos permanecem desativados.

## 5. Política de modelos (roteador `llm/router.py`)

| Tarefa | Perfil | Exemplo de modelo |
|---|---|---|
| Classificar intenção, extrair agendamento | `rapido` | DeepSeek-chat, GPT-4o-mini |
| Detectar erro, gerar resposta, traduzir | `forte` | Anthropic (Sonnet), GPT-4o |
| Embeddings | `embedding` | **local**: `Qwen/Qwen3-Embedding-0.6B` em CPU (1024 dims, sem chave do aluno — ADR-005) |

O perfil é escolhido pelo nó; o provedor concreto é decidido pelo roteador com base nos tokens que o aluno cadastrou e na ordem de preferência em `config.py`. Falha → fallback para o próximo provedor disponível. O perfil `embedding` é a exceção: roda localmente e não depende de chave.

## 6. Checkpointing e memória

- `construir_grafo` aceita checkpointer opcional, mas o runner padrão compila sem ele. Persistência atual de conversas ocorre em `mensagens`; não há retomada automática de um nó interrompido por checkpoint.
- O runner carrega os 20 últimos turnos da sessão, sem blocos de correção; o tutor usa os 12 últimos, mais a mensagem atual e sua correção. O detector usa quatro turnos anteriores.
- **Perto no tempo, transcrição; longe, resumo.** Três camadas que se somam, sem que nenhuma substitua a outra (ADR-009): a sessão corrente entra como transcrição por `_carregar_historico`; o resto de hoje, como transcrição por `carregar_memoria_dia`; os dias anteriores, como resumo em prosa por `memoria/`. A fronteira é a densidade: perto, o literal cabe e informa; longe, só o resumo cabe.
- Por isso `memoria/` **exclui as sessões de hoje** nos dois caminhos de leitura, com o mesmo `hour=0` no fuso do aluno que `carregar_memoria_dia` usa — caso contrário o dia corrente chegaria ao prompt duas vezes, uma delas resumida.
- O estado carrega memória em dois campos distintos, e o prompt os rotula separadamente do material do RF05: `memorias_recentes` (por recência, atravessa a meia-noite) e `memorias_similares` (por similaridade, responde "do que a gente falou sobre X"). Fundir memória com material seria dar a um resumo de conversa a autoridade de uma fonte que o aluno escolheu ler.
- A adaptação de dificuldade é instruída pelo prompt a partir do histórico recente, dos resumos anteriores e da contagem de `categoria_correcao`, e precisa ser avaliada com respostas reais do modelo.
- Não há nível CEFR nem currículo adaptativo persistidos — permanecem fora de escopo (ADR-009).

## 7. Testabilidade

Cada nó é uma função pura sobre o estado que recebe os serviços (`LLMRouter`, `RAGService`, ...) via `config["configurable"]`. Nos testes, injetam-se dublês. `tests/test_agents_graph.py` compila o grafo com stubs e verifica os caminhos da tabela acima.
