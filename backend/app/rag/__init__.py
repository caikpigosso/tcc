"""RAG: crawler, chunking, embeddings e busca vetorial."""

from app.rag.crawler import (
    ConteudoNaoHTML,
    CrawlerError,
    PaginaGrandeDemais,
    PaginaInacessivel,
    PaginaLimpa,
    RobotsBloqueado,
    fetch_clean,
    limpar_cache_robots,
    limpar_html,
)
from app.rag.embeddings import dividir_em_chunks
from app.rag.retriever import (
    K_PADRAO,
    LIMIAR_SIMILARIDADE,
    RAGService,
    criar_rag_do_usuario,
    montar_consulta_similares,
    similaridade_de_distancia,
)

__all__ = [
    "K_PADRAO",
    "LIMIAR_SIMILARIDADE",
    "ConteudoNaoHTML",
    "CrawlerError",
    "PaginaGrandeDemais",
    "PaginaInacessivel",
    "PaginaLimpa",
    "RAGService",
    "RobotsBloqueado",
    "criar_rag_do_usuario",
    "dividir_em_chunks",
    "fetch_clean",
    "limpar_cache_robots",
    "limpar_html",
    "montar_consulta_similares",
    "similaridade_de_distancia",
]
