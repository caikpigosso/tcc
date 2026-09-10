import { useEffect, useState } from "react";
import { api, ApiError } from "@/api/client";
import type { ResumoOut } from "@/api/types";
import { Card, Stat } from "@/components/Card";
import { useAuth } from "@/hooks/useAuth";

function fmt(iso: string) { return new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" }); }

export default function Dashboard() {
  const [r, setR] = useState<ResumoOut | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  useEffect(() => { api.resumo().then(setR).catch((e) => setErro(String(e.message ?? e))); }, []);

  return (
    <>
      <h1>Visão Geral</h1>
      {erro && <p className="error">{erro}</p>}
      <div className="grid">
        <Stat rotulo="Sessões agendadas" valor={r?.sessoes_agendadas ?? "–"} />
        <Stat rotulo="Correções esta semana" valor={r?.correcoes_semana ?? "–"} />
        <Stat rotulo="Materiais cadastrados" valor={r?.materiais_cadastrados ?? "–"} />
      </div>
      <Card titulo="Próxima sessão">
        {r?.proxima_sessao ? (
          <>
            <p style={{ margin: "4px 0", fontSize: 16 }}>{fmt(r.proxima_sessao.data_agendada)}</p>
            <p className="muted" style={{ margin: 0 }}>Tópico: {r.proxima_sessao.topico_contexto ?? "livre"}</p>
          </>
        ) : <p className="muted" style={{ margin: 0 }}>Nenhuma sessão agendada. Combine um horário com o tutor no WhatsApp ou em Agendamentos.</p>}
      </Card>
      <PreferenciaAudio />
    </>
  );
}

/** Liga/desliga as respostas em áudio do tutor (PATCH /me). */
function PreferenciaAudio() {
  const { usuario, carregando, recarregar } = useAuth();
  const [erro, setErro] = useState<string | null>(null);
  const [salvando, setSalvando] = useState(false);
  const ligada = usuario?.preferencia_audio ?? false;

  async function alternar() {
    setErro(null); setSalvando(true);
    try { await api.patchMe({ preferencia_audio: !ligada }); await recarregar(); }
    catch (e) { setErro(e instanceof ApiError ? e.message : "Falha ao salvar a preferência."); }
    finally { setSalvando(false); }
  }

  return (
    <Card titulo="Preferências">
      {erro && <p className="error">{erro}</p>}
      {carregando || !usuario ? (
        <p className="muted" style={{ margin: 0 }}>Carregando…</p>
      ) : (
        <div className="row">
          <div style={{ flex: 1, minWidth: 240 }}>
            <p style={{ margin: "0 0 4px", fontWeight: 600 }}>Respostas em áudio</p>
            <p className="muted" style={{ margin: 0, fontSize: 13 }}>
              Com a preferência ligada o tutor responde em áudio mesmo quando você escreve — inclusive
              nas sessões que ele inicia no horário combinado.
            </p>
          </div>
          <span className={`badge ${ligada ? "ok" : ""}`}>{ligada ? "Ligada" : "Desligada"}</span>
          <button className="btn ghost" disabled={salvando} aria-pressed={ligada} onClick={() => void alternar()}>
            {ligada ? "Desligar" : "Ligar"}
          </button>
        </div>
      )}
    </Card>
  );
}
