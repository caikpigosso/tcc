# ADR-009 — Memória de sessão: o resumo como unidade

**Status:** Aceito; implementação pendente
**Data:** 2026-09-10

## Contexto

O tutor esquece o aluno à meia-noite.

Duas camadas de memória já existem e funcionam:

- `_carregar_historico` (`agents/runner.py`) — os 20 últimos turnos da **sessão
  corrente**, que tem janela de 30 min;
- `carregar_memoria_dia` (`agents/memory.py`) — até 60 mensagens / 12.000
  caracteres das **outras sessões do mesmo dia**, num bloco `memoria_dia` que
  chega só ao tutor, separado do histórico recente.

A continuidade dentro do dia, portanto, já está resolvida: o aluno que responde
entre duas reuniões encontra um tutor que sabe do que falavam. O corte é à
**meia-noite do fuso do aluno** — `carregar_memoria_dia` ancora o início do
período em `hour=0` local. Quem estudou segunda e volta na terça encontra um
tutor para quem segunda nunca existiu. O `DAG.md` já registra o limite: *"é
contexto parcial, não memória ilimitada de dias anteriores"*.

Duas restrições do mecanismo atual explicam por que ele não se estende
simplesmente a mais dias:

1. **Ele carrega transcrição literal.** Estender a janela para uma semana
   significaria despejar dias de conversa crua no prompt, a cada turno. Os tetos
   de 60 mensagens e 12.000 caracteres existem justamente porque a transcrição
   não escala; ampliá-los troca amnésia por diluição.
2. **Ele é cronológico, não seletivo.** Traz o que é recente, não o que é
   pertinente. Não há como perguntar "do que a gente falou sobre viagem?".

Três carências distintas costumam ser agrupadas sob a palavra "memória", e elas
têm custos e urgências bem diferentes:

| # | Carência | Situação hoje | Natureza |
|---|---|---|---|
| 1 | **Continuidade entre dias** — retomar o assunto de ontem | resolvida só dentro do dia | representação do contexto |
| 2 | **Memória pedagógica** — o que o aluno erra ao longo das semanas | ausente | agregação em SQL |
| 3 | **Busca semântica** — "do que falamos sobre viagem?" | ausente | busca vetorial |

A (2) já está meio construída e jogada fora: o runner tem `Correcao.categoria`
em mãos a cada correção e não a persiste — dívida registrada no `ROADMAP.md`.
A (3) é a única que exige vetor, e é a de menor retorno pedagógico das três.

`DAG.md` §6 declara hoje: *"não há nível CEFR, currículo ou memória pedagógica
de longo prazo persistidos"*. Em um trabalho sobre ensino **personalizado**, essa
é uma limitação declarada que convém deixar de ter.

## Decisão

Adotar o **resumo de sessão como unidade de memória**: uma linha por sessão
encerrada, contendo o resumo em prosa e seu embedding.

A escolha da unidade é o cerne do ADR, porque ela é o que faz as três carências
serem resolvidas pelo mesmo artefato:

- **(1) continuidade entre dias** — a sessão nova recebe no prompt os resumos das
  últimas sessões, e não a transcrição delas. O corte da meia-noite desaparece
  sem alargar a janela literal de `carregar_memoria_dia`: um resumo de uma aula
  inteira cabe em poucas centenas de caracteres, onde a transcrição dela ocuparia
  os 12.000 disponíveis. É a diferença entre lembrar e reler.
- **(3) busca semântica** — os resumos *são* o índice vetorial. Não há segundo
  índice a manter.
- **(2) pedagógico** — o resumo nomeia os tropeços recorrentes em prosa,
  complementando a contagem por categoria, que é feita em SQL.

### Três camadas que não se substituem

A memória de sessão **soma-se** aos dois mecanismos existentes; nenhum deles é
removido ou alterado por este ADR:

| Alcance | Mecanismo | Forma |
|---|---|---|
| Sessão corrente | `_carregar_historico` | transcrição, 20 turnos |
| Resto de hoje | `carregar_memoria_dia` | transcrição, tetos de 60 msg / 12 k caracteres |
| Dias anteriores | `memoria/` (este ADR) | resumo em prosa, por recência e por similaridade |

A fronteira é a densidade da informação: perto no tempo, o literal cabe e vale a
pena; longe, só o resumo cabe. Um resumo do que aconteceu há uma hora seria
perda de informação sem ganho de espaço — por isso `carregar_memoria_dia`
continua como está, e o resumo começa onde ele termina.

Daí uma regra que vale para os dois caminhos de leitura da memória: **as sessões
de hoje são excluídas**, pelo mesmo `hour=0` no fuso do aluno que
`carregar_memoria_dia` usa como âncora. Sem esse recorte, o dia corrente chegaria
ao prompt duas vezes — uma como transcrição, outra como resumo da mesma
conversa. As camadas são contíguas, não sobrepostas, e é isso que torna a
fronteira testável.

Se o bloco de 12.000 caracteres vier a incomodar no custo de prompt, substituí-lo
por resumos também dentro do dia passa a ser possível — mas é mudança de
comportamento testado, com ADR próprio, e está **fora do escopo** deste.

### Esquema

Tabela nova `memorias_sessao` (migration `0007`):

| Coluna | Tipo | Observação |
|---|---|---|
| `id` | `varchar(36)` | uuid |
| `usuario_id` | FK `usuarios` `ON DELETE CASCADE` | escopo de toda busca |
| `sessao_id` | FK `sessoes_estudo` `ON DELETE CASCADE`, **único** | volta à transcrição literal |
| `resumo` | `text` | vazio enquanto `pendente` |
| `status` | enum `pendente \| pronta \| erro` | espelha `StatusMaterial` |
| `tentativas` | `int` | retomada pelo job; coluna própria, não rótulo |
| `criado_em` / `atualizado_em` | `timestamptz` | `criado_em` é o relógio da desistência |
| `vetor_embedding` | `vector(1024)` | nulo enquanto não `pronta` |

Índice HNSW `vector_cosine_ops`, como em `materiais_contexto`.

E uma coluna em `mensagens` (mesma migration): `categoria_correcao varchar(20)`,
nula exceto nas linhas `tipo_conteudo = 'correcao'`.

### Quando o resumo é escrito

A sessão fecha em três pontos, e todos passam a gravar o placeholder:
`runner.py` ao estourar a janela, `runner.py` ao encerrar a conversa, e
`expirar_sessoes_ociosas` no scheduler.

O placeholder `pendente` é gravado **na mesma transação que fecha a sessão**.
Isso é mais forte do que a garantia equivalente do RF05, onde o placeholder
precisa de um commit próprio: aqui não existe janela em que uma sessão esteja
fechada sem ter memória pendente. Uma queda no meio do trabalho pesado deixa a
linha `pendente`, que o job `resumir_sessoes_pendentes` encontra e refaz — o
mesmo desenho de `retomar_materiais_travados`.

A geração em si (chamada de LLM + embedding) nunca roda no caminho da resposta:
vai para `TarefasEmSegundoPlano`, o executor que os nós já usam. O aluno que
manda a primeira mensagem da sessão nova não espera o resumo da anterior.

**Sessões encerradas antes da migration não ganham memória.** A `0007` não faz
backfill: gerar resumo do histórico inteiro de todos os alunos seria uma rajada
de chamadas de LLM, com as chaves deles, disparada por um comando de migração —
lugar errado para isso. A memória passa a existir a partir da primeira sessão
que fechar com o código novo. Se um backfill vier a ser desejado, é script
próprio, com controle de ritmo e consentimento explícito.

### Com as chaves de quem

O resumo é gerado com as chaves de API **do próprio aluno**, decifradas em
memória no momento do uso e nunca logadas (RNF01), pelo mesmo caminho que
`criar_rag_do_usuario` já estabeleceu para trabalho fora de request. O embedding
é local (ADR-005) e não consome chave.

Aluno sem chave válida não ganha memória: a linha vai para `erro` e a conversa
segue normalmente. Memória é enriquecimento, nunca pré-requisito.

### Memória e material não se misturam

`recuperar_contexto` passa a consultar duas fontes — `RAGService` (o que o aluno
mandou ler) e `MemoriaService` (o que o aluno e o tutor conversaram) — e as
mantém em **blocos separados** no estado e no prompt.

Fundir as duas listas seria um erro pedagógico, não apenas de engenharia: o
tutor poderia citar como fonte, com a autoridade de um material que o aluno
escolheu, algo que na verdade é o resumo de uma conversa anterior — inclusive de
uma em que o aluno errou.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| **Embedding mensagem a mensagem** (coluna vetorial em `mensagens`) | Unidade de recuperação errada: em conversa o sentido mora na troca, não no turno — recuperar *"acho que sim"* fora de contexto não informa ninguém. Põe um embed de CPU num caminho que hoje é só SQL, a cada mensagem. O índice enche de "ok", "oi" e saudações, que é justamente o ruído que degrada vizinho-mais-próximo. E não resolve (1) nem (2): continuidade e agregação continuariam sendo trabalho à parte. |
| **Alargar `carregar_memoria_dia` para N dias** | É a alternativa mais barata que existe — trocar o `hour=0` de hoje por um `agora - N dias`. Rejeitada porque os tetos de 60 mensagens e 12.000 caracteres continuariam valendo: com mais dias concorrendo pelo mesmo orçamento, o bloco passa a trazer pedaços truncados de várias aulas em vez da aula de hoje inteira. Troca amnésia por diluição, e continua cronológica em vez de pertinente. |
| **Alargar a janela de sessão** (30 min → 6 h) | Não ataca o problema: a continuidade dentro do dia já é feita por `carregar_memoria_dia`, não pela janela. Alargá-la só engorda a transcrição literal do bloco de histórico recente. |
| **Sem vetor: só carry-over textual + SQL** | Resolve (1) e (2) inteiros e é mais barato. Foi a opção preterida por decisão de escopo — vale registrar que é o ponto de parada coerente se o prazo apertar: a tabela já existe, e a busca vetorial passa a ser aditiva. |
| **Checkpointer do LangGraph** | Persiste estado de execução de um grafo interrompido, não conhecimento sobre o aluno. Resolve outro problema. |

## Calibração pendente do limiar

ADR-005 mediu o limiar **0,40** sobre pares consulta/documento em que os
documentos eram textos temáticos. Os resumos de sessão são uma distribuição
diferente: mais curtos, em primeira pessoa, com vocabulário de aula e nomes
recorrentes do próprio aluno. Resumos de duas aulas do mesmo aluno tendem a ser
mutuamente mais parecidos do que duas páginas quaisquer da web.

O modelo e o espaço vetorial são os mesmos, então **não** há reindexação a fazer
— mas o limiar precisa ser remedido sobre resumos reais antes de se confiar
nele, pelo mesmo procedimento do ADR-005. Até lá, `0,40` vale como ponto de
partida documentado, não como valor validado.

## Consequências

- (+) A limitação declarada em `DAG.md` §6 deixa de existir, e o sistema passa a
  sustentar a palavra "personalizado" com um mecanismo, não com um prompt.
- (+) Custo de 1 chamada de LLM + 1 embedding **por sessão**, não por mensagem —
  desprezível perto do tráfego de conversa que já existe.
- (+) Reusa o que está construído e testado: espaço vetorial e provedor do
  ADR-005, o padrão de durabilidade do RF05, `TarefasEmSegundoPlano`, e o
  `hnsw.iterative_scan = strict_order` que `db/session.py` já liga em toda
  conexão — o problema HNSW × filtro `usuario_id` do `ROADMAP.md` já está
  coberto para a tabela nova.
- (+) `categoria_correcao` persistida destrava "onde eu erro mais" no dashboard,
  que hoje é uma dívida aberta, e alimenta o prompt do tutor.
- (+) Três entregas independentes; parar em qualquer uma delas deixa o sistema
  coerente.
- (−) **O resumo pode omitir ou inventar.** É conteúdo gerado por LLM tratado
  como memória. Mitigação: a linha guarda `sessao_id`, então todo resumo permite
  voltar à transcrição exata — e o dashboard deve oferecer esse caminho.
- (−) Modo de falha novo: sessão fechada e nunca resumida. Mitigado pelo job de
  retomada, mas é mais um estado a vigiar.
- (−) O limiar de similaridade fica não validado até a medição acima; um limiar
  errado cala a busca em silêncio, sem erro nenhum (a mesma armadilha registrada
  no ADR-005).
- (−) Perda silenciosa para aluno sem chave válida — precisa ficar visível no
  painel, como já acontece com material que falhou.
- (−) Crescimento sem teto: uma linha por sessão, para sempre. Aceitável no
  volume do trabalho; a política de retenção fica registrada como pendência.
- (−) Migration `0007`, módulo novo e testes para segurar o portão de 80% de
  cobertura.
- (−) Nada disso está em RF do documento do TCC: entra como **extensão de
  RF01/RF02**, pelo mesmo precedente do ADR-008.

## Fora de escopo

Nível CEFR e currículo adaptativo; memória compartilhada entre alunos (cada
memória é estritamente escopada por `usuario_id`); edição ou apagamento
seletivo do resumo pelo aluno (o apagamento hoje é em cascata, junto com a
conta); resumo incremental dentro de uma sessão longa — o resumo é escrito uma
vez, quando a sessão fecha.
