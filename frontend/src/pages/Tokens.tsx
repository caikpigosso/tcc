import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "@/api/client";
import type { Provedor, TokenProvedorOut } from "@/api/types";
import { Card } from "@/components/Card";

const ROTULO: Record<Provedor, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  deepseek: "DeepSeek",
  kimi: "Kimi (Moonshot)",
  glm: "GLM (Z.ai)",
  elevenlabs: "ElevenLabs",
  fishaudio: "Fish Audio",
};

export default function Tokens() {
  const [lista, setLista] = useState<TokenProvedorOut[]>([]);
  const [edit, setEdit] = useState<Record<string, string>>({});
  const [erro, setErro] = useState<string | null>(null);
  const [ocupado, setOcupado] = useState<Provedor | null>(null);

  const carregar = useCallback(
    () =>
      api
        .tokens()
        .then(setLista)
        .catch((e) => setErro(String(e.message ?? e))),
    [],
  );
  useEffect(() => {
    void carregar();
  }, [carregar]);

  async function salvar(p: Provedor) {
    const valor = (edit[p] ?? "").trim();
    if (!valor) return;
    setErro(null);
    setOcupado(p);
    try {
      await api.putToken(p, valor);
      setEdit({ ...edit, [p]: "" });
      await carregar();
    } catch (e) {
      setErro(e instanceof ApiError ? e.message : "Falha ao salvar.");
    } finally {
      setOcupado(null);
    }
  }
  async function remover(p: Provedor) {
    if (!confirm(`Remover o token de ${ROTULO[p]}?`)) return;
    setOcupado(p);
    try {
      await api.deleteToken(p);
      await carregar();
    } finally {
      setOcupado(null);
    }
  }

  return (
    <>
      <h1>Tokens de API</h1>
      <p className="muted">
        Chaves armazenadas com criptografia AES-256 e nunca exibidas em texto
        puro.
      </p>
      {erro && <p className="error">{erro}</p>}
      <Card>
        <div className="table-scroll">
          <table className="table">
            <thead>
              <tr>
                <th>Provedor</th>
                <th>Chave (token)</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {lista.map((t) => (
                <tr key={t.provedor}>
                  <td>{ROTULO[t.provedor]}</td>
                  <td>
                    <input
                      type="password"
                      style={{ width: 260 }}
                      placeholder={
                        t.ativo ? `••••••••${t.ultimos4 ?? ""}` : "cole o token"
                      }
                      value={edit[t.provedor] ?? ""}
                      onChange={(e) =>
                        setEdit({ ...edit, [t.provedor]: e.target.value })
                      }
                      autoComplete="off"
                    />
                  </td>
                  <td>
                    <span className={`badge ${t.ativo ? "ok" : ""}`}>
                      {t.ativo ? "Ativo" : "Inativo"}
                    </span>
                  </td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    <button
                      className="btn ghost"
                      disabled={
                        ocupado === t.provedor ||
                        !(edit[t.provedor] ?? "").trim()
                      }
                      onClick={() => salvar(t.provedor)}
                    >
                      Salvar
                    </button>{" "}
                    {t.ativo && (
                      <button
                        className="btn danger"
                        disabled={ocupado === t.provedor}
                        onClick={() => remover(t.provedor)}
                      >
                        Remover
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
