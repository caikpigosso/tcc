import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { api, ApiError } from "@/api/client";
import type { AgenteIn, AgenteOut, CatalogoVoz } from "@/api/types";
import { Card } from "@/components/Card";

const VAZIO: AgenteIn = { nome: "", identificador: "", idioma: "" };

interface Dados {
  readonly agentes: readonly AgenteOut[];
  readonly catalogo: CatalogoVoz;
}

export default function Agentes() {
  const [dados, setDados] = useState<Dados | null>(null);
  const [form, setForm] = useState<AgenteIn | null>(null);
  const [carregando, setCarregando] = useState(true);
  const [salvando, setSalvando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const [cadastrado, setCadastrado] = useState<string | null>(null);

  const carregar = useCallback(async () => {
    setCarregando(true);
    setErro(null);
    try {
      const [agentes, catalogo] = await Promise.all([api.agentes(), api.catalogoVoz()]);
      setDados({ agentes, catalogo });
    } catch (e) {
      setErro(e instanceof ApiError ? e.message : "Não foi possível carregar os agentes. Tente novamente.");
    } finally { setCarregando(false); }
  }, []);
  useEffect(() => { void carregar(); }, [carregar]);

  function abrir() {
    setForm({ ...VAZIO, idioma: dados?.catalogo.idiomas[0]?.codigo ?? "" });
    setCadastrado(null);
    setErro(null);
  }

  function editar(valor: AgenteIn) { setForm(valor); setErro(null); setCadastrado(null); }

  async function salvar(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form || !dados) return;
    setSalvando(true); setErro(null); setCadastrado(null);
    try {
      const novo = await api.criarAgente({
        nome: form.nome.trim(),
        identificador: form.identificador.trim(),
        idioma: form.idioma,
      });
      setDados({ ...dados, agentes: [...dados.agentes, novo] });
      // Fecha o formulário só no sucesso: falha preserva o que foi digitado.
      setForm(null);
      setCadastrado(novo.nome);
    } catch (e) {
      setErro(e instanceof ApiError ? e.message : "Não foi possível cadastrar. Suas alterações foram mantidas.");
    } finally { setSalvando(false); }
  }

  async function arquivar(agente: AgenteOut) {
    setErro(null); setCadastrado(null);
    try {
      await api.arquivarAgente(agente.id);
      setDados((atual) => atual && {
        ...atual,
        agentes: atual.agentes.map((a) => (a.id === agente.id ? { ...a, ativo: false } : a)),
      });
    } catch (e) {
      setErro(e instanceof ApiError ? e.message : "Não foi possível arquivar o agente.");
    }
  }

  const nomeIdioma = (codigo: string) =>
    dados?.catalogo.idiomas.find((i) => i.codigo === codigo)?.nome ?? codigo;

  return <div className="agentes-page">
    <h1>Agentes de estudo</h1>
    <p className="muted">
      Cada professor tem idioma, voz e histórico próprios, no mesmo WhatsApp. Cadastrar
      um agente não inicia conversa: a aula só começa por um agendamento seu.
    </p>

    {carregando && <p role="status">Carregando agentes…</p>}
    {erro && <p className="error" role="alert">{erro}</p>}
    {cadastrado && <p role="status">
      Agente {cadastrado} cadastrado. Nenhuma mensagem foi enviada ao aluno.
    </p>}
    {!carregando && !dados && <button className="btn ghost" onClick={() => void carregar()}>Tentar novamente</button>}

    {dados && <>
      <Card titulo="Seus agentes" acoes={
        !form && <button className="btn" onClick={abrir}>Novo agente</button>
      }>
        {dados.agentes.length === 0 && <p className="muted">Nenhum agente cadastrado ainda.</p>}
        <ul className="agentes-lista">
          {dados.agentes.map((a) => <li key={a.id}>
            <span className="agente-nome">{a.nome}</span>
            <span className="muted"> · {a.identificador} · {nomeIdioma(a.idioma)}</span>
            <span className="badge">{a.tipo === "roteador" ? "Recepção" : "Professor"}</span>
            {!a.ativo && <span className="badge">Arquivado</span>}
            {a.ativo && a.tipo === "estudo" &&
              <button className="btn ghost" onClick={() => void arquivar(a)}>Arquivar</button>}
          </li>)}
        </ul>
      </Card>

      {form && <form onSubmit={(e) => void salvar(e)}>
        <fieldset className="agente-form" disabled={salvando}>
          <Card titulo="Novo agente">
            <div className="field">
              <label htmlFor="agente-nome">Nome do agente</label>
              <input id="agente-nome" value={form.nome} required maxLength={150}
                onChange={(e) => editar({ ...form, nome: e.target.value })} />
            </div>
            <div className="field">
              <label htmlFor="agente-identificador">Identificador</label>
              <input id="agente-identificador" value={form.identificador} required maxLength={64}
                onChange={(e) => editar({ ...form, identificador: e.target.value })} />
              <p className="muted">Como o aluno chama o professor no WhatsApp. Único por aluno.</p>
            </div>
            <div className="field">
              <label htmlFor="agente-idioma">Idioma de estudo</label>
              <select id="agente-idioma" value={form.idioma} required
                onChange={(e) => editar({ ...form, idioma: e.target.value })}>
                {dados.catalogo.idiomas.map((i) => <option value={i.codigo} key={i.codigo}>{i.nome}</option>)}
              </select>
              <p className="muted">O idioma não muda depois que o agente tem histórico.</p>
            </div>
            <div className="acoes">
              <button className="btn" type="submit">Salvar agente</button>
              <button className="btn ghost" type="button" onClick={() => setForm(null)}>Cancelar</button>
            </div>
          </Card>
        </fieldset>
      </form>}
    </>}
  </div>;
}
