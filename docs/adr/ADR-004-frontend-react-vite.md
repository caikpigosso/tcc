# ADR-004 — Dashboard como SPA React + Vite + TypeScript

**Status:** Aceito
**Data:** 2026-09-10

## Contexto

O dashboard (RF06) tem sete telas com formulários, tabelas e um resumo. É consumido apenas pelo aluno, autenticado por JWT, e conversa com a API REST do backend.

## Decisão

Construir o dashboard como **SPA em React 18 + Vite + TypeScript**, em `frontend/`, independente do backend. Roteamento com React Router; chamadas HTTP com `fetch` encapsulado em `src/api/client.ts`; estado local por página (sem gerenciador global até haver necessidade). Build estático servido separadamente em dev (`:5173`) e, em produção, pelo próprio FastAPI ou por CDN.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Server-rendered (Jinja + HTMX) | Mais simples, mas o protótipo do TCC e a experiência desejada (interações dinâmicas nas tabelas de tokens/agendamentos) se beneficiam de uma SPA; TypeScript também documenta os contratos da API. |
| Next.js | SSR não traz benefício para um painel autenticado; adiciona complexidade de deploy. |
| Vue / Svelte | Equivalentes tecnicamente; React tem maior ecossistema e material de apoio. |

## Consequências

- (+) Separação clara backend/frontend; contratos tipados.
- (+) Vite: dev server rápido, build simples.
- (−) Dois toolchains (Python + Node) — mitigado pelo `Makefile`.
- (−) CORS deve ser configurado no FastAPI para o origin do Vite em dev.
