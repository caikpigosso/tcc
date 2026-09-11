import type { CatalogoVoz, PapelIdioma, PerfilVoz, ProntidaoVoz, TokenProvedorOut } from "@/api/types";
import { Card } from "@/components/Card";

interface Props {
  readonly papel: PapelIdioma;
  readonly idioma: string;
  readonly perfil: PerfilVoz | null;
  readonly catalogo: CatalogoVoz;
  readonly tokens: readonly TokenProvedorOut[];
  readonly prontidao: ProntidaoVoz;
  readonly alterado: boolean;
  readonly obrigatorio: boolean;
  readonly onChange: (perfil: PerfilVoz | null) => void;
}

const TITULOS = { materno: "idioma nativo", alvo: "idioma em aprendizado" } as const;

export function PerfilVozFields({ papel, idioma, perfil, catalogo, tokens, prontidao, alterado, obrigatorio, onChange }: Props) {
  const titulo = TITULOS[papel];
  const provedor = catalogo.provedores.find((p) => p.id === perfil?.provedor);
  const modelo = provedor?.modelos.find((m) => m.id === perfil?.modelo);
  const chave = tokens.find((t) => t.provedor === perfil?.provedor)?.ativo;
  const compativel = modelo?.idiomas.includes(idioma);

  return <Card titulo={`Voz do ${titulo}`}>
    <div className="field">
      <label htmlFor={`provedor-${papel}`}>Provedor — {titulo}</label>
      <select id={`provedor-${papel}`} value={perfil?.provedor ?? ""} required={obrigatorio}
        onChange={(e) => {
          const escolhido = catalogo.provedores.find((p) => p.id === e.target.value);
          onChange(escolhido ? { provedor: escolhido.id, modelo: "", voice_id: "", idioma } : null);
        }}>
        <option value="">Selecione um provedor</option>
        {catalogo.provedores.map((p) => <option key={p.id} value={p.id}>{p.nome}</option>)}
      </select>
    </div>
    <div className="field">
      <label htmlFor={`modelo-${papel}`}>Modelo — {titulo}</label>
      <select id={`modelo-${papel}`} value={perfil?.modelo ?? ""} disabled={!perfil} required={!!perfil}
        onChange={(e) => { if (perfil) onChange({ ...perfil, modelo: e.target.value }); }}>
        <option value="">Selecione um modelo</option>
        {perfil?.modelo && !modelo && <option value={perfil.modelo} disabled>{perfil.modelo} (indisponível)</option>}
        {provedor?.modelos.map((m) => <option key={m.id} value={m.id} disabled={!m.idiomas.includes(idioma)}>
          {m.nome}{m.idiomas.includes(idioma) ? "" : " (idioma incompatível)"}
        </option>)}
      </select>
    </div>
    <div className="field">
      <label htmlFor={`voz-${papel}`}>Identificador da voz — {titulo}</label>
      <input id={`voz-${papel}`} value={perfil?.voice_id ?? ""} disabled={!perfil} required={!!perfil}
        maxLength={128} pattern="[A-Za-z0-9_\-]+" title="Use letras, números, hífen ou sublinhado." autoComplete="off" spellCheck={false} aria-describedby={`voz-ajuda-${papel}`}
        onChange={(e) => { if (perfil) onChange({ ...perfil, voice_id: e.target.value }); }} />
      <small id={`voz-ajuda-${papel}`} className="muted">Copie o ID da voz no provedor. Na Fish Audio, use o ID de referência.</small>
    </div>
    {perfil && <div className="voz-status">
      <p><span className={`badge ${chave ? "ok" : "warn"}`}>{chave ? "Chave cadastrada" : "Chave não cadastrada"}</span></p>
      {perfil.modelo && !compativel && <p className="error">Modelo incompatível com o idioma selecionado ou indisponível. Escolha outro modelo para este perfil.</p>}
      {alterado || perfil.idioma !== idioma
        ? <p className="muted">Perfil alterado: precisa de revalidação ao salvar.</p>
        : <p className={prontidao.pronto ? "muted" : "error"}>{prontidao.pronto ? "Configuração válida para uso." : prontidao.motivo ?? "Perfil pendente de validação."}</p>}
      <p className="muted">Recursos do modelo: {modelo?.recursos.length ? modelo.recursos.join(", ") : "nenhum recurso expressivo informado"}.</p>
    </div>}
    <p className="muted voz-help">Tom, ritmo, pausas e risadas: controles não ativos nesta versão.</p>
  </Card>;
}
