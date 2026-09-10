"""RAG: crawler, chunking, embeddings e busca vetorial."""

from app.rag.crawler import CrawlerError, PaginaLimpa, fetch_clean, limpar_html
from app.rag.embeddings import dividir_em_chunks
from app.rag.retriever import RAGService

__all__ = ["CrawlerError", "PaginaLimpa", "RAGService", "dividir_em_chunks", "fetch_clean", "limpar_html"]
