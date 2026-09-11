# AILang

Framework de agentes autônomos para o ensino ativo e personalizado de idiomas via WhatsApp.

O AILang atua como um tutor particular pró-ativo: usa o idioma materno para orientar e explicar, introduz o idioma de estudo com exemplos e exercícios curtos, conversa por texto e áudio e corrige erros textuais antes de continuar. Agenda sessões de estudo, inicia a conversa no horário combinado e adapta os assuntos aos interesses do aluno a partir de links que ele envia. A avaliação de pronúncia por análise acústica ainda não está implementada.

## Funcionalidades

- Interação multimodal (texto e áudio) pelo WhatsApp
- Correção pedagógica ativa antes de dar continuidade à conversa
- Transcrição e tradução sob demanda quando o aluno não compreende um áudio
- Agendamento de sessões e início proativo da conversa
- Contextualização por RAG a partir de URLs enviadas pelo aluno, com embeddings gerados localmente (sem enviar o conteúdo a terceiros)
- Dashboard web para gestão de perfil e tokens de API (armazenados com AES-256)
- Voz bilíngue configurável: provedor, modelo e voz por idioma, com política linguística por agente
- Arquitetura agnóstica de provedor de LLM (OpenAI, Anthropic, DeepSeek) e de voz (ElevenLabs, Fish Audio)

## Arquitetura

```
WhatsApp ──▶ Webhook (FastAPI) ──▶ Grafo de agentes (LangGraph) ──▶ LLM / STT / TTS
                                          │
                                          ├──▶ PostgreSQL + pgvector
                                          └──▶ Agendador (APScheduler)

Dashboard (React) ──▶ API REST (FastAPI) ──▶ PostgreSQL
```

Detalhes em [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) e o fluxo do grafo em [`docs/DAG.md`](docs/DAG.md).

## Stack

| Camada | Tecnologia |
|---|---|
| Backend | Python 3.12, FastAPI, LangGraph, SQLAlchemy 2, Alembic |
| Banco de dados | PostgreSQL 16 + pgvector |
| Embeddings (RAG) | `Qwen/Qwen3-Embedding-0.6B` local, em CPU (sentence-transformers) |
| Frontend | React 18, Vite, TypeScript |
| Testes | pytest, vitest |

## Começando

Pré-requisitos: Python 3.10+, Node 18+, Docker.

```bash
make setup                  # dependências do backend e do frontend; cria o .env
make db-up                  # sobe o PostgreSQL com pgvector
make migrate                # aplica as migrations
make dev                    # backend em :8000 e frontend em :5173
```

Uma variável precisa ser preenchida no `.env` antes de subir — a aplicação
recusa iniciar sem ela, porque é o que cifra os tokens dos alunos:

```bash
python3 -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"
# cole o resultado em AILANG_MASTER_KEY
```

Extras opcionais, fora do `make setup` por serem pesados:

```bash
make setup-embeddings       # RAG com modelo local em CPU
make setup-whatsapp-qr      # conectar o WhatsApp lendo um QR Code
```

Para o canal QR, instale também `libmagic` e `ffmpeg` (inclui `ffprobe`):
`brew install libmagic ffmpeg` no macOS ou `sudo apt install libmagic1 ffmpeg`
no Debian/Ubuntu. Os executáveis precisam estar no `PATH` do backend.

O guia completo de configuração — todos os modos de operação, todas as
variáveis e o que fazer quando algo não sobe — está em
[`docs/OPERACAO.md`](docs/OPERACAO.md).

Para usar vozes independentes, cadastre as chaves em **Tokens de API** e configure
os dois perfis em **Voz e idiomas**. Em instalações existentes, aplique a migração
`0006` com `make migrate` e atualize backend/frontend. Salvar a configuração não
gera áudio nem garante crédito no provedor; tons e risadas permanecem desativados.
Veja o [guia de voz e idiomas](docs/VOZ.md).

Testes e lint:

```bash
make test
make lint
```

## Estrutura do repositório

```
backend/    API, orquestração de agentes, integrações e migrations
frontend/   Dashboard do aluno
docs/       Arquitetura, especificações por requisito e registros de decisão
```

## Documentação

- [Configuração e execução](docs/OPERACAO.md)
- [Voz e idiomas](docs/VOZ.md)
- [Arquitetura](docs/ARCHITECTURE.md)
- [Fluxo do grafo de agentes](docs/DAG.md)
- [Especificações por requisito](docs/specs/)
- [Registros de decisão (ADR)](docs/adr/)
- [Roadmap](docs/ROADMAP.md)

## Licença

Projeto acadêmico — Trabalho de Conclusão de Curso em Engenharia de Software (UNIGRAN). Todos os direitos reservados ao autor.
