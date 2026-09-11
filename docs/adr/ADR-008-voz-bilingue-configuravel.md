# ADR-008 — Voz bilíngue configurável por agente e idioma

**Status:** Aceito — implementado (efeitos expressivos desativados)
**Data:** 2026-09-10
**Substitui:** [ADR-007](ADR-007-decisao-de-voz-por-perfil.md)

## Contexto

O aluno já tem `idioma_materno` e `idioma_alvo`. O tutor pode alternar entre eles, mas o painel só cadastra as chaves dos serviços de voz. Modelo e voz são parâmetros dos adaptadores, sem configuração persistida por aluno. A seleção atual prioriza ElevenLabs quando ambas as chaves estão presentes.

O novo modo exige que **o mesmo agente fale os dois idiomas**, com escolha independente de provedor, modelo e voz para cada um. Não são dois alunos, duas sessões ou dois idiomas de estudo simultâneos: são o idioma nativo e o idioma em aprendizado na mesma conversa. A proposta de seleção automática do ADR-007 não pode sobrescrever essa escolha.

## Decisão

### Configuração no painel

Adicionar a seção **Voz e idiomas**, integrada à gestão de chaves do RF06:

- Idioma nativo e idioma em aprendizado, associados aos campos existentes do aluno, sem cadastro duplicado.
- Dois perfis de síntese: `materno` e `alvo`. Cada perfil define `provedor` (`fishaudio` ou `elevenlabs`), `modelo` e `voice_id`. Na Fish Audio, o adaptador traduz `voice_id` para o identificador de referência da API.
- Os dois perfis podem usar o mesmo provedor ou provedores diferentes, com modelos e vozes independentes. Uma única chave cifrada por provedor continua atendendo os dois perfis.
- Para cada agente que produz conteúdo ao aluno, permitir a política `materno`, `alvo` ou `bilingue`. O tutor começa em `bilingue`: explica no materno e pratica no alvo. A política bilíngue permite alternância; não obriga repetir cada frase nos dois idiomas.
- A política do agente escolhe os idiomas permitidos; o perfil do idioma escolhe a voz. Nós internos de classificação, recuperação ou agendamento não ganham uma voz própria só por integrarem o grafo. Confirmações e explicações de apoio usam o materno por padrão.

As configurações pertencem ao aluno autenticado. Salvar preferências não gera áudio nem altera a chave. O painel deve distinguir chave cadastrada, configuração válida e síntese efetivamente testada: acesso à API não garante saldo nem acesso à voz/modelo.

### Contrato de domínio e fluxo

| Elemento | Conteúdo | Responsabilidade |
|---|---|---|
| Perfil de voz | papel do idioma, provedor, modelo, voz | Preferência persistida do aluno |
| Política do agente | identificador do agente, `materno` / `alvo` / `bilingue` | Idiomas permitidos na saída |
| Segmento de fala | texto limpo, papel do idioma, agente de origem, ordem | Resultado estruturado da geração |
| Plano de síntese | idioma resolvido, provedor, modelo, voz e direção expressiva compatível | Entrada validada do adaptador |

Implementação: `voice/preferences.py` define `PerfilVoz`, `PoliticasAgentes` e `ConfiguracaoVoz`; `agents/segments.py` valida `SaidaSegmentada`. A migração `0006` adiciona `usuarios.configuracao_voz_json`, `mensagens.idioma` e `mensagens.agente_origem`, todos nullable e sem backfill. `GET/PUT /api/v1/voz` carregam/salvam idiomas e configuração; `GET /api/v1/voz/catalogo` oferece o catálogo validado. Os perfis incluem um snapshot `idioma` para detectar alterações posteriores sem revalidação. Não há campo de direção expressiva ativo nesta entrega.

1. Webhook e scheduler carregam as mesmas preferências persistidas ao iniciar o turno. Uma edição vale a partir do próximo turno; não troca a voz no meio de uma resposta já iniciada.
2. O agente produz segmentos ordenados, identificando `materno` ou `alvo`. A saída é validada contra a política do agente e os dois idiomas do aluno antes da síntese.
3. Cada segmento resolve o idioma e seu perfil. O texto pedagógico não contém tags de voz nem chaves de API. A correção textual obrigatória do RF02 continua antes da resposta principal.
4. O adaptador recebe o idioma explícito do segmento e usa o mecanismo permitido pelo modelo. Não enviar campos de idioma não suportados pela API. A detecção automática do STT continua permitindo entrada nos dois idiomas.
5. Na primeira implementação, cada segmento de idioma resulta em um áudio separado, enviado na ordem original. Não concatenar binários de provedores distintos. Alternância dentro da mesma resposta mantém o mesmo agente e a mesma sessão.
6. Cada envio é confirmado e persistido individualmente com seu texto limpo, idioma, origem e tipo efetivamente enviado. O RF03 usa somente áudios confirmados; segmentos em texto não se tornam áudio no histórico. Citações de transcrição são preservadas literalmente e podem ter idioma desconhecido (`null`); a política de apoio não traduz nem modifica a citação original.

Exemplo: o tutor explica em português usando o perfil materno da Fish Audio, pronuncia um exemplo em inglês usando o perfil alvo da ElevenLabs e retoma a orientação em português. São três segmentos ordenados do mesmo tutor, não uma troca de agente.

### Validação, expressividade e falhas

- Validar provedor, modelo, voz e compatibilidade linguística no backend, além do formulário. Os identificadores aceitos e as capacidades precisam ser conferidos na documentação vigente de cada provedor durante a implementação; este ADR não fixa um catálogo de modelos.
- A escolha explícita do aluno tem precedência sobre a antiga ordem de provedores e sobre sugestões do modelo de linguagem. Não trocar automaticamente modelo ou voz para obter uma capacidade diferente.
- Tom, ritmo, pausas e risadas são opcionais e dependem do perfil `(provedor, modelo)`. Um manifesto de capacidades continua útil, mas serve para validar a escolha, não para substituí-la. Controles indisponíveis devem ser identificados no painel; não prometer sua execução.
- Direção expressiva fica separada do texto. Somente o adaptador aplica a sintaxe específica. Correções não recebem risadas; clareza pedagógica tem prioridade sobre expressividade. Síntese de exemplos não equivale a avaliação acústica da pronúncia do aluno.
- Falha de chave, saldo, modelo, voz ou síntese produz fallback escrito do segmento afetado. Não chamar outro provedor silenciosamente, nem repetir segmentos já confirmados. Se o transporte falhar, o segmento não é marcado como enviado.
- Preferências incompletas não são apresentadas como configuração bilíngue ativa. Alunos sem perfis novos continuam no fluxo legado até configurar o modo; a migração não inventa vozes preferidas nem altera tokens.
- Trocar um idioma exige revalidar seu perfil de voz; remover uma chave torna os perfis dependentes indisponíveis. O painel informa o problema, e o próximo turno usa fallback escrito para esses segmentos, sem escolher outra voz por conta própria.

### Compatibilidade e limites

O comportamento entregue e as instruções de ativação estão em [Voz](../VOZ.md). A implantação requer aplicar a migração e atualizar backend/frontend. Efeitos não são habilitados automaticamente. O novo modo não depende de nível CEFR, IPA, timestamps ou escolha automática de perfis. Eventuais evoluções desses recursos exigem especificação e validação próprias. A validação de segmentos confere estrutura, tamanho e papéis permitidos, não o idioma semântico de cada frase; qualidade pedagógica e acústica exigem avaliação própria.

## Alternativas consideradas

| Alternativa | Consequência |
|---|---|
| Uma única voz com idioma automático | Mantém o fluxo atual, mas não atende à escolha independente por idioma. |
| Um agente fixo para cada idioma | Divide identidade e contexto sem necessidade; o requisito é alternância no mesmo agente. |
| Seleção automática por capacidade (ADR-007) | Pode trocar a voz, o modelo e o provedor escolhidos pelo aluno. |
| Perfis por idioma e política por agente, adotado | Separa intenção pedagógica de síntese, preserva escolhas e torna o roteamento verificável. |

## Consequências

A implementação inclui persistência com migração, API autenticada, formulário, saída segmentada e propagação das configurações nos fluxos reativo e proativo. A segmentação pode aumentar o número de áudios, a latência e o custo; a saída é limitada a 1–6 blocos, 2000 caracteres por bloco e 6000 no total, sem fragmentar palavra por palavra.

Testes devem comprovar isolamento entre alunos, salvamento e recarga, escolha exata de modelo/voz, alternância de idioma, ordem, fallback parcial e ausência de áudio fantasma. A qualidade de pronúncia e dos efeitos exige escuta real com acesso e saldo disponíveis. Critérios rastreáveis: [RF01](../specs/SPEC-RF01-interacao-multimodal.md) e [RF06](../specs/SPEC-RF06-dashboard-tokens.md).
