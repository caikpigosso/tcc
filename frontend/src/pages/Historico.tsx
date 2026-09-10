import { useEffect, useState } from "react";
import { api } from "@/api/client";
import type { MensagemOut, MetricasOut, PontoDiarioOut, SessaoOut, TendenciaOut } from "@/api/types";
import { Card, Stat } from "@/components/Card";

function fmt(iso: string) { return new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" }); }

/** "2026-09-10" → "10/09". Sem `new Date`: ele leria a data como UTC e, num fuso
 *  negativo como o de Campo Grande, mostraria o dia anterior. */
function diaCurto(dia: string) { const [, m, d] = dia.split("-"); return `${d}/${m}`; }
function diaLongo(dia: string) { const [a, m, d] = dia.split("-"); return `${d}/${m}/${a}`; }

const JANELAS = [7, 30, 90];

// Geometria do gráfico. O SVG é desenhado nessas medidas e depois escalado por
// CSS (`width: 100%`), então cabe tanto no painel largo quanto no celular.
const LARGURA = 720, MARGEM = 10;
const ALT_VOLUME = 104, ALT_CORRECOES = 28, ESPACO = 12, ALT_EIXO = 16;
const ALTURA = MARGEM + ALT_VOLUME + ESPACO + ALT_CORRECOES + ALT_EIXO;

function GraficoVolume({ serie }: { serie: PontoDiarioOut[] }) {
  const passo = (LARGURA - MARGEM * 2) / serie.length;
  const largura = Math.max(1, passo - Math.min(3, passo * 0.3));
  const maxVolume = Math.max(1, ...serie.map((p) => p.mensagens_aluno));
  const maxCorrecoes = Math.max(1, ...serie.map((p) => p.correcoes));
  const baseVolume = MARGEM + ALT_VOLUME;
  const baseCorrecoes = baseVolume + ESPACO + ALT_CORRECOES;
  const marcos = [0, Math.floor((serie.length - 1) / 2), serie.length - 1];

  return (
    <figure className="grafico">
      <svg viewBox={`0 0 ${LARGURA} ${ALTURA}`} className="grafico-svg" role="img"
        aria-label={`Mensagens por dia de ${diaLongo(serie[0].dia)} a ${diaLongo(serie[serie.length - 1].dia)}`}>
        <line x1={MARGEM} y1={baseVolume} x2={LARGURA - MARGEM} y2={baseVolume} className="grafico-eixo" />
        <line x1={MARGEM} y1={baseCorrecoes} x2={LARGURA - MARGEM} y2={baseCorrecoes} className="grafico-eixo" />
        {serie.map((p, i) => {
          const x = MARGEM + i * passo + (passo - largura) / 2;
          const alturaTotal = (p.mensagens_aluno / maxVolume) * ALT_VOLUME;
          const alturaAudio = (p.audios_aluno / maxVolume) * ALT_VOLUME;
          const alturaCorrecao = (p.correcoes / maxCorrecoes) * ALT_CORRECOES;
          return (
            <g key={p.dia}>
              <title>
                {`${diaLongo(p.dia)}: ${p.mensagens_aluno} mensagem(ns), ${p.audios_aluno} em áudio, ${p.correcoes} correção(ões)`}
              </title>
              <rect className="barra-volume" x={x} y={baseVolume - alturaTotal} width={largura} height={alturaTotal} />
              <rect className="barra-audio" x={x} y={baseVolume - alturaAudio} width={largura} height={alturaAudio} />
              <rect className="barra-correcao" x={x} y={baseCorrecoes - alturaCorrecao} width={largura} height={alturaCorrecao} />
            </g>
          );
        })}
        {marcos.map((i) => (
          <text key={i} className="grafico-rotulo" y={ALTURA - 3}
            x={Math.min(LARGURA - MARGEM, Math.max(MARGEM, MARGEM + i * passo + passo / 2))}
            textAnchor={i === 0 ? "start" : i === serie.length - 1 ? "end" : "middle"}>
            {diaCurto(serie[i].dia)}
          </text>
        ))}
      </svg>
      <figcaption className="legenda muted">
        <span><i className="chave volume" /> mensagens por texto</span>
        <span><i className="chave audio" /> em áudio</span>
        <span><i className="chave correcao" /> correções recebidas</span>
      </figcaption>
    </figure>
  );
}

function Tendencia({ tendencia, amostraMinima }: { tendencia: TendenciaOut; amostraMinima: number }) {
  if (!tendencia.amostra_suficiente) {
    return (
      <p className="muted" style={{ margin: 0 }}>
        Para comparar as duas metades do período, cada uma precisa de pelo menos {amostraMinima} mensagens suas.
        Até lá a conta diria mais sobre o acaso do que sobre o seu inglês — hoje há {tendencia.anterior.mensagens_aluno} e {tendencia.recente.mensagens_aluno}.
      </p>
    );
  }
  const anterior = tendencia.anterior.taxa_por_100 ?? 0;
  const recente = tendencia.recente.taxa_por_100 ?? 0;
  const escala = Math.max(anterior, recente, 1);
  const variacao = tendencia.variacao_por_100 ?? 0;
  const melhorou = variacao < 0;
  const linhas: [string, string, number][] = [
    [`${diaCurto(tendencia.anterior.inicio)} a ${diaCurto(tendencia.anterior.fim)}`, "antes", anterior],
    [`${diaCurto(tendencia.recente.inicio)} a ${diaCurto(tendencia.recente.fim)}`, "agora", recente],
  ];
  return (
    <>
      {linhas.map(([periodo, marca, valor]) => (
        <div className="comparativo" key={marca}>
          <span className="muted comparativo-rotulo">{periodo}</span>
          <span className="barra"><span className={`barra-preenchida ${marca}`} style={{ width: `${(valor / escala) * 100}%` }} /></span>
          <strong className="comparativo-valor">{valor.toFixed(1)}</strong>
        </div>
      ))}
      <p className="muted" style={{ marginBottom: 0 }}>
        {variacao === 0
          ? "Mesma frequência de correção nas duas metades do período."
          : `${melhorou ? "Queda" : "Alta"} de ${Math.abs(variacao).toFixed(1)} correções por 100 mensagens — ${melhorou ? "você está sendo corrigido menos praticando o mesmo tanto." : "vale rever os pontos corrigidos com mais calma."}`}
      </p>
    </>
  );
}

function Metricas({ dados }: { dados: MetricasOut }) {
  const { taxa_correcao: taxa, tendencia } = dados;
  if (dados.mensagens_aluno === 0) {
    return (
      <p className="muted" style={{ margin: 0 }}>
        Ainda não há prática registrada entre {diaLongo(dados.inicio)} e {diaLongo(dados.fim)}.
        Converse com o tutor no WhatsApp e os números aparecem aqui.
      </p>
    );
  }
  const audio = dados.proporcao_audio === null ? 0 : Math.round(dados.proporcao_audio * 100);
  return (
    <>
      <div className="grid">
        <Stat rotulo="Mensagens suas" valor={dados.mensagens_aluno}
          detalhe={`${dados.audios_aluno} em áudio (${audio}%)`} />
        <Stat rotulo="Correções por 100 mensagens"
          valor={taxa.taxa_por_100 === null ? "—" : taxa.taxa_por_100.toFixed(1)}
          detalhe={taxa.amostra_suficiente
            ? `${taxa.correcoes} correções em ${taxa.mensagens_aluno} mensagens`
            : `faltam ${dados.amostra_minima - taxa.mensagens_aluno} mensagens para esta conta significar algo`} />
        <Stat rotulo="Dias praticados" valor={dados.dias_ativos} detalhe={`de ${dados.dias} dias`} />
        <Stat rotulo="Sequência atual" valor={`${dados.sequencia_atual} ${dados.sequencia_atual === 1 ? "dia" : "dias"}`}
          detalhe={`melhor do período: ${dados.melhor_sequencia}`} />
      </div>
      <GraficoVolume serie={dados.serie} />
      <h4 className="subtitulo">Está melhorando?</h4>
      <Tendencia tendencia={tendencia} amostraMinima={dados.amostra_minima} />
    </>
  );
}

export default function Historico() {
  const [sessoes, setSessoes] = useState<SessaoOut[]>([]);
  const [sel, setSel] = useState<string>("");
  const [msgs, setMsgs] = useState<MensagemOut[]>([]);
  const [dias, setDias] = useState(30);
  const [metricas, setMetricas] = useState<MetricasOut | null>(null);
  const [carregando, setCarregando] = useState(true);
  const [erro, setErro] = useState<string | null>(null);

  useEffect(() => { api.sessoes().then((s) => { setSessoes(s); if (s[0]) setSel(s[0].id); }).catch(() => undefined); }, []);
  useEffect(() => { if (sel) api.historico(sel).then(setMsgs).catch(() => setMsgs([])); }, [sel]);

  useEffect(() => {
    let atual = true;
    setCarregando(true);
    setErro(null);
    api.metricas(dias)
      .then((m) => { if (atual) setMetricas(m); })
      .catch((e: Error) => { if (atual) { setMetricas(null); setErro(e.message); } })
      .finally(() => { if (atual) setCarregando(false); });
    // Descarta a resposta que chegar depois de o aluno trocar de janela.
    return () => { atual = false; };
  }, [dias]);

  return (
    <>
      <h1>Histórico de Conversa</h1>
      <Card titulo="Seu progresso" acoes={
        <div className="field" style={{ marginBottom: 0 }}>
          <select aria-label="Período das métricas" value={dias} onChange={(e) => setDias(Number(e.target.value))}>
            {JANELAS.map((n) => <option key={n} value={n}>últimos {n} dias</option>)}
          </select>
        </div>
      }>
        {carregando && <p className="muted" style={{ margin: 0 }}>Carregando métricas…</p>}
        {!carregando && erro && <p className="error" style={{ margin: 0 }}>Não foi possível carregar as métricas: {erro}</p>}
        {!carregando && !erro && metricas && <Metricas dados={metricas} />}
      </Card>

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
