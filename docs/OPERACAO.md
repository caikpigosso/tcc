# Configuração e execução

Como preparar o ambiente, escolher os modos de operação e subir o AILang.
Para o desenho do sistema, ver `ARCHITECTURE.md`; para o grafo de agentes,
`DAG.md`; para as decisões e seus porquês, `adr/`.

---

## 1. Pré-requisitos

| | Versão | Observação |
|---|---|---|
| Python | **3.10+** | o `python3` do macOS ainda é 3.9 — o `make setup` procura sozinho um 3.13/3.12/3.11/3.10 |
| Node | 18+ | para o dashboard |
| Docker | qualquer | só para o Postgres; dá para usar um Postgres próprio |
| `libmagic` | — | **só** se for usar o canal por QR Code (§5.2) |
| `ffmpeg` e `ffprobe` | — | áudio no canal QR; ambos vêm no pacote `ffmpeg` (§5.2) |

O projeto **não roda em Python 3.9**. Se `make setup` reclamar que não achou
interpretador, instale um (`brew install python@3.13`) ou aponte o seu:

```bash
make setup PYTHON=/caminho/para/python3.12
```

---

## 2. Instalação

```bash
make setup      # venv do backend, dependências do frontend, cria o .env
make db-up      # Postgres 16 + pgvector no Docker
make migrate    # cria o esquema
```

O `make setup` copia `.env.example` para `.env` se ainda não existir. **O `.env`
não é versionado** — é onde ficam as suas chaves.

### Extras opcionais

Ficam de fora do `make setup` porque são pesados e nem todo mundo precisa:

```bash
make setup-embeddings     # RAG local: torch, ~2 GB + ~640 MB de modelo no 1º uso
make setup-whatsapp-qr    # canal por QR Code; exige libmagic e ffmpeg no sistema
```

---

## 3. O mínimo para subir

Três variáveis precisam de atenção no `.env`; o resto tem padrão utilizável.

### `AILANG_MASTER_KEY` — obrigatória

Cifra os tokens de API dos alunos (RNF01). **Sem ela a aplicação não sobe** — a
validação é na inicialização, de propósito: antes, uma chave ausente deixava o
sistema subir e quebrava só quando alguém salvava um token.

```bash
python3 -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"
```

> Trocar essa chave torna ilegíveis todos os tokens já salvos. Os alunos
> precisam recadastrar.

### `JWT_SECRET` — troque antes de expor

O padrão é literalmente `troque-em-producao`. Qualquer segredo longo serve.

### `DATABASE_URL`

O padrão aponta para o container do `make db-up`. Só mexa se usar outro banco.

---

## 4. Rodando

```bash
make dev            # backend :8000 + frontend :5173
make dev-backend    # só a API
make dev-frontend   # só o dashboard
```

Verificação rápida:

```bash
curl localhost:8000/health          # {"status":"ok","env":"dev"}
open http://localhost:5173          # dashboard
open http://localhost:8000/docs     # OpenAPI
```

### Testes e qualidade

```bash
make test        # backend (pytest) + frontend (vitest)
make lint        # ruff + mypy --strict + tsc + eslint
make fmt         # formata antes de commitar
make coverage    # cobertura; falha abaixo de 80%
make test-pg     # os testes que exigem Postgres real (busca vetorial)
```

`make test-pg` existe porque o operador de distância do pgvector não existe em
SQLite: esse caminho **só** é exercitado com Postgres de verdade.

---

## 5. Modos de operação

Três escolhas mudam o comportamento do sistema. Todas por variável de ambiente.

### 5.1 Provedor de embeddings — `EMBEDDING_PROVIDER`

| Valor | O que faz |
|---|---|
| `local` (padrão) | `Qwen/Qwen3-Embedding-0.6B` em CPU, 1024 dimensões. Sem chave, sem custo, o texto do aluno não sai do servidor. Exige `make setup-embeddings`. |
| `openai` | `text-embedding-3-small`, 1536 dimensões, com a chave do aluno. |

**Atenção ao trocar:** a dimensão do vetor muda, então a coluna do banco muda
junto (`EMBEDDING_DIMS` + migration) e **todo material precisa ser reindexado** —
vetores de modelos diferentes não são comparáveis.

Menos óbvio, e mais perigoso: o **limiar de similaridade** é calibrado para o
modelo. O valor atual (0,40) foi medido com o Qwen3; com 0,75, que era o valor
herdado da suposição inicial, o RAG devolveria contexto vazio em toda conversa
**sem erro nenhum no log**. Trocar de modelo obriga a repetir a medição —
ver `adr/ADR-005-embeddings-locais-qwen3.md`.

Sem o extra instalado, `EMBEDDING_PROVIDER=local` não derruba nada: o RAG apenas
responde sem contexto e o dashboard mostra os materiais como erro.

### 5.2 Canal do WhatsApp — `WHATSAPP_MODO`

| Valor | O que faz |
|---|---|
| `meta` (padrão) | Meta Cloud API, oficial. Webhook com assinatura HMAC. |
| `qr` | WhatsApp Web pareado por QR Code. **Não oficial.** |

**Modo `meta`** exige conta comercial verificada, número dedicado e um endereço
público HTTPS para o webhook:

```
WHATSAPP_VERIFY_TOKEN=...      # o que você definir no painel da Meta
WHATSAPP_APP_SECRET=...        # valida a assinatura dos eventos recebidos
WHATSAPP_ACCESS_TOKEN=...      # autoriza o envio
WHATSAPP_PHONE_NUMBER_ID=...
```

**Modo `qr`** dispensa tudo isso — é o que torna a demonstração viável:

```bash
brew install libmagic ffmpeg   # ou: sudo apt install libmagic1 ffmpeg
make setup-whatsapp-qr
# no .env:
#   WHATSAPP_MODO=qr
#   WHATSAPP_QR_BANCO=./whatsapp-sessao.db
make dev                       # o QR aparece no terminal
```

O pareamento é pedido uma vez; reinícios reconectam sozinhos. Para trocar de
número, apague o arquivo da sessão.

O Neonize usa `ffprobe` para ler a duração do áudio antes de montar a mensagem.
Confira `ffmpeg -version` e `ffprobe -version` no mesmo ambiente que inicia o
backend. O `make setup-whatsapp-qr` avisa se os executáveis estiverem ausentes,
mas não instala pacotes do sistema. Se alterar o `PATH`, reinicie o backend.

> **Use um chip separado.** O canal contraria os Termos de Serviço do WhatsApp e
> o número pode ser bloqueado sem aviso, inclusive durante a apresentação. O
> arquivo da sessão é uma **credencial**: dá acesso à conta pareada, e por isso
> está no `.gitignore`. Detalhes em `adr/ADR-006-canal-whatsapp-por-qr.md`.

### 5.3 Provedores de LLM

Cada aluno cadastra as próprias chaves no dashboard; o servidor não guarda chave
nenhuma no `.env`. O que fica em configuração é **qual modelo usar** e **em que
ordem tentar os provedores**.

```
LLM_PREFERENCIA_RAPIDO=deepseek,kimi,glm,openai,anthropic
LLM_PREFERENCIA_FORTE=anthropic,openai,glm,kimi,deepseek
```

O perfil `rapido` atende tarefas baratas (classificar intenção, extrair
agendamento); o `forte`, as que exigem qualidade (detectar erro, responder,
traduzir). O roteador tenta na ordem e cai para o próximo quando um falha.

Os identificadores de modelo ficam fora do código porque mudam a cada geração:

```
OPENAI_MODELO_RAPIDO=gpt-4o-mini
OPENAI_MODELO_FORTE=gpt-4o
DEEPSEEK_MODELO_RAPIDO=deepseek-chat
DEEPSEEK_MODELO_FORTE=deepseek-chat
KIMI_MODELO_RAPIDO=kimi-k3
KIMI_MODELO_FORTE=kimi-k3
ANTHROPIC_MODELO_RAPIDO=          # sem valor: o provedor fica de fora
GLM_MODELO_RAPIDO=
```

**Provedor sem modelo configurado não entra na lista de candidatos.** É
deliberado: pedir uma geração sem dizer qual modelo usar renderia um erro do
servidor no meio da conversa do aluno; ficando de fora, o roteador segue para o
próximo pelo caminho já tratado de "provedor indisponível".

#### Endereço da API — `KIMI_BASE_URL`, `GLM_BASE_URL`

Só mexa se a conta não estiver no endpoint padrão. Vale para dois casos reais:

- a **Z.ai** separa a cobrança por token (`api/paas/v4`) da cota da assinatura
  mensal (`api/coding/paas/v4`);
- a **Moonshot** separa por região (`.ai` e `.cn`), e a chave de uma não vale na
  outra.

Apontar para o endereço errado **não gera erro de autenticação**: a chave é
aceita e o consumo simplesmente não sai da cota que você pagou.

> A assinatura do ChatGPT (Plus, Pro, Business, Enterprise) **não** dá acesso à
> API da OpenAI — são cobranças separadas, e a API exige créditos próprios. Já
> GLM e Kimi vendem assinaturas que expõem endpoint compatível; é a única forma
> de teto de gasto entre os provedores suportados.

---

## 6. Todas as variáveis

### Aplicação

| Variável | Padrão | Para quê |
|---|---|---|
| `APP_ENV` | `dev` | aparece em `/health`; `dev` liga o eco de SQL |
| `API_PREFIX` | `/api/v1` | prefixo das rotas REST |
| `CORS_ORIGINS` | `http://localhost:5173` | lista separada por vírgula |
| `DATABASE_URL` | Postgres local | precisa ser `postgresql+asyncpg://` |

### Segurança

| Variável | Padrão | Para quê |
|---|---|---|
| `AILANG_MASTER_KEY` | — | **obrigatória.** AES-256 dos tokens (RNF01) |
| `JWT_SECRET` | `troque-em-producao` | assina o token do dashboard |
| `JWT_EXPIRE_MINUTES` | `60` | validade da sessão |

### WhatsApp

| Variável | Padrão | Para quê |
|---|---|---|
| `WHATSAPP_MODO` | `meta` | `meta` ou `qr` (§5.2) |
| `WHATSAPP_VERIFY_TOKEN` | — | handshake do webhook (modo `meta`) |
| `WHATSAPP_APP_SECRET` | — | valida a assinatura dos eventos |
| `WHATSAPP_ACCESS_TOKEN` | — | autoriza o envio |
| `WHATSAPP_PHONE_NUMBER_ID` | — | número emissor |
| `WHATSAPP_API_VERSION` | `v20.0` | versão da Graph API |
| `WHATSAPP_QR_SESSAO` | `ailang` | nome da sessão pareada |
| `WHATSAPP_QR_BANCO` | (vazio) | arquivo da sessão — **é credencial** |

### Sessões de estudo

As quatro se afinam juntas: a janela decide quando uma conversa nova começa; as
demais, quando o sistema desiste de uma sessão parada.

| Variável | Padrão | Para quê |
|---|---|---|
| `SESSAO_JANELA_MINUTOS` | `30` | silêncio que encerra a conversa e abre outra |
| `SESSAO_SEM_RESPOSTA_HORAS` | `24` | sessão sem resposta do aluno vira `expirada` |
| `SESSAO_ATRASO_MAXIMO_HORAS` | `24` | sessão atrasada demais não vira conversa fora de hora |
| `SCHEDULER_INTERVALO_SEGUNDOS` | `60` | frequência do disparo proativo |
| `SCHEDULER_EXPIRACAO_INTERVALO_SEGUNDOS` | `900` | frequência da limpeza |
| `FUSO_PADRAO` | `America/Campo_Grande` | usado quando o aluno não tem fuso |

> `SESSAO_ATRASO_MAXIMO_HORAS` **nunca** pode ficar abaixo de
> `SCHEDULER_INTERVALO_SEGUNDOS`: a expiração passaria a consumir sessões que o
> disparo ainda ia atender. Há validação que impede a aplicação de subir assim.

### Observabilidade

| Variável | Padrão | Para quê |
|---|---|---|
| `AILANG_LOG_FORMATO` | `auto` | `auto` \| `json` \| `legivel` |
| `AILANG_LOG_NIVEL` | `INFO` | nível mínimo |

Em `auto`, quem decide é o destino: terminal interativo sai legível, arquivo ou
container sai em JSON. Todo evento carrega um identificador de correlação que
amarra o turno inteiro — útil para demonstrar o percurso de uma mensagem.

**Nunca entram em log:** tokens dos alunos, conteúdo das conversas, telefone,
e-mail e nome. Só identificadores e métricas.

---

## 7. Quando algo não sobe

| Sintoma | Causa provável |
|---|---|
| `AILANG_MASTER_KEY inválida` na subida | chave ausente ou fora do formato — §3 |
| `Nenhum Python >= 3.10 encontrado` | `python3` é o 3.9 do sistema — use `PYTHON=` |
| `WHATSAPP_MODO inválido` | só `meta` ou `qr` |
| Materiais presos em `processando` | extra de embeddings não instalado — `make setup-embeddings` |
| RAG nunca traz contexto | limiar incompatível com o modelo — §5.1 |
| Aluno não recebe resposta | nenhum provedor com chave **e** modelo configurados — §5.3 |
| Canal por QR não inicia | falta `libmagic` no sistema — §5.2 |
| TTS retorna HTTP 200, mas o QR falha com `ffprobe: command not found` | falta o pacote `ffmpeg` ou seus executáveis no `PATH` do backend — §5.2; a síntese funcionou, mas o envio não foi confirmado |
| `no LID found for <numero>@s.whatsapp.net` | o WhatsApp conhece o contato noutra grafia (com/sem o nono dígito) ou só por LID; o envio tenta as alternativas sozinho — se persistir, confira o número cadastrado |
| Mensagem chega mas o aluno não é encontrado | o telefone cadastrado precisa bater com o que envia, em E.164 (`+55DDNÚMERO`) |
| Erro de conexão com o banco | `make db-up` e depois `make migrate` |

O log estruturado costuma responder mais rápido que a mensagem de erro na tela:

```bash
make dev-backend 2>&1 | grep -i erro
```

---

## 8. Encerrando

```bash
make db-down    # para o Postgres (o volume permanece)
make clean      # remove venv, node_modules, caches e artefatos de build
```

`make clean` **não** apaga o `.env`, o volume do banco nem a sessão do WhatsApp.
