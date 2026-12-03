/**
 * As teses acompanhadas, em palavras.
 *
 * O alcance vem do servidor como três contagens, e é uma SIMULAÇÃO: quantas
 * pessoas teriam o caminho aberto se a tese fosse conferida por advogado.
 * Por isso a frase diz "poderiam" enquanto ninguém conferiu, e só diz
 * "podem" depois — a diferença entre as duas palavras é a regra do produto.
 */
import type { Tese } from "./envio";

export function saudacao(agora: Date): string {
  const h = agora.getHours();
  if (h >= 5 && h < 12) return "Bom dia";
  if (h >= 12 && h < 18) return "Boa tarde";
  return "Boa noite";
}

const DO_TEMA: Record<string, string> = {
  julgado: "Julgado",
  afetado: "Vai ser julgado",
  a_conferir: "Situação a conferir",
};
const DA_ACAO: Record<string, string> = {
  transitado_em_julgado: "Ação com trânsito em julgado",
  em_andamento: "Ação em andamento",
};

/** Vazio para o código que a tela não conhece. */
export function rotuloDaSituacaoDaTese(t: Pick<Tese, "tipo" | "situacao">): string {
  return (t.tipo === "acao" ? DA_ACAO : DO_TEMA)[t.situacao] ?? "";
}

const pessoas = (n: number, um: string, muitos: string) =>
  `${n} ${n === 1 ? `pessoa ${um}` : `pessoas ${muitos}`}`;

export function alcanceEmPalavras(
  t: Pick<Tese, "tipo" | "situacao" | "conferida" | "poderiam" | "dependem" | "fora">,
): string {
  if (t.poderiam + t.dependem + t.fora === 0) return "Ninguém da base é alcançado por enquanto.";
  if (t.tipo === "tema" && t.situacao === "afetado") {
    return `Ainda não há tese. ${pessoas(t.dependem, "é", "são")} da carreira que o tema alcança.`;
  }
  const abre = t.conferida ? "Conferida por advogado:" : "Se for conferida por advogado:";
  const verbo = t.conferida ? ["pode", "podem"] : ["poderia", "poderiam"];
  return (
    `${abre} ${pessoas(t.poderiam, verbo[0]!, verbo[1]!)}, ` +
    `${t.dependem} ${t.dependem === 1 ? "depende" : "dependem"} de alguma conferência e ` +
    `${t.fora} ${t.fora === 1 ? "fica" : "ficam"} de fora.`
  );
}


// ------------------------------------------- vários sindicatos, uma lista

export interface TeseJunta extends Tese {
  /** Como a soma se divide: um item por sindicato que tem esta tese. */
  porSindicato: {
    entidade: string; nome: string; poderiam: number; dependem: number; fora: number;
    /** A conferência é de CADA sindicato: conferir num não confere no outro. */
    conferida: boolean; conferida_por: string; conferida_em: string;
    pode_conferir: boolean; pode_desfazer: boolean; por_que_nao: string;
    /** Tema incluído pelo portal neste sindicato: por quem, e se dá para retirar. */
    incluida_por: string; pode_retirar: boolean;
  }[];
}

/** As teses de todos os sindicatos do escritório, UMA LINHA POR TESE.
 *
 *  Cada sindicato traz as teses da carreira dele, e a mesma tese aparece em
 *  mais de um. Mostrar uma lista por sindicato fazia o escritório ler o
 *  mesmo tema várias vezes para somar de cabeça — e a pergunta dele é uma
 *  só: "este julgamento alcança quantas pessoas, e de quem?".
 *
 *  A ordem é a da notícia: o que tem a data mais recente primeiro. */
export function tesesJuntas(
  sindicatos: { entidade: string; nome: string; teses?: Tese[] }[],
): TeseJunta[] {
  const juntas = new Map<string, TeseJunta>();
  for (const s of sindicatos) {
    for (const t of s.teses ?? []) {
      const atual =
        juntas.get(t.id) ?? { ...t, poderiam: 0, dependem: 0, fora: 0, porSindicato: [] };
      atual.poderiam += t.poderiam;
      atual.dependem += t.dependem;
      atual.fora += t.fora;
      atual.porSindicato.push({
        entidade: s.entidade, nome: s.nome,
        poderiam: t.poderiam, dependem: t.dependem, fora: t.fora,
        conferida: t.conferida, conferida_por: t.conferida_por ?? "",
        conferida_em: t.conferida_em ?? "",
        pode_conferir: t.pode_conferir === true, pode_desfazer: t.pode_desfazer === true,
        por_que_nao: t.por_que_nao ?? "",
        incluida_por: t.incluida_por ?? "", pode_retirar: t.pode_retirar === true,
      });
      // NA LINHA DE CIMA, "conferida" só se for em TODOS os sindicatos: com
      // um faltando, dizer "Conferida" esconderia justamente o que falta.
      atual.conferida = atual.porSindicato.every((x) => x.conferida);
      juntas.set(t.id, atual);
    }
  }
  // A data que ordena é a do fato MAIS NOVO: se o tribunal julgou e o
  // catálogo ainda não sabe, é a do julgamento.
  const quando = (t: TeseJunta) =>
    (t.no_tribunal?.diverge && t.no_tribunal.julgado_em) || t.data || "";
  return [...juntas.values()].sort((a, b) => quando(b).localeCompare(quando(a)));
}

/** "hoje", "ontem", "há 12 dias". Vazio para data ilegível ou no futuro. */
export function haQuanto(data: string, agora: Date): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(data ?? "");
  if (!m) return "";
  const dia = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  const hoje = new Date(agora.getFullYear(), agora.getMonth(), agora.getDate());
  const dias = Math.round((hoje.getTime() - dia.getTime()) / 86_400_000);
  if (dias < 0) return "";
  if (dias === 0) return "hoje";
  if (dias === 1) return "ontem";
  return `há ${dias} dias`;
}

/** Em que pé a tese está, para o selo da linha.
 *
 *  QUANDO O TRIBUNAL JÁ ANDOU E O CATÁLOGO NÃO, vale a palavra do tribunal —
 *  é o fato público, lido do arquivo oficial dele — e `aAtualizar` avisa que
 *  o catálogo ficou para trás. Os NÚMEROS de quem a tese alcança continuam
 *  os do catálogo: a máquina sabe que foi julgado, não a quem serve.
 */
export function emQuePeEsta(
  t: Pick<Tese, "tipo" | "situacao" | "data" | "tribunal" | "no_tribunal">,
  agora: Date,
): { texto: string; aAtualizar: boolean } {
  const nt = t.no_tribunal;
  // Sigla cabe no selo ("no STJ"); nome por extenso não, e já está no título.
  const onde = t.tribunal.length <= 6 ? t.tribunal : "tribunal";
  if (nt?.diverge && nt.decidido) {
    const quando = haQuanto(nt.julgado_em, agora);
    return { texto: `Julgado ${quando} no ${onde}`.replace("  ", " "), aAtualizar: true };
  }
  if (nt?.diverge && nt.situacao) {
    return { texto: `No ${onde}: ${nt.situacao}`, aAtualizar: true };
  }
  const rotulo = rotuloDaSituacaoDaTese(t);
  const quando = t.situacao === "afetado" ? "" : haQuanto(t.data, agora);
  return { texto: [rotulo, quando].filter(Boolean).join(" "), aAtualizar: false };
}


/** "1.240 pessoas: 812 aposentados, 300 ativos, 128 pensionistas" — o tamanho
 *  de uma carreira num sindicato, para o cartão do radar. Só entra na frase
 *  o que existe; quem não tem a situação no cadastro é dito à parte. */
export function tamanhoDaCarreira(c: {
  total: number; ativo: number; aposentado: number; pensionista: number; sem_situacao: number;
}): string {
  const n = (v: number) => v.toLocaleString("pt-BR");
  const partes = [
    c.aposentado ? `${n(c.aposentado)} ${c.aposentado === 1 ? "aposentado" : "aposentados"}` : "",
    c.ativo ? `${n(c.ativo)} ${c.ativo === 1 ? "ativo" : "ativos"}` : "",
    c.pensionista ? `${n(c.pensionista)} ${c.pensionista === 1 ? "pensionista" : "pensionistas"}` : "",
    c.sem_situacao ? `${n(c.sem_situacao)} sem a situação no cadastro` : "",
  ].filter(Boolean);
  const cabeca = `${n(c.total)} ${c.total === 1 ? "pessoa" : "pessoas"}`;
  return partes.length ? `${cabeca}: ${partes.join(", ")}` : cabeca;
}
