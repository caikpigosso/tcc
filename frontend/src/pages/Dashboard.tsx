import { useEffect, useState } from "react";
import { api } from "@/api/client";
import type { ResumoOut } from "@/api/types";
import { Card, Stat } from "@/components/Card";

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
    </>
  );
}
