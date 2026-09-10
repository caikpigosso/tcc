# SPEC-RF01 — Interação multimodal no WhatsApp

**Requisito:** O agente deve ser capaz de receber, interpretar e enviar mensagens tanto em texto quanto em áudio por meio do WhatsApp.
**Status:** Aprovado
**Módulos:** `whatsapp/webhook.py`, `whatsapp/client.py`, `voice/stt.py`, `voice/tts.py`, `agents/nodes/responder.py`, `agents/nodes/output.py`

## Objetivo

Permitir que o aluno converse com o tutor no WhatsApp usando texto ou áudio, e que o tutor responda no formato mais adequado ao contexto, mantendo o histórico da sessão.

## Regras de negócio

1. Toda mensagem recebida é persistida em `mensagens` com `remetente='aluno'` e `tipo_conteudo` em `{'texto','audio'}` **antes** de qualquer processamento.
2. Áudio recebido é transcrito (STT) para o idioma alvo da sessão; a transcrição é armazenada em `conteudo_texto` e o caminho da mídia em `url_audio`.
3. Se a transcrição falhar ou vier vazia, o tutor responde em texto pedindo para repetir — não invoca o grafo.
4. O tutor responde em **áudio** quando: a mensagem do aluno foi áudio **ou** o aluno pediu prática oral. Caso contrário, texto.
5. A correção pedagógica (RF02), quando houver, sai **sempre em texto** e **antes** da resposta principal.
6. Toda resposta enviada é persistida com `remetente='agente'` e o `tipo_conteudo` correspondente, incluindo a transcrição do áudio gerado (necessária para RF03).
7. Idioma da conversa = `idioma_alvo` do aluno. O tutor não muda de idioma a menos que o aluno peça tradução (RF03).

## Fluxo

Ver `docs/ARCHITECTURE.md` §3.

## Interfaces / contratos

```python
class STTProvider(Protocol):
    async def transcribe(self, audio: bytes, mime: str, language: str) -> str: ...

class TTSProvider(Protocol):
    async def synthesize(self, text: str, language: str, voice_id: str | None) -> bytes: ...

class WhatsAppClient(Protocol):
    async def send_text(self, to: str, text: str) -> str: ...        # retorna message_id
    async def send_audio(self, to: str, audio: bytes, mime: str) -> str: ...
    async def download_media(self, media_id: str) -> tuple[bytes, str]: ...

@dataclass
class Resposta:
    tipo: Literal["texto", "audio", "correcao"]
    texto: str            # para áudio, é a transcrição (o que será sintetizado)
```

## Critérios de aceite

- [ ] Mensagem de texto do aluno gera resposta em texto no idioma alvo em < 8 s (p95).
- [ ] Mensagem de áudio do aluno é transcrita e gera resposta em áudio em < 15 s (p95).
- [ ] Ordem de envio: correção (texto) → resposta principal → confirmações.
- [ ] Todas as mensagens (entrada e saída) constam no histórico do dashboard.
- [ ] Webhook rejeita requisições com assinatura inválida (HTTP 403).

## Casos de teste

| ID | Cenário | Esperado | Arquivo |
|---|---|---|---|
| T01.1 | POST no webhook com assinatura inválida | 403 | `test_whatsapp_webhook.py` |
| T01.2 | Texto simples, sem erro | 1 resposta `texto` | `test_agents_graph.py` |
| T01.3 | Áudio válido | STT chamado; resposta `audio` | `test_agents_graph.py` |
| T01.4 | Áudio com STT retornando vazio | resposta pedindo repetição; grafo não executa | `test_whatsapp_webhook.py` |
| T01.5 | `formatar_saida` com correção + resposta em áudio | `[correcao, audio]` nesta ordem | `test_output_node.py` |

## Fora de escopo

Imagens, documentos, figurinhas, mensagens de grupo, reações.
