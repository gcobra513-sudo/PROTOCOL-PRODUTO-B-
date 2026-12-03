/**
 * As teses acompanhadas, ditas a quem vai propor a ação.
 *
 * O servidor manda a situação em código e o alcance em três contagens. Aqui
 * isso vira palavra — e o cuidado é um só: o número é uma SIMULAÇÃO, e a
 * frase tem de dizer "poderiam", nunca "podem".
 */
import { describe, expect, it } from "vitest";

import { alcanceEmPalavras, emQuePeEsta, haQuanto, rotuloDaSituacaoDaTese, saudacao, tesesJuntas } from "./teses";

const tese = {
  id: "T", tipo: "tema", rotulo: "STJ, Tema 9.001", tribunal: "STJ", situacao: "julgado",
  data: "2026-11-20", questao: "", tese: "", fonte: "", conferida: false,
  poderiam: 12, dependem: 30, fora: 3,
};

describe("a saudação do painel", () => {
  it("muda com a hora de quem lê", () => {
    expect(saudacao(new Date(2026, 10, 27, 8))).toBe("Bom dia");
    expect(saudacao(new Date(2026, 10, 27, 14))).toBe("Boa tarde");
    expect(saudacao(new Date(2026, 10, 27, 20))).toBe("Boa noite");
    expect(saudacao(new Date(2026, 10, 27, 3))).toBe("Boa noite");
  });
});

describe("a situação de uma tese", () => {
  it("em palavras de quem acompanha tribunal", () => {
    expect(rotuloDaSituacaoDaTese(tese)).toBe("Julgado");
    expect(rotuloDaSituacaoDaTese({ ...tese, situacao: "afetado" })).toBe("Vai ser julgado");
    expect(rotuloDaSituacaoDaTese({ ...tese, situacao: "a_conferir" })).toBe("Situação a conferir");
    expect(rotuloDaSituacaoDaTese({ ...tese, tipo: "acao", situacao: "transitado_em_julgado" })).toBe("Ação com trânsito em julgado");
  });
  it("código que a tela não conhece não vira rótulo inventado", () => {
    expect(rotuloDaSituacaoDaTese({ ...tese, situacao: "xyz" })).toBe("");
  });
});

describe("o alcance de uma tese na base", () => {
  it("não conferida: é simulação, e a frase diz 'poderiam'", () => {
    expect(alcanceEmPalavras(tese)).toBe(
      "Se for conferida por advogado: 12 pessoas poderiam, 30 dependem de alguma conferência e 3 ficam de fora.",
    );
  });
  it("conferida: já vale, e a frase diz 'podem'", () => {
    expect(alcanceEmPalavras({ ...tese, conferida: true })).toBe(
      "Conferida por advogado: 12 pessoas podem, 30 dependem de alguma conferência e 3 ficam de fora.",
    );
  });
  it("tema que ainda vai ser julgado não promete nada", () => {
    expect(alcanceEmPalavras({ ...tese, situacao: "afetado", poderiam: 0, dependem: 45, fora: 0 })).toBe(
      "Ainda não há tese. 45 pessoas são da carreira que o tema alcança.",
    );
  });
  it("base vazia é dita, não contada em zeros", () => {
    expect(alcanceEmPalavras({ ...tese, poderiam: 0, dependem: 0, fora: 0 })).toBe(
      "Ninguém da base é alcançado por enquanto.",
    );
  });
});

describe("as teses de vários sindicatos, juntas numa lista só", () => {
  const de = (id: string, extra = {}) => ({ ...tese, id, ...extra });
  const sindicatos = [
    { entidade: "a", nome: "Sindicato A", teses: [de("T1", { poderiam: 5, dependem: 37, fora: 0 }), de("ACAO", { tipo: "acao", data: "", situacao: "transitado_em_julgado", conferida: true, poderiam: 4, dependem: 1, fora: 2 })] },
    { entidade: "b", nome: "Sindicato B", teses: [de("T1", { poderiam: 0, dependem: 8, fora: 0 }), de("T2", { situacao: "afetado", data: "2026-11-15", poderiam: 0, dependem: 8, fora: 0 })] },
  ];

  it("a mesma tese em dois sindicatos vira UMA linha, com a soma e a divisão", () => {
    const t1 = tesesJuntas(sindicatos).find((t) => t.id === "T1")!;
    expect([t1.poderiam, t1.dependem]).toEqual([5, 45]);
    expect(t1.porSindicato).toMatchObject([
      { entidade: "a", nome: "Sindicato A", poderiam: 5, dependem: 37, fora: 0 },
      { entidade: "b", nome: "Sindicato B", poderiam: 0, dependem: 8, fora: 0 },
    ]);
  });

  it("a conferência é de cada sindicato: a linha só é 'conferida' se for em todos", () => {
    const tese = sindicatos[0]!.teses!.find((t) => t.id === "T1")!;
    const juntas = tesesJuntas([
      { entidade: "a", nome: "A", teses: [{ ...tese, conferida: true, conferida_por: "Escritório X" }] },
      { entidade: "b", nome: "B", teses: [{ ...tese, conferida: false, pode_conferir: true }] },
    ]);
    expect(juntas[0]!.conferida).toBe(false);
    expect(juntas[0]!.porSindicato.map((x) => [x.conferida, x.conferida_por, x.pode_conferir])).toEqual([
      [true, "Escritório X", false],
      [false, "", true],
    ]);
  });

  it("o que tem data mais recente vem primeiro; o que não tem data, por último", () => {
    expect(tesesJuntas(sindicatos).map((t) => t.id)).toEqual(["T1", "T2", "ACAO"]);
  });

  it("sem sindicato nenhum, lista vazia", () => {
    expect(tesesJuntas([])).toEqual([]);
    expect(tesesJuntas([{ entidade: "a", nome: "A" }])).toEqual([]);
  });
});

describe("há quanto tempo", () => {
  const hoje = new Date(2026, 10, 27, 10);
  it("em palavras curtas", () => {
    expect(haQuanto("2026-11-27", hoje)).toBe("hoje");
    expect(haQuanto("2026-11-26", hoje)).toBe("ontem");
    expect(haQuanto("2026-11-15", hoje)).toBe("há 12 dias");
  });
  it("data que não se lê, ou no futuro, não vira palavra", () => {
    expect(haQuanto("", hoje)).toBe("");
    expect(haQuanto("2027-01-01", hoje)).toBe("");
  });
});

describe("em que pé está, contando o que o tribunal publicou", () => {
  const hoje = new Date(2026, 10, 28, 10);
  const base = { tipo: "tema", tribunal: "STJ", situacao: "afetado", data: "2024-12-18" };
  const lido = { situacao: "Mérito Julgado", decidido: true, julgado_em: "2026-11-27",
    afetado_em: "2024-12-18", lido_em: "2026-11-28T06:00:00+00:00", fonte: "x", frase: "" };

  it("sem leitura do tribunal, vale o catálogo", () => {
    expect(emQuePeEsta(base, hoje)).toEqual({ texto: "Vai ser julgado", aAtualizar: false });
    expect(emQuePeEsta({ ...base, situacao: "julgado", data: "2026-11-27" }, hoje))
      .toEqual({ texto: "Julgado ontem", aAtualizar: false });
  });

  it("o tribunal julgou e o catálogo não sabe: diz o que o tribunal diz, e que falta atualizar", () => {
    expect(emQuePeEsta({ ...base, no_tribunal: { ...lido, diverge: true } }, hoje))
      .toEqual({ texto: "Julgado ontem no STJ", aAtualizar: true });
  });

  it("tribunal de nome comprido vira 'no tribunal': o nome já está no título da linha", () => {
    const longo = { ...base, tribunal: "Tribunal de Exemplo (FICTÍCIO)", no_tribunal: { ...lido, diverge: true } };
    expect(emQuePeEsta(longo, hoje).texto).toBe("Julgado ontem no tribunal");
    const nt = { ...lido, situacao: "Em Julgamento", decidido: false, julgado_em: "", diverge: true };
    expect(emQuePeEsta({ ...longo, no_tribunal: nt }, hoje).texto).toBe("No tribunal: Em Julgamento");
  });

  it("divergência que não é julgamento mostra a palavra do tribunal", () => {
    const nt = { ...lido, situacao: "Em Julgamento", decidido: false, julgado_em: "", diverge: true };
    expect(emQuePeEsta({ ...base, no_tribunal: nt }, hoje))
      .toEqual({ texto: "No STJ: Em Julgamento", aAtualizar: true });
  });

  it("quando batem, vale o catálogo, sem alarme", () => {
    expect(emQuePeEsta({ ...base, no_tribunal: { ...lido, diverge: false } }, hoje).aAtualizar)
      .toBe(false);
  });
});

describe("o tamanho da carreira, no cartão do radar", () => {
  it("diz o total e só as situações que existem", async () => {
    const { tamanhoDaCarreira } = await import("./teses");
    expect(tamanhoDaCarreira({ total: 1240, ativo: 300, aposentado: 812, pensionista: 128, sem_situacao: 0 }))
      .toBe("1.240 pessoas: 812 aposentados, 300 ativos, 128 pensionistas");
    expect(tamanhoDaCarreira({ total: 1, ativo: 0, aposentado: 1, pensionista: 0, sem_situacao: 0 }))
      .toBe("1 pessoa: 1 aposentado");
    expect(tamanhoDaCarreira({ total: 42, ativo: 0, aposentado: 0, pensionista: 0, sem_situacao: 42 }))
      .toBe("42 pessoas: 42 sem a situação no cadastro");
  });
});
