import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "@/App";
import { auth } from "@/api/client";
import type { ConfiguracaoVoz, VozOut } from "@/api/types";

const configuracao = {
  ativo: true,
  materno: { provedor: "elevenlabs", modelo: "eleven_multilingual_v2", voice_id: "voz-nativa", idioma: "pt-BR" },
  alvo: { provedor: "elevenlabs", modelo: "eleven_v3", voice_id: "voz-pratica", idioma: "en" },
  agentes: { tutor: "bilingue", apoio: "materno", correcao: "materno" },
} satisfies ConfiguracaoVoz;
const resposta: VozOut = {
  idioma_materno: "pt-BR", idioma_alvo: "en", configuracao,
  prontidao: { materno: { pronto: true, motivo: null }, alvo: { pronto: true, motivo: null } },
};
const catalogo = {
  idiomas: [{ codigo: "pt-BR", nome: "Português (Brasil)" }, { codigo: "en", nome: "Inglês" }, { codigo: "ja", nome: "Japonês" }],
  provedores: [
    { id: "elevenlabs", nome: "ElevenLabs", modelos: [
      { id: "eleven_multilingual_v2", nome: "Multilingual v2", idiomas: ["pt-BR", "en"], recursos: [] },
      { id: "eleven_v3", nome: "Eleven v3", idiomas: ["pt-BR", "en", "ja"], recursos: ["tom", "pausas"] },
    ] },
    { id: "fishaudio", nome: "Fish Audio", modelos: [
      { id: "s2-pro", nome: "S2 Pro", idiomas: ["pt-BR", "en", "ja"], recursos: ["tom"] },
    ] },
  ],
};
let carga: VozOut = resposta;
let statusSalvar = 200;
let statusCarga = 200;
let ultimaGravacao: unknown;
let requisicoes: string[];

beforeEach(() => {
  auth.token = "sessao-de-teste";
  window.history.replaceState({}, "", "/voz");
  carga = resposta;
  statusSalvar = 200;
  statusCarga = 200;
  ultimaGravacao = undefined;
  requisicoes = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const caminho = String(input);
    requisicoes.push(`${init?.method} ${caminho}`);
    if (caminho.endsWith("/me")) return Response.json({ id: "aluno", nome: "Ana", idioma_materno: "pt-BR", idioma_alvo: "en" });
    if (caminho.endsWith("/voz/catalogo")) return Response.json(catalogo);
    if (caminho.endsWith("/tokens")) return Response.json([
      { provedor: "elevenlabs", ativo: true, ultimos4: "1234", atualizado_em: null },
      { provedor: "fishaudio", ativo: false, ultimos4: null, atualizado_em: null },
    ]);
    if (caminho.endsWith("/voz") && init?.method === "PUT") {
      ultimaGravacao = typeof init.body === "string" ? JSON.parse(init.body) : undefined;
      if (statusSalvar !== 200) return Response.json({ detail: "Provedor indisponível. Tente novamente." }, { status: statusSalvar });
      carga = { ...resposta, configuracao: { ...configuracao, alvo: { ...configuracao.alvo, voice_id: "nova-voz" } } };
      return Response.json(carga);
    }
    if (caminho.endsWith("/voz")) return statusCarga === 200 ? Response.json(carga) : Response.json({ detail: "Preferências indisponíveis." }, { status: statusCarga });
    return Response.json({ detail: "Rota inesperada" }, { status: 404 });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function abrir() {
  render(<App />);
  await screen.findByRole("heading", { name: "Voz e idiomas" });
  await screen.findByLabelText("Identificador da voz — idioma nativo");
}

describe("Voz e idiomas", () => {
  it("carrega perfis independentes do mesmo provedor e os status sem revelar chaves", async () => {
    await abrir();
    expect(screen.getByLabelText("Modelo — idioma nativo")).toHaveValue("eleven_multilingual_v2");
    expect(screen.getByLabelText("Modelo — idioma em aprendizado")).toHaveValue("eleven_v3");
    expect(screen.getByLabelText("Identificador da voz — idioma nativo")).toHaveValue("voz-nativa");
    expect(screen.getByLabelText("Tutor")).toHaveValue("bilingue");
    expect(screen.getByRole("link", { name: "Gerenciar chaves" })).toHaveAttribute("href", "/tokens");
    expect(screen.getAllByText(/Chave cadastrada/).length).toBeGreaterThan(0);
    expect(screen.getByText(/Síntese não testada/)).toBeInTheDocument();
    expect(requisicoes.every((r) => r.startsWith("GET"))).toBe(true);
  });

  it("salva escolhas exatas e recarrega o valor persistido sem gerar áudio", async () => {
    await abrir();
    fireEvent.change(screen.getByLabelText("Identificador da voz — idioma em aprendizado"), { target: { value: "nova-voz" } });
    fireEvent.click(screen.getByRole("button", { name: "Salvar preferências" }));
    await screen.findByText(/Preferências salvas/);
    expect(ultimaGravacao).toEqual({ idioma_materno: "pt-BR", idioma_alvo: "en", configuracao: { ...configuracao, alvo: { ...configuracao.alvo, voice_id: "nova-voz" } } });
    cleanup();
    await abrir();
    expect(screen.getByLabelText("Identificador da voz — idioma em aprendizado")).toHaveValue("nova-voz");
    expect(requisicoes.filter((r) => r.startsWith("PUT"))).toEqual(["PUT /api/v1/voz"]);
    expect(requisicoes.some((r) => /synthesize|tts|audio/.test(r))).toBe(false);
  });

  it("preserva a edição se a validação do provedor falhar", async () => {
    statusSalvar = 502;
    await abrir();
    fireEvent.change(screen.getByLabelText("Identificador da voz — idioma em aprendizado"), { target: { value: "minha-edicao" } });
    fireEvent.click(screen.getByRole("button", { name: "Salvar preferências" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Provedor indisponível");
    expect(screen.getByLabelText("Identificador da voz — idioma em aprendizado")).toHaveValue("minha-edicao");
    expect(screen.queryByText(/Preferências salvas/)).not.toBeInTheDocument();
  });

  it("sinaliza idioma alterado e impede modelo incompatível sem substituir a voz", async () => {
    await abrir();
    fireEvent.change(screen.getByLabelText("Idioma nativo"), { target: { value: "ja" } });
    expect(screen.getByLabelText("Modelo — idioma nativo")).toHaveValue("eleven_multilingual_v2");
    expect(screen.getByLabelText("Identificador da voz — idioma nativo")).toHaveValue("voz-nativa");
    expect(await screen.findByText(/Modelo incompatível com o idioma selecionado/)).toBeInTheDocument();
    expect(within(screen.getByLabelText("Modelo — idioma nativo")).getByRole("option", { name: /Multilingual v2/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Salvar preferências" })).toBeDisabled();
  });

  it("permite desativar o modo mantendo os dois perfis", async () => {
    await abrir();
    fireEvent.click(screen.getByRole("switch", { name: "Ativar modo bilíngue" }));
    expect(screen.getByText(/fluxo legado/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Salvar preferências" }));
    await waitFor(() => expect(ultimaGravacao).toMatchObject({ configuracao: { ativo: false } }));
  });

  it("carrega o aluno legado com perfis vazios sem selecionar vozes por conta própria", async () => {
    carga = { ...carga, configuracao: { ...carga.configuracao, ativo: false, materno: null, alvo: null } };
    await abrir();
    expect(screen.getByRole("switch", { name: "Ativar modo bilíngue" })).not.toBeChecked();
    expect(screen.getByLabelText("Provedor — idioma nativo")).toHaveValue("");
    expect(screen.getByLabelText("Provedor — idioma em aprendizado")).toHaveValue("");
    expect(screen.getByLabelText("Identificador da voz — idioma nativo")).toBeDisabled();
  });

  it("permite trocar só um perfil para Fish Audio e avisa da chave ausente", async () => {
    await abrir();
    fireEvent.change(screen.getByLabelText("Provedor — idioma em aprendizado"), { target: { value: "fishaudio" } });
    expect(screen.getByLabelText("Modelo — idioma em aprendizado")).toHaveValue("");
    expect(screen.getByLabelText("Identificador da voz — idioma em aprendizado")).toHaveValue("");
    expect(screen.getByLabelText("Identificador da voz — idioma nativo")).toHaveValue("voz-nativa");
    expect(screen.getByText("Chave não cadastrada")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Modelo — idioma em aprendizado"), { target: { value: "s2-pro" } });
    fireEvent.change(screen.getByLabelText("Identificador da voz — idioma em aprendizado"), { target: { value: "referencia-fish" } });
    fireEvent.change(screen.getByLabelText("Apoio"), { target: { value: "alvo" } });
    fireEvent.click(screen.getByRole("button", { name: "Salvar preferências" }));
    await waitFor(() => expect(ultimaGravacao).toMatchObject({ configuracao: {
      materno: { provedor: "elevenlabs", voice_id: "voz-nativa" },
      alvo: { provedor: "fishaudio", modelo: "s2-pro", voice_id: "referencia-fish", idioma: "en" },
      agentes: { apoio: "alvo" },
    } }));
  });

  it("oferece recarga após falha inicial sem liberar um formulário incompleto", async () => {
    statusCarga = 503;
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Preferências indisponíveis");
    expect(screen.queryByRole("button", { name: "Salvar preferências" })).not.toBeInTheDocument();
    statusCarga = 200;
    fireEvent.click(screen.getByRole("button", { name: "Tentar novamente" }));
    await screen.findByLabelText("Identificador da voz — idioma nativo");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
