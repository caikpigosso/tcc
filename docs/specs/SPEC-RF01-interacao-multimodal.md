# SPEC-RF01 — Interação multimodal no WhatsApp

**Requisito:** O agente deve ser capaz de receber, interpretar e enviar mensagens tanto em texto quanto em áudio por meio do WhatsApp.
**Status:** Aprovado
**Módulos:** `whatsapp/webhook.py`, `whatsapp/client.py`, `voice/stt.py`, `voice/tts.py`, `agents/nodes/responder.py`, `agents/nodes/output.py`

## Objetivo

Permitir que o aluno converse com o tutor no WhatsApp usando texto ou áudio, e que o tutor responda no formato mais adequado ao contexto, mantendo o histórico da sessão.

## Regras de negócio

1. A mensagem aceita para conversa é persistida em `mensagens` com `remetente='aluno'` e `tipo_conteudo` em `{'texto','audio'}` antes de invocar o grafo. No caso de áudio, download e transcrição acontecem primeiro; entradas cuja transcrição falhou não chegam ao runner.
2. Áudio recebido é transcrito (STT) com detecção automática de idioma (`language=""`): o aluno pode falar no idioma materno, no alvo ou alternar entre eles. STT transcreve, não traduz. A transcrição é armazenada em `conteudo_texto` e o caminho da mídia em `url_audio`.
3. Se a transcrição falhar ou vier vazia, o tutor responde em texto pedindo para repetir — não invoca o grafo.
4. O tutor responde em **áudio** quando: a mensagem do aluno foi áudio, **ou** a preferência de áudio está ligada no perfil, **ou** o aluno pediu por escrito para ouvir a resposta ("manda em áudio", "como fica isso em áudio?", "como se pronuncia..."). Caso contrário, texto. O pedido escrito é reconhecido por heurística determinística em `agents/audio_request.py` (menção, negação e condição não contam), vale **só para o turno** e não altera a preferência salva. O prompt do tutor nunca afirma que não consegue enviar áudio.
5. A correção pedagógica (RF02), quando houver, sai **sempre em texto** e **antes** da resposta principal.
6. Respostas do grafo só são persistidas como mensagens do agente após confirmação individual do transporte, com ID WhatsApp não vazio e `tipo_conteudo` efetivamente enviado. Se o TTS falha e a alternativa escrita é enviada, o registro é `texto`, não `audio`. A transcrição do áudio confirmado fica em `conteudo_texto` para RF03. Falhas posteriores não apagam respostas anteriores já confirmadas. Aceitação pelo transporte não comprova entrega ou reprodução no aparelho.
7. O `idioma_materno` é a base de acolhimento, orientação e explicação. O `idioma_alvo` é ensinado progressivamente dentro do assunto trazido pelo aluno, com exemplos e significado quando forem úteis. Perguntas de continuação e exercícios são opcionais, não uma obrigação a cada turno. Pedir ajuda no idioma materno ou misturar idiomas não é, por si só, erro.
8. Sem experiência conhecida, o tutor começa simples e pergunta sobre ela. Ajusta a dificuldade às respostas disponíveis no histórico, verifica a tentativa antes de avançar e retoma explicações quando o aluno não entende. Pedidos explícitos de imersão são respeitados; ajuda no idioma materno continua disponível.
9. O prompt do tutor recebe a correção do turno e continua respondendo ao conteúdo do aluno, sem repetir o bloco, a frase corrigida ou sua explicação. Responde à pergunta antes de oferecer prática; não transforma a própria pergunta do aluno em uma tarefa para ele responder. Não acrescenta correções ou sugestões de estilo por conta própria na resposta principal; reformulações e explicações explícitas continuam disponíveis quando o aluno as pede. Introduz no máximo uma construção nova quando útil, normalmente em 2–4 frases. Um esclarecimento em português deve ser reconhecido, sem insistência no exercício anterior nem repetição da justificativa gramatical.
10. A síntese do diálogo também usa detecção automática (`idioma=""` em `enviar_respostas`), tanto em sessões reativas como proativas. Chamadas que informam um idioma explícito continuam sendo aceitas. A pronúncia de textos mistos depende do modelo/voz do provedor e exige avaliação auditiva real.

### Extensão bilíngue configurável — implementada

11. O mesmo agente alterna entre `idioma_materno` e `idioma_alvo`, conforme sua política configurada (`materno`, `alvo` ou `bilingue`). Cada idioma resolve um perfil salvo com provedor, modelo e voz, configurado no RF06. A escolha explícita prevalece sobre a ordem atual de provedores. Ver [ADR-008](../adr/ADR-008-voz-bilingue-configuravel.md).
12. A resposta bilíngue é composta por segmentos ordenados com texto limpo, agente de origem e papel do idioma. Cada segmento usa seu perfil e vira uma mensagem separada, então a contagem de blocos é a contagem de bolhas que o aluno recebe: o prompt pede de 1 a 3 blocos coerentes e proíbe partir um mesmo raciocínio entre eles. Blocos **seguidos no mesmo idioma** são fundidos antes da síntese — usariam a mesma voz, e separá-los só pica a fala em notas de voz que o aluno toca uma a uma; a fusão para quando o texto unido passa do limite por segmento, porque um áudio longo demais é pior que dois. Trocas de idioma continuam em mensagens distintas, que é onde a voz realmente muda. O idioma é explícito no plano; o adaptador só transmite os campos aceitos pelo modelo. Isso substitui a síntese de texto misto com detecção automática da regra 10 apenas quando o novo modo estiver configurado.
13. A correção textual continua antes da resposta principal. Explicações usam o materno e exemplos/prática usam o alvo no tutor bilíngue. Não há obrigação de duplicar cada frase nos dois idiomas. STT continua aceitando alternância, e sua transcrição não comprova erro de pronúncia.
14. Tom, ritmo e risadas dependem das capacidades do modelo escolhido. Os controles permanecem desativados até avaliação auditiva; o envelope rejeita marcações expressivas. Não trocar de modelo/voz para obter um efeito. Correções não recebem risadas.
15. Falha de síntese gera texto apenas para o segmento afetado, sem troca silenciosa de provedor. Persistir cada envio confirmado com tipo efetivo e preservar a ordem, sem reenviar segmentos anteriores. Webhook e scheduler usam a mesma configuração.
16. O encerramento da aplicação espera os turnos em andamento antes de derrubar o canal. Um turno responde em várias mensagens e cada uma só é gravada após a confirmação do transporte (regra 6): cortar no meio entrega ao aluno um pedaço da conversa — a correção sem a resposta do tutor — e não deixa registro do resto. No canal por QR o turno roda dentro do handler de evento da biblioteca, fora do ciclo de vida da requisição, então não há o que aguardar sem uma contagem explícita dos turnos em voo. A espera tem limite (30s): um turno travado em um provedor não impede o encerramento, e o que sobrar é registrado em log. No modo `meta` o turno roda dentro da requisição HTTP, já drenada pelo servidor.
17. Com o tutor em `bilingue` e sem pedido explícito de idioma, a mistura acompanha o que o aluno **acabou de produzir**: havendo tentativa dele no idioma alvo, a resposta sai predominantemente no alvo, e o materno fica para o que ele não entenderia de outro jeito. É orientação, não trava — a regra 7 continua valendo, e o materno segue disponível para explicar e acolher. A tentativa é reconhecida por detecção local (Lingua) **por trecho**, não sobre a mensagem inteira: falas de aula são mistas, e a confiança global afoga a tentativa no meio do materno — em "Beleza, então vamos lá. What's your favorite character?" o inteiro dá 0,22 de confiança em inglês, enquanto o trecho isolado é reconhecido sem dúvida. Vale a partir de três palavras no alvo, para um estrangeirismo solto ("muito nice") não passar por prática. Sem essa regra, um aluno que pergunta inteiramente no idioma alvo recebe a resposta quase toda no materno: ele arrisca e não ouve de volta o idioma que veio praticar.

## Fluxo

Ver `docs/ARCHITECTURE.md` §3.

## Interfaces / contratos

`voice/preferences.py` define os perfis persistidos e as políticas; `agents/segments.py` valida o envelope `{segmentos: [{idioma: "materno" | "alvo", texto: "..."}]}`. Limites: 1–6 segmentos, 2000 caracteres por segmento, 6000 no total. O prompt pede no máximo 3; a validação continua aceitando até 6 de propósito, para um bloco a mais não derrubar a resposta inteira na alternativa segura. Envelope inválido vira resposta segura em texto, não JSON no histórico. A validação garante estrutura e papéis permitidos, não classifica o idioma semântico do texto gerado.

Quando existe entrada do aluno, o tutor recebe a última mensagem `user` em JSON com `mensagem_aluno` e `correcao_preparada`. O segundo campo contém o feedback separado ou `null`, indicando que não há correção preparada naquele turno; isso não é uma garantia de correção gramatical. O início proativo sem entrada continua usando o marcador de início de sessão.

```python
class STTProvider(Protocol):
    async def transcribe(self, audio: bytes, mime: str, *, language: str, api_key: str) -> str: ...

class TTSProvider(Protocol):
    async def synthesize(self, text: str, *, language: str, api_key: str,
                         voice_id: str | None = None) -> tuple[bytes, str]: ...

class WhatsAppClient(Protocol):
    async def send_text(self, to: str, text: str) -> str: ...        # retorna message_id
    async def send_audio(self, to: str, audio: bytes, mime: str) -> str: ...
    async def download_media(self, media_id: str) -> tuple[bytes, str]: ...

@dataclass
class Resposta:
    tipo: Literal["texto", "audio", "correcao"]
    texto: str            # para áudio, é a transcrição (o que será sintetizado)
    mensagem_id: str | None = None  # preenchido pelo runner para confirmar esta resposta
    sessao_id: str | None = None
    idioma: str | None = None
    agente_origem: AgenteVoz | None = None
    perfil_voz: PerfilVoz | None = None
    voz_configurada: bool = False  # impede voltar ao seletor legado quando falta perfil
```

## Critérios de aceite

- [ ] Mensagem de texto do aluno gera resposta em texto, com apoio no idioma materno e prática no alvo, em < 8 s (p95).
- [ ] Mensagem de áudio do aluno é transcrita e gera resposta em áudio em < 15 s (p95).
- [ ] Ordem de envio: correção (texto) → resposta principal → confirmações.
- [ ] Todas as mensagens (entrada e saída) constam no histórico do dashboard.
- [ ] Webhook rejeita requisições com assinatura inválida (HTTP 403).
- [ ] Mesmo tutor alterna materno → alvo → materno usando exatamente os perfis configurados, sem perder contexto.
- [ ] Alterar a política linguística de um agente altera os idiomas permitidos, sem mudar a política de outro agente.
- [ ] Tag expressiva não aparece no texto pedagógico, no histórico nem no fallback escrito.
- [ ] Falha em um segmento gera texto para esse segmento, sem trocar de provedor nem duplicar os já enviados.
- [ ] Sessão reativa e sessão proativa usam os mesmos perfis e políticas persistidos.

## Casos de teste

| ID | Cenário | Esperado | Arquivo |
|---|---|---|---|
| T01.1 | POST no webhook com assinatura inválida | 403 | `test_whatsapp_webhook.py` |
| T01.2 | Texto simples, sem erro | 1 resposta `texto` | `test_agents_graph.py` |
| T01.3 | Áudio válido | STT chamado; resposta `audio` | `test_agents_graph.py` |
| T01.4 | Áudio com STT retornando vazio | resposta pedindo repetição; grafo não executa | `test_whatsapp_webhook.py` |
| T01.5 | `formatar_saida` com correção + resposta em áudio | `[correcao, audio]` nesta ordem | `test_output_node.py` |
| T01.6 | Entrada e saída de diálogo bilíngue, reativa/proativa | STT/TTS sem idioma imposto; idioma explícito preservado em chamadas diretas | `test_voice_bilingue.py` |
| T01.7 | Correção no turno atual | fala e correção chegam como campos JSON na última mensagem user; sem assistant prefill | `test_pedagogia_regressoes.py` |
| T01.8 | Correção histórica descartada | tutor recebe a fala atual e `correcao_preparada: null`; sai somente a resposta principal | `test_correcao_turno_atual.py` |
| T01.9 | Fish retorna HTTP 402, ou não há chave TTS | texto confirmado e persistido como texto; RF03 sem áudio fantasma | `test_entrega_confirmada.py` |
| T01.10 | Síntese e envio de áudio confirmados | áudio persistido com ID do transporte | `test_entrega_confirmada.py` |
| T01.11 | Falha de envio, ID vazio ou falha após primeira resposta | item não confirmado ausente; primeira entrega permanece gravada | `test_entrega_confirmada.py` |
| T01.29 | Encerramento com turno em andamento | espera o turno terminar antes de cancelar o canal | `test_scheduler_canal.py`, `test_encerramento_turno.py` |
| T01.30 | Encerramento com turno travado | a espera estoura e a aplicação encerra, com aviso em log | `test_scheduler_canal.py`, `test_encerramento_turno.py` |
| T01.31 | Mensagem mista com tentativa no alvo, ou só materno | direcionamento para o alvo apenas no primeiro caso | `test_resposta_segmentada.py` |
| T01.32 | Política de um idioma só, ou sessão proativa | envelope sem direcionamento de idioma | `test_resposta_segmentada.py` |
| T01.33 | Blocos seguidos no mesmo idioma | fundidos em uma mensagem; troca de idioma permanece separada | `test_resposta_segmentada.py` |
| T01.34 | Fusão que estouraria o limite por segmento | blocos preservados separados | `test_resposta_segmentada.py` |
| T01.35 | Texto pedindo áudio ("como ficaria isso em áudio?"), sem preferência | resposta `audio`; prompt com o bloco do pedido | `test_pedido_audio.py` |
| T01.36 | Texto comum, ou menção/negação de áudio | resposta `texto`; nenhum bloco de pedido | `test_pedido_audio.py` |
| T01.37 | Sessão proativa | só a preferência decide o formato | `test_pedido_audio.py` |

### Casos do modo bilíngue

Os antigos cenários T01.12–T01.20 pertenciam à proposta substituída do ADR-007. Os testes abaixo usam provedores simulados e comprovam contratos/roteamento, não qualidade acústica.

| ID | Cenário | Esperado | Arquivo |
|---|---|---|---|
| T01.21 | Mesmo tutor, materno → alvo → materno, Fish/ElevenLabs | Três segmentos na ordem, com idioma, modelo e voz correspondentes | `test_runtime_bilingue.py`, `test_voz_fluxo_completo.py` |
| T01.22 | Mesmo provedor com vozes/modelos distintos | Preferências por idioma respeitadas sem usar defaults no lugar delas | `test_runtime_perfis.py` |
| T01.23 | Agente configurado como materno, alvo ou bilíngue | Segmentos validados contra a política; sem papel fora do par do aluno | `test_runtime_bilingue.py` |
| T01.24 | Configuração em turnos reativo e proativo | Mesmos perfis carregados em ambos; plano congelado no turno | `test_voz_fluxo_completo.py`, `test_runtime_perfis.py` |
| T01.25 | Falha TTS no segmento intermediário | Áudio → texto → áudio; tipos efetivos confirmados, sem duplicação | `test_voz_fluxo_completo.py` |
| T01.26 | Marcações no envelope ou correção antes dos áudios | Saída inválida rejeitada; correção permanece textual | `test_runtime_bilingue.py` |
| T01.27 | Aluno sem perfis novos | Fluxo legado preservado; nenhuma preferência inventada | `test_voice_bilingue.py`, `test_configuracao_voz_api.py` |
| T01.28 | Voz indisponível após salvar ou chave removida | Fallback escrito, sem uso silencioso do outro provedor | `test_voz_fluxo_completo.py`, `test_runtime_perfis.py` |

## Avaliação pedagógica manual

Para liberar o novo modo, configurar no painel os dois perfis, reabrir a tela e conferir a persistência; depois ouvir uma resposta real com alternância materno → alvo → materno. Repetir em sessão proativa, com provedores iguais e distintos, verificando voz, inteligibilidade, ordem e histórico. Uma falha de síntese deve produzir texto somente no trecho afetado. Validar tons/risadas separadamente por modelo, quando habilitados; testes de payload não comprovam o resultado acústico.

Com um provedor real, verificar: (a) iniciante pt-BR aprendendo inglês pede ajuda; (b) aluno erra uma construção; (c) aluno acerta e recebe uma pequena progressão; (d) pedido de imersão; (e) falante de inglês aprendendo espanhol; (f) áudio com alternância entre idiomas. Observar explicação compreensível, exemplo correto e tentativa proporcional à dificuldade. Testes com respostas roteirizadas comprovam contratos e roteamento, não a qualidade linguística do modelo nem as metas de latência.

Regressões conversacionais: após corrigir uma frase, o aluno explica seu sentido no idioma materno e recebe reconhecimento, não uma segunda correção; uma pergunta sobre o assunto recebe resposta efetiva após a correção; uma pergunta elíptica compreensível, como "Asta, and your favorite character?", não exige completar a estrutura gramatical. Verificar também que o tutor não inventa fatos quando desconhece a resposta. Esses critérios dependem da saída real do modelo, não de testes que fixem a redação do prompt.

Validação de 10/09/2026 com `deepseek-flash`, em grafo isolado e sem envio ao WhatsApp: a pergunta recebeu resposta sobre o assunto e a elipse foi aceita sem correção. A guarda impediu blocos de correção originados apenas do histórico, mas o tutor ainda acrescentou explicações gramaticais antigas ao responder a um esclarecimento materno. Esse último critério permanece pendente: o envelope e o prompt orientam o modelo, mas não há validação semântica da resposta principal que assegure ausência de repetição. Alterações de modelo ou prompt exigem nova avaliação.

## Fora de escopo

Imagens, documentos, figurinhas, mensagens de grupo, reações. Diagnóstico CEFR, currículo persistente e progressão entre sessões seguem fora de escopo; a adaptação usa o histórico recente da sessão. Nível CEFR, IPA e timestamps não são pré-requisitos do modo bilíngue configurável. Estudar dois idiomas-alvo simultâneos e concatenar áudios de provedores diferentes também ficam fora desta entrega.

Capacidades expressivas dos provedores, diagnóstico de crédito, limitações de confirmação e critérios de avaliação auditiva: [Voz](../VOZ.md). Decisão vigente para configuração e roteamento: [ADR-008](../adr/ADR-008-voz-bilingue-configuravel.md). O modo está implementado; direção expressiva permanece desativada. Pedidos escritos valem para um turno; alternar o formato de forma permanente por mensagem permanece fora de escopo (é feito na preferência do perfil).
