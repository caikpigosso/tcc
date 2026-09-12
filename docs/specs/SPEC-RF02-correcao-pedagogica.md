# SPEC-RF02 — Correção pedagógica ativa

**Requisito:** Sempre que o usuário cometer um erro gramatical ou de pronúncia (não nativa), o sistema deve enviar uma correção em texto antes de dar continuidade à conversa.
**Status:** Aprovado
**Atendimento atual:** correção textual implementada; avaliação acústica de pronúncia pendente.
**Módulos:** `agents/nodes/correction.py`, `agents/nodes/output.py`

## Objetivo

Transformar cada erro do aluno em um micro-momento de aprendizado, sem quebrar a fluidez: corrigir rápido, em texto, e seguir a conversa.

## Regras de negócio

1. A detecção roda somente sobre a última mensagem do aluno no `idioma_alvo` (já transcrita, se áudio). Até quatro turnos anteriores servem apenas para contexto, nunca como origem de uma nova correção. Em mensagens mistas, não transforma o trecho materno em uma correção por tradução.
2. Consideram-se erros: gramática, ortografia, concordância, preposição, ordem de palavras, e **construções não nativas** (ex.: tradução literal do português).
3. **Não** disparar correção quando: mensagem ≤ 2 palavras; só emoji/pontuação; a mensagem é um comando (ex.: "agendar amanhã 19h"); a mensagem está no idioma materno (o aluno pediu ajuda ou esclareceu o que quis dizer). Elipses e perguntas de retorno compreensíveis na conversa informal são aceitas; preferência de estilo não é erro obrigatório.
4. Formato da correção (texto, no idioma materno do aluno, curto). Com mais de um reparo, o título aparece uma única vez e cada erro ocupa um parágrafo:
   ```
   ✏️ Correção
   Você disse: "<trecho com erro>"
   Mais natural: "<versão corrigida>"
   <1 frase explicando o porquê>

   Você disse: "<outro trecho>"
   Mais natural: "<versão corrigida>"
   <1 frase explicando o porquê>
   ```
5. No máximo **um bloco** de correção por turno, com até **três** reparos dentro dele, ordenados do mais relevante pedagogicamente para o menos. Uma mensagem longa — tipicamente um áudio de apresentação — erra em tentativas diferentes, e devolver só o primeiro reparo entrega ao aluno um conserto solto, sem relação com a maior parte do que ele disse. O teto existe pelo motivo oposto: corrigir tudo transforma o micro-momento de aprendizado em prova corrigida. O que passar de três fica para turnos posteriores. Reparos que citam trechos sobrepostos contam como um só.
6. A correção é persistida em `mensagens` com `tipo_conteudo='correcao'`.
7. O contrato STT atual entrega somente texto, sem evidência acústica para avaliar **pronúncia**. O prompt proíbe inferir erros fonéticos, e o nó descarta resultados com categoria `pronuncia`, inclusive em mensagens originadas de áudio. Gramática e ortografia da transcrição continuam analisáveis; pronúncia requer uma futura integração de avaliação de áudio.
8. A resposta do detector é validada com um modelo Pydantic estrito. JSON malformado, raiz que não seja objeto, booleano textual ou campos com tipos inválidos não geram feedback; a conversa continua pelo tutor. Dentro de uma lista válida, a validação é **por item**: um reparo em branco, fora do turno ou reprovado pelo filtro de idioma é descartado sozinho, sem levar junto os demais — antes, um único item inventado anulava a correção inteira. O detector também aceita a forma antiga, de um erro só por resposta, tratando-a como lista de um item.
9. Rótulos do bloco seguem o idioma materno para pt/en/es/fr (incluindo variantes regionais). Nos demais idiomas, o bloco usa apenas os trechos com uma seta; a explicação continua sendo solicitada ao LLM no idioma materno.
10. `trecho_original` é obrigatório em cada reparo e deve ocorrer na mensagem atual, respeitando os limites de palavras. A comparação normaliza Unicode, aspas/apóstrofos tipográficos, caixa e espaços, mas não traduz nem reconstrói a frase. Trechos ausentes, vazios ou encontrados somente no histórico são descartados. Se o aluno repetir efetivamente o erro em uma nova tentativa, ele pode ser corrigido novamente.
11. Com voz bilíngue configurada (ADR-008), a política `correcao` escolhe a língua da explicação e dos rótulos: alvo quando configurada como `alvo`; materno nos modos `materno` e `bilingue`. Trechos original e corrigido mantêm o idioma da citação. O bloco continua exclusivamente textual e anterior aos áudios, sem risadas ou outras marcações expressivas.
12. A **categoria** da correção é persistida junto com o bloco, em `mensagens.categoria_correcao` (ADR-009). Hoje o runner tem `Correcao.categoria` em mãos e a descarta, o que torna impossível responder "onde eu erro mais" sem reprocessar texto. A coluna é nula fora das linhas `tipo_conteudo='correcao'`, e `pronuncia` não aparece nela enquanto valer a regra 7.

Essa guarda controla o bloco de correção, não a semântica da resposta principal gerada pelo tutor. A repetição de explicações antigas dentro dessa resposta ainda foi observada na avaliação real; ver as limitações registradas em `SPEC-RF01-interacao-multimodal.md`.

## Fluxo

Além das instruções ao avaliador, o filtro offline [Lingua](https://github.com/pemistahl/lingua-py)
verifica o idioma do trecho original proposto. Quando a confiança no idioma materno
é pelo menos 0,8 entre materno/alvo, a correção é descartada. Isso preserva uma tentativa
em inglês dentro de uma mensagem portuguesa. Ajustes apenas de espaçamento não são
feedback pedagógico. Idiomas iguais, códigos não suportados e trechos ambíguos não são
bloqueados por esse filtro; a avaliação continua dependendo do LLM. O filtro não avalia
pronúncia e não faz chamadas externas. A dependência é instalada no setup do backend.

`detectar_erro` → (`tem_erro`) → `gerar_correcao` → `recuperar_contexto` → `gerar_resposta` → `formatar_saida` (correção primeiro).

## Interfaces / contratos

```python
@dataclass
class ErroDetectado:
    trecho_original: str | None
    trecho_corrigido: str | None
    explicacao: str | None
    categoria: Literal["gramatica","ortografia","nao_nativo","pronuncia"] | None


@dataclass
class ResultadoDeteccao:
    tem_erro: bool
    erros: list[ErroDetectado]
```

Prompt de detecção retorna JSON estrito com esses campos (usar `response_format`/structured output do provedor). O estado do grafo carrega `correcoes: list[Correcao]`; `gerar_correcao` reúne todas em um único `correcao_texto`.

## Critérios de aceite

- [ ] "I has eat lunch" → correção com "I have eaten lunch" / "I had lunch".
- [ ] "ok" → sem correção.
- [ ] Mensagem em português pedindo ajuda → sem correção; tutor responde.
- [ ] A correção chega **antes** da resposta principal.
- [ ] Nunca mais de um **bloco** de correção por turno, com no máximo três reparos dentro dele.
- [ ] Áudio longo com erros em frases diferentes → os reparos saem juntos, não um só.

## Casos de teste

| ID | Entrada | Esperado | Arquivo |
|---|---|---|---|
| T02.1 | "I has eat lunch" (stub LLM devolve erro) | `tem_erro=True`, correção formatada | `test_correction_node.py` |
| T02.2 | "ok" | nó não chama LLM; `tem_erro=False` | `test_correction_node.py` |
| T02.3 | "👍" | `tem_erro=False` | `test_correction_node.py` |
| T02.4 | Turno com correção + resposta | `respostas[0].tipo == "correcao"` | `test_output_node.py` |
| T02.5 | JSON com forma/tipos inválidos ou correção em branco | sem correção, sem exceção | `test_pedagogia_regressoes.py` |
| T02.6 | Detector afirma erro de pronúncia sem análise acústica | resultado descartado | `test_pedagogia_regressoes.py` |
| T02.7 | Aluno com idioma materno en-US | rótulos da correção em inglês | `test_pedagogia_regressoes.py` |
| T02.8 | Explicação materna; detector devolve erro do histórico | grafo continua sem bloco de correção | `test_correcao_turno_atual.py` |
| T02.9 | Trecho original ausente/vazio ou só parte de outra palavra | correção descartada | `test_correcao_turno_atual.py` |
| T02.10 | Trecho atual com diferença de apóstrofo, caixa ou espaços | correção preservada, inclusive ao repetir uma tentativa | `test_correcao_turno_atual.py` |
| T02.11 | Português apresentado pelo LLM como erro de inglês, ou mudança apenas de espaços | correção descartada pelo filtro local | `test_correcao_turno_atual.py` |
| T02.12 | Mensagem mista com erro na tentativa em inglês | trecho inglês ainda recebe correção | `test_correcao_turno_atual.py` |
| T02.13 | Áudio de apresentação com erros em frases distintas | todos os reparos no mesmo bloco, na ordem recebida | `test_correction_node.py` |
| T02.14 | Vários reparos válidos | um único título, um erro por parágrafo | `test_correction_node.py` |
| T02.15 | Detector devolve mais reparos que o teto | no máximo três | `test_correction_node.py` |
| T02.16 | Um item cita trecho ausente da mensagem | só ele é descartado; os demais permanecem | `test_correction_node.py` |
| T02.17 | Dois itens sobre trechos sobrepostos | viram um só | `test_correction_node.py` |
| T02.18 | `tem_erro=true` com lista vazia, ou resposta na forma antiga | sem correção / lista de um item | `test_correction_node.py` |

## Fora de escopo

Avaliação de nível (CEFR). As estatísticas de erro deixam de estar fora de escopo com a persistência da categoria (regra 12): a agregação por janela de tempo alimenta a métrica do dashboard e o prompt do tutor. O que permanece fora é qualquer inferência de nível a partir dessas contagens.
