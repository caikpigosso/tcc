/** Cliente HTTP único: injeta JWT, trata erros e 401. */

import type {
  AgenteIn, AgenteOut, LoginIn, MaterialOut, MensagemOut, MetricasOut, Provedor, RegistroIn, ResumoOut,
  SessaoIn, SessaoOut, TokenOut, TokenProvedorOut, UsuarioOut, CatalogoVoz, VozIn, VozOut,
} from "./types";

const BASE = "/api/v1";
const TOKEN_KEY = "ailang.jwt";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export const auth = {
  get token(): string | null {
    try { return localStorage.getItem(TOKEN_KEY); } catch { return null; }
  },
  set token(v: string | null) {
    try {
      if (v) localStorage.setItem(TOKEN_KEY, v);
      else localStorage.removeItem(TOKEN_KEY);
    } catch { /* noop */ }
  },
};

let onUnauthorized: (() => void) | null = null;
export function setOnUnauthorized(fn: () => void) { onUnauthorized = fn; }

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
  const res = await fetch(BASE + path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  if (res.status === 401) { auth.token = null; onUnauthorized?.(); }
  if (!res.ok) {
    let msg = res.statusText;
    try { const j = await res.json(); msg = j.detail ?? msg; } catch { /* corpo vazio */ }
    throw new ApiError(res.status, typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const api = {
  // auth
  register: (d: RegistroIn) => request<UsuarioOut>("POST", "/auth/register", d),
  login: (d: LoginIn) => request<TokenOut>("POST", "/auth/login", d),
  // perfil
  me: () => request<UsuarioOut>("GET", "/me"),
  patchMe: (d: Partial<UsuarioOut>) => request<UsuarioOut>("PATCH", "/me", d),
  voz: () => request<VozOut>("GET", "/voz"),
  catalogoVoz: () => request<CatalogoVoz>("GET", "/voz/catalogo"),
  salvarVoz: (d: VozIn) => request<VozOut>("PUT", "/voz", d),
  // tokens
  tokens: () => request<TokenProvedorOut[]>("GET", "/tokens"),
  putToken: (p: Provedor, token: string) => request<TokenProvedorOut>("PUT", `/tokens/${p}`, { token }),
  deleteToken: (p: Provedor) => request<void>("DELETE", `/tokens/${p}`),
  // agentes
  agentes: () => request<AgenteOut[]>("GET", "/agentes"),
  criarAgente: (d: AgenteIn) => request<AgenteOut>("POST", "/agentes", d),
  arquivarAgente: (id: string) => request<void>("DELETE", `/agentes/${id}`),
  // sessões
  sessoes: () => request<SessaoOut[]>("GET", "/sessoes"),
  criarSessao: (d: SessaoIn) => request<SessaoOut>("POST", "/sessoes", d),
  cancelarSessao: (id: string) => request<void>("DELETE", `/sessoes/${id}`),
  // materiais
  materiais: () => request<MaterialOut[]>("GET", "/materiais"),
  adicionarMaterial: (url: string) => request<MaterialOut>("POST", "/materiais", { url }),
  // histórico / resumo
  historico: (sessaoId: string) => request<MensagemOut[]>("GET", `/historico?sessao_id=${encodeURIComponent(sessaoId)}`),
  resumo: () => request<ResumoOut>("GET", "/dashboard/resumo"),
  metricas: (dias: number) => request<MetricasOut>("GET", `/dashboard/metricas?dias=${dias}`),
};
