# ADR-003 — AES-256-GCM para tokens de API dos alunos

**Status:** Aceito
**Data:** 2026-09-10

## Contexto

RNF01 exige que os tokens de API fornecidos pelos alunos sejam armazenados de forma que um vazamento do banco de dados não os exponha. O sistema precisa, porém, recuperar o valor em claro para chamar os provedores em nome do aluno — logo, hash não serve; precisa ser cifra reversível.

## Decisão

Cifrar cada token com **AES-256-GCM** (biblioteca `cryptography`), usando uma **chave mestra de 32 bytes** fornecida ao servidor via variável de ambiente `AILANG_MASTER_KEY` (base64). Para cada registro: nonce aleatório de 12 bytes; armazena-se `base64(nonce || ciphertext || tag)`. O `usuario_id` é usado como *associated data* (AAD), amarrando o ciphertext ao dono. Descriptografia ocorre apenas no momento da chamada ao provedor, em memória, sem cache nem log.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Armazenar em claro com permissões de banco | Não atende RNF01. |
| Fernet | Também AES, mas CBC+HMAC e sem AAD; GCM é padrão mais moderno e permite amarrar ao usuário. |
| KMS em nuvem (AWS KMS, GCP KMS) | Ideal em produção; fora do escopo/custo do TCC. Deixado como evolução (a chave mestra pode passar a vir do KMS sem mudar o formato). |
| Cifra por usuário derivada da senha | Impediria o disparo proativo (RF04), que ocorre sem o aluno logado. |

## Consequências

- (+) Vazamento do banco sem a chave mestra não expõe tokens.
- (+) AAD impede reutilizar ciphertext de um usuário em outro.
- (−) A chave mestra é ponto único de confiança; deve ficar fora do repositório e do banco (env/secret manager).
- (−) Rotação exige re-cifrar todas as linhas (script previsto na fase 6).
