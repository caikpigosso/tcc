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

export function Stat({ rotulo, valor }: { rotulo: string; valor: number | string }) {
  return (
    <div className="card stat">
      <span className="muted">{rotulo}</span>
      <strong>{valor}</strong>
    </div>
  );
}
