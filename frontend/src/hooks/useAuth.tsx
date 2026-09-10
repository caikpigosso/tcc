import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { api, auth, setOnUnauthorized } from "@/api/client";
import type { UsuarioOut } from "@/api/types";

interface AuthCtx {
  usuario: UsuarioOut | null;
  carregando: boolean;
  login: (email: string, senha: string) => Promise<void>;
  logout: () => void;
  recarregar: () => Promise<void>;
}

const Ctx = createContext<AuthCtx | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [usuario, setUsuario] = useState<UsuarioOut | null>(null);
  const [carregando, setCarregando] = useState(true);

  const recarregar = useCallback(async () => {
    if (!auth.token) { setUsuario(null); setCarregando(false); return; }
    try { setUsuario(await api.me()); } catch { setUsuario(null); } finally { setCarregando(false); }
  }, []);

  const logout = useCallback(() => { auth.token = null; setUsuario(null); }, []);

  const login = useCallback(async (email: string, senha: string) => {
    const t = await api.login({ email, senha });
    auth.token = t.access_token;
    await recarregar();
  }, [recarregar]);

  useEffect(() => { setOnUnauthorized(logout); void recarregar(); }, [logout, recarregar]);

  const value = useMemo(() => ({ usuario, carregando, login, logout, recarregar }), [usuario, carregando, login, logout, recarregar]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthCtx {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useAuth precisa estar dentro de <AuthProvider>");
  return ctx;
}
