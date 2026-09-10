# ADR-002 — PostgreSQL + pgvector como único banco

**Status:** Aceito
**Data:** 2026-09-10

## Contexto

O sistema precisa de armazenamento relacional (usuários, tokens, sessões, mensagens) e de busca vetorial por similaridade para o RAG (RF05). Manter dois bancos (relacional + vetorial dedicado) aumenta a complexidade operacional de um projeto acadêmico executado por uma pessoa.

## Decisão

Usar **PostgreSQL 16** com a extensão **pgvector** para tudo. Embeddings ficam na coluna `materiais_contexto.vetor_embedding vector(1024)` com índice HNSW (cosseno). A dimensão segue o modelo escolhido em ADR-005. ORM SQLAlchemy 2 (async) e migrations com Alembic. O checkpointer do LangGraph também usa este banco.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Pinecone / Weaviate / Qdrant dedicado | Mais um serviço para operar e pagar; volume de dados por aluno é pequeno (dezenas de URLs). |
| SQLite + FAISS | Sem concorrência adequada para webhook + scheduler + API simultâneos. |
| MongoDB | Modelo é claramente relacional (FKs entre usuário/sessão/mensagem). |

## Consequências

- (+) Uma única infraestrutura; transações entre dados relacionais e vetoriais.
- (+) Docker Compose com imagem `pgvector/pgvector:pg16` resolve o ambiente de dev.
- (−) Escala vetorial inferior a bancos dedicados — irrelevante para o volume do projeto.
