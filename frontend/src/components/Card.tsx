import type { ReactNode } from "react";

export function Card({ titulo, children, acoes }: { titulo?: string; children: ReactNode; acoes?: ReactNode }) {
  return (
    <section className="card">
      {(titulo || acoes) && (
        <header className="card-head">
          {titulo && <h3>{titulo}</h3>}
          {acoes}
        </header>
      )}
      {children}
    </section>
  );
}

export function Stat({ rotulo, valor, detalhe }: { rotulo: string; valor: number | string; detalhe?: ReactNode }) {
  return (
    <div className="card stat">
      <span className="muted">{rotulo}</span>
      <strong>{valor}</strong>
      {/* Linha de contexto: um número sozinho ("12") diz pouco; "12 de 30 dias" diz. */}
      {detalhe && <span className="stat-detalhe muted">{detalhe}</span>}
    </div>
  );
}
