/**
 * A senha, conferida na tela antes de ir ao servidor.
 *
 * O servidor confere de novo — a tela não é defesa. Ela existe para a pessoa
 * saber, enquanto digita, o que falta, em vez de preencher tudo e levar um
 * "não" no fim. As regras são as do servidor (`servidor/contas.py`).
 */
import { describe, expect, it } from "vitest";

import { problemasDaSenha, SENHA_MINIMA } from "./conta";

describe("a senha, na tela", () => {
  it("o que serve: comprimento, e pode ser uma frase", () => {
    expect(problemasDaSenha("meu neto pedro")).toEqual([]);
    expect(problemasDaSenha("cavalo-azul-2026")).toEqual([]);
  });

  it("curta diz quantos caracteres faltam", () => {
    expect(SENHA_MINIMA).toBe(10);
    expect(problemasDaSenha("abc")).toEqual(["Faltam 7 caracteres (o mínimo é 10)."]);
    expect(problemasDaSenha("123456789")).toEqual(["Falta 1 caractere (o mínimo é 10)."]);
  });

  it("vazia não reclama: a pessoa ainda não começou", () => {
    expect(problemasDaSenha("")).toEqual([]);
  });

  it("só espaço não conta como caractere", () => {
    expect(problemasDaSenha("          ")).toEqual(["Faltam 10 caracteres (o mínimo é 10)."]);
  });

  it("repetição de um caractere só não serve", () => {
    expect(problemasDaSenha("aaaaaaaaaaaa")).toEqual(["Use mais variedade: esta é fácil de adivinhar."]);
  });
});
