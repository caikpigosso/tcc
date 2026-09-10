# SPEC-RF03 — Transcrição e tradução sob demanda

**Requisito:** Caso o usuário informe que não compreendeu um áudio enviado pelo agente, o sistema deve fornecer a transcrição textual e oferecer a tradução para o idioma materno.
**Status:** Aprovado
**Módulos:** `agents/nodes/intent.py` (intenção `nao_entendi`), `agents/nodes/fallback.py`

## Objetivo

Garantir que um áudio incompreendido não trave a aula: o aluno ganha o texto na hora e, se quiser, a tradução.

## Regras de negócio

1. A intenção `nao_entendi` só é possível quando existe `ultimo_audio_agente` (transcrição do último áudio enviado pelo tutor na sessão). Sem isso, a frase "não entendi" é tratada como `conversar`.
2. Sinais de `nao_entendi` (em qualquer idioma): "não entendi", "repete", "what?", "não escutei", "pode escrever?", "manda em texto", "translate", "traduz".
3. Passo 1 — o tutor envia a **transcrição** do último áudio em texto, no idioma alvo, e pergunta se quer a tradução.
4. Passo 2 — se o aluno confirmar ("sim", "yes", "traduz", "please"), o tutor envia a **tradução** para o `idioma_materno`. A confirmação é uma nova mensagem, portanto um novo turno: a intenção `nao_entendi` com `historico[-1]` sendo a pergunta de tradução ⇒ envia tradução direto.
5. Se o aluno já pedir tradução na primeira mensagem ("traduz isso"), pula a pergunta e envia transcrição + tradução juntas.
6. Nenhuma correção (RF02) é aplicada a mensagens classificadas como `nao_entendi`.

## Fluxo

`classificar_intencao` → `nao_entendi` → `transcrever_traduzir` → `formatar_saida`.

## Interfaces / contratos

O nó lê `state["ultimo_audio_agente"]` e `state["historico"]`; escreve `resposta_texto`. Tradução via `LLMRouter.complete(perfil="forte")`.

## Critérios de aceite

- [ ] Após áudio do tutor, "não entendi" → texto com transcrição + oferta de tradução.
- [ ] "sim" na sequência → tradução para pt-BR.
- [ ] "não entendi" sem áudio prévio → resposta normal de conversa.
- [ ] "traduz" direto → transcrição + tradução no mesmo turno.

## Casos de teste

| ID | Cenário | Esperado | Arquivo |
|---|---|---|---|
| T03.1 | `ultimo_audio_agente` presente, "não entendi" | intenção `nao_entendi`; resposta contém transcrição | `test_intent_node.py`, `test_fallback_node.py` |
| T03.2 | sem `ultimo_audio_agente`, "não entendi" | intenção `conversar` | `test_intent_node.py` |
| T03.3 | histórico termina com oferta de tradução, aluno diz "sim" | resposta é tradução | `test_fallback_node.py` |

## Fora de escopo

Redução de velocidade do áudio, reenvio do mesmo áudio.
