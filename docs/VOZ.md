# Voz: envio, diagnóstico e expressividade

## Modo bilíngue configurável

O mesmo agente alterna entre o idioma nativo e o idioma em aprendizado, com **provedor, modelo e voz independentes para cada idioma**. Ambos os perfis podem usar Fish Audio, ElevenLabs ou um provedor diferente em cada idioma. A chave continua sendo cadastrada uma vez por provedor, protegida por criptografia.

O painel tem a seção **Voz e idiomas** (`/voz`), com os dois perfis e a política linguística de tutor, apoio e correção: materno, alvo ou bilíngue. No modo bilíngue, o tutor é orientado a explicar no materno e introduzir prática no alvo sem trocar de agente nem traduzir toda frase automaticamente. A política limita os papéis de idioma aceitos; a validação estrutural não comprova o idioma semântico ou a qualidade pedagógica de cada texto gerado.

Pedidos explícitos como “fale comigo em inglês” restringem a fala do tutor bilíngue
ao idioma escolhido, sem alterar o perfil salvo nem o idioma dos agentes de apoio
e correção. A decisão usa a mensagem atual e os pedidos do aluno no histórico
disponível da sessão (20 registros); não é uma preferência persistida nem recuperada
da memória de outros dias. Pedidos reconhecidos em português/inglês podem escolher
um dos idiomas do par configurado. O pedido mais recente substitui o anterior;
pedir uma explicação pontual explicitamente no materno libera os dois idiomas naquele turno. Políticas
monolíngues do painel continuam prevalecendo.

“Vamos traduzindo se eu tiver dificuldade” não pede tradução agora. Já “não entendi,
traduz” aciona RF03. Durante a prática, o tutor é orientado a continuar o assunto;
a avaliação gramatical pertence ao corretor e é enviada em texto antes dos áudios.

Uma resposta que alterna idiomas é dividida em segmentos ordenados, cada um sintetizado com seu perfil e enviado como áudio separado quando a saída solicitada é áudio. A escolha salva prevalece; falhas geram texto para o segmento afetado, sem troca silenciosa de voz ou provedor. Tons e risadas permanecem desativados até validação auditiva por modelo e voz.

O contrato completo está no [ADR-008](adr/ADR-008-voz-bilingue-configuravel.md), que substitui a seleção automática proposta no ADR-007. Configuração de painel/API: [RF06](specs/SPEC-RF06-dashboard-tokens.md). Critérios de geração e envio: [RF01](specs/SPEC-RF01-interacao-multimodal.md).

### Como configurar

1. Aplicar a migração `0006` (`make migrate`) e reiniciar o backend; publicar o build atualizado do frontend.
2. Em **Tokens de API**, cadastrar a chave de cada provedor escolhido.
3. Em **Voz e idiomas**, selecionar idioma nativo e idioma em aprendizado; preencher provedor, modelo e ID da voz nos dois perfis. Copiar o ID do painel do respectivo provedor, não o nome da voz.
4. Definir a política de tutor, apoio e correção; ativar o modo e salvar. O backend consulta metadados de voz/modelo, sem gerar áudio pago. Erro de validação não substitui as preferências anteriores.
5. Reabrir a tela para conferir os valores. Para receber voz, ativar também a preferência de áudio no perfil, enviar uma mensagem de áudio ou pedir por escrito ("manda em áudio") — o pedido escrito vale só para aquela resposta.

`GET/PUT /api/v1/voz` carregam/salvam a configuração autenticada; `GET /api/v1/voz/catalogo` informa modelos e idiomas permitidos. O catálogo atual oferece Fish `s2-pro`/`s2.1-pro`/`s2.1-pro-free` e ElevenLabs `eleven_multilingual_v2`/`eleven_flash_v2_5`/`eleven_v3`. Os idiomas disponíveis são `pt-BR`, `en`, `es`, `fr`, `de`, `it`, `ja`, `ko` e `zh`.

**S2.1 Pro Free:** selecione Fish Audio → S2.1 Pro Free no perfil desejado. Segundo a [documentação da Fish Audio](https://docs.fish.audio/developer-guide/models-pricing/models-overview), usa o mesmo modelo e cobertura linguística do S2.1 Pro, gratuitamente para desenvolvimento e testes sob limites de uso justo, sem garantias de tempo até o primeiro áudio (TTFA) ou acordo de processamento de dados (DPA). Continua exigindo chave e voz acessíveis. O sistema envia exatamente `s2.1-pro-free` e não troca para um modelo pago em caso de falha. A inclusão não altera perfis já salvos e não exige nova migração.

As preferências são congeladas ao iniciar cada turno, inclusive no scheduler; edições valem no turno seguinte. Sem configuração ativa, o fluxo legado continua. Configuração corrompida, chave ausente ou idioma alterado sem revalidar não autorizam escolha automática de outra voz. A prontidão exibida reflete configuração e chave cadastrada, não uma consulta contínua ao provedor nem comprovação de crédito ou pronúncia.

## Áudio solicitado não significa áudio enviado

O grafo produz uma intenção de saída (`Resposta.tipo`). A confirmação do transporte é que determina o conteúdo registrado no histórico: áudio sintetizado e aceito pelo cliente de WhatsApp é `audio`; quando o TTS falha e o envio alternativo funciona, é `texto`. Uma resposta sem confirmação não deve aparecer como enviada.

A confirmação exige um ID não vazio do transporte. Isso significa **aceitação do envio**, não comprovação de entrega, reprodução ou leitura no aparelho. Cada resposta é confirmada individualmente, preservando uma correção já enviada mesmo quando a resposta seguinte falha. Não há garantia transacional entre o WhatsApp e o banco: se o envio funcionar e a gravação falhar, é necessária reconciliação operacional; não há outbox/reenvio automático implementado.

Registros antigos de áudio sem ID de envio são inconclusivos. Não devem alimentar o contexto do tutor nem a transcrição sob demanda (RF03), e não são automaticamente convertidos em texto ou apagados. A ausência de `url_audio`, isoladamente, não prova falha: a aplicação guarda a transcrição, mas não arquiva o binário de saída.

## Quando só chega texto

No modo bilíngue, o tutor exige um envelope JSON. As respostas antigas com idioma
registrado e permitido para a resposta atual são enviadas ao modelo no mesmo envelope,
não como exemplos de texto livre. Falas antigas em outro idioma e registros sem
metadados suficientes permanecem como contexto explicitamente
identificado. Em teste real com DeepSeek, o histórico livre reproduziu respostas só
com espaços (`finish_reason=stop`); serializar as falas antigas em JSON permitiu
respostas válidas sem apagar a conversa. Isso não elimina todas as falhas possíveis
do provedor. A transformação afeta somente a requisição; o histórico salvo é preservado.

Antes de investigar TTS, confira se o LLM gerou uma resposta. Um HTTP 200 da
DeepSeek seguido de `resposta sem conteúdo de texto` interrompe a geração
antes da Fish Audio/ElevenLabs. A [documentação da DeepSeek](https://api-docs.deepseek.com/guides/json_mode/)
reconhece conteúdo ocasionalmente vazio no modo JSON. Nesse caso, o adaptador
faz no máximo uma recuperação ao **mesmo modelo**, com o mesmo limite de
tokens, temperatura e contexto. Essa chamada omite `response_format` e reforça
a instrução de devolver JSON; só um objeto JSON sintaticamente válido segue
para os validadores dos agentes. Isso evita repetir a mesma requisição que
retornou vazia, sem tratar texto livre ou JSON truncado como uma avaliação.
Não repete erros HTTP de chave, saldo, quota ou servidor. A chamada adicional
pode consumir cota e não garante recuperação da API externa. Se continuar
sem JSON utilizável, segue o fallback de provedores configurados.
Se a geração da fala principal esgotar as opções, o tutor devolve um aviso
seguro em texto, sem tentar TTS e sem perder uma correção já preparada.

Essa proteção também existe no runner para falhas de LLM nas demais etapas,
como `detectar_erro`, antes de o tutor responder. Nesse caso, o turno termina
com um aviso escrito no idioma configurado para o agente de apoio, sem
inventar correção, confirmar agendamento ou encerrar a sessão. A mensagem
recebida e sua transcrição são preservadas; o aviso só entra no histórico
de saída após confirmação do transporte. O mesmo ID recebido não gera outro
turno. Erros internos que não sejam `LLMError` continuam sendo reportados.
Isso evita silêncio e rollback por indisponibilidade do LLM; não corrige a
indisponibilidade do provedor nem comprova entrega no aparelho. Se o traceback
termina em `detectar_erro`, ele não demonstra uma falha de codec ou de TTS.

1. Conferir se o formato solicitado foi áudio: entrada de áudio, preferência de áudio salva no perfil ou pedido escrito reconhecido no turno (`agents/audio_request.py`; menção, negação e condição não contam). O pedido escrito não muda a preferência salva.
2. Conferir se há chave válida do provedor salvo para o idioma, não apenas de LLM. Somente no modo legado a seleção prioriza ElevenLabs e depois Fish Audio; nenhum modo tenta automaticamente outro TTS após falha de síntese.
3. Verificar o erro do provedor sem registrar tokens nem conteúdo de conversas. Uma chave válida não garante saldo, quota ou acesso ao modelo.
4. Se a síntese funcionar, investigar o upload/envio pelo canal ativo (Meta ou QR) e o ID retornado. Não usar o tipo planejado como prova de envio.

No canal QR, `ffprobe: command not found` após HTTP 200 do TTS indica uma
dependência local ausente, não uma falha da Fish Audio ou ElevenLabs. Instale
`ffmpeg` (inclui `ffprobe`) e mantenha ambos no `PATH` do backend; veja
[o preparo do canal QR](OPERACAO.md). Os adaptadores TTS recebem
OGG/Opus sem conversão local, mas o Neonize usa `ffprobe` para ler a duração
antes de montar a mensagem. Isso não afeta o envio pelo canal Meta.

### Áudio no histórico, mas ausente no WhatsApp

O ID registrado comprova aceitação pelo transporte, não entrega ao aparelho.
No canal QR, a mensagem de voz deve preservar o MIME do provedor, incluindo
`audio/ogg; codecs=opus`. O Neonize detecta apenas `audio/ogg`; por isso o
adaptador monta a mensagem, aplica o MIME completo e só então a envia.
Há [relato no WhatsMeow](https://github.com/tulir/whatsmeow/discussions/213)
de áudio OGG não aparecer no cliente móvel quando o codec é omitido.

O teste local verifica o protobuf preparado, não a entrega no celular. Após
alterar o envio, teste uma nova mensagem; as anteriores não são reenviadas
automaticamente. Se persistir, correlacione o ID com os recibos do WhatsApp:
o sistema ainda não persiste recibos de entrega ou leitura.

Na validação de 10/09/2026, uma síntese real com Fish Audio `s2-pro` retornou **HTTP 402, crédito de API insuficiente**. O saldo de API é separado do saldo da plataforma, conforme a resposta do serviço. A geração precisa de saldo/acesso apropriado; corrigir o histórico não repõe crédito. Esse resultado comprova a condição da execução de diagnóstico, não a causa de cada mensagem histórica. Gerencie crédito no [painel de desenvolvedores Fish Audio](https://fish.audio/app/developers).

## Capacidades por provedor

| Integração | Capacidade do modelo | O que o sistema usa hoje |
|---|---|---|
| Fish Audio `s2-pro` / `s2.1-pro` / `s2.1-pro-free` | Cues e direção emocional específicos do modelo. | Modelo e referência de voz escolhidos; detecção automática de idioma. Sem cues ou controles de prosódia. |
| ElevenLabs `eleven_multilingual_v2` | Emoção influenciada pelo texto, pontuação e ajustes de voz. | Modelo e voz escolhidos; não envia `language_code`, não suportado neste modelo. Sem `voice_settings`. |
| ElevenLabs `eleven_flash_v2_5` / `eleven_v3` | Flash prioriza latência; v3 oferece audio tags como `[laughs]`. | Modelo e voz escolhidos, idioma base explícito. Tags e controles expressivos desativados. |

Fish S2 usa colchetes; Fish S1 usa parênteses. Não tratar tags como sintaxe universal. A [documentação dos modelos Fish](https://docs.fish.audio/developer-guide/models-pricing/models-overview) descreve os cues; o [contrato TTS](https://docs.fish.audio/api-reference/endpoint/openapi-v1/text-to-speech) também expõe velocidade/volume (`prosody`) e expressividade (`temperature`). Os [guias ElevenLabs](https://elevenlabs.io/docs/overview/capabilities/text-to-speech/best-practices) distinguem as capacidades do v3, inclusive limitações de pausas e influência da voz escolhida.

Os defaults de saída são Opus: `opus_48000_64` na ElevenLabs e `opus` na Fish, com MIME `audio/ogg; codecs=opus`. Modelo e voz são configuráveis por idioma; o formato permanece definido no adaptador. Contratos de metadados: [Fish Audio](https://docs.fish.audio/api-reference/endpoint/model/get-model), [vozes ElevenLabs](https://elevenlabs.io/docs/api-reference/voices/get) e [modelos ElevenLabs](https://elevenlabs.io/docs/api-reference/models/list).

## Antes de habilitar efeitos no tutor

A direção expressiva ainda não está implementada. Ela deve ficar separada do texto pedagógico: o texto limpo continua no histórico, na transcrição e no fallback escrito; somente o payload de síntese recebe a sintaxe compatível com o provedor/modelo. Evitar risadas ao corrigir erros do aluno e usar entonação com moderação, sem prejudicar a pronúncia dos exemplos.

Avaliar auditivamente por modelo/voz: explicação no idioma materno, exemplo no idioma alvo, alternância entre ambos, pergunta com entonação, pausa, risada contextual e fallback sem tags visíveis. Testes de payload não comprovam a execução acústica dos efeitos. A avaliação real de qualidade ficou bloqueada pelo erro de crédito; modelos, preferências e saldo não foram alterados automaticamente.

## Verificação da implementação

Em 10/09/2026, a suíte passou com 638 testes backend (1 teste PostgreSQL opcional ignorado), cobertura de 89,82% e 11 testes frontend; build, Ruff e mypy passaram. A migração foi exercitada separadamente em PostgreSQL 16 descartável, incluindo upgrade/downgrade e preservação de idiomas e chaves legadas.

O teste integrado `test_voz_fluxo_completo.py` percorre API → grafo real → adaptadores HTTP → transporte simulado → banco nos modos reativo e proativo. Com HTTP 402 no segmento intermediário, confirma áudio → texto → áudio sem troca de provedor. O painel foi operado em navegador com API e banco isolados: salvamento/recarga, política por agente, erro sem sobrescrita, revalidação, desativação, navegação e foco por teclado; capturas em 375, 768 e 1280 px passaram por duas revisões visuais.

Esses resultados não representam deploy, envio real ao WhatsApp ou avaliação acústica. Os testes usam metadados e síntese simulados, sem cobrança. Permanecem os avisos anteriores das fixtures JWT e de fast-refresh em `useAuth.tsx`.
