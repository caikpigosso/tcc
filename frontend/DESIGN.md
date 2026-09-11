# Sistema visual do dashboard AILang

## 1. Direção

Painel operacional em português para o aluno configurar seu ensino. Preserva o sistema existente em `src/styles.css`, `Card.tsx` e `Layout.tsx`: superfícies claras, formulários nativos e navegação lateral. A página Voz e idiomas organiza a tarefa em idiomas, perfis independentes e políticas. Nenhuma nova biblioteca visual.

## 2. Cores

Tokens existentes: `--bg: #f6f7f9`, `--panel: #fff`, `--line: #e3e6ea`, `--text: #1f2328`, `--muted: #6b7280`, `--dark: #111827`, `--danger: #b91c1c`, `--ok: #15803d`, `--warn: #a16207`. Novos estilos referenciam esses tokens. Status sempre inclui texto; cor não é o único indicador.

## 3. Tipografia

Fonte do sistema (`system-ui, -apple-system, Segoe UI, Roboto, sans-serif`). Escala existente: título 22px, marca 18px, corpo 16px, título de card 15px, campo 14px, rótulo/erro 13px, badge 12px. Rótulos com peso 600. Identificadores longos quebram dentro do painel.

## 4. Espaçamento e layout

Conteúdo máximo 1100px; sidebar 220px. Espaçamento existente de 4/8/12/16/20/24/28px, preservando padding dos cards de 16px 18px e campos de 9px 11px. Perfis em duas colunas quando há espaço e uma coluna no breakpoint existente de 720px. A página possui scroll vertical natural; apenas a navegação pode rolar horizontalmente no celular.

## 5. Componentes

- `Card`: seção branca com borda e título; mantém a anatomia existente.
- Campos: `.field`, label associado, input/select nativos. Provedor, modelo e identificador da voz repetem no componente `PerfilVozFields`, com IDs próprios por idioma. Campo vazio solicita escolha explícita. Opção incompatível fica desabilitada sem trocar o valor salvo.
- Botões `.btn` e `.btn.ghost`: ação primária de salvar e ação secundária de tentar carregar. Foco visível, estado ocupado, ação desabilitada durante requisição.
- Switch: checkbox nativo com `role=switch`, rótulo e explicação de modo ativo/legado.
- Feedback: `role=alert` para falha; `role=status` para carregamento e sucesso. Status de chave separado da prontidão da configuração e de síntese não testada.

## 6. Interação e movimento

Sem animação adicional. Controles preservam teclado e foco nativos; links contextuais sublinhados. Hover usa a borda escura já presente; disabled usa a opacidade existente. Salvar não gera áudio; erros mantêm a edição. Alterações nos idiomas mostram necessidade de revalidar o perfil.

## 7. Profundidade e superfície

Bordas de 1px com `--line`, raio de card `--radius: 10px`, controles 8px. Sem sombras, gradientes ou mídia decorativa.

## 8. Acessibilidade e dívida

Tarefa atendida por teclado e em tela estreita: labels únicos, agrupamento por perfil, foco visível, mensagens anunciadas, texto de ajuda e estados compreensíveis sem cor. Contraste mínimo alvo AA. Reutiliza o `Card` existente com título h3, cuja hierarquia global permanece uma limitação anterior. Catálogo indisponível bloqueia o formulário com tentativa de recarga. A auditoria visual e de performance continua aberta: depende de execução no navegador, que o build verde não substitui.
