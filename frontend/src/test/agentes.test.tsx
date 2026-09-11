import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "@/App";
import { auth } from "@/api/client";

const configuracao = { ativo: false, materno: null, alvo: null, agentes: { tutor: "alvo", apoio: "materno", correcao: "materno" } };
const agentes = [
  { id: "ana", nome: "Ana", identificador: "ana", idioma: "en", tipo: "estudo", ativo: true, configuracao_voz: configuracao },
  { id: "leo", nome: "Léo", identificador: "leo", idioma: "es", tipo: "estudo", ativo: true, configuracao_voz: configuracao },
];
let gravacao: unknown;
let falha = false;

beforeEach(() => {
  auth.token = "teste";
  gravacao = undefined;
  falha = false;
  window.history.replaceState({}, "", "/agentes");
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith("/me")) return Response.json({ id: "aluno", nome: "Aluno", idioma_materno: "pt-BR", idioma_alvo: "en" });
    if (url.endsWith("/voz/catalogo")) return Response.json({ idiomas: [{ codigo: "en", nome: "Inglês" }, { codigo: "es", nome: "Espanhol" }, { codigo: "pt-BR", nome: "Português" }], provedores: [] });
    if (url.endsWith("/tokens")) return Response.json([]);
    if (url.endsWith("/agentes/roteamento")) return Response.json({ canal: "whatsapp", agente_ativo_id: "ana", versao: 1, convite: null });
    if (url.endsWith("/agentes") && init?.method === "POST") {
      gravacao = typeof init.body === "string" ? JSON.parse(init.body) : null;
      return falha ? Response.json({ detail: "Identificador já cadastrado." }, { status: 409 }) : Response.json({ ...agentes[0], id: "novo", nome: "Bia" }, { status: 201 });
    }
    if (url.endsWith("/agentes")) return Response.json(agentes);
    return Response.json({ detail: "Não encontrado" }, { status: 404 });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("cadastra professor com idioma próprio e sem iniciar contato", async () => {
  render(<App />);
  await screen.findByRole("heading", { name: "Agentes de estudo" });
  fireEvent.click(await screen.findByRole("button", { name: "Novo agente" }));
  fireEvent.change(screen.getByLabelText("Nome do agente"), { target: { value: "Bia" } });
  fireEvent.change(screen.getByLabelText("Identificador"), { target: { value: "bia" } });
  fireEvent.change(screen.getByLabelText("Idioma de estudo"), { target: { value: "es" } });
  fireEvent.click(screen.getByRole("button", { name: "Salvar agente" }));
  await waitFor(() => expect(gravacao).toMatchObject({ nome: "Bia", identificador: "bia", idioma: "es" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Nenhuma mensagem foi enviada");
});

it("preserva o formulário quando o cadastro falha", async () => {
  falha = true;
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Novo agente" }));
  fireEvent.change(screen.getByLabelText("Nome do agente"), { target: { value: "Bia" } });
  fireEvent.change(screen.getByLabelText("Identificador"), { target: { value: "ana" } });
  fireEvent.click(screen.getByRole("button", { name: "Salvar agente" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Identificador já cadastrado");
  expect(screen.getByLabelText("Nome do agente")).toHaveValue("Bia");
});
