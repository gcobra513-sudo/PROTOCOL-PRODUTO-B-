/**
 * O que o painel do sindicato diz, a partir do panorama.
 *
 * A DISTINÇÃO QUE FAZ O PAINEL VALER: o maior gargalo da base **não é**
 * necessariamente o que o sindicato pode resolver. Um tema afetado no STJ
 * pode segurar a base inteira, e não há decisão de diretoria que o destrave.
 *
 * Então são duas frases diferentes, e confundi-las seria mandar o sindicato
 * trabalhar no que não depende dele:
 *
 *   o maior            quantas pessoas estão paradas, e no quê
 *   o maior ACIONÁVEL  o que a diretoria resolve amanhã e move mais gente
 *
 * A segunda é a que vale a reunião.
 */
import type {
  AcessoPelaPlanilha,
  FilaDeLeitura,
  Gargalo,
  Mudancas,
  MudancaDeVeredicto,
  PessoaNaLista,
  PreviaDaPlanilha,
  PreviaDaFicha,
  PreviaDoRol,
  RolVigente,
  ResultadoDoApagamento,
} from "./envio";

/** O maior gargalo que o próprio sindicato destrava, ou nulo se não houver.
 *
 *  Os gargalos já vêm do servidor do maior para o menor, então o primeiro da
 *  categoria certa é o maior dela. Reordenar aqui seria duplicar uma regra
 *  que já tem dono. */
export function primeiroAcionavel(gargalos: Gargalo[]): Gargalo | null {
  return gargalos.find((g) => g.quem === "CONFERENCIA") ?? null;
}

/** Quanta gente está parada em pendência de tribunal — e só de tribunal.
 *
 *  Serve para a frase que evita trabalho inútil: dizer ao sindicato que
 *  N pessoas não dependem dele nem delas. */
export function presosNoTribunal(gargalos: Gargalo[]): number {
  return Math.max(
    0,
    ...gargalos.filter((g) => g.quem === "TRIBUNAL").map((g) => g.pessoas),
    0,
  );
}

/** "1 pessoa" / "12 pessoas". Plural errado num painel que o diretor mostra
 *  em reunião é o tipo de descuido que faz duvidar do número ao lado. */
export function pessoas(n: number): string {
  return n === 1 ? "1 pessoa" : `${n} pessoas`;
}

/** A fração de uma ação, como o painel mostra: "3 de 10 (30%)".
 *
 *  Sem denominador, "3 participam" não diz nada — 3 de 4 e 3 de 4.000 são
 *  situações opostas. */
export function fracao(parte: number, total: number): string {
  if (total <= 0) return "—";
  return `${parte} de ${total} (${Math.round((parte / total) * 100)}%)`;
}

/** Como cada lugar do apagamento se chama na tela do gestor.
 *
 *  O vocabulário interno não sobe para a tela: "tombstone" e "vestígio" são
 *  palavras nossas, e um gestor de sindicato lendo "tombstone" num painel
 *  não aprende nada — desconfia. */
const LUGARES: [keyof ResultadoDoApagamento, string][] = [
  ["arquivos", "arquivos no disco (documentos entregues e histórico)"],
  ["diario", "envios redigidos no diário"],
  ["rol", "linhas na planilha de filiados"],
  ["acervo", "ingestões da planilha"],
  ["portao", "códigos e sessões de acesso"],
  ["logs", "linhas de registro"],
];

export interface ResumoDoApagamento {
  /** Terminou? É `vestigios` vazio, e nada mais. */
  terminou: boolean;
  frase: string;
  linhas: string[];
  nota?: string;
}

/** O que a tela diz depois de um apagamento.
 *
 *  A ÚNICA REGRA QUE NÃO SE QUEBRA AQUI: `vestigios` não vazio não pode ler
 *  como sucesso. O servidor devolve 200 com a lista cheia de propósito —
 *  dizer 200 e esconder o resto seria afirmar um apagamento que não
 *  aconteceu —, e uma tela que pintasse isso de verde desfaria essa
 *  honestidade na última polegada, que é justamente onde ela importa.
 *
 *  O `marcador` NÃO SOBE. Ele é HMAC do CPF: identificador estável por
 *  pessoa, e portanto mais um lugar com dado pessoal. Serve ao operador no
 *  log, não ao gestor na tela. */
export function resumoDoApagamento(
  saida: ResultadoDoApagamento,
): ResumoDoApagamento {
  const linhas: string[] = [];
  for (const [chave, texto] of LUGARES) {
    const n = Number(saida[chave] ?? 0);
    // ZERO NÃO VIRA LINHA: dez linhas com zero esconderiam a única que não
    // é zero, e é essa que o gestor precisa ver.
    if (n > 0) linhas.push(`${n} ${texto}`);
  }
  for (const [tabela, n] of Object.entries(saida.banco ?? {})) {
    if (n > 0) linhas.push(`${n} em ${tabela} (banco de consulta)`);
  }

  const sobrou = saida.vestigios?.length ?? 0;
  const terminou = sobrou === 0;
  return {
    terminou,
    linhas,
    frase: terminou
      ? "Pronto: nada sobrou desta pessoa nesta entidade."
      : `Ainda sobra coisa desta pessoa em ${sobrou} lugar(es). ` +
        "O apagamento NÃO terminou — é seguro repetir, e repetir é o que " +
        "resolve. Se insistir, avise quem opera o servidor.",
    nota: saida.email_conhecido
      ? undefined
      : "O sindicato não tinha e-mail desta pessoa em cadastro, então o " +
        "aviso de que o pedido foi atendido precisa sair por outro caminho.",
  };
}

/** A frase de um grupo de mudança, no sentido certo.
 *
 *  OS DOIS SENTIDOS NA MESMA TELA, e confundi-los é o pior erro possível
 *  aqui: dizer "agora pode" a quem DEIXOU de poder faria o sindicato ligar
 *  para a pessoa com a notícia errada — e notícia errada sobre direito é o
 *  que destrói a confiança no produto inteiro.
 *
 *  `PODE` de um lado e qualquer outra coisa do outro basta para decidir o
 *  sentido: `FALTA` e `NAO_PODE` são os dois "não dá hoje", e a diferença
 *  entre eles não muda o que o gestor faz com a notícia.
 */
export function frasesDaMudanca(m: MudancaDeVeredicto): string {
  const quantos = pessoas(m.pessoas);
  const trilha = m.trilha === "executar" ? "executar" : "ajuizar";
  if (m.para === "PODE") {
    return `${quantos} passou a poder ${trilha} em ${m.referencia}.`;
  }
  if (m.de === "PODE") {
    return `${quantos} deixou de poder ${trilha} em ${m.referencia}.`;
  }
  return `${quantos} mudou de situação em ${m.referencia} ` +
    `(${m.de} para ${m.para}).`;
}

export interface ResumoDasMudancas {
  /** Ocupa espaço na tela? Nada mudou NÃO ocupa; não dar para saber ocupa. */
  mostra: boolean;
  frase: string;
  catalogo: string;
}

/** Se a seção de mudanças aparece, e com que manchete.
 *
 *  TRÊS ESTADOS, E O TERCEIRO É O QUE IMPORTA:
 *
 *    mudou alguma coisa   aparece, com a contagem
 *    nada mudou           NÃO aparece — seção vazia é ruído, e o painel
 *                         tem assunto melhor
 *    não dá para saber    APARECE, dizendo isso
 *
 *  O terceiro existe porque `total: 0` e "sem banco" produziriam a mesma
 *  tela se ninguém os separasse — e aí o painel tranquilizaria sem base.
 */
export function resumoDasMudancas(m: Mudancas): ResumoDasMudancas {
  if (m.sem_banco) {
    return {
      mostra: true,
      frase:
        "Não temos como saber o que mudou: este servidor está sem o banco " +
        "que guarda o veredicto anterior.",
      catalogo: m.catalogo,
    };
  }
  if (m.total <= 0) {
    return { mostra: false, frase: "", catalogo: m.catalogo };
  }
  return {
    mostra: true,
    frase:
      `${pessoas(m.total)} mudou de situação desde o catálogo anterior. ` +
      "Nada foi avisado a ninguém: quem fala com o filiado é o sindicato.",
    catalogo: m.catalogo,
  };
}

/** A fila de leitura humana, como o painel a diz.
 *
 *  Documento de foto ou de scanner ENTRA (decisão de 10/11/2026), e uma
 *  pessoa lê. Aceitar e não mostrar criaria uma fila invisível: o filiado
 *  acha que entregou, e o sindicato não sabe que há o que ler.
 *
 *  O QUE ESTA FRASE NÃO PODE FAZER é prometer o fluxo que ainda não existe.
 *  Hoje a fila tem entrada e contador, e NÃO tem saída: não há tela para
 *  registrar o que a pessoa leu. Então a frase diz o estado e a
 *  consequência — "a resposta fica incompleta" — e não diz "em análise".
 */
export function resumoDaFilaDeLeitura(f: FilaDeLeitura): {
  mostra: boolean;
  frase: string;
} {
  if (f.sem_banco) {
    return {
      mostra: true,
      frase:
        "Sem o banco, não dá para saber quantos documentos esperam leitura " +
        "por uma pessoa.",
    };
  }
  // O QUE NEM UMA PESSOA LEU. Sai da fila, e não pode sumir junto: é a
  // lista de a quem o sindicato tem de pedir o documento de novo.
  const semLeitura =
    f.ilegiveis > 0
      ? ` ${f.ilegiveis === 1 ? "1 documento" : `${f.ilegiveis} documentos`} ` +
        "não deu para ler nem por uma pessoa: é preciso pedir de novo a quem " +
        "mandou."
      : "";
  if (f.documentos <= 0) {
    return { mostra: f.ilegiveis > 0, frase: semLeitura.trim() };
  }
  const docs =
    f.documentos === 1
      ? "1 documento chegou"
      : `${f.documentos} documentos chegaram`;
  const espera = f.documentos === 1 ? "espera" : "esperam";
  return {
    mostra: true,
    frase:
      `${docs} como imagem, de ${pessoas(f.pessoas)}, e ${espera} a ` +
      "conferência de uma pessoa. Até lá, a resposta sobre elas fica incompleta." +
      semLeitura,
  };
}

// ------------------------------------------------ o formulário de leitura

/** O que se pede ao gestor, por tipo de documento.
 *
 *  SÓ O QUE O MOTOR USA. Pedir que ele transcreva a sentença inteira é pedir
 *  um trabalho que ninguém faz e que ninguém usaria. Tipo que não
 *  conhecemos não ganha campo inventado: só se registra que foi lido.
 *
 *  A regra de verdade mora no servidor (`conferencia.validar`); isto existe
 *  para a tela não deixar o gestor descobrir a regra levando um erro. */
export function camposDaLeitura(tipo: string): string[] {
  if (tipo === "sentenca") return ["dispositivo", "numero_processo"];
  if (tipo === "certidao_transito") return ["transito_em_julgado"];
  if (tipo === "contribuicao") return ["periodo_inicio", "periodo_fim"];
  return [];
}

/** O que falta para poder registrar. Lista vazia = pode. Cada item é a
 *  frase que o gestor lê. */
export function faltaNaLeitura(
  tipo: string,
  valores: Record<string, string>,
): string[] {
  const v = (campo: string) => (valores[campo] ?? "").trim();
  if (tipo === "sentenca") {
    return v("dispositivo") ? [] : ["o que a sentença decidiu"];
  }
  if (tipo === "certidao_transito") {
    return v("transito_em_julgado") ? [] : ["a data do trânsito em julgado"];
  }
  if (tipo === "contribuicao") {
    if (!v("periodo_inicio") || !v("periodo_fim")) {
      return ["o período que o comprovante cobre"];
    }
    return v("periodo_fim") < v("periodo_inicio")
      ? ["o período termina antes de começar"]
      : [];
  }
  return [];
}

/** Os fatos que vão para o servidor: só os campos DO TIPO, e nunca vazio.
 *  Campo vazio mandado é pior que campo ausente — parece que alguém leu e
 *  não havia nada. */
export function fatosDaLeitura(
  tipo: string,
  valores: Record<string, string>,
): Record<string, string> {
  const saida: Record<string, string> = {};
  for (const campo of camposDaLeitura(tipo)) {
    const valor = (valores[campo] ?? "").trim();
    if (valor) saida[campo] = valor;
  }
  return saida;
}

const DISPOSITIVOS: Record<string, string> = {
  procedente: "Procedente",
  parcialmente_procedente: "Parcialmente procedente",
  improcedente: "Improcedente",
  extinto: "Extinto, sem decidir o pedido",
};

export function rotuloDoDispositivo(valor: string): string {
  return DISPOSITIVOS[valor] ?? valor;
}

// ----------------------------------------------------- nome por nome

const semAcento = (t: string) =>
  t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

/** O filtro da lista. `dono` é um dos três donos de pendência, ou `"PODE"`
 *  para quem já pode alguma coisa, ou vazio para todo mundo.
 *
 *  A BUSCA NÃO EXIGE ACENTO NEM MAIÚSCULA: o gestor digita "jose" e
 *  "joao", e exigir o acento seria fazer a busca falhar para quem escreve
 *  como todo mundo escreve.
 *
 *  Quem depende de dois donos aparece nos DOIS filtros. Escolher um só
 *  esconderia a pessoa de quem filtra por "o que depende de mim". */
export function filtrarPessoas(
  pessoas: PessoaNaLista[],
  filtro: { texto: string; dono: string; portal?: FiltroDoPortal },
): PessoaNaLista[] {
  const texto = semAcento(filtro.texto.trim());
  return pessoas.filter((p) => {
    if (texto && !semAcento(p.nome).includes(texto)) return false;
    if (filtro.portal === "entrou" && !p.cadastrou) return false;
    if (filtro.portal === "falta" && p.cadastrou) return false;
    if (filtro.dono === "PODE") return p.pode;
    if (filtro.dono) return p.depende_de.includes(filtro.dono);
    return true;
  });
}

/** As MESMAS palavras de `pendencia.ROTULO_CURTO` no servidor: a pendência
 *  com outro nome aqui faria o gestor achar que são coisas diferentes. */
const DEPENDE: Record<string, string> = {
  VOCE: "depende do filiado",
  CONFERENCIA: "depende do sindicato",
  TRIBUNAL: "depende do tribunal",
};

export function rotuloDoDono(dono: string): string {
  return DEPENDE[dono] ?? dono;
}

/** A situação de uma pessoa, numa linha. Quem não pode nada e não tem
 *  pendência não ganha estado inventado: nenhuma ação a alcança. */
export function situacaoDaPessoa(p: PessoaNaLista): string {
  const partes: string[] = [];
  if (p.pode) partes.push("já pode");
  for (const dono of p.depende_de) partes.push(rotuloDoDono(dono));
  return partes.length ? partes.join(" · ") : "sem ação que a alcance";
}

// ------------------------------------------------- a prévia da planilha

/** O que o gestor lê ANTES de confirmar a planilha.
 *
 *  A planilha é a base inteira do sindicato, e a confirmação é a única
 *  conferência que ela recebe. Então cada linha aqui é uma coisa que ele
 *  precisa saber para decidir — e o que não aconteceu NÃO vira linha:
 *  "0 pediram apagamento" em toda prévia é o ruído que ensina a não ler,
 *  justamente para o dia em que o número não for zero.
 */
export function resumoDaPlanilha(p: PreviaDaPlanilha): string[] {
  const linhas = [`${pessoas(p.pessoas)} no arquivo.`];
  if (p.inalcancaveis > 0) {
    linhas.push(
      `Você não consegue falar com ${p.inalcancaveis} ` +
        `(sem e-mail que sirva, ou CPF que não fecha) — ` +
        "elas entram na base, mas não conseguem usar o portal.",
    );
  }
  if (p.divergentes > 0) {
    linhas.push(
      `${p.divergentes === 1 ? "1 linha repete" : `${p.divergentes} linhas repetem`} ` +
        "uma pessoa com informação diferente (divergência): nada é escolhido " +
        "sozinho, e elas aparecem para você decidir.",
    );
  }
  if (p.colunas_ausentes.length) {
    linhas.push(`A planilha não trouxe: ${p.colunas_ausentes.join(", ")}.`);
  }
  if (p.apagados_a_pedido > 0) {
    linhas.push(
      `${pessoas(p.apagados_a_pedido)} desta planilha ` +
        `${p.apagados_a_pedido === 1 ? "pediu" : "pediram"} apagamento e NÃO ` +
        "será gravada. Tire do arquivo: enquanto estiver nele, todo envio vai " +
        "pular de novo.",
    );
  }
  return linhas;
}

/** O que a planilha muda em quem consegue ENTRAR no portal.
 *
 *  A FRASE DA TROCA É A QUE IMPORTA. A planilha não troca o e-mail de quem
 *  já entra: fica pedido, e o código continua indo para o endereço de
 *  antes. Se isto dissesse "3 e-mails atualizados", o gestor avisaria os
 *  filiados e eles esperariam um código que não chega.
 *
 *  `gravado` muda o tempo do verbo: na prévia nada aconteceu ainda.
 */
export function resumoDoAcesso(
  a: AcessoPelaPlanilha | undefined,
  gravado: boolean,
): string[] {
  if (!a) return [];
  const linhas: string[] = [];
  if (a.novos > 0) {
    linhas.push(
      gravado
        ? `${pessoas(a.novos)} ${a.novos === 1 ? "nova já pode" : "novas já podem"} entrar no portal: ` +
            "o código de acesso vai para o e-mail desta planilha."
        : `${pessoas(a.novos)} ${a.novos === 1 ? "nova vai poder" : "novas vão poder"} entrar no portal ` +
            "com o e-mail desta planilha.",
    );
  }
  if (a.novos_aguardando > 0) {
    const n = a.novos_aguardando;
    linhas.push(
      `${pessoas(n)} ${n === 1 ? "nova veio" : "novas vieram"} com um e-mail que outra pessoa ` +
        `também usa, e por isso NÃO ${n === 1 ? "entra" : "entram"} ainda: quem opera o serviço ` +
        "confere antes. Com um e-mail só dela na planilha, cada uma entra na hora.",
    );
  }
  if (a.novos_por_dominio > 0) {
    const n = a.novos_por_dominio;
    linhas.push(
      `${pessoas(n)} ${n === 1 ? "nova usa" : "novas usam"} um mesmo domínio de e-mail, fora ` +
        `dos provedores comuns, que aparece em várias pessoas, e por isso NÃO ` +
        `${n === 1 ? "entra" : "entram"} ainda: quem opera o serviço confere antes. Se é o ` +
        "domínio da repartição, avise quem opera — uma conferência libera todas.",
    );
  }
  if (a.trocas_aguardando > 0) {
    linhas.push(
      `${pessoas(a.trocas_aguardando)} que já ${a.trocas_aguardando === 1 ? "entra" : "entram"} no portal ` +
        `${a.trocas_aguardando === 1 ? "veio" : "vieram"} com e-mail diferente. A troca NÃO vale ` +
        "por esta planilha: é conferida por quem opera o serviço, e até lá o " +
        "código continua indo para o e-mail de antes. Cada pessoa é avisada " +
        "do pedido, nesse e-mail de antes.",
    );
  }
  if (a.trocas_recusadas > 0) {
    linhas.push(
      `${pessoas(a.trocas_recusadas)} ${a.trocas_recusadas === 1 ? "tem" : "têm"} troca de e-mail já recusada ` +
        "e a planilha continua pedindo. Corrija o arquivo, ou fale com quem " +
        "opera o serviço.",
    );
  }
  if (a.sem_email > 0) {
    linhas.push(
      `${pessoas(a.sem_email)} ${a.sem_email === 1 ? "nova não tem" : "novas não têm"} e-mail que sirva: ` +
        `${a.sem_email === 1 ? "entra" : "entram"} na base, mas não ${a.sem_email === 1 ? "consegue" : "conseguem"} entrar no portal.`,
    );
  }
  if (a.divergentes > 0) {
    linhas.push(
      `${pessoas(a.divergentes)} ${a.divergentes === 1 ? "aparece" : "aparecem"} com dois e-mails ` +
        "diferentes na planilha. Nenhum foi escolhido: deixe um só.",
    );
  }
  if (a.fora_da_planilha > 0) {
    linhas.push(
      `${pessoas(a.fora_da_planilha)} ${a.fora_da_planilha === 1 ? "entra" : "entram"} no portal e não ` +
        `${a.fora_da_planilha === 1 ? "está" : "estão"} nesta planilha. ${a.fora_da_planilha === 1 ? "Continua" : "Continuam"} entrando: ` +
        "a planilha não tira ninguém do acesso.",
    );
  }
  return linhas;
}

/** O que um envio de rol muda, em frases — o que o gestor lê ANTES de
 *  confirmar.
 *
 *  A PRIMEIRA LINHA É UM ALARME quando ninguém da base está na lista: é o
 *  sinal mais claro de arquivo errado, e numa lista declarada completa
 *  confirmar assim poria a base inteira fora do rol.
 *
 *  E "fora do rol" SÓ APARECE em lista completa. Na parcial, quem não está
 *  nela fica sem resposta — dizer outra coisa aqui faria o gestor acreditar
 *  numa resposta que o sistema não deu.
 */
export function resumoDoEnvioDoRol(p: PreviaDoRol): string[] {
  const linhas: string[] = [];
  if (p.constam === 0) {
    linhas.push(
      "Ninguém da sua base está nesta lista. Confira se é o arquivo certo " +
        "e se é o rol desta ação.",
    );
  } else {
    linhas.push(
      `${pessoas(p.constam)} da sua base ` +
        `${p.constam === 1 ? "consta" : "constam"} desta lista.`,
    );
  }
  if (p.completo && p.nao_constam > 0) {
    linhas.push(
      `${pessoas(p.nao_constam)} da sua base não ` +
        `${p.nao_constam === 1 ? "está" : "estão"} na lista e ` +
        `${p.nao_constam === 1 ? "passa" : "passam"} a aparecer como fora do ` +
        "rol desta ação — porque você declarou que a lista é o rol inteiro.",
    );
  }
  // DECLARADA COMPLETA E NÃO VALEU. Sem esta frase o gestor marca a caixa,
  // lê "sem resposta" e conclui que o sistema ignorou o que ele disse.
  const naoValeu = p.declarado_completo && !p.completo;
  if (naoValeu) {
    linhas.push(
      `${p.invalidas} linha(s) do arquivo não trazem CPF válido — o caso ` +
        "mais comum é o CPF que começa com zero e perdeu o zero no Excel. " +
        "Enquanto houver linha que não deu para ler, ninguém é dado como " +
        "fora: quem não foi reconhecido pode ser justamente uma delas. " +
        "Corrija o arquivo e envie de novo.",
    );
  }
  if (!p.completo && p.sem_resposta > 0) {
    linhas.push(
      `${pessoas(p.sem_resposta)} da sua base não ` +
        `${p.sem_resposta === 1 ? "foi reconhecida" : "foram reconhecidas"} ` +
        `na lista e ${p.sem_resposta === 1 ? "continua" : "continuam"} sem ` +
        "resposta" +
        (naoValeu ? "." : ": a lista não foi declarada completa."),
    );
  }
  if (p.fora_da_base > 0) {
    linhas.push(
      `${p.fora_da_base} CPF(s) da lista não são da sua base e não ficam ` +
        "guardados.",
    );
  }
  if (p.invalidas > 0 && !naoValeu) {
    linhas.push(
      `${p.invalidas} linha(s) do arquivo não trazem CPF válido e ficaram ` +
        "de fora — confira o arquivo.",
    );
  }
  return linhas;
}

/** O rol que vale hoje para uma ação. A data sai como se lê aqui
 *  (dd/mm/aaaa), tirada do texto e não de `Date`: o fuso do navegador
 *  mudaria o dia de um envio feito perto da meia-noite. */
export function resumoDoRolVigente(r: RolVigente): string[] {
  const [ano, mes, dia] = r.enviado_em.slice(0, 10).split("-");
  const linhas = [
    `Rol enviado em ${dia}/${mes}/${ano} (${r.arquivo}), ` +
      `${r.completo ? "declarado completo" : r.declarado_completo ? "declarado completo, mas com linhas que não deu para ler" : "como lista parcial"}.`,
    `${pessoas(r.constam)} da base ${r.constam === 1 ? "consta" : "constam"}` +
      (r.completo
        ? `; ${pessoas(r.nao_constam)} não ${r.nao_constam === 1 ? "consta" : "constam"}.`
        : "."),
  ];
  if (r.sem_resposta > 0) {
    linhas.push(
      `${pessoas(r.sem_resposta)} da base ` +
        `${r.sem_resposta === 1 ? "está" : "estão"} sem resposta — ` +
        (r.completo
          ? "entraram na base depois do envio. "
          : "não estão na lista, ou entraram depois do envio. ") +
        "Envie o rol de novo para incluí-las.",
    );
  }
  return linhas;
}

/** Os lugares do painel onde uma pendência se resolve. A chave vem do
 *  servidor (`pendencia.NO_ROL`); a âncora é o `id` do cartão. */
const ONDE_SE_RESOLVE: Record<
  string,
  { ancora: string; rotulo: string; aba: AbaDoPainel }
> = {
  "rol-de-substituidos": {
    ancora: "#rol-de-substituidos",
    rotulo: "Enviar o rol",
    aba: "envios",
  },
};

/** Em que aba mora uma âncora do painel, ou nulo se não é de nenhuma. */
export function abaDaAncora(ancora: string): AbaDoPainel | null {
  const achada = Object.values(ONDE_SE_RESOLVE).find(
    (o) => o.ancora === ancora,
  );
  return achada ? achada.aba : null;
}

/** O atalho para onde esta pendência se resolve, ou nulo.
 *
 *  NÃO ADIVINHA PELA FRASE. Quem diz onde é o servidor, na origem; e um
 *  lugar que esta tela não conhece não vira link para lugar nenhum. */
export function atalhoDoGargalo(
  g: Gargalo,
): { ancora: string; rotulo: string; aba: AbaDoPainel } | null {
  return (g.onde && ONDE_SE_RESOLVE[g.onde]) || null;
}


// ------------------------------------------------------------ o painel em abas

/** Quem entrou no portal, quem ainda não — ou tanto faz. */
export type FiltroDoPortal = "" | "entrou" | "falta";

export type AbaDoPainel =
  | "resumo" | "filiados" | "documentos" | "envios" | "proto";

/** AS ABAS DO PAINEL, na ordem em que aparecem.
 *
 *  O painel era uma página só, com dez telas de rolagem (medido): o envio
 *  da base e o pedido de apagamento ficavam no fim de tudo, depois de uma
 *  lista de cinquenta nomes. Cada aba responde a UMA pergunta de quem
 *  administra: como está a base, quem são as pessoas, o que eu tenho de
 *  ler, e o que eu tenho de mandar. */
export const ABAS_DO_PAINEL: {
  id: AbaDoPainel;
  rotulo: string;
  /** O nome no celular, onde as cinco têm de caber À VISTA. Uma fileira
   *  que rola de lado esconderia "Envios" e "Proto" de quem não sabe que
   *  dá para arrastar. */
  curto: string;
}[] = [
  { id: "resumo", rotulo: "Resumo", curto: "Resumo" },
  { id: "filiados", rotulo: "Filiados", curto: "Filiados" },
  { id: "documentos", rotulo: "Documentos para ler", curto: "Documentos" },
  { id: "envios", rotulo: "Envios e pedidos", curto: "Envios" },
  // Por último: é o atalho para tudo que está nas outras, para quem
  // prefere perguntar a procurar.
  { id: "proto", rotulo: "Pergunte ao Proto", curto: "Proto" },
];

/** Como o Proto se apresenta ao gestor. */
export const ABERTURA_DO_PROTO_DO_GESTOR = [
  "Olá. Sou o Proto, o assistente automático do portal: respondo na hora, com o que está neste painel.",
  "Não sou uma pessoa e não dou parecer. Eu conto e digo em que aba está a lista — nomes de filiados não aparecem nesta conversa.",
];

export const PERGUNTAS_DO_GESTOR_AO_PROTO = [
  "Quantos filiados estão na base?",
  "Com quantos eu não consigo falar?",
  "Quantos já entraram no portal?",
  "Quantos documentos esperam leitura?",
  "O que resolver primeiro?",
];

export type QuadroDoTopo =
  | "acervo" | "inalcancaveis" | "cadastrados" | "sem_cadastro" | "podem";

/** Para onde leva cada quadro do topo: a LISTA do que ele conta. Número
 *  que não abre em nomes obriga o gestor a procurar por conta própria quem
 *  são aquelas pessoas.
 *
 *  `dono` é o filtro de situação da lista ("PODE", ou de quem depende). */
export function destinoDoQuadro(
  q: QuadroDoTopo,
): { aba: AbaDoPainel; portal: FiltroDoPortal; dono: string; ancora: string } {
  const lista = { aba: "filiados" as const, portal: "" as FiltroDoPortal, dono: "", ancora: "" };
  if (q === "cadastrados") return { ...lista, portal: "entrou" };
  if (q === "sem_cadastro") return { ...lista, portal: "falta" };
  if (q === "inalcancaveis") return { ...lista, ancora: "nao-alcanca" };
  if (q === "podem") return { ...lista, dono: "PODE" };
  return lista;
}


// --------------------------------------------------- o painel cabe no celular

/** Quantas pendências a lista mostra antes de "ver todas". */
const PENDENCIAS_A_VISTA = 4;

/** As pendências que aparecem de saída, e quantas ficaram guardadas.
 *
 *  Medido num celular: a aba Resumo tinha mais de dez alturas de tela, e
 *  metade era esta lista. As primeiras são as que seguram mais gente (a
 *  ordem vem do servidor); o resto fica a um toque.
 *
 *  A QUE TEM ATALHO NUNCA É GUARDADA. "Enviar o rol" é o que o gestor FAZ:
 *  escondê-la seria tirar da tela justamente a linha que tem botão. */
export function pendenciasAVista(
  gargalos: Gargalo[],
  todas: boolean,
): { visiveis: Gargalo[]; guardadas: number } {
  if (todas || gargalos.length <= PENDENCIAS_A_VISTA) {
    return { visiveis: gargalos, guardadas: 0 };
  }
  const visiveis = gargalos.filter(
    (g, i) => i < PENDENCIAS_A_VISTA || atalhoDoGargalo(g) !== null,
  );
  return { visiveis, guardadas: gargalos.length - visiveis.length };
}

/** Quantos filiados a lista mostra de cada vez. No celular cada pessoa ocupa
 *  três linhas, e quinze delas eram quatro telas de rolagem. */
export function linhasPorVez(larguraDaTela: number): number {
  return larguraDaTela < 640 ? 6 : 15;
}


// ------------------------------------------------------ a ficha financeira

/** O envio da ficha, em frases. Tudo o que ficou de fora é dito, com o
 *  motivo: o gestor que lê "4 pessoas" de um arquivo com 6 precisa saber
 *  o que houve com as outras duas antes de confirmar. */
export function resumoDoEnvioDaFicha(p: PreviaDaFicha): string[] {
  const linhas: string[] = [];
  if (p.pessoas === 0) {
    linhas.push(
      "Ninguém deste arquivo é da sua base. Confira se é o arquivo certo.",
    );
  } else {
    linhas.push(
      `A ficha de ${pessoas(p.pessoas)} da sua base, com ` +
        `${p.competencias} ${p.competencias === 1 ? "mês" : "meses"} ao todo.`,
    );
  }
  if (p.fora_da_base > 0) {
    linhas.push(
      `${pessoas(p.fora_da_base)} do arquivo não ` +
        `${p.fora_da_base === 1 ? "é" : "são"} da sua base, e a ficha ` +
        `${p.fora_da_base === 1 ? "dela" : "delas"} não fica guardada.`,
    );
  }
  if (p.invalidas > 0) {
    linhas.push(
      `${p.invalidas} ${p.invalidas === 1 ? "linha não pôde ser lida" : "linhas não puderam ser lidas"}` +
        " (CPF, mês ou valor que não deu para entender) e " +
        `${p.invalidas === 1 ? "ficou" : "ficaram"} de fora.`,
    );
  }
  if (p.divergentes > 0) {
    linhas.push(
      `${pessoas(p.divergentes)} ${p.divergentes === 1 ? "tem" : "têm"} o mesmo mês com dois valores diferentes. ` +
        `A ficha ${p.divergentes === 1 ? "dela" : "delas"} não entrou: corrija o arquivo e envie de novo.`,
    );
  }
  return linhas;
}


/** "Números das 14:32", ou "" quando são de agora mesmo (menos de um
 *  minuto) ou quando o servidor não disse a hora. Dizer a hora de um número
 *  de dez segundos atrás só faria o gestor desconfiar dele. */
export function horaDosNumeros(atualizadoEm: string, agora: Date = new Date()): string {
  const quando = new Date(atualizadoEm);
  if (!atualizadoEm || Number.isNaN(quando.getTime())) return "";
  if (agora.getTime() - quando.getTime() < 60_000) return "";
  const hora = quando.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
  const outroDia = quando.toDateString() !== agora.toDateString();
  return outroDia
    ? `Números de ${quando.toLocaleDateString("pt-BR", { day: "2-digit", month: "2-digit" })}, ${hora}`
    : `Números das ${hora}`;
}

/** O que o gestor lê sobre os convites por e-mail de uma inscrição.
 *
 *  `sem_email` nulo quer dizer que nenhuma rodada chegou ao fim ainda: o
 *  envio é em massa e leva tempo. Dizer "0 sem e-mail" nesse meio seria
 *  afirmar o que ainda não se contou. */
export function convitesDitos(c: { convidados: number; sem_email: number | null; aberta: boolean }): string {
  const filiados = (n: number) => (n === 1 ? "1 filiado" : `${n} filiados`);
  if (c.sem_email === null) {
    if (c.convidados > 0) return `Convite por e-mail enviado a ${filiados(c.convidados)} até agora; o envio continua.`;
    return c.aberta ? "Os convites por e-mail começam a sair em instantes." : "";
  }
  const enviado = `Convite por e-mail enviado a ${filiados(c.convidados)}.`;
  if (c.sem_email === 0) return enviado;
  return c.sem_email === 1
    ? `${enviado} 1 alcançado não tem e-mail no cadastro do sindicato: só vê o convite se entrar no portal.`
    : `${enviado} ${c.sem_email} alcançados não têm e-mail no cadastro do sindicato: só veem o convite se entrarem no portal.`;
}

/** Quantos e-mails uma inscrição pode mandar, dito antes de o gestor abrir
 *  ou liberar: um convite por alcançado e, perto do prazo, um lembrete a
 *  quem não se inscreveu. "Até", porque quem não tem e-mail não recebe. */
export function emailsDaInscricao(podem: number): string {
  if (!podem) return "";
  const n = podem.toLocaleString("pt-BR");
  return podem === 1
    ? "Isto manda até 1 e-mail de convite e, perto do prazo, até 1 de lembrete."
    : `Isto manda até ${n} e-mails de convite e, perto do prazo, até ${n} de lembrete.`;
}

/** Por que o sindicato não alcança alguém, em palavras de quem vai ligar.
 *  O servidor explica o motivo com o termo de quem programa ("não fecha o
 *  dígito verificador"); o gestor precisa saber o que corrigir na planilha. */
export function motivoDito(motivo: string): string {
  if (/dígito verificador/i.test(motivo)) return "CPF com erro de digitação na planilha";
  if (/sem e-mail/i.test(motivo)) return "sem e-mail na planilha";
  return motivo;
}
