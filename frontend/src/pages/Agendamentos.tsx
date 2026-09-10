import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/api/client";
import type { SessaoOut } from "@/api/types";
import { Card } from "@/components/Card";

function fmt(iso: string) {
  return new Date(iso).toLocaleString("pt-BR", {
    dateStyle: "short",
    timeStyle: "short",
  });
}
const BADGE: Record<string, string> = {
  pendente: "warn",
  em_andamento: "ok",
  concluida: "ok",
  cancelada: "",
  expirada: "err",
};

export default function Agendamentos() {
  const [lista, setLista] = useState<SessaoOut[]>([]);
  const [f, setF] = useState({
    data: "",
    hora: "19:00",
    topico: "",
    recorrencia: "",
  });
  const [erro, setErro] = useState<string | null>(null);

  const carregar = useCallback(
    () =>
      api
        .sessoes()
        .then(setLista)
        .catch((e) => setErro(String(e.message ?? e))),
    [],
  );
  useEffect(() => {
    void carregar();
  }, [carregar]);

  async function criar(e: React.FormEvent) {
    e.preventDefault();
    setErro(null);
    try {
      const iso = new Date(`${f.data}T${f.hora}:00`).toISOString();
      await api.criarSessao({
        data_agendada: iso,
        topico_contexto: f.topico || null,
        recorrencia: (f.recorrencia || null) as "diaria" | "semanal" | null,
      });
      setF({ ...f, topico: "" });
      await carregar();
    } catch (err) {
      setErro(err instanceof ApiError ? err.message : "Falha ao agendar.");
    }
  }
  async function cancelar(id: string) {
    if (confirm("Cancelar esta sessão?")) {
      await api.cancelarSessao(id);
      await carregar();
    }
  }

  return (
    <>
      <h1>Agendamentos</h1>
      {erro && <p className="error">{erro}</p>}
      <Card titulo="Nova sessão">
        <form className="row" onSubmit={criar}>
          <div className="field">
            <label>Data</label>
            <input
              type="date"
              value={f.data}
              onChange={(e) => setF({ ...f, data: e.target.value })}
              required
            />
          </div>
          <div className="field">
            <label>Hora</label>
            <input
              type="time"
              value={f.hora}
              onChange={(e) => setF({ ...f, hora: e.target.value })}
              required
            />
          </div>
          <div className="field">
            <label>Tópico</label>
            <input
              value={f.topico}
              onChange={(e) => setF({ ...f, topico: e.target.value })}
              placeholder="ex.: viagens"
            />
          </div>
          <div className="field">
            <label>Recorrência</label>
            <select
              value={f.recorrencia}
              onChange={(e) => setF({ ...f, recorrencia: e.target.value })}
            >
              <option value="">Única</option>
              <option value="diaria">Diária</option>
              <option value="semanal">Semanal</option>
            </select>
          </div>
          <button className="btn">+ Agendar</button>
        </form>
      </Card>
      <Card>
        <div className="table-scroll">
          <table className="table">
            <thead>
              <tr>
                <th>Data / Hora</th>
                <th>Tópico</th>
                <th>Recorrência</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {lista.length === 0 && (
                <tr>
                  <td colSpan={5} className="muted">
                    Nenhuma sessão.
                  </td>
                </tr>
              )}
              {lista.map((s) => (
                <tr key={s.id}>
                  <td>{fmt(s.data_agendada)}</td>
                  <td>{s.topico_contexto ?? "—"}</td>
                  <td>{s.recorrencia ?? "única"}</td>
                  <td>
                    <span className={`badge ${BADGE[s.status] ?? ""}`}>
                      {s.status.replace("_", " ")}
                    </span>
                  </td>
                  <td>
                    {s.status === "pendente" && (
                      <button
                        className="btn ghost"
                        onClick={() => cancelar(s.id)}
                      >
                        Cancelar
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}
