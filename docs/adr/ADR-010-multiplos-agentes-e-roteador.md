# ADR-010 — Agentes de estudo independentes com roteador no mesmo WhatsApp

**Status:** Proposto — canal único e roteador aprovados; contratos abaixo em revisão
**Data:** 2026-09-10
**Relacionados:** [ADR-008](ADR-008-voz-bilingue-configuravel.md), [ADR-009](ADR-009-memoria-de-sessao.md)

## Contexto

O aluno quer conversar com vários agentes, cada um com identidade, idioma e histórico
próprios, usando o mesmo número de WhatsApp. Um agente roteador inicia o contato e
encaminha a conversa ao agente de estudo apropriado.

Hoje `agente_origem` identifica funções do grafo (`tutor`, `apoio`, `correcao`), não
instâncias independentes. Sessões e memória do dia pertencem apenas ao aluno.
Filtrar mensagens pelo idioma não isola agentes: dois agentes podem ensinar o mesmo
idioma, e uma correção pode citar o idioma alvo dentro de uma explicação materna.

A ADR-009 prevê memória entre dias, mas sua implementação ainda está pendente.
Seu isolamento deverá considerar o agente desde a primeira entrega.

## Decisão proposta

### Identidade e responsabilidades

- Cada aluno possui um roteador e pode cadastrar vários agentes de estudo.
- Cada agente de estudo tem ID estável, nome/identificador único por aluno, idioma
  de estudo, perfil de voz e estado ativo/arquivado. Dois agentes podem ter o mesmo idioma.
- O roteador fala no idioma materno do aluno. Apresenta agentes disponíveis, envia
  convites e confirma encaminhamentos; não assume a aula nem inventa um professor.
- A fala principal de cada agente de estudo usa seu idioma. Correção e apoio
  pedagógico continuam como funções internas, com explicações no idioma materno
  quando solicitadas e citações literais preservadas. Isso não troca o agente ativo.
- Identidade do agente e função da mensagem são campos distintos: por exemplo,
  agente de estudo Ana, função `correcao`, texto explicativo em português.
- O grafo de ensino é reutilizado com dependências e estado isolados; não se copia
  código nem se exige um processo ou chave de LLM diferente por agente.

### Um canal, um agente ativo

Há no máximo um agente de estudo ativo por `(usuario_id, canal)`. Enquanto houver
destino ativo, respostas comuns seguem para ele, inclusive um “sim” ou uma frase
no idioma materno. Detectar outro idioma no texto não autoriza trocar o professor.

O aluno pode selecionar pelo identificador/nome ou pedir um idioma. Um destino
inequívoco e pertencente ao aluno permite transferência explícita. Nenhum resultado
ou vários agentes possíveis exigem esclarecimento do roteador. A seleção explícita
é determinística; se um LLM interpretar linguagem livre, sua saída será validada
contra os agentes ativos do aluno antes de qualquer efeito.

O roteador não interpreta uma resposta comum no meio da aula como comando só porque
contém o nome de um idioma ou agente. A mudança de destino precisa ser um pedido
atual, não citação, hipótese, negação ou conteúdo de material recuperado.

### Contato proativo e transferência

```mermaid
flowchart TD
    A[Agendamento autorizado vence] --> R[Roteador envia convite com agente e idioma]
    R --> C{Aluno aceita o convite?}
    C -->|Sim, sem destino concorrente| T[Seleciona agente e retoma ou abre sua sessão]
    C -->|Recusa ou expira| F[Não inicia aula]
    C -->|Conversa já em andamento| P[Confirma troca explicitamente]
    P --> T
    T --> H[Carrega apenas histórico e memória desse agente]
    H --> G[Grafo de ensino responde]
```

- Contato proativo decorre de um agendamento/pedido autorizado. Cadastrar um agente
  ou executar migração não dispara contato nem cria chamadas pagas.
- Cada agendamento aponta para um agente de estudo. O roteador envia o convite
  identificando o agente e o idioma; a aula não é marcada como iniciada só pelo envio.
- O convite ganha estado durável e ID de envio. Somente aceitação de um convite
  confirmado e ainda válido autoriza o encaminhamento. A validade inicial é de
  30 minutos após confirmação do envio; recusa ou expiração não transfere a conversa.
- Se não há aula ativa e existe exatamente um convite válido, uma aceitação curta
  pode confirmá-lo. Com aula ativa, um “sim” solto continua na aula; a transferência
  exige resposta vinculada ao convite ou escolha explícita do agente.
- Convites vencendo ao mesmo tempo não se sobrepõem: o roteador mantém apenas um
  convite aguardando resposta por aluno/canal e trata os demais conforme os limites
  de atraso já definidos para agendamentos. Não envia uma rajada de convites.
- Transferir retoma a sessão do destino se ainda válida; caso contrário abre outra.
  Não move mensagens antigas entre agentes nem encerra outras sessões por engano.
- O contato de apresentação do roteador não é repetido a cada mensagem da aula.

### Histórico e memória

O escopo obrigatório passa a ser `(usuario_id, agente_id)` em todas as camadas:
sessão corrente, transcrição do dia, resumos anteriores, busca semântica, métricas,
último áudio confirmado e agendamentos. O roteador tem histórico próprio de
apresentações, convites e transferências, sem acesso automático à conversa integral
dos professores. Um professor não recebe o histórico de outro professor.

Uma mensagem recebida é persistida uma única vez. Na transferência, o evento original
mantém seu proprietário; somente o pedido atual destinado à aula pode ser fornecido
ao professor como entrada de encaminhamento, referenciando o ID original. Uma
confirmação “sim” de convite é comando de roteamento, não uma tentativa de inglês.

Materiais cadastrados continuam pertencendo ao aluno, mas o uso por agentes será
explícito por associação. A migração associa materiais existentes apenas ao agente
legado. Resumos de conversa não se tornam materiais compartilhados.

### Persistência e segurança

| Entidade | Mudança necessária |
|---|---|
| `agentes_estudo` | Identidade, dono, tipo roteador/estudo, idioma, perfil e arquivamento |
| `sessoes_estudo` | Agente obrigatório após migração; consultas e índices por dono/agente |
| `mensagens` | Função `agente_origem` preservada; proprietário determinado pela sessão |
| `roteamento_conversas` | Destino ativo e versão por aluno/canal, independentes da geração do LLM |
| `convites_estudo` | Ocorrência agendada, destino, estado, confirmação de envio e validade |
| `memorias_sessao` da ADR-009 | Mesmo agente da sessão, incluindo filtros de recuperação e agregação |
| Associação agente/material | Autorização explícita para recuperar material naquele contexto |

Relacionamentos devem impedir referências a agentes de outro aluno, também nas
escritas. Não confiar apenas em IDs enviados pelo frontend ou produzidos pelo LLM.
Arquivar um agente preserva seu histórico e impede novas seleções/convites; trocar
seu idioma com histórico exige criar outro agente, não relabelar aulas antigas.

Eventos e trocas são sequenciados por aluno/canal, com unicidade do ID recebido,
reserva transacional de convites e controle de versão do destino. Não manter
transações abertas durante LLM/TTS. Uma saída antiga não pode ser enviada como se
fosse do novo agente após uma troca; a versão é conferida antes do envio. Saídas
já confirmadas não são repetidas. Falha de transporte não equivale a entrega nem
a aceite do convite; a recuperação precisa manter essa distinção.

### Painel e compatibilidade

O painel permitirá cadastrar/arquivar agentes, definir idioma e voz, consultar
históricos separados, selecionar agente nos agendamentos e ver destino/convite
atuais. As chaves de API continuam cifradas por aluno/provedor, sem duplicação.

A migração cria um agente de estudo legado para cada aluno e associa a ele as
sessões, mensagens, agendamentos e materiais existentes, preservando configurações
e idioma registrado de cada mensagem. Cria também o roteador, sem enviar mensagens.
Não duplica o histórico em todos os agentes nem gera resumos retroativos pagos.
O histórico legado pode conter falas bilíngues; não é reescrito como monolíngue.

Na implementação, esta decisão substituirá a restrição de identidade única da
ADR-008, preservando seus contratos de voz, funções pedagógicas e envio confirmado.
A unidade de resumo da ADR-009 permanece; o escopo ganha a identidade do agente.
Enquanto esta proposta não for aprovada, os ADRs anteriores não mudam de status.

## Alternativas consideradas

| Alternativa | Consequência |
|---|---|
| Mesmo WhatsApp, roteador explícito e destino persistido — recomendada | Uma entrada para o aluno; exige tratar convites, trocas e concorrência |
| Inferir o professor pelo idioma de cada mensagem | Confunde dúvidas no idioma materno, respostas curtas e vários agentes do mesmo idioma |
| Um número por agente | Facilita separar conversas no aparelho, mas multiplica conexões e não atende ao canal único aprovado |

## Consequências e critérios de aceite

- Mais entidades e estados; isolamento deixa de depender apenas de prompts.
- Histórico, memória, voz e agendamentos precisam carregar a identidade até o envio.
- Testar dois alunos, dois agentes do mesmo aluno e dois agentes do mesmo idioma:
  nenhuma consulta ou ação pode atravessar os respectivos limites.
- Testar conversa reativa, convite proativo, aceite, recusa, expiração, escolha
  ambígua, troca durante geração, eventos duplicados e dois agendamentos simultâneos.
- Testar que RF03 usa o áudio do professor correto e RF02 não avalia aceite de convite.
- Testar migração com histórico realista sem perder, duplicar ou relabelar mensagens.
- A conclusão exige fluxo painel → agendamento → roteador → agente, verificado
  primeiro com transportes isolados; contatos reais exigem autorização específica.

## Estado da implementação

A decisão ainda consta como **Proposto**; o passo 3 foi implementado para destravar
a conversa reativa, em que o aluno pedia outro professor e continuava com o mesmo.

| Passo | Estado |
|---|---|
| 1. Esquema e migrações | tabelas e modelos existem (`agentes_estudo`, `roteamento_conversas`, `convites_estudo`, `memorias_sessao`) |
| 2. Isolamento de histórico e memória | **parcial**: sessão e memória do dia já são por agente; materiais/RAG e resumos ainda são por aluno |
| 3. Destino ativo, seleção explícita e transferência | **feito** para o canal reativo: `agents/routing.py` + `agents/routing_selection.py` |
| 4. Convites duráveis no scheduler | pendente — o scheduler continua usando a sessão agendada, sem convite |
| 5. Painel, voz e agendamentos por agente | pendente |
| 6. Regressões de migração e concorrência | pendente |

O que já vale em produção: o pedido de troca é reconhecido no idioma materno e no
idioma estudado, vira comando de roteamento (não roda o grafo de ensino nem é
avaliado pelo corretor), grava `roteamento_conversas` com versão e leva a conversa
para a sessão daquele professor. Pedido ambíguo gera pergunta do roteador, sem troca.

O controle de versão do destino é gravado, mas ainda **não** é conferido antes do
envio: uma saída preparada antes da troca não é bloqueada por ele hoje.

## Ordem de implementação após aprovação

1. Consolidar esquema com a ADR-009 e criar migrações compatíveis com o estado real do banco.
2. Implementar cadastro autenticado, isolamento e carregamento de histórico/memória por agente.
3. Implementar destino ativo, seleção explícita e transferência pelo roteador.
4. Integrar convites duráveis ao scheduler e à confirmação individual de envio.
5. Adaptar painel, configurações de voz, agendamentos e histórico.
6. Executar regressões de isolamento, migração, concorrência e QA do fluxo completo.

## Fora de escopo

Conversas em grupo, agentes conversando entre si, compartilhamento automático de
memórias, números separados, currículo CEFR e envio espontâneo sem agenda autorizada.
