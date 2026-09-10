import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError } from "@/api/client";

export default function Cadastro() {
  const nav = useNavigate();
  const [f, setF] = useState({ nome: "", email: "", telefone_whatsapp: "", senha: "", confirmar: "" });
  const [erro, setErro] = useState<string | null>(null);
  const [ocupado, setOcupado] = useState(false);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  async function enviar(e: React.FormEvent) {
    e.preventDefault();
    if (f.senha !== f.confirmar) { setErro("As senhas não coincidem."); return; }
    setErro(null); setOcupado(true);
    try {
      await api.register({ nome: f.nome, email: f.email, telefone_whatsapp: f.telefone_whatsapp, senha: f.senha });
      nav("/login");
    } catch (err) {
      setErro(err instanceof ApiError ? err.message : "Falha ao cadastrar.");
    } finally { setOcupado(false); }
  }

  return (
    <div className="auth">
      <form className="card" onSubmit={enviar}>
        <h1 style={{ textAlign: "center" }}>Criar conta</h1>
        <div className="field"><label>Nome completo</label><input value={f.nome} onChange={set("nome")} required minLength={2} /></div>
        <div className="field"><label>E-mail</label><input type="email" value={f.email} onChange={set("email")} required /></div>
        <div className="field"><label>Telefone (WhatsApp, formato +5567999999999)</label>
          <input value={f.telefone_whatsapp} onChange={set("telefone_whatsapp")} required pattern="^\+[1-9]\d{7,14}$" placeholder="+5567999999999" /></div>
        <div className="field"><label>Senha</label><input type="password" value={f.senha} onChange={set("senha")} required minLength={8} /></div>
        <div className="field"><label>Confirmar senha</label><input type="password" value={f.confirmar} onChange={set("confirmar")} required /></div>
        {erro && <p className="error">{erro}</p>}
        <button className="btn" style={{ width: "100%" }} disabled={ocupado}>Cadastrar</button>
        <p className="muted" style={{ textAlign: "center", marginTop: 14 }}>Já tenho conta · <Link to="/login"><u>Entrar</u></Link></p>
      </form>
    </div>
  );
}
