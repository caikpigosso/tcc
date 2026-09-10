# ADR-006 — Canal alternativo do WhatsApp pareado por QR Code

**Status:** Aceito (restrito a desenvolvimento e demonstração)
**Data:** 2026-09-10

## Contexto

O RF01 exige que o aluno converse com o tutor pelo WhatsApp. A implementação
original usa a **Meta Cloud API** (ADR implícito no SPEC-RF01): webhook HTTP,
assinatura HMAC, envio por `graph.facebook.com`. É o caminho oficial e suportado.

O custo de operar esse caminho, porém, é alto para um trabalho acadêmico:

1. exige conta comercial (Meta Business) verificada, com documentos;
2. exige um número dedicado, que não pode estar em uso no aplicativo comum;
3. o webhook precisa de endereço público com HTTPS — em desenvolvimento, um
   túnel de terceiros apontando para a máquina local;
4. fora da janela de 24 h, só é possível iniciar conversa com modelo de mensagem
   aprovado previamente, o que atrapalha justamente o RF04 (sessão proativa).

Nada disso é problema em produção; tudo é problema numa banca, onde o sistema
precisa ser demonstrado ao vivo, de um notebook, em poucos minutos.

## Decisão

Manter a Meta Cloud API como canal padrão e **acrescentar** um segundo canal,
pareado por QR Code, sobre o protocolo do WhatsApp Web — o mesmo mecanismo de
"aparelhos conectados" do aplicativo. A escolha é por configuração:

```
WHATSAPP_MODO=meta   # padrão: Meta Cloud API, oficial, via webhook
WHATSAPP_MODO=qr     # WhatsApp Web pareado por QR Code
```

Biblioteca: **`neonize`** (Python), que embute o `whatsmeow` — a implementação em
Go mais usada do protocolo. Fica como extra opcional (`whatsapp-qr`), então quem
não usa o canal não carrega a dependência.

A troca custa uma linha porque a arquitetura já separava o contrato da
implementação: `ClienteMensagens` (em `whatsapp/client.py`) define o envio, e
`processar_evento` é o ponto de entrada de uma mensagem recebida. O canal por QR
implementa o primeiro e chama o segundo. **O grafo, o runner, a transcrição, a
persistência e o agendamento não sabem qual canal está em uso.**

| | `meta` | `qr` |
|---|---|---|
| Entrada | `POST /webhook/whatsapp`, com HMAC | conexão persistente, evento da biblioteca |
| Saída | `graph.facebook.com` | mesma conexão |
| Áudio do tutor | mídia enviada por upload | nota de voz (`ptt`) |
| Sessão | token de acesso | pareamento gravado em SQLite |
| Suporte | oficial | nenhum |

## Consequências

- (+) Demonstração roda de um notebook: lê o QR e conversa, sem conta comercial,
  sem número dedicado e sem túnel HTTPS.
- (+) Sem a janela de 24 h nem modelo aprovado, a sessão proativa do RF04 pode
  ser demonstrada como foi projetada.
- (+) O canal oficial continua inteiro, testado e documentado — é ele que a
  monografia descreve como arquitetura de produção.
- (−) **O canal por QR não é oficial.** O protocolo vem de engenharia reversa, o
  uso contraria os Termos de Serviço do WhatsApp e o número pode ser bloqueado
  sem aviso, inclusive durante uma apresentação. Por isso: **usar um chip
  separado, nunca o número pessoal**, e manter `WHATSAPP_MODO=meta` como padrão.
- (−) Duas formas de entrada para manter. O risco é contido porque o caminho se
  junta cedo: os dois produzem o mesmo `EventoMensagem` e chamam o mesmo
  `processar_evento`.
- (−) `neonize` depende de `libmagic` no sistema (`brew install libmagic` no
  macOS, `apt install libmagic1` no Debian) — não resolve só com `pip`.
- (−) A sessão pareada é uma credencial: o arquivo SQLite dá acesso à conta do
  WhatsApp e não pode ser versionado nem compartilhado.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Só a Meta Cloud API | Correto para produção, mas inviabiliza a demonstração ao vivo nas condições de uma banca. |
| Só o canal por QR | Jogaria fora o webhook, a validação HMAC e os testes já escritos, e faria a monografia descrever uma arquitetura que o código não tem. Pior: apoiaria o trabalho inteiro num canal que pode ser bloqueado. |
| `Baileys` ou `whatsapp-web.js` (Node) | Mesma capacidade, mas exigiriam um segundo processo em outra linguagem, com um protocolo próprio entre ele e o backend. `neonize` roda no mesmo processo Python. |
| `whatsapp-web.js` (Puppeteer) | Além do processo extra, sobe um Chromium inteiro — consumo alto e mais partes para quebrar durante a apresentação. |
| Simular o WhatsApp com uma tela de chat | Removeria o risco, mas descaracterizaria o RF01, cujo ponto é o aluno usar o aplicativo que já tem. |

## Como usar

```bash
make setup-whatsapp-qr          # instala o extra (requer libmagic no sistema)
# no .env:
#   WHATSAPP_MODO=qr
#   WHATSAPP_QR_BANCO=./whatsapp-sessao.db
make dev                        # o QR aparece no terminal no primeiro pareamento
```

O pareamento é pedido uma vez; reinícios seguintes reconectam pela sessão
gravada. Para trocar de número, apague o arquivo da sessão.
