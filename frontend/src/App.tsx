import { BrowserRouter, Route, Routes } from "react-router-dom";
import { AuthProvider } from "@/hooks/useAuth";
import Layout from "@/components/Layout";
import ProtectedRoute from "@/components/ProtectedRoute";
import Login from "@/pages/Login";
import Cadastro from "@/pages/Cadastro";
import Dashboard from "@/pages/Dashboard";
import Tokens from "@/pages/Tokens";
import Agendamentos from "@/pages/Agendamentos";
import Materiais from "@/pages/Materiais";
import Historico from "@/pages/Historico";
import Voz from "@/pages/Voz";
import Agentes from "@/pages/Agentes";

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/cadastro" element={<Cadastro />} />
          <Route element={<ProtectedRoute />}>
            <Route element={<Layout />}>
              <Route index element={<Dashboard />} />
              <Route path="tokens" element={<Tokens />} />
              <Route path="voz" element={<Voz />} />
              <Route path="agentes" element={<Agentes />} />
              <Route path="agendamentos" element={<Agendamentos />} />
              <Route path="materiais" element={<Materiais />} />
              <Route path="historico" element={<Historico />} />
            </Route>
          </Route>
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  );
}
