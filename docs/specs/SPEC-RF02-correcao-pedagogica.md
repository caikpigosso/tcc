# SPEC-RF02 — Correção pedagógica ativa

**Requisito:** Sempre que o usuário cometer um erro gramatical ou de pronúncia (não nativa), o sistema deve enviar uma correção em texto antes de dar continuidade à conversa.
**Status:** Aprovado
**Módulos:** `agents/nodes/correction.py`, `agents/nodes/output.py`

## Objetivo

Transformar cada erro do aluno em um micro-momento de aprendizado, sem quebrar a fluidez: corrigir rápido, em texto, e seguir a conversa.

## Regras de negócio

1. A detecção roda sobre o texto do aluno (já transcrito, se áudio) no `idioma_alvo`.
2. Consideram-se erros: gramática, ortografia, concordância, preposição, ordem de palavras, e **construções não nativas** (ex.: tradução literal do português).
3. **Não** disparar correção quando: mensagem ≤ 2 palavras; só emoji/pontuação; a mensagem é um comando (ex.: "agendar amanhã 19h"); a mensagem está no idioma materno (o aluno pediu ajuda).
4. Formato da correção (texto, no idioma materno do aluno, curto):
   ```
   ✏️ Correção
   Você disse: "<trecho com erro>"
   Mais natural: "<versão corrigida>"
   <1 frase explicando o porquê>
   ```
5. No máximo **um** bloco de correção por turno. Se houver vários erros, o LLM escolhe o mais relevante pedagogicamente e menciona brevemente os demais.
6. A correção é persistida em `mensagens` com `tipo_conteudo='correcao'`.
7. Erros de **pronúncia** (áudio) só são apontados se a transcrição do STT vier com marcadores de baixa confiança ou se a palavra transcrita indicar troca fonética típica; caso contrário, tratam-se como erro textual.

## Fluxo

`detectar_erro` → (`tem_erro`) → `gerar_correcao` → `recuperar_contexto` → `gerar_resposta` → `formatar_saida` (correção primeiro).

## Interfaces / contratos

```python
@dataclass
class ResultadoDeteccao:
    tem_erro: bool
    trecho_original: str | None
    trecho_corrigido: str | None
    explicacao: str | None
    categoria: Literal["gramatica","ortografia","nao_nativo","pronuncia"] | None
```

Prompt de detecção retorna JSON estrito com esses campos (usar `response_format`/structured output do provedor).

## Critérios de aceite

- [ ] "I has eat lunch" → correção com "I have eaten lunch" / "I had lunch".
- [ ] "ok" → sem correção.
- [ ] Mensagem em português pedindo ajuda → sem correção; tutor responde.
- [ ] A correção chega **antes** da resposta principal.
- [ ] Nunca mais de uma correção por turno.

## Casos de teste

| ID | Entrada | Esperado | Arquivo |
|---|---|---|---|
| T02.1 | "I has eat lunch" (stub LLM devolve erro) | `tem_erro=True`, correção formatada | `test_correction_node.py` |
| T02.2 | "ok" | nó não chama LLM; `tem_erro=False` | `test_correction_node.py` |
| T02.3 | "👍" | `tem_erro=False` | `test_correction_node.py` |
| T02.4 | Turno com correção + resposta | `respostas[0].tipo == "correcao"` | `test_output_node.py` |

## Fora de escopo

Avaliação de nível (CEFR), estatísticas de erros (fase 6).
