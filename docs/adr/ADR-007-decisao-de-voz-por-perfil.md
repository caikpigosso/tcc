# ADR-007 — Decisão de voz por perfil de capacidades

**Status:** Substituído por [ADR-008](ADR-008-voz-bilingue-configuravel.md)
**Data:** 2026-09-10

Registro histórico da decisão anterior. O modo vigente planejado prioriza perfis escolhidos pelo aluno para cada idioma, com alternância no mesmo agente. As propostas abaixo não representam funcionalidades já implementadas.

## Contexto

O tutor já fala (RF01), mas fala sempre do mesmo jeito. Duas limitações se somam hoje:

1. **A escolha do provedor não é uma decisão.** `selecionar_tts` devolve o primeiro provedor com chave cadastrada, numa ordem fixa (`elevenlabs`, `fishaudio`). Se o aluno cadastrou as duas chaves, a Fish Audio nunca é usada — mesmo quando seria a melhor opção para aquele áudio.
2. **A síntese recebe só o texto.** `enviar_respostas` chama `synthesize(texto, language, api_key)`. Nenhum controle de ritmo, entonação ou pronúncia chega ao provedor, embora as duas APIs ofereçam esses controles.

O custo pedagógico é concreto: um aluno A1 ouve no mesmo ritmo que um C2, e a correção de pronúncia (RF02, categoria `pronuncia`) é explicada em texto sem que o tutor consiga pronunciar a palavra corretamente em áudio.

`docs/VOZ.md` já levanta as capacidades expressivas dos provedores e estabelece as condições para habilitá-las. Este ADR não as repete: decide **quem escolhe** entre elas, **com que critério** e **por onde o parâmetro trafega**.

O levantamento das duas APIs mostrou capacidades **assimétricas entre provedores** e, dentro da ElevenLabs, **mutuamente exclusivas entre modelos** — o que impede tratar "provedor" como unidade de decisão.

## Decisão

Adotar um **manifesto de capacidades por perfil `(provedor, modelo)`**, consultado por um **decisor puro** que produz um `PlanoDeVoz` por mensagem.

### Perfis e o que cada um sabe fazer

| Perfil | Velocidade | Emoção (tag) | Sintaxe da tag | IPA / fonemas | Timestamps |
|---|---|---|---|---|---|
| `elevenlabs/eleven_multilingual_v2` | ✅ 0,7–1,2 | ❌ | — | ❌ | ✅ |
| `elevenlabs/eleven_flash_v2` | ✅ 0,7–1,2 | ❌ | — | ⚠️ só inglês | ✅ |
| `elevenlabs/eleven_v3` | ❌ | ✅ | colchetes | ✅ multilíngue | ✅ |
| `fishaudio/s2.1-pro` | ✅ 0,5–2,0 | ✅ | colchetes | ❌ | ✅ |
| `fishaudio/s1` | ✅ 0,5–2,0 | ✅ | **parênteses** | ❌ | ✅ |

A coluna de sintaxe existe porque, como registra `docs/VOZ.md`, as famílias da Fish Audio divergem — S2 usa colchetes, S1 usa parênteses. Tag não é sintaxe universal, e o manifesto é o lugar onde essa diferença fica declarada em vez de espalhada em condicionais.

Fontes: faixa `voice_settings.speed` de 0,7 a 1,2 e sua indisponibilidade no `eleven_v3`, no guia de Voice Settings da ElevenLabs; exigência do `eleven_flash_v2`/`eleven_v3` para tags de fonema, e do `eleven_v3` para IPA fora do inglês, no guia de Pronunciation Dictionaries; `prosody.speed` (0,5–2,0) e tags de emoção da Fish Audio, no OpenAPI de `/v1/tts`.

### Contratos

```python
@dataclass(frozen=True)
class CapacidadesVoz:
    """O que um perfil sabe fazer. O decisor só consulta isto."""
    provedor: str
    modelo: str
    faixa_velocidade: tuple[float, float] | None   # None = não suporta
    tags_emocao: frozenset[str]                    # vazio = não suporta
    sintaxe_tag: Literal["colchetes", "parenteses"] | None
    ipa: bool
    idiomas_ipa: frozenset[str] | None             # None = qualquer idioma
    timestamps: bool

@dataclass(frozen=True)
class PlanoDeVoz:
    """A decisão já tomada, pronta para o adaptador traduzir."""
    velocidade: float = 1.0
    emocao: str | None = None          # nome puro da emoção, sem sintaxe
    ipa: tuple[TermoIPA, ...] = ()
    voice_id: str | None = None
```

`TTSProvider.synthesize` passa a receber `plano: PlanoDeVoz | None = None` e absorve nele o `voice_id`, hoje um parâmetro solto que nenhum chamador preenche. `Resposta` ganha `plano: PlanoDeVoz | None = None` — é por esse campo que a decisão do grafo chega ao transporte, no mesmo padrão de campos opcionais já usado por `mensagem_id` e `sessao_id`.

Cada adaptador **traduz** o plano para os campos da sua API (`voice_settings.speed` na ElevenLabs, `prosody.speed` na Fish Audio) e **ignora em silêncio** o que seu perfil não suporta. O decisor nunca conhece nome de campo de API; o adaptador nunca decide política pedagógica.

### O texto pedagógico não carrega direção expressiva

`PlanoDeVoz.emocao` guarda o **nome puro** da emoção (`curious`), nunca `[curious]` nem `(curious)`. A sintaxe é aplicada pelo adaptador, no momento de montar o payload, a partir do `sintaxe_tag` do perfil.

Isso cumpre a regra já estabelecida em `docs/VOZ.md`: o texto limpo é o que vai para o histórico, para a transcrição do RF03 e para o fallback escrito; somente o payload de síntese recebe a sintaxe do provedor. Uma tag que vazasse para `Resposta.texto` apareceria escrita na tela do aluno quando o TTS falhasse — exatamente o cenário de fallback que o RF01 exige que funcione.

### Regra de decisão

`decidir_voz(...) -> tuple[str, PlanoDeVoz] | None`, função pura, nesta ordem:

1. **Pronúncia manda no perfil.** Correção de categoria `pronuncia` exige `ipa` — hoje só a ElevenLabs, e no idioma alvo fora do inglês só o `eleven_v3`. Sem chave da ElevenLabs, devolve `None`: a correção sai em texto e **nenhum áudio é sintetizado**. Pronunciar aproximadamente a palavra que o aluno errou ensinaria o erro.
2. **O nível vira velocidade.** A1/A2 → 0,75; B1/B2 → 0,9; C1/C2 → 1,0; nível ausente → 1,0. O valor é limitado à faixa do perfil escolhido, então 0,75 vira 0,7 na ElevenLabs e permanece 0,75 na Fish Audio.
3. **Correção não recebe emoção.** Resposta de tipo `correcao`, ou áudio derivado de correção, sai com `emocao=None` — sem exceção. `docs/VOZ.md` é explícito em evitar risadas ao corrigir o aluno, e entonação expressiva sobre um exemplo de pronúncia prejudica justamente o que o exemplo deveria ensinar.
4. **A emoção é sugerida e validada.** Fora do caso acima, a tag só sobrevive se pertencer ao `tags_emocao` do perfil **já escolhido**. Tag inválida é descartada; o áudio sai sem ela.
5. **Empate resolve pela ordem de preferência** já existente em `PROVEDORES_VOZ`.

### O conflito velocidade × `eleven_v3`, e como é resolvido

Na ElevenLabs, controle de velocidade e modelo `eleven_v3` são excludentes — e o `eleven_v3` é justamente o exigido por emoção e por IPA multilíngue. Para o aluno que só cadastrou a ElevenLabs, o tutor não consegue, na mesma requisição, falar devagar **e** pronunciar com fonemas.

**A pronúncia correta ganha, e o perfil troca por mensagem.** Numa correção de pronúncia, o objetivo daquele áudio é ensinar como a palavra soa; entregá-la em ritmo lento porém errada não cumpre o requisito. O áudio de correção é curto e isolado — a conversa volta ao perfil lento na mensagem seguinte.

A Fish Audio não tem esse conflito: ritmo e emoção convivem no mesmo modelo. Disso decorre uma inversão útil — para o caso comum (conversa com entonação, aluno iniciante) a **Fish Audio é o perfil mais completo**, enquanto a **ElevenLabs é o especialista** convocado pela correção de pronúncia.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Manifesto por **provedor**, não por perfil | Impossível: dentro da ElevenLabs as capacidades mudam com o modelo, e duas delas se excluem. Um único manifesto por provedor teria que mentir sobre velocidade ou sobre IPA. |
| O adaptador se vira sozinho com uma "intenção de voz" | Resolve os parâmetros, mas não escolhe **entre** provedores — a ordem fixa continuaria decidindo. Era metade do problema. |
| Registry com pontuação por provedor | Elegante para N provedores; com dois, esconde uma regra simples atrás de uma heurística e dificulta justificar por que um áudio saiu como saiu. |
| O modelo de linguagem decide tudo (provedor e parâmetros) | Custa tokens em todo turno, varia entre execuções iguais e exige validação pesada da saída. Um tutor que fala em ritmo diferente a cada mensagem, sem o nível do aluno ter mudado, é um defeito. |
| Nível inferido da densidade de correções | Dispensa migration, mas oscila turno a turno e mede desempenho recente, não proficiência. |

O modelo de linguagem entra apenas onde errar é barato: **sugerir a tag de emoção**, sempre dentro de um vocabulário fechado e sempre validada contra o perfil escolhido. Se a sugestão vier inválida, é descartada e o áudio sai mesmo assim.

## Nível de proficiência

O sistema não registra proficiência hoje — nem em `AgentState`, nem em `usuarios`. A regra 2 acima depende disso, então a decisão inclui:

- coluna `usuarios.nivel` (`A1`…`C2`), **nullable**, sem backfill: aluno sem nível declarado ouve em velocidade neutra;
- campo no cadastro do dashboard;
- `nivel` em `AgentState`, propagado pelos **dois** pontos de entrada — o webhook (reativo) e o agendador do RF04 (proativo). Propagar só no primeiro faria a aula agendada falar em ritmo diferente da conversa.

Isto é **autodeclaração**, não diagnóstico. O SPEC-RF01 mantém "diagnóstico CEFR" fora de escopo, e essa fronteira continua de pé: o sistema passa a **registrar** um nível informado pelo aluno e a usá-lo como parâmetro de síntese; não passa a **inferir** proficiência nem a construir progressão entre sessões.

## Falhas e fallback

O comportamento atual — TTS falhou, manda texto, a conversa continua — é preservado. Muda o que `docs/VOZ.md` registra hoje como "não tenta automaticamente o outro TTS após uma falha de síntese": passa a existir fallback **entre perfis**, e ele é condicional:

- plano sem capacidade exclusiva → falhou um provedor, tenta o outro;
- plano com capacidade exclusiva (IPA) → não tenta o outro, cai direto para texto. Trocar de provedor aqui entregaria exatamente o áudio que a regra 1 recusou.

Isso tem valor operacional comprovado: a validação de 10/09/2026 registrada em `docs/VOZ.md` obteve **HTTP 402 (crédito de API insuficiente)** numa síntese real com Fish Audio. Falha de crédito num provedor é precisamente o caso em que tentar o outro entrega o áudio em vez de silêncio.

Não há fallback silencioso de modelo: se o `eleven_v3` falhar, o sistema não repete a chamada em `eleven_multilingual_v2` fingindo sucesso — o aluno receberia a correção de pronúncia sem a pronúncia.

## Faseamento

| Fase | Entrega | Por que separada |
|---|---|---|
| 1 | `CapacidadesVoz`, `PlanoDeVoz`, `decidir_voz`, `Resposta.plano`, nível CEFR (migration + dashboard), **velocidade** | Vale sozinha e não troca modelo nenhum |
| 2 | **Emoção + IPA** | Ambas exigem `eleven_v3`; ativá-las na ElevenLabs **desliga** a velocidade lá. Não é acréscimo à fase 1, é troca de perfil |
| 3 | **Timestamps** (RF03) | Única que muda o retorno de `synthesize` de binário para JSON + base64 + alinhamento |

## Consequências

**Positivas.** A política pedagógica fica em uma função pura, testável sem rede e sem modelo de linguagem — e legível como texto de defesa. Acrescentar um terceiro provedor passa a ser declarar um perfil, não editar a regra. O `voice_id`, hoje aceito e nunca preenchido, ganha caminho de uso.

**Negativas.** `base.py`, descrito como contrato congelado, muda em dois pontos (`synthesize` e o novo `PlanoDeVoz`). O número de combinações testáveis cresce: perfil × nível × correção × chaves disponíveis. E a fase 2 obriga a validar que o `eleven_v3` aceita `opus_48000_64` — o default de saída atual — sem o que a mensagem deixa de ser voz no WhatsApp e vira anexo de áudio comum.

**Pendente antes da fase 2.** O vocabulário exato de tags aceitas por `eleven_v3` e por `s2.1-pro` precisa ser fixado a partir da documentação vigente na implementação; os manifestos nascem com o subconjunto que ambos comprovadamente aceitam. A troca de modelo exige a avaliação auditiva que `docs/VOZ.md` já especifica — e que segue bloqueada enquanto não houver crédito de API.
