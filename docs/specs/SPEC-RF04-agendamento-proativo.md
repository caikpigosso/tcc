# SPEC-RF04 — Agendamento proativo

**Requisito:** O sistema deve interpretar intenções de agendamento na conversa e programar rotinas (via crontab) para iniciar conversas ativamente no horário combinado.
**Status:** Aprovado
**Módulos:** `agents/nodes/scheduling.py`, `scheduler/jobs.py`, `db/models.py::SessaoEstudo`

## Objetivo

Tornar o tutor pró-ativo: o aluno combina um horário em linguagem natural e o tutor "aparece" sozinho no WhatsApp na hora certa, já com um tópico.

## Regras de negócio

1. Intenção `agendar` quando a mensagem expressa desejo de estudar em momento futuro: "amanhã às 19h", "todo dia 8h", "me lembra sexta", "podemos continuar mais tarde?".
2. Extração estruturada retorna `{data_hora: datetime tz-aware, recorrencia: None|"diaria"|"semanal", topico: str|None}`. Fuso = `usuarios.fuso_horario` (default `America/Campo_Grande`).
3. Se data/hora ambígua (ex.: "mais tarde"), o tutor pergunta o horário exato; **não** cria sessão.
4. Ao confirmar, cria `SessaoEstudo(status='pendente', data_agendada=..., topico_contexto=...)` e responde confirmando em texto: "Combinado! Te chamo em 12/09 às 19:00 para falarmos de <tópico>."
5. Recorrência cria um job cron no scheduler; cada disparo cria uma nova `SessaoEstudo` na hora.
6. O scheduler (`jobs.py`) roda a cada 60 s: busca `pendente` com `data_agendada <= now()`, marca `em_andamento` (com lock otimista para evitar duplo disparo) e invoca o grafo em `modo='proativo'`.
7. Mensagem proativa: saudação curta no idioma alvo + gancho sobre o tópico (usa RAG se houver material). Enviada em **texto** (RNF03; áudio só se o aluno tiver preferência salva).
8. Sessão sem resposta do aluno em 24 h → `status='expirada'`.
9. Aluno pode cancelar pelo dashboard ou pela conversa ("cancela o de amanhã").

## Fluxo

Conversa: `classificar_intencao` → `agendar` → `extrair_agendamento` → `formatar_saida`.
Disparo: `scheduler.jobs.disparar_sessoes_pendentes()` → `graph.invoke(modo='proativo')` → `whatsapp.send_text`.

## Interfaces / contratos

```python
@dataclass
class Agendamento:
    data_hora: datetime          # tz-aware
    recorrencia: Literal["diaria","semanal"] | None
    topico: str | None
    ambiguo: bool                # True → pedir esclarecimento
```

## Critérios de aceite

- [ ] "amanhã às 19h" (hoje 10/09, fuso -04:00) → sessão 11/09 19:00-04:00.
- [ ] "mais tarde" → tutor pergunta horário; nenhuma sessão criada.
- [ ] No horário, o aluno recebe mensagem sem ter enviado nada.
- [ ] Duas instâncias do scheduler não disparam a mesma sessão duas vezes.

## Casos de teste

| ID | Cenário | Esperado | Arquivo |
|---|---|---|---|
| T04.1 | Extrair "amanhã às 19h" com relógio fixo | datetime correto, `ambiguo=False` | `test_scheduling_node.py` |
| T04.2 | Extrair "mais tarde" | `ambiguo=True` | `test_scheduling_node.py` |
| T04.3 | Job com 2 sessões pendentes, 1 futura | invoca grafo 2×, futura intacta | `test_scheduler_jobs.py` |
| T04.4 | Job executado 2× simultaneamente | cada sessão disparada 1× | `test_scheduler_jobs.py` |
| T04.5 | Sessão em andamento sem resposta do aluno há 24 h | `status='expirada'` | `test_sessao_expirada.py` |
| T04.6 | Sessão pendente atrasada além do teto de disparo | `status='expirada'`; recorrência reagendada | `test_sessao_expirada.py` |

## Fora de escopo

Integração com Google Calendar; lembretes 10 min antes (fase 6).
