import { describe, expect, it, beforeEach, vi } from "vitest";
import { api, ApiError, auth, setOnUnauthorized } from "@/api/client";

function mockFetch(status: number, body: unknown) {
  globalThis.fetch = vi.fn(async () => ({
    ok: status >= 200 && status < 300,
    status,
    statusText: "x",
    json: async () => body,
  })) as unknown as typeof fetch;
}

describe("api client", () => {
  beforeEach(() => { auth.token = null; });

  it("injeta o JWT no header Authorization", async () => {
    auth.token = "abc";
    mockFetch(200, { id: "u1" });
    await api.me();
    const [, init] = (fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0] as [string, RequestInit];
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer abc");
  });

  it("converte erro em ApiError com detail", async () => {
    mockFetch(409, { detail: "E-mail já cadastrado." });
    await expect(api.register({ nome: "a", email: "a@b.c", telefone_whatsapp: "+5511999999999", senha: "12345678" }))
      .rejects.toMatchObject({ status: 409, message: "E-mail já cadastrado." } satisfies Partial<ApiError>);
  });

  it("em 401 limpa o token e chama o callback", async () => {
    auth.token = "expirado";
    const cb = vi.fn();
    setOnUnauthorized(cb);
    mockFetch(401, { detail: "Token expirado." });
    await expect(api.me()).rejects.toBeInstanceOf(ApiError);
    expect(auth.token).toBeNull();
    expect(cb).toHaveBeenCalledOnce();
  });
});
