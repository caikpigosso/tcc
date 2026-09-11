import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "@/hooks/useAuth";

const MENU = [
  { to: "/", rotulo: "Dashboard", end: true },
  { to: "/tokens", rotulo: "Tokens de API" },
  { to: "/voz", rotulo: "Voz e idiomas" },
  { to: "/agentes", rotulo: "Agentes de estudo" },
  { to: "/agendamentos", rotulo: "Agendamentos" },
  { to: "/materiais", rotulo: "Materiais" },
  { to: "/historico", rotulo: "Histórico" },
];

export default function Layout() {
  const { usuario, logout } = useAuth();
  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <strong>AILang</strong>
          <span className="muted"> · Framework de Ensino de Idiomas</span>
        </div>
        <div className="user">
          <span>{usuario?.nome ?? ""}</span>
          <button className="btn ghost" onClick={logout}>Sair</button>
        </div>
      </header>
      <div className="body">
        <nav className="sidebar" aria-label="Menu principal">
          {MENU.map((m) => (
            <NavLink key={m.to} to={m.to} end={m.end} className={({ isActive }) => (isActive ? "active" : "")}>
              {m.rotulo}
            </NavLink>
          ))}
        </nav>
        <main className="content">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
