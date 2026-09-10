# ADR-005 — Embeddings locais em CPU com Qwen3-Embedding-0.6B

**Status:** Aceito
**Data:** 2026-09-10

## Contexto

O RAG (RF05) precisa transformar chunks de páginas e a mensagem do aluno em vetores para busca por similaridade no pgvector. A primeira versão do projeto assumia embeddings via API (OpenAI `text-embedding-3-small`, 1536 dimensões), o que trazia três problemas: (1) custo por token em cada URL indexada e em **cada turno** de conversa (a consulta também é vetorizada); (2) dependência de o aluno ter cadastrado uma chave OpenAI mesmo que use outro provedor para o chat; (3) latência de rede em um caminho que roda a cada mensagem.

Alternativas via API de terceiros (ex.: MiniMax `embo-01`, também 1536 dims) resolveriam o custo, mas manteriam a dependência de chave e de rede.

## Decisão

Gerar embeddings **localmente, em CPU**, com o modelo aberto **`Qwen/Qwen3-Embedding-0.6B`** (Hugging Face), executado in-process via `sentence-transformers`.

Parâmetros adotados:

| Item | Valor |
|---|---|
| Modelo | `Qwen/Qwen3-Embedding-0.6B` (Apache 2.0, sem gate no Hugging Face) |
| Dimensões | **1024** (nativas; o modelo suporta Matryoshka de 32 a 1024 caso seja preciso reduzir) |
| Coluna | `materiais_contexto.vetor_embedding vector(1024)` |
| Índice | HNSW, `vector_cosine_ops` |
| Normalização | vetores L2-normalizados (cosseno ≡ produto interno) |
| Assimetria | consulta recebe instrução (`Instruct: …\nQuery: …`); documento é indexado sem instrução |
| Limiar de similaridade | **0,40** — medido, não herdado (ver abaixo) |
| Execução | CPU, `torch` + `sentence-transformers`; modelo carregado uma vez no lifespan da app |
| Configuração | `EMBEDDING_PROVIDER=local`, `EMBEDDING_MODEL=Qwen/Qwen3-Embedding-0.6B`, `EMBEDDING_DIMS=1024` |

A interface `EmbeddingProvider` passa a receber `tipo: "documento" | "consulta"` para acomodar a assimetria — o mesmo ajuste que qualquer provedor moderno (MiniMax, EmbeddingGemma) exigiria.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| OpenAI `text-embedding-3-small` (API) | Custo por turno, exige chave OpenAI do aluno, latência de rede. |
| MiniMax `embo-01` (API) | Barato, mas ainda API + chave; formato de request fora do padrão; dependência de provedor estrangeiro para todo o RAG. |
| `google/embeddinggemma-300m` | Mais rápido em CPU (300M), mas pontuação multilíngue menor (61,2 vs 64,3 no MMTEB) e download com aceite de termos (gated). Mantido como **plano B** — mesma interface, só troca `EMBEDDING_MODEL`. |
| `jinaai/jina-embeddings-v5-text-small` | Pontuação mais alta, porém mais pesado e licença potencialmente não comercial. |
| `intfloat/multilingual-e5-small` (384 dims) | Leve e MIT, mas qualidade claramente inferior aos modelos de 2025/2026. |
| Serviço separado de embeddings (Ollama/TEI) | Mais um processo para operar; in-process é suficiente para o volume de um aluno por vez. |

## Calibração do limiar de similaridade

O limiar não é uma constante universal: depende do par (modelo, forma do prompt).
O valor de **0,75** que o projeto usava veio da suposição inicial de
`text-embedding-3-small` e **não se aplica** a este modelo.

Medição com o modelo carregado, sobre sete pares consulta/documento em que a
resposta certa é conhecida (cinco documentos temáticos distintos):

| | mínimo | média | máximo |
|---|---|---|---|
| pares **relevantes** | 0,509 | 0,595 | 0,713 |
| melhor documento **irrelevante** | 0,126 | 0,180 | 0,265 |

Em todos os sete casos o documento correto foi o mais próximo. A separação entre
as duas faixas é larga — o pior acerto (0,509) fica bem acima do pior engano
(0,265) — mas a faixa inteira está **abaixo de 0,75**: com o limiar antigo,
nenhum dos sete resultados relevantes sobreviveria ao corte, e o RAG devolveria
contexto vazio em toda conversa.

Adotado **0,40**, aproximadamente o ponto médio da lacuna, o que deixa margem
para os dois lados. Qualquer limiar entre 0,30 e 0,50 preserva os sete acertos
sem admitir nenhum ruído nesta amostra.

**Trocar de modelo obriga a repetir esta medição**, junto com a reindexação que a
mudança de espaço vetorial já exige.

## Consequências

- (+) RAG sem custo variável e sem chave de terceiros; funciona mesmo que o aluno só tenha token de LLM de um provedor.
- (+) Latência de consulta previsível (sem rede); indexação já é assíncrona por spec.
- (+) Modelo aberto e reproduzível — argumento forte na defesa (privacidade: o conteúdo lido pelo aluno não sai do servidor para gerar embeddings).
- (−) Primeiro uso baixa ~640 MB do Hugging Face; consumo de RAM de ~1,5–2 GB com o modelo carregado.
- (−) `torch` entra como dependência opcional (`pip install -e ".[local-embeddings]"`); imagem Docker fica maior.
- (−) Trocar de modelo exige reindexar todos os materiais (dimensão/espaço vetorial mudam) — documentado em `SPEC-RF05`.
- (−) Em CPU, o 0,6B leva algumas centenas de ms por chunk de ~800 tokens; aceitável porque a indexação roda em background e a consulta é curta. Medido: ~440 ms para vetorizar uma consulta curta, já com o modelo aquecido.
- (−) O limiar de similaridade fica preso ao modelo: trocá-lo sem recalibrar cala o RAG em silêncio, sem erro nenhum.
