import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import type { AgenteVoz, CatalogoVoz, ConfiguracaoVoz, PapelIdioma, TokenProvedorOut, VozIn, VozOut } from "@/api/types";
import { Card } from "@/components/Card";
import { PerfilVozFields } from "@/components/PerfilVozFields";

const PAPEIS = ["materno", "alvo"] as const;
const IDIOMA = { materno: "Idioma nativo", alvo: "Idioma em aprendizado" } as const;
const AGENTES: Readonly<Record<AgenteVoz, string>> = { tutor: "Tutor", apoio: "Apoio", correcao: "Correção" };
const POLITICAS = [
  { id: "materno", nome: "Idioma nativo" }, { id: "alvo", nome: "Idioma em aprendizado" }, { id: "bilingue", nome: "Bilíngue" },
] as const;

interface DadosVoz { readonly salvo: VozOut; readonly catalogo: CatalogoVoz; readonly tokens: readonly TokenProvedorOut[] }

export default function Voz() {
  const [dados, setDados] = useState<DadosVoz | null>(null);
  const [form, setForm] = useState<VozIn | null>(null);
  const [carregando, setCarregando] = useState(true);
  const [salvando, setSalvando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);
  const [sucesso, setSucesso] = useState(false);

  const carregar = useCallback(async () => {
    setCarregando(true);
    setErro(null);
    try {
      const [salvo, catalogo, tokens] = await Promise.all([api.voz(), api.catalogoVoz(), api.tokens()]);
      setDados({ salvo, catalogo, tokens });
      setForm({ idioma_materno: salvo.idioma_materno, idioma_alvo: salvo.idioma_alvo, configuracao: salvo.configuracao });
    } catch (e) {
      setErro(e instanceof ApiError ? e.message : "Não foi possível carregar as preferências. Tente novamente.");
    } finally { setCarregando(false); }
  }, []);
  useEffect(() => { void carregar(); }, [carregar]);

  function editar(valor: VozIn) { setForm(valor); setSucesso(false); setErro(null); }
  function configurar(configuracao: ConfiguracaoVoz) { if (form) editar({ ...form, configuracao }); }

  async function salvar(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form || !dados) return;
    setSalvando(true); setErro(null); setSucesso(false);
    const configuracao = { ...form.configuracao };
    for (const papel of PAPEIS) {
      const perfil = configuracao[papel];
      if (perfil) configuracao[papel] = { ...perfil, idioma: form[`idioma_${papel}`], voice_id: perfil.voice_id.trim() };
    }
    try {
      const salvo = await api.salvarVoz({ ...form, configuracao });
      setDados({ ...dados, salvo });
      setForm({ idioma_materno: salvo.idioma_materno, idioma_alvo: salvo.idioma_alvo, configuracao: salvo.configuracao });
      setSucesso(true);
    } catch (e) {
      setErro(e instanceof ApiError ? e.message : "Não foi possível salvar. Suas alterações foram mantidas.");
    } finally { setSalvando(false); }
  }

  const compativel = (papel: PapelIdioma) => {
    const perfil = form?.configuracao[papel];
    if (!perfil) return true;
    return dados?.catalogo.provedores.find((p) => p.id === perfil.provedor)?.modelos
      .find((m) => m.id === perfil.modelo)?.idiomas.includes(form?.[`idioma_${papel}`] ?? "") ?? false;
  };

  return <div className="voz-page">
    <h1>Voz e idiomas</h1>
    <p className="muted">Escolha como o mesmo tutor explica no seu idioma e pratica o idioma em aprendizado.</p>
    {carregando && <p role="status">Carregando preferências…</p>}
    {erro && <p className="error" role="alert">{erro}</p>}
    {!carregando && !dados && <button className="btn ghost" onClick={() => void carregar()}>Tentar novamente</button>}
    {dados && form && <form onSubmit={(e) => void salvar(e)}>
      <fieldset className="voz-form" disabled={salvando}>
        <Card titulo="Seus idiomas">
          <div className="voz-grid">
            {PAPEIS.map((papel) => <div className="field" key={papel}>
              <label htmlFor={`idioma-${papel}`}>{IDIOMA[papel]}</label>
              <select id={`idioma-${papel}`} value={form[`idioma_${papel}`]} required
                onChange={(e) => editar({ ...form, [`idioma_${papel}`]: e.target.value })}>
                {!dados.catalogo.idiomas.some((i) => i.codigo === form[`idioma_${papel}`]) && <option value={form[`idioma_${papel}`]}>{form[`idioma_${papel}`]} (fora do catálogo)</option>}
                {dados.catalogo.idiomas.map((i) => <option value={i.codigo} key={i.codigo}>{i.nome}</option>)}
              </select>
            </div>)}
          </div>
          <label className="voz-switch"><input type="checkbox" role="switch" checked={form.configuracao.ativo}
            onChange={(e) => configurar({ ...form.configuracao, ativo: e.target.checked })} /> Ativar modo bilíngue</label>
          <p className="muted voz-help">{form.configuracao.ativo
            ? "O modo será ativado ao salvar dois perfis válidos. Cada segmento usa a voz do seu idioma."
            : "Modo desativado: o fluxo legado continua em uso até você ativar e salvar os dois perfis."}</p>
        </Card>
        <div className="voz-grid">
          {PAPEIS.map((papel) => <PerfilVozFields key={papel} papel={papel} idioma={form[`idioma_${papel}`]}
            perfil={form.configuracao[papel]} catalogo={dados.catalogo} tokens={dados.tokens}
            prontidao={dados.salvo.prontidao[papel]} obrigatorio={form.configuracao.ativo}
            alterado={JSON.stringify(form.configuracao[papel]) !== JSON.stringify(dados.salvo.configuracao[papel])}
            onChange={(perfil) => configurar({ ...form.configuracao, [papel]: perfil })} />)}
        </div>
        <Card titulo="Idiomas por agente">
          <p className="muted voz-help">Bilíngue permite alternar os dois idiomas na mesma conversa; não repete obrigatoriamente cada frase.</p>
          <div className="voz-grid voz-politicas">
            {(["tutor", "apoio", "correcao"] as const).map((agente) => <div className="field" key={agente}>
              <label htmlFor={`politica-${agente}`}>{AGENTES[agente]}</label>
              <select id={`politica-${agente}`} value={form.configuracao.agentes[agente]} onChange={(e) => {
                const politica = POLITICAS.find((p) => p.id === e.target.value);
                if (politica) configurar({ ...form.configuracao, agentes: { ...form.configuracao.agentes, [agente]: politica.id } });
              }}>{POLITICAS.map((p) => <option key={p.id} value={p.id}>{p.nome}</option>)}</select>
            </div>)}
          </div>
        </Card>
        <Card titulo="Chaves e validação">
          <p>Uma chave por provedor atende aos dois perfis. <Link className="voz-link" to="/tokens">Gerenciar chaves</Link></p>
          <p className="muted voz-help">Síntese não testada: salvar valida a configuração, mas não gera áudio nem garante saldo ou qualidade da voz. As alterações valem a partir do próximo turno.</p>
        </Card>
        <div className="voz-actions">
          <button className="btn" type="submit" disabled={salvando || !PAPEIS.every(compativel)}>{salvando ? "Salvando…" : "Salvar preferências"}</button>
          {sucesso && <p className="voz-success" role="status">Preferências salvas. Nenhum áudio foi gerado.</p>}
        </div>
      </fieldset>
    </form>}
  </div>;
}
