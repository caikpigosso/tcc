import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/api/client";
import type { MaterialOut } from "@/api/types";
import { Card } from "@/components/Card";

const BADGE: Record<string, string> = {
  processado: "ok",
  processando: "warn",
  erro: "err",
};

export default function Materiais() {
  const [lista, setLista] = useState<MaterialOut[]>([]);
  const [url, setUrl] = useState("");
  const [erro, setErro] = useState<string | null>(null);

  const carregar = useCallback(
    () =>
      api
        .materiais()
        .then(setLista)
        .catch((e) => setErro(String(e.message ?? e))),
    [],
  );
  useEffect(() => {
    void carregar();
  }, [carregar]);

  async function adicionar(e: React.FormEvent) {
    e.preventDefault();
    setErro(null);
    try {
      await api.adicionarMaterial(url.trim());
      setUrl("");
      await carregar();
    } catch (err) {
      setErro(err instanceof ApiError ? err.message : "Falha ao adicionar.");
    }
  }

  return (
    <>
      <h1>Materiais de Contexto (RAG)</h1>
      <p className="muted">
        Envie URLs de interesse; o sistema extrai o texto e usa como contexto
        das conversas.
      </p>
      {erro && <p className="error">{erro}</p>}
      <form className="row" onSubmit={adicionar} style={{ marginBottom: 16 }}>
        <div className="field" style={{ flex: 3 }}>
          <input
            type="url"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://…"
            required
          />
        </div>
        <button className="btn">+ Adicionar</button>
      </form>
      <Card>
        <div className="table-scroll">
          <table className="table">
            <thead>
              <tr>
                <th>URL</th>
                <th>Título</th>
                <th>Status</th>
                <th>Adicionado</th>
              </tr>
            </thead>
            <tbody>
              {lista.length === 0 && (
                <tr>
                  <td colSpan={4} className="muted">
                    Nenhum material.
                  </td>
                </tr>
              )}
              {lista.map((m) => (
                <tr key={m.url_origem}>
                  <td>
                    <a href={m.url_origem} target="_blank" rel="noreferrer">
                      <u>
                        {m.url_origem.replace(/^https?:\/\//, "").slice(0, 48)}
                      </u>
                    </a>
                  </td>
                  <td>{m.titulo ?? "—"}</td>
                  <td>
                    <span className={`badge ${BADGE[m.status] ?? ""}`}>
                      {m.status}
                    </span>
                  </td>
                  <td>{new Date(m.criado_em).toLocaleDateString("pt-BR")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}
