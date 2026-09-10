# SPEC-RF06 — Dashboard e gestão segura de tokens de API

**Requisito:** O sistema deve prover um painel web para que o usuário insira e gerencie seus tokens dos serviços externos (DeepSeek, OpenAI, Anthropic, ElevenLabs e Fish Audio).
**Status:** Aprovado
**Módulos:** `api/`, `auth/`, `crypto/`, `frontend/src/pages/`

## Objetivo

O aluno traz as próprias chaves (BYOK). O sistema as guarda de forma que um vazamento do banco não exponha nenhuma chave (RNF01) e nunca as mostra de volta em texto puro.

## Regras de negócio

1. Cadastro exige nome, e-mail único, telefone WhatsApp único (E.164), senha ≥ 8 caracteres. Senha armazenada com bcrypt.
2. Login devolve JWT (HS256, 60 min) com `sub=usuario_id`. Todas as rotas exceto `/auth/*` exigem `Authorization: Bearer`.
3. Provedores suportados: `openai`, `anthropic`, `deepseek`, `elevenlabs`, `fishaudio`. Cada aluno pode ter **um** token por provedor.
4. Ao salvar token: cifrar com AES-256-GCM (chave mestra do servidor + nonce aleatório de 12 bytes por registro), armazenar `nonce || ciphertext || tag` em base64 na coluna correspondente. Salvar também `ultimos4` (últimos 4 caracteres) para exibição.
5. `GET /tokens` devolve apenas `{provedor, ativo, ultimos4, atualizado_em}`. **Nunca** o valor.
6. Atualizar = sobrescrever. Não há "ver token". Há "remover" (seta NULL).
7. Antes de salvar, o backend faz uma chamada de validação barata ao provedor (ex.: listar modelos). O provedor **recusar** a chave (401/403) → 422 com mensagem clara, token não é salvo. A validação **não concluir** (timeout, rede, 5xx) → 502, token também não é salvo: responder 422 acusaria de errada uma chave que pode estar correta, e salvar sem conferir daria um "salvo com sucesso" que só falharia depois, no meio de uma aula.
8. Descriptografia acontece somente em `llm/router.py` e `voice/*`, no momento da chamada, e o valor nunca é logado nem cacheado.
9. Rotação da chave mestra: script `scripts/rotate_master_key.py` (fase 6) re-cifra todas as linhas.

## Endpoints (REST, prefixo `/api/v1`)

| Método | Rota | Descrição |
|---|---|---|
| POST | `/auth/register` | cria usuário |
| POST | `/auth/login` | devolve JWT |
| GET | `/me` | perfil |
| PATCH | `/me` | atualiza nome, idioma alvo, idioma materno, fuso |
| GET | `/tokens` | lista provedores e status |
| PUT | `/tokens/{provedor}` | salva/atualiza token (valida antes) |
| DELETE | `/tokens/{provedor}` | remove |
| GET/POST/DELETE | `/sessoes` | agendamentos |
| GET/POST/DELETE | `/materiais` | materiais de contexto |
| GET | `/historico?sessao_id=` | mensagens da sessão |
| GET | `/dashboard/resumo` | contadores para a tela inicial |

## Telas (frontend)

Login, Cadastro, Dashboard (resumo), Tokens de API, Agendamentos, Materiais, Histórico — conforme protótipo do TCC.

## Critérios de aceite

- [ ] Salvar token válido → 200; `GET /tokens` mostra `ativo=true` e `ultimos4`.
- [ ] Salvar token inválido → 422; nada persistido.
- [ ] Provedor fora do ar durante a validação → 502; nada persistido.
- [ ] Dump do banco não contém nenhum token em claro (teste procura pelo valor).
- [ ] Rota protegida sem JWT → 401; com JWT expirado → 401.
- [ ] Senha nunca aparece em resposta nem em log.

## Casos de teste

| ID | Cenário | Esperado | Arquivo |
|---|---|---|---|
| T06.1 | `encrypt` → `decrypt` | round-trip idêntico | `test_crypto.py` |
| T06.2 | Mesmo texto cifrado 2× | ciphertexts diferentes (nonce) | `test_crypto.py` |
| T06.3 | Ciphertext adulterado | `decrypt` lança erro (tag) | `test_crypto.py` |
| T06.4 | Hash + verificação de senha | ok / senha errada falha | `test_auth.py` |
| T06.5 | JWT válido / expirado / assinatura errada | ok / 401 / 401 | `test_auth.py` |
| T06.6 | `PUT /tokens/openai` com validador stub OK | 200, banco tem ciphertext ≠ token | `test_tokens_api.py` |

## Fora de escopo

2FA, OAuth social, múltiplos tokens por provedor, equipes/organizações.
