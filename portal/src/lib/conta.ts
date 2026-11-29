/** A senha, conferida na tela. As regras são as de `servidor/contas.py`; o
 *  servidor confere de novo, e é ele quem decide. */
export const SENHA_MINIMA = 10;

export function problemasDaSenha(senha: string): string[] {
  if (!senha) return [];
  const faltam = SENHA_MINIMA - senha.trim().length;
  if (faltam > 0) {
    return [
      `${faltam === 1 ? "Falta 1 caractere" : `Faltam ${faltam} caracteres`} (o mínimo é ${SENHA_MINIMA}).`,
    ];
  }
  if (new Set(senha.trim().toLowerCase()).size < 4) {
    return ["Use mais variedade: esta é fácil de adivinhar."];
  }
  return [];
}
