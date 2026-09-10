import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "@/hooks/useAuth";

export default function ProtectedRoute() {
  const { usuario, carregando } = useAuth();
  const loc = useLocation();
  if (carregando) return <p className="muted" style={{ padding: 24 }}>Carregando…</p>;
  if (!usuario) return <Navigate to="/login" replace state={{ from: loc.pathname }} />;
  return <Outlet />;
}
