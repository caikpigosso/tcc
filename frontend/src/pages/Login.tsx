import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "@/hooks/useAuth";
import { ApiError } from "@/api/client";

export default function Login() {
  const { login } = useAuth();
  const nav = useNavigate();
  const loc = useLocation();
  const [email, setEmail] = useState("");
  const [senha, setSenha] = useState("");
  const [erro, setErro] = useState<string | null>(null);
  const [ocupado, setOcupado] = useState(false);

  async function enviar(e: React.FormEvent) {
    e.preventDefault();
    setErro(null); setOcupado(true);
    try {
      await login(email, senha);
      nav((loc.state as { from?: string } | null)?.from ?? "/", { replace: true });
    } catch (err) {
      setErro(err instanceof ApiError ? err.message : "Falha ao entrar.");
    } finally { setOcupado(false); }
  }

  return (
    <div className="auth">
      <form className="card" onSubmit={enviar}>
        <h1 style={{ textAlign: "center" }}>AILang</h1>
        <p className="muted" style={{ textAlign: "center", marginTop: -8 }}>Acesse sua conta</p>
        <div className="field"><label htmlFor="email">E-mail</label>
          <input id="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="username" /></div>
        <div className="field"><label htmlFor="senha">Senha</label>
          <input id="senha" type="password" value={senha} onChange={(e) => setSenha(e.target.value)} required autoComplete="current-password" /></div>
        {erro && <p className="error">{erro}</p>}
        <button className="btn" style={{ width: "100%" }} disabled={ocupado}>{ocupado ? "Entrando…" : "Entrar"}</button>
        <p className="muted" style={{ textAlign: "center", marginTop: 14 }}>Não tem conta? <Link to="/cadastro"><u>Cadastre-se</u></Link></p>
      </form>
    </div>
  );
}
