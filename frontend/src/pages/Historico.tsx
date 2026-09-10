import { useEffect, useState } from "react";
import { api } from "@/api/client";
import type { MensagemOut, SessaoOut } from "@/api/types";
import { Card } from "@/components/Card";

function fmt(iso: string) { return new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" }); }

export default function Historico() {
  const [sessoes, setSessoes] = useState<SessaoOut[]>([]);
  const [sel, setSel] = useState<string>("");
  const [msgs, setMsgs] = useState<MensagemOut[]>([]);

  useEffect(() => { api.sessoes().then((s) => { setSessoes(s); if (s[0]) setSel(s[0].id); }).catch(() => undefined); }, []);
  useEffect(() => { if (sel) api.historico(sel).then(setMsgs).catch(() => setMsgs([])); }, [sel]);

  return (
    <>
      <h1>Histórico de Conversa</h1>
      <div className="field" style={{ maxWidth: 420 }}>
        <label>Sessão</label>
        <select value={sel} onChange={(e) => setSel(e.target.value)}>
          {sessoes.length === 0 && <option value="">Nenhuma sessão</option>}
          {sessoes.map((s) => <option key={s.id} value={s.id}>{fmt(s.data_agendada)} · {s.topico_contexto ?? "livre"} · {s.status}</option>)}
        </select>
      </div>
      <Card>
        <div className="chat">
          {msgs.length === 0 && <p className="muted" style={{ margin: 0 }}>Sem mensagens nesta sessão.</p>}
          {msgs.map((m) => (
            <div key={m.id} className={`bubble ${m.remetente === "aluno" ? "aluno" : ""} ${m.tipo_conteudo === "correcao" ? "correcao" : ""}`}>
              <div className="muted" style={{ fontSize: 11, marginBottom: 4 }}>
                {m.remetente === "aluno" ? "Aluno" : "Agente"}{m.tipo_conteudo === "audio" ? " · áudio" : ""} · {fmt(m.enviada_em)}
              </div>
              {m.conteudo_texto ?? <em className="muted">(sem transcrição)</em>}
            </div>
          ))}
        </div>
      </Card>
    </>
  );
}
