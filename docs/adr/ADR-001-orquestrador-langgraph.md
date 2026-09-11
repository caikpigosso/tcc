# ADR-001 — LangGraph como orquestrador de agentes

**Status:** Aceito
**Data:** 2026-09-10

## Contexto

O núcleo do AILang é um fluxo com estado executado a cada mensagem: classificar intenção → (condicional) detectar e corrigir erro → recuperar contexto → gerar resposta → formatar saída, com ramificações para agendamento, fallback de tradução e registro de URL. O fluxo precisa de: roteamento condicional, ciclos (conversa contínua), retentativas em falhas de provedor, persistência de estado por sessão (checkpointing) e boa observabilidade para depuração e para a defesa do trabalho.

## Decisão

Adotar **LangGraph** (v1.x) como orquestrador. O grafo é declarado em `backend/app/agents/graph.py`; os nós são funções puras sobre um `TypedDict` de estado; serviços externos são injetados via `RunnableConfig`. Checkpointer `PostgresSaver` no mesmo banco da aplicação.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| **CrewAI** | Modelo por papéis é elegante para "equipe de agentes", mas o nosso fluxo é um pipeline condicional bem definido, não uma negociação entre papéis. Menor controle sobre transições, observabilidade inferior e overhead de tokens maior em benchmarks de 2026. |
| **AutoGen** | Forte em conversas multiagente livres; excessivo para um fluxo determinístico e com menos ferramentas de produção. |
| **OpenAI Agents SDK** | Simples, mas acoplado ao ecossistema OpenAI — conflita com o requisito de ser agnóstico de provedor (RNF02). |
| **Hermes Agent (Nous Research)** | Runtime de agente pessoal persistente com memória e skills; arquitetura promissora, porém projeto muito recente (2026), voltado a agente único self-hosted e não a multiusuário via WhatsApp. Risco alto para o prazo do TCC. Mantido como referência na revisão bibliográfica. |
| **Implementação própria (máquina de estados manual)** | Viável, mas reinventa checkpointing, retries e tracing que o LangGraph já oferece maduros. |

## Consequências

- (+) Grafo explícito = diagrama direto na documentação (`docs/DAG.md`) e argumento sólido na banca.
- (+) Checkpointing e tracing (LangSmith opcional) prontos.
- (+) Nós puros facilitam testes unitários sem rede.
- (−) Dependência do ecossistema LangChain (versões evoluem rápido; fixar versão em `pyproject.toml`).
- (−) Curva de aprendizado maior que CrewAI.

## Estado da implementação

O grafo aceita um checkpointer opcional, mas o runner atual ainda o compila sem `PostgresSaver`. O histórico é persistido pela aplicação em `mensagens`. Checkpointing permanece parte da decisão arquitetural, não uma capacidade já habilitada em produção; ver `DAG.md` §6.
