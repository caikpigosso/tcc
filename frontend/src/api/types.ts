/** Tipos da API — espelham backend/app/api/schemas.py */

export type Provedor =
  | "openai"
  | "anthropic"
  | "deepseek"
  | "kimi"
  | "glm"
  | "elevenlabs"
  | "fishaudio";

export interface RegistroIn {
  nome: string;
  email: string;
  telefone_whatsapp: string;
  senha: string;
  idioma_alvo?: string;
  idioma_materno?: string;
}

export interface LoginIn {
  email: string;
  senha: string;
}

export interface TokenOut {
  access_token: string;
  token_type: string;
}

export interface UsuarioOut {
  id: string;
  nome: string;
  email: string;
  telefone_whatsapp: string;
  idioma_alvo: string;
  idioma_materno: string;
  fuso_horario: string;
  /** Receber as respostas do tutor em áudio, mesmo escrevendo por texto. */
  preferencia_audio: boolean;
}

export interface TokenProvedorOut {
  provedor: Provedor;
  ativo: boolean;
  ultimos4: string | null;
  atualizado_em: string | null;
}

export interface SessaoIn {
  data_agendada: string;
  topico_contexto?: string | null;
  recorrencia?: "diaria" | "semanal" | null;
}

export interface SessaoOut {
  id: string;
  data_agendada: string;
  status: string;
  topico_contexto: string | null;
  recorrencia: string | null;
}

export interface MaterialOut {
  url_origem: string;
  titulo: string | null;
  status: string;
  criado_em: string;
}

export interface MensagemOut {
  id: string;
  remetente: "aluno" | "agente";
  tipo_conteudo: "texto" | "audio" | "correcao";
  conteudo_texto: string | null;
  enviada_em: string;
}

export interface ResumoOut {
  sessoes_agendadas: number;
  correcoes_semana: number;
  materiais_cadastrados: number;
  proxima_sessao: SessaoOut | null;
}

/** Um dia do calendário do aluno. A série vem sem buracos: dia parado vem zerado. */
export interface PontoDiarioOut {
  dia: string;
  mensagens_aluno: number;
  /** Subconjunto de mensagens_aluno enviado como áudio. */
  audios_aluno: number;
  correcoes: number;
}

/** Correções a cada 100 mensagens do aluno. Nula quando a amostra é pequena demais. */
export interface TaxaCorrecaoOut {
  inicio: string;
  fim: string;
  mensagens_aluno: number;
  correcoes: number;
  taxa_por_100: number | null;
  amostra_suficiente: boolean;
}

/** Primeira metade da janela contra a segunda. Variação negativa é melhora. */
export interface TendenciaOut {
  anterior: TaxaCorrecaoOut;
  recente: TaxaCorrecaoOut;
  variacao_por_100: number | null;
  amostra_suficiente: boolean;
}

export interface MetricasOut {
  inicio: string;
  fim: string;
  dias: number;
  fuso_horario: string;
  amostra_minima: number;
  mensagens_aluno: number;
  audios_aluno: number;
  correcoes: number;
  proporcao_audio: number | null;
  dias_ativos: number;
  sequencia_atual: number;
  melhor_sequencia: number;
  taxa_correcao: TaxaCorrecaoOut;
  tendencia: TendenciaOut;
  serie: PontoDiarioOut[];
}
