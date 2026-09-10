# SPEC-RF05 — Web Crawler e RAG para contexto

**Requisito:** O sistema deve receber URLs enviadas pelo usuário, extrair o conteúdo da página e utilizá-lo como contexto para as conversas.
**Status:** Aprovado
**Módulos:** `rag/crawler.py`, `rag/embeddings.py`, `rag/retriever.py`, `agents/nodes/materials.py`, `agents/nodes/rag_retrieve.py`

## Objetivo

Deixar o aluno praticar o idioma falando sobre o que ele realmente lê — notícias, posts, artigos — e enriquecer o vocabulário com o conteúdo desses materiais.

## Regras de negócio

1. URL detectada na mensagem (regex http/https) com pouco ou nenhum texto adicional ⇒ intenção `enviar_url`. Se vier com texto relevante ("olha isso, o que acha?"), registra a URL **e** segue como `conversar`.
2. Crawler: GET com timeout 10 s, `User-Agent` identificado, segue até 3 redirects, respeita `robots.txt`. Só `text/html`. Tamanho máx. 2 MB.
3. Limpeza: extrai título + corpo principal (readability), remove nav/rodapé/scripts. Texto limpo máx. 20 000 caracteres (trunca).
4. Chunking: ~800 tokens com sobreposição de 100. Cada chunk gera um embedding de **1024 dims** com o modelo local `Qwen/Qwen3-Embedding-0.6B` (ADR-005) → linha em `materiais_contexto` (uma linha por chunk, agrupadas por `url_origem`).
   - Embeddings são **assimétricos**: chunks são vetorizados como `tipo="documento"` (texto puro); a mensagem do aluno como `tipo="consulta"` (com instrução `Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery: …`).
   - Vetores L2-normalizados; o modelo roda em CPU, carregado uma vez no lifespan da app. Nenhum conteúdo sai do servidor para gerar embeddings.
   - Trocar `EMBEDDING_MODEL`/`EMBEDDING_DIMS` exige **reindexar** todos os materiais (script `scripts/reindexar_materiais.py`, fase 5).
5. Processamento é **assíncrono**: o tutor confirma na hora ("Recebi o link, já vou ler!") e o material fica `status='processando'` até concluir. Falha → `status='erro'` e o tutor avisa.
6. Recuperação (`recuperar_contexto`): embedding da mensagem atual (`tipo="consulta"`) → top-k (k=4) por similaridade de cosseno no índice HNSW, filtrado por `usuario_id`, limiar 0,70 (calibrar após medir com o Qwen3). Resultado vai ao prompt do `gerar_resposta` como "materiais do aluno".
7. Em modo proativo, se a sessão tem `topico_contexto` apontando para um material, usa os chunks daquele material diretamente.
8. Materiais são do aluno; nunca compartilhados entre usuários.

## Fluxo

Registro: `classificar_intencao` → `enviar_url` → `registrar_url` (enfileira) → `formatar_saida`.
Uso: `recuperar_contexto` (todo turno de conversa) → `gerar_resposta`.

## Interfaces / contratos

```python
class Crawler(Protocol):
    async def fetch_clean(self, url: str) -> PaginaLimpa: ...   # título, texto

class EmbeddingProvider(Protocol):
    nome: str
    dimensoes: int            # 1024 para o Qwen3-Embedding-0.6B
    requer_chave: bool        # False para o provedor local
    async def embed(self, textos: list[str], *, tipo: Literal["documento", "consulta"], api_key: str = "") -> list[list[float]]: ...

class RAGService(Protocol):
    async def registrar_url(self, usuario_id: str, url: str) -> str: ...        # material_id
    async def buscar(self, usuario_id: str, consulta: str, k: int = 4) -> list[Trecho]: ...
```

## Critérios de aceite

- [ ] Enviar URL de notícia → confirmação imediata; em < 60 s material fica `processado`.
- [ ] Próxima mensagem sobre o tema → resposta cita conteúdo do artigo.
- [ ] URL inválida/404 → tutor avisa que não conseguiu ler.
- [ ] Material de um aluno nunca aparece para outro.

## Casos de teste

| ID | Cenário | Esperado | Arquivo |
|---|---|---|---|
| T05.1 | Mensagem só com URL | intenção `enviar_url`, `url_enviada` preenchida | `test_intent_node.py` |
| T05.2 | HTML com nav+artigo (fixture) | texto limpo contém artigo, não contém nav | `test_crawler.py` |
| T05.3 | Texto de 5 000 tokens | chunks de ~800 com overlap 100 | `test_rag_embeddings.py` |
| T05.5 | Provedor local com modelo fake | consulta recebe instrução, documento não; saída com `dimensoes` colunas; vetor normalizado | `test_local_embedding.py` |
| T05.6 | Roteador com provedor local | `embed()` funciona sem chave do aluno | `test_llm_router.py` |
| T05.4 | Busca com stub de embeddings | retorna só trechos do `usuario_id` | `test_retriever.py` |

## Fora de escopo

PDFs, vídeos (YouTube), páginas com login, JS-rendered (SPA) sem fallback.
