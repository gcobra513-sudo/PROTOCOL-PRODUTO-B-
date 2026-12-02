/**
 * O que a tela MANDA pelo fio.
 *
 * ESTA É A CLASSE DE DEFEITO QUE NENHUMA OUTRA SUÍTE PEGA, e o `LEIAME.md`
 * do servidor já dizia isso com outras palavras: "o navegador mandando um
 * nome de campo que o servidor não espera". Os testes de `painel.ts` provam
 * o que a tela DIZ; os do servidor provam o que ele ACEITA. Entre os dois
 * havia um lugar sem teste, e é exatamente a tradução de nome de campo que
 * mora nele: no TypeScript o campo é `pedidoPor`, no corpo HTTP é
 * `pedido_por`, e nada conferia a tradução.
 *
 * Um erro aqui não daria erro: o servidor leria `corpo.get("pedido_por")`
 * como vazio, e apagaria a pessoa SEM REGISTRO DE QUEM MANDOU — que é o
 * mesmo defeito que a correção do I6 acabou de fechar do lado do servidor.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  apagarFiliado,
  enviarDocumentosDoSindicato,
  enviarPlanilha,
  registrarLeitura,
} from "./envio";

const RESPOSTA = {
  marcador: "abc", banco: {}, portao: 0, diario: 0, arquivos: 0,
  rol: 0, acervo: 0, logs: 0, email_conhecido: true, vestigios: [],
};

function fingirFetch(corpo: unknown = RESPOSTA, ok = true, status = 200) {
  const espia = vi.fn(async (_url: string, _opcoes: RequestInit) => ({
    ok,
    status,
    json: async () => corpo,
  }));
  vi.stubGlobal("fetch", espia);
  return espia;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("apagarFiliado, no fio", () => {
  it("manda os nomes de campo que o servidor lê", async () => {
    const espia = fingirFetch();
    await apagarFiliado("sind-x", "T0K3N", {
      cpf: "111.444.777-35",
      motivo: "pedido do titular",
      pedidoPor: "gestor@exemplo.invalid",
    });

    const [url, opcoes] = espia.mock.calls[0]!;
    expect(url).toContain("/api/entidade/sind-x/apagar");
    expect(opcoes.method).toBe("POST");
    const corpo = JSON.parse(String(opcoes.body));
    // snake_case, como o servidor lê. `pedidoPor` aqui apagaria sem autor.
    expect(Object.keys(corpo).sort()).toEqual(["cpf", "motivo", "pedido_por"]);
    expect(corpo.pedido_por).toBe("gestor@exemplo.invalid");
  });

  it("manda o token do gestor, sem o qual a rota é 401", async () => {
    const espia = fingirFetch();
    await apagarFiliado("sind-x", "T0K3N", {
      cpf: "111.444.777-35", motivo: "", pedidoPor: "g",
    });
    const [, opcoes] = espia.mock.calls[0]!;
    const cabecalhos = opcoes.headers as Record<string, string>;
    expect(cabecalhos.Authorization).toBe("Bearer T0K3N");
    expect(cabecalhos["Content-Type"]).toBe("application/json");
  });

  it("escapa o apelido da entidade na URL", async () => {
    const espia = fingirFetch();
    await apagarFiliado("a/b", "T", {
      cpf: "111.444.777-35", motivo: "", pedidoPor: "g",
    });
    const [url] = espia.mock.calls[0]!;
    expect(url).toContain("a%2Fb");
  });

  it("erro do servidor sobe como erro, nunca como apagamento feito", async () => {
    // O 503 do I6 ("não conseguimos registrar quem pediu") chega aqui. Se
    // isto devolvesse o corpo em vez de levantar, a tela diria que apagou.
    fingirFetch({ detail: { erro: "sem registro, não apagamos nada" } },
                false, 503);
    await expect(
      apagarFiliado("sind-x", "T", {
        cpf: "111.444.777-35", motivo: "", pedidoPor: "g",
      }),
    ).rejects.toThrow("sem registro");
  });
});

describe("registrarLeitura, no fio", () => {
  it("manda resultado, fatos e observação com os nomes que o servidor lê", async () => {
    // O que o gestor registra vira FATO. Um nome de campo errado aqui não
    // daria erro de rede: daria 422 para ele, ou — pior — um fato a menos.
    const espia = fingirFetch({ resultado: "lido", tipo: "sentenca", fatos: {} });
    await registrarLeitura("sind-x", "T0K3N", "abc.def", {
      resultado: "lido",
      fatos: { dispositivo: "procedente" },
      observacao: "página 3",
    });
    const [url, opcoes] = espia.mock.calls[0]!;
    expect(url).toContain("/api/entidade/sind-x/conferencia/abc.def");
    expect(opcoes.method).toBe("POST");
    const corpo = JSON.parse(String(opcoes.body));
    expect(Object.keys(corpo).sort()).toEqual(["fatos", "observacao", "resultado"]);
    expect(corpo.fatos).toEqual({ dispositivo: "procedente" });
    expect((opcoes.headers as Record<string, string>).Authorization).toBe(
      "Bearer T0K3N",
    );
  });

  it("recusa do servidor sobe com os PROBLEMAS, para o gestor saber o que corrigir", async () => {
    fingirFetch(
      { detail: { erro: "leitura não registrada",
                  problemas: ["a data do trânsito em julgado está no futuro"] } },
      false, 422);
    await expect(
      registrarLeitura("sind-x", "T", "abc.def", {
        resultado: "lido", fatos: {}, observacao: "",
      }),
    ).rejects.toThrow("no futuro");
  });
});

describe("o envio do sindicato, no fio", () => {
  const ARQ = new File(["cpf;nome\r\n"], "base.csv", { type: "text/csv" });

  it("a planilha vai no campo `arquivo`, e a prévia NÃO manda confirmação", async () => {
    // Mandar `confirmar` na primeira etapa gravaria sem o gestor ter visto
    // nada — a prévia existe exatamente para isso não acontecer.
    const espia = fingirFetch({ sha256: "abc", gravado: false });
    await enviarPlanilha("sind-x", "T0K3N", ARQ);
    const [url, opcoes] = espia.mock.calls[0]!;
    expect(url).toContain("/api/entidade/sind-x/planilha");
    const corpo = opcoes.body as FormData;
    expect(corpo.get("arquivo")).toBeInstanceOf(File);
    expect(corpo.get("confirmar")).toBe("");
    // SEM Content-Type à mão: é o navegador que escreve o limite do
    // multipart, e fixá-lo aqui faria o servidor não achar o arquivo.
    expect(Object.keys(opcoes.headers as object)).toEqual(["Authorization"]);
  });

  it("a confirmação leva a impressão digital do arquivo conferido", async () => {
    const espia = fingirFetch({ sha256: "abc", gravado: true });
    await enviarPlanilha("sind-x", "T", ARQ, "abc");
    expect((espia.mock.calls[0]![1].body as FormData).get("confirmar")).toBe("abc");
  });

  it("os documentos vão TODOS no campo `arquivos`", async () => {
    const espia = fingirFetch({ sha256: "x", gravado: false, sobraram: [] });
    await enviarDocumentosDoSindicato("sind-x", "T", [ARQ, ARQ]);
    const [url, opcoes] = espia.mock.calls[0]!;
    expect(url).toContain("/api/entidade/sind-x/documentos-do-sindicato");
    expect((opcoes.body as FormData).getAll("arquivos")).toHaveLength(2);
  });

  it("recusa da planilha sobe com os problemas do arquivo", async () => {
    fingirFetch({ detail: { erro: "a planilha não pôde ser usada",
                            problemas: ["base.csv não tem coluna de CPF"] } },
                false, 422);
    await expect(enviarPlanilha("sind-x", "T", ARQ)).rejects.toThrow("coluna de CPF");
  });
});

describe("resposta de erro que a página não lê", () => {
  // Achado ao proibir cache nas respostas da API (auditoria, h6-6): sem
  // cache, uma resposta cujo corpo ninguém lê fica EM ABERTO no navegador —
  // a conexão presa, a aba "carregando". Quem não vai ler o corpo, descarta.
  // Com servidor declarado: sem ele estas funções nem chegam a pedir.
  const comServidor = async () => {
    vi.stubEnv("VITE_API", "http://api.exemplo.invalid");
    vi.resetModules();
    return import("./envio");
  };
  const comResposta = (ok: boolean) => {
    const cancelar = vi.fn(async () => undefined);
    vi.stubGlobal("fetch", vi.fn(async () => ({
      ok, status: ok ? 200 : 404, json: async () => ({ apelido: "x", nome: "X" }),
      body: { cancel: cancelar },
    })));
    return cancelar;
  };

  it("sindicato que não existe: devolve nulo e descarta o corpo", async () => {
    const api = await comServidor();
    const cancelar = comResposta(false);
    expect(await api.verEntidade("nao-existe")).toBeNull();
    expect(cancelar).toHaveBeenCalledTimes(1);
  });

  it("papéis que o servidor não disse: nulo, e descarta o corpo", async () => {
    const api = await comServidor();
    const cancelar = comResposta(false);
    expect(await api.verPapeis("t")).toBeNull();
    expect(cancelar).toHaveBeenCalledTimes(1);
  });

  it("sair não lê a resposta — e por isso a descarta", async () => {
    const api = await comServidor();
    const cancelar = comResposta(true);
    await api.sair("t");
    expect(cancelar).toHaveBeenCalledTimes(1);
  });

  it("resposta boa é lida, não descartada", async () => {
    const api = await comServidor();
    const cancelar = comResposta(true);
    expect((await api.verEntidade("x"))?.nome).toBe("X");
    expect(cancelar).not.toHaveBeenCalled();
  });
});

describe("continuar conectado: retomar a conta", () => {
  it("dois pedidos ao mesmo tempo viram UM — a lembrança vale uma vez só", async () => {
    const { retomarConta } = await import("./envio");
    let chamadas = 0;
    const original = globalThis.fetch;
    globalThis.fetch = (async () => {
      chamadas += 1;
      await new Promise((r) => setTimeout(r, 5));
      return new Response(
        JSON.stringify({ token: "t", entidade: "demo", nome: "S", verificada: true }),
        { status: 200 },
      );
    }) as typeof fetch;
    try {
      const [a, b] = await Promise.all([retomarConta("11144477735"), retomarConta("11144477735")]);
      expect(chamadas).toBe(1);
      expect(a).toEqual(b);
      expect(a.token).toBe("t");
      await retomarConta("11144477735");
      expect(chamadas).toBe(2);
    } finally {
      globalThis.fetch = original;
    }
  });
});

describe("minhasAcoes — com quem está o caso", () => {
  it("entrega os encaminhamentos que o servidor mandou, com a procuração", async () => {
    // O cartão "Com quem está o seu caso" lê daqui. A lista era descartada
    // nesta função, e o cartão nunca aparecia (achado em 01/12/2026).
    const caso = {
      acao: "ACAO-1", rotulo: "Ação de exemplo", escritorio: "Escritório de Exemplo (fictício)",
      contato: "", situacao: "RECEBIDO", faltam: [], encaminhado_em: "2026-12-01T00:00:00+00:00",
      procuracao: true,
    };
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ encaminhamentos: [caso] }), { status: 200 })));
    const { minhasAcoes } = await import("./envio");
    const dados = await minhasAcoes("token");
    expect(dados.encaminhamentos).toEqual([caso]);
    vi.unstubAllGlobals();
  });
});

describe("o link de entrada", () => {
  it("só reconhece o segredo na forma certa, depois do #", async () => {
    const { segredoDoLink } = await import("./envio");
    const segredo = "a".repeat(43);
    expect(segredoDoLink(`#entrar=${segredo}`)).toBe(segredo);
    for (const torto of ["", "#entrar=", "#entrar=curto", `#outra=${segredo}`, `#entrar=${segredo}&x=1`,
                         `#entrar=${"a".repeat(42)}<`, `entrar=${segredo}`]) {
      expect(segredoDoLink(torto)).toBe("");
    }
  });
});
