# SPEC-RF03 — Transcrição e tradução sob demanda

**Requisito:** Caso o usuário informe que não compreendeu um áudio enviado pelo agente, o sistema deve fornecer a transcrição textual e oferecer a tradução para o idioma materno.
**Status:** Aprovado
**Módulos:** `agents/nodes/intent.py` (intenção `nao_entendi`), `agents/nodes/fallback.py`

## Objetivo

Garantir que um áudio incompreendido não trave a aula: o aluno ganha o texto na hora e, se quiser, a tradução.

## Regras de negócio

1. A intenção `nao_entendi` só é possível quando existe `ultimo_audio_agente` (transcrição do último áudio com ID de envio confirmado pelo transporte na sessão). Sem isso, a frase "não entendi" é tratada como `conversar`. Registros antigos de áudio sem ID não comprovam envio e ficam fora dessa seleção e do contexto conversacional; não são apagados nem reclassificados automaticamente.
2. Pedidos atuais reconhecidos incluem "não entendi", "repete", "what?", "não escutei", "pode escrever?", "manda em texto", "translate", "traduz". A regra local cobre formas explícitas de português/inglês e alguns sinais de espanhol, não qualquer formulação em qualquer idioma. Menções, negações e tradução futura/condicional não acionam RF03: “depois traduzimos se eu tiver dificuldade” continua no tutor. “Se puder, traduz” é cortesia e continua sendo pedido atual.
3. Passo 1 — o tutor envia a **transcrição** literal do último áudio em texto (preservando os idiomas usados) e pergunta se quer a tradução.
4. Passo 2 — se o aluno confirmar ("sim", "yes", "traduz", "please"), o tutor envia a **tradução** para o `idioma_materno`. O classificador consulta a oferta no último turno antes das heurísticas gerais, encaminhando a confirmação ao tradutor. A confirmação é reconhecida como resposta curta completa, não como prefixo de palavras: "simples assim" e "quero praticar outra frase" continuam sendo conversa. "traduz" é também um pedido direto.
5. Se o aluno já pedir tradução na primeira mensagem ("traduz isso"), pula a pergunta e envia transcrição + tradução juntas.
6. Nenhuma correção (RF02) é aplicada a mensagens classificadas como `nao_entendi`.
7. Uma recusa após a oferta (inclusive "não precisa traduzir") retorna à conversa antes de procurar sinais como "traduz". A tradução solicitada é gerada no idioma materno configurado. No legado, mensagens operacionais fixas permanecem em português. No modo bilíngue configurado, a oferta usa o idioma da política de `apoio` (materno quando bilíngue); citações são preservadas literalmente, sem reescrita pela política.
8. No modo segmentado, a transcrição é a do último segmento de áudio confirmado, não de todos os áudios do turno. Sua citação pode ter `idioma=null` quando não há metadado confiável. A tradução segue no idioma materno, mesmo se a política de apoio escolher o alvo; ambos os conteúdos citados permanecem texto.

## Fluxo

`classificar_intencao` → `nao_entendi` → `transcrever_traduzir` → `formatar_saida`.

## Interfaces / contratos

O nó lê `state["ultimo_audio_agente"]` e `state["historico"]`; escreve `resposta_texto` no legado ou `respostas_segmentadas` no modo configurado, com auxílio de `fallback_segments.py`. Tradução via `LLMRouter.complete(perfil="forte")`.

## Critérios de aceite

- [ ] Após áudio do tutor, "não entendi" → texto com transcrição + oferta de tradução.
- [ ] "sim" na sequência → tradução para `idioma_materno`.
- [ ] "não entendi" sem áudio prévio → resposta normal de conversa.
- [ ] "traduz" direto → transcrição + tradução no mesmo turno.

## Casos de teste

| ID | Cenário | Esperado | Arquivo |
|---|---|---|---|
| T03.1 | `ultimo_audio_agente` presente, "não entendi" | intenção `nao_entendi`; resposta contém transcrição | `test_intent_node.py`, `test_fallback_node.py` |
| T03.2 | sem `ultimo_audio_agente`, "não entendi" | intenção `conversar` | `test_intent_node.py` |
| T03.3 | histórico termina com oferta de tradução, aluno diz "sim" | resposta é tradução | `test_fallback_node.py` |
| T03.4 | Grafo real em dois turnos: oferta → sim | intenção `nao_entendi`, uma chamada de tradução, sem tutor/corretor | `test_pedagogia_regressoes.py` |
| T03.5 | Oferta → recusa ou conversa com prefixo semelhante | intenção `conversar` | `test_pedagogia_regressoes.py` |
| T03.6 | Áudio legado sem ID de confirmação | não alimenta histórico/RF03; registro original preservado | `test_entrega_confirmada.py` |
| T03.7 | Política de apoio alvo; oferta seguida de confirmação | oferta localizada e citação preservada; tradução no materno | `test_runtime_bilingue.py` |
| T03.8 | Tradução condicional/futura, negada ou apenas mencionada | conversa continua; não repete áudio nem traduz | `test_traducao_condicional.py` |
| T03.9 | Dificuldade presente com pedido direto, cortesia ou fala sem pontuação | ajuda atual preservada; tradução só quando pedida | `test_traducao_condicional.py` |

## Fora de escopo

Redução de velocidade do áudio, reenvio do mesmo áudio.
