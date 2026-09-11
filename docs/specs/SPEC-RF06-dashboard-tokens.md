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
8. Descriptografia acontece no momento das chamadas de LLM/voz e da validação de metadados em `api/voice.py`; o valor nunca é devolvido, logado ou cacheado.
9. Rotação da chave mestra: script `scripts/rotate_master_key.py` (fase 6) re-cifra todas as linhas.

## Endpoints (REST, prefixo `/api/v1`)

| Método | Rota | Descrição |
|---|---|---|
| POST | `/auth/register` | cria usuário |
| POST | `/auth/login` | devolve JWT |
| GET | `/me` | perfil |
| PATCH | `/me` | atualiza nome, idioma alvo, idioma materno, fuso |
| GET | `/tokens` | lista provedores e status |
| GET | `/voz` | idiomas, perfis, políticas e prontidão do aluno |
| PUT | `/voz` | salva idiomas e configuração atomicamente; modo ativo valida metadados |
| GET | `/voz/catalogo` | modelos e idiomas permitidos, sem segredos |
| PUT | `/tokens/{provedor}` | salva/atualiza token (valida antes) |
| DELETE | `/tokens/{provedor}` | remove |
| GET/POST/DELETE | `/sessoes` | agendamentos |
| GET/POST/DELETE | `/materiais` | materiais de contexto |
| GET | `/historico?sessao_id=` | mensagens da sessão |
| GET | `/dashboard/resumo` | contadores para a tela inicial |

## Telas (frontend)

Login, Cadastro, Dashboard (resumo), Tokens de API, Agendamentos, Materiais, Histórico — conforme protótipo do TCC.

### Voz e idiomas — implementado

Rota do painel `/voz`, conforme o [ADR-008](../adr/ADR-008-voz-bilingue-configuravel.md):

- Editar idioma materno e idioma alvo usando o perfil existente.
- Configurar dois perfis de voz, um para cada idioma, com provedor (Fish Audio ou ElevenLabs), modelo e identificador de voz. Permitir modelos/vozes diferentes mesmo quando o provedor é o mesmo.
- Configurar a política de cada agente com saída ao aluno: materno, alvo ou bilíngue. O tutor bilíngue alterna os dois perfis na mesma conversa.
- Integrar os campos à gestão existente de chaves, sem devolver o segredo ou exigir uma chave por idioma.
- Mostrar os valores persistidos ao reabrir a tela, os recursos disponíveis por modelo e erros de configuração sem apagar a preferência anterior quando o salvamento falhar.
- Distinguir chave cadastrada de síntese validada. Salvar o formulário não realiza geração paga. Remoção de chave ou mudança de idioma sinaliza os perfis que precisam de revalidação.

A API carrega e salva apenas os perfis do usuário autenticado, sem receber um ID de aluno editável. `PUT /voz` recebe `{idioma_materno, idioma_alvo, configuracao: {ativo, materno, alvo, agentes}}`. Cada perfil contém `{provedor, modelo, voice_id, idioma}`; `agentes` contém `tutor`, `apoio` e `correcao`. A resposta acrescenta `prontidao: {materno: {pronto, motivo}, alvo: {pronto, motivo}}`. Perfis incompletos não podem ser ativados; desativados podem ser salvos sem consulta remota. Salvar ativo consulta apenas metadados via GET, não síntese. Recusa de recurso retorna 422; indisponibilidade, quota, rede ou resposta inválida retorna 502. Nada é salvo quando a validação falha.

A prontidão é local: chave cadastrada, idioma correspondente e catálogo válido; não prova saldo nem disponibilidade remota contínua. Efeitos expressivos são informados como desativados. Migração `0006`: JSON nullable sem backfill, preservando tokens e idiomas existentes.

## Critérios de aceite

- [ ] Salvar token válido → 200; `GET /tokens` mostra `ativo=true` e `ultimos4`.
- [ ] Salvar token inválido → 422; nada persistido.
- [ ] Provedor fora do ar durante a validação → 502; nada persistido.
- [ ] Dump do banco não contém nenhum token em claro (teste procura pelo valor).
- [ ] Rota protegida sem JWT → 401; com JWT expirado → 401.
- [ ] Senha nunca aparece em resposta nem em log.
- [x] Configurar e recarregar dois perfis independentes, inclusive um Fish Audio e outro ElevenLabs.
- [x] Política bilíngue e idiomas do aluno permanecem salvos e são usados pelo mesmo agente em turnos reativos e proativos.
- [x] Seleção incompatível é rejeitada sem sobrescrever a configuração válida; saldo insuficiente não é apresentado como chave inválida.
- [x] Alterar preferências não expõe nem modifica tokens; usuário A não lê ou altera os perfis de B.
- [x] O formulário informa que modelo, voz ou recursos indisponíveis exigem ajuste, sem substituir a escolha silenciosamente.

## Casos de teste

| ID | Cenário | Esperado | Arquivo |
|---|---|---|---|
| T06.1 | `encrypt` → `decrypt` | round-trip idêntico | `test_crypto.py` |
| T06.2 | Mesmo texto cifrado 2× | ciphertexts diferentes (nonce) | `test_crypto.py` |
| T06.3 | Ciphertext adulterado | `decrypt` lança erro (tag) | `test_crypto.py` |
| T06.4 | Hash + verificação de senha | ok / senha errada falha | `test_auth.py` |
| T06.5 | JWT válido / expirado / assinatura errada | ok / 401 / 401 | `test_auth.py` |
| T06.6 | `PUT /tokens/openai` com validador stub OK | 200, banco tem ciphertext ≠ token | `test_tokens_api.py` |

### Casos do modo bilíngue

Cobertura implementada; falhas remotas usam transportes HTTP simulados, sem consumo de crédito.

| ID | Cenário | Esperado | Arquivo |
|---|---|---|---|
| T06.7 | Salvar e recarregar perfis materno/alvo com provedores distintos | Cada modelo e voz preservado | `backend/tests/test_configuracao_voz_api.py` |
| T06.8 | Mesmo provedor, vozes e modelos diferentes por idioma | Sem sobrescrita entre perfis; uma chave cifrada | `backend/tests/test_configuracao_voz_falhas.py` |
| T06.9 | Política materno/alvo/bilíngue por agente | Persistência e validação de agentes/políticas permitidos | `backend/tests/test_configuracao_voz_api.py` |
| T06.10 | Combinação inválida ou acesso de outro usuário | Rejeição sem alteração nem vazamento de segredos | `backend/tests/test_configuracao_voz_api.py`, `backend/tests/test_configuracao_voz_falhas.py` |
| T06.11 | Abrir, editar, salvar, recarregar e tratar erro no painel | Valores persistidos e feedback acessível; nenhum TTS ao salvar | `frontend/src/test/voz.test.tsx` |
| T06.12 | Remover chave ou trocar idioma | Perfil dependente sinalizado como indisponível ou pendente de revalidação | `backend/tests/test_configuracao_voz_api.py` |

## Fora de escopo

2FA, OAuth social, múltiplos tokens por provedor, equipes/organizações.
