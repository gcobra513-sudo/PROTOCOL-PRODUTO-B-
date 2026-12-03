/**
 * O cliente do servidor do portal.
 *
 * O PORTAL FUNCIONA COM E SEM SERVIDOR, e isso é decisão, não transição
 * inacabada:
 *
 * - **com** `VITE_API` configurada, o cadastro é enviado e a pessoa recebe um
 *   protocolo. É o fluxo final;
 * - **sem** ela, o portal confere tudo no aparelho e a pessoa baixa o pacote
 *   para entregar ao sindicato por fora. É o que já existia, e continua
 *   servindo para demonstração e para sindicato que ainda não tem servidor.
 *
 * O que não existe é um terceiro caminho que finge enviar. A tela diz qual dos
 * dois está valendo.
 *
 * TODA MENSAGEM DE ERRO QUE CHEGA DAQUI VAI PARA A TELA. O servidor responde
 * `{erro, problemas?}`; jogar isso fora e mostrar "algo deu errado" é
 * transformar um diagnóstico preciso — "falta o arquivo sentenca.pdf" — em
 * suporte por telefone.
 */
import type { DocumentoEnviado, Rascunho } from "./tipos";
import { linhaDoCadastro, nomearDocumentos } from "./exportar";

// `VITE_API=/` quer dizer "a API está no MESMO endereço do portal" — é assim
// quando um servidor só entrega as páginas e a API. Aí a base fica vazia (os
// pedidos saem relativos), e o que diz que há servidor é a variável existir.
const DECLARADA: string = (import.meta.env.VITE_API ?? "").trim();
const BASE: string = DECLARADA.replace(/\/+$/, "");

/** Descarta o corpo de uma resposta que não vai ser lida.
 *
 *  As respostas da API não ficam em cache (`no-store`), e sem cache o
 *  navegador não "termina" sozinho de receber um corpo que ninguém lê: a
 *  resposta fica em aberto, com a conexão presa. Quem não vai ler, descarta.
 */
function descartar(r: Response): void {
  void r.body?.cancel().catch(() => undefined);
}

export function servidorLigado(): boolean {
  return DECLARADA.length > 0;
}

/** O apelido da entidade, do mesmo `?entidade=` que a página inicial lê. */
export function entidadeDoLink(): string {
  try {
    return (new URLSearchParams(window.location.search).get("entidade") ?? "")
      .trim()
      .toLowerCase();
  } catch {
    return "";
  }
}

export class ErroDoServidor extends Error {
  problemas: string[];
  status: number;
  constructor(mensagem: string, status: number, problemas: string[] = []) {
    super(mensagem);
    this.name = "ErroDoServidor";
    this.status = status;
    this.problemas = problemas;
  }
}

async function pedir(caminho: string, corpo: unknown): Promise<any> {
  let resposta: Response;
  try {
    resposta = await fetch(`${BASE}${caminho}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(corpo),
    });
  } catch {
    throw new ErroDoServidor(
      "Não conseguimos falar com o servidor. Confira a sua conexão.",
      0,
    );
  }
  const dados = await resposta.json().catch(() => ({}));
  if (!resposta.ok) {
    const d = dados?.detail ?? {};
    throw new ErroDoServidor(
      d.erro ?? "O servidor recusou o pedido.",
      resposta.status,
      Array.isArray(d.problemas) ? d.problemas : [],
    );
  }
  return dados;
}

export interface Entidade {
  apelido: string;
  nome: string;
  /** O SERVIDOR é quem sabe que isto é demonstração, não o portal: o código
   *  aqui é o mesmo nos dois casos, e deixá-lo adivinhar pelo endereço
   *  erraria no dia em que o endereço mudasse. */
  demonstracao?: boolean;
  aviso_demonstracao?: string;
  /** Só em demonstração: com que CPF fictício entrar. */
  acessos_da_demonstracao?: { quem: string; cpf: string; area: string }[];
}

export async function verEntidade(apelido: string): Promise<Entidade | null> {
  if (!servidorLigado() || !apelido) return null;
  try {
    const r = await fetch(`${BASE}/api/entidade/${encodeURIComponent(apelido)}`);
    if (!r.ok) {
      descartar(r);
      return null;
    }
    return (await r.json()) as Entidade;
  } catch {
    return null;
  }
}

export interface CodigoPedido {
  minutos: number;
  aviso: string;
  /** Só em PROTOCOL_MODO_ENSAIO. Existe para a tela poder DIZER que é ensaio. */
  codigoDoEnsaio?: string;
}

export async function pedirCodigo(
  entidade: string,
  cpf: string,
): Promise<CodigoPedido> {
  const d = await pedir("/api/acesso/codigo", { entidade, cpf });
  return {
    minutos: d.minutos ?? 15,
    aviso: d.aviso ?? "",
    codigoDoEnsaio: d.codigo_do_ensaio,
  };
}

export async function conferirCodigo(
  entidade: string,
  cpf: string,
  codigo: string,
): Promise<{ token: string; nome: string }> {
  const d = await pedir("/api/acesso/conferir", { entidade, cpf, codigo });
  return { token: d.token, nome: d.nome ?? "" };
}

/** O SEGREDO DO LINK DE ENTRADA, se o endereço o traz depois do "#".
 *
 *  O e-mail do código leva um link `…?entidade=x#entrar=<segredo>`. A parte
 *  depois do "#" não é mandada ao servidor pelo navegador — então o segredo
 *  não fica em log de acesso. Quem lê é esta função, e quem chama o APAGA
 *  do endereço em seguida, para não sobrar no histórico nem num print. */
export function segredoDoLink(hash?: string): string {
  const bruto = hash ?? (typeof window === "undefined" ? "" : window.location.hash);
  const achado = /^#entrar=([A-Za-z0-9_-]{40,64})$/.exec(bruto);
  return achado ? achado[1]! : "";
}

/** Entra com o segredo do link. Uma vez só: o servidor o gasta. */
export async function entrarPeloLink(
  entidade: string,
  segredo: string,
): Promise<{ token: string; nome: string }> {
  const d = await pedir("/api/acesso/link", { entidade, segredo });
  return { token: d.token, nome: d.nome ?? "" };
}

// ------------------------------------------------------------- a conta
//
// O filiado cria a própria conta, com o e-mail dele e uma senha. A conta
// nasce NÃO verificada, e o servidor recusa a ela tudo o que o sindicato
// sabe sobre a pessoa (`conta_nao_verificada`).

export interface SessaoDaConta {
  token: string;
  nome: string;
  verificada: boolean;
}

export async function criarConta(
  entidade: string, cpf: string, email: string, senha: string,
): Promise<CodigoPedido> {
  const d = await pedir("/api/conta/criar", { entidade, cpf, email, senha });
  return { minutos: d.minutos ?? 15, aviso: d.aviso ?? "", codigoDoEnsaio: d.codigo_do_ensaio };
}

export async function confirmarConta(
  entidade: string, cpf: string, codigo: string,
): Promise<SessaoDaConta> {
  const d = await pedir("/api/conta/confirmar", { entidade, cpf, codigo });
  return { token: d.token, nome: d.nome ?? "", verificada: d.verificada === true };
}

export async function entrarNaConta(
  entidade: string, cpf: string, senha: string, lembrar = false,
): Promise<SessaoDaConta> {
  const d = await pedir("/api/conta/entrar", { entidade, cpf, senha, ...(lembrar ? { lembrar: true } : {}) });
  return { token: d.token, nome: d.nome ?? "", verificada: d.verificada === true };
}

/** "CONTINUAR CONECTADO": o aparelho em que a pessoa marcou a caixa abre uma
 *  sessão nova sem senha. A lembrança fica num cookie que esta página NÃO
 *  LÊ, e só viaja quando o portal e o servidor estão no mesmo endereço.
 *
 *  UM PEDIDO DE CADA VEZ: a lembrança vale uma vez e é trocada no uso. Dois
 *  pedidos juntos com a mesma — o relógio da tela parada e o aviso de
 *  sessão vencida, por exemplo — fariam o segundo ser recusado. */
let retomando: Promise<SessaoDaConta & { entidade: string }> | null = null;

export function retomarConta(cpf: string): Promise<SessaoDaConta & { entidade: string }> {
  if (!retomando) {
    retomando = pedir("/api/conta/retomar", { cpf })
      .then((d) => ({
        token: d.token as string, nome: d.nome ?? "", verificada: d.verificada === true,
        entidade: d.entidade ?? "",
      }))
      .finally(() => { retomando = null; });
  }
  return retomando;
}

export async function esqueciASenha(entidade: string, cpf: string): Promise<CodigoPedido> {
  const d = await pedir("/api/conta/esqueci", { entidade, cpf });
  return { minutos: d.minutos ?? 15, aviso: d.aviso ?? "", codigoDoEnsaio: d.codigo_do_ensaio };
}

export async function trocarASenha(
  entidade: string, cpf: string, codigo: string, senha: string,
): Promise<void> {
  await pedir("/api/conta/trocar-senha", { entidade, cpf, codigo, senha });
}

/** Esta sessão é de conta com senha, e a conta está verificada? Nulo quando
 *  não deu para saber — e aí a tela NÃO trata como não verificada: quem
 *  recusa é o servidor, e ele recusa de qualquer jeito. */
export async function estadoDaConta(
  token: string,
): Promise<{
  conta: boolean;
  verificada: boolean;
  /** O que a própria pessoa enviou e ainda espera a verificação. */
  enviado: { quando: string; arquivos: string[] } | null;
  /** O pedido de verificação por documento, se ela já mandou um. */
  identidade: { situacao: "esperando" | "recusada"; motivo?: string } | null;
} | null> {
  try {
    const r = await fetch(`${BASE}/api/conta/estado`, {
      headers: { authorization: `Bearer ${token}` },
    });
    if (!r.ok) return null;
    const d = await r.json();
    const enviado =
      d.enviado && Array.isArray(d.enviado.arquivos)
        ? { quando: String(d.enviado.quando ?? ""), arquivos: d.enviado.arquivos.map(String) }
        : null;
    const identidade =
      d.identidade && (d.identidade.situacao === "esperando" || d.identidade.situacao === "recusada")
        ? { situacao: d.identidade.situacao, motivo: d.identidade.motivo ? String(d.identidade.motivo) : undefined }
        : null;
    return { conta: d.conta === true, verificada: d.verificada === true, enviado, identidade };
  } catch {
    return null;
  }
}

/** Se quem abriu a sessão é filiado, gestor, ou as duas coisas — para o
 *  menu. Nulo quando não deu para saber: o menu então mostra tudo, como
 *  antes, em vez de esconder o que talvez seja da pessoa. */
export async function verPapeis(
  token: string,
): Promise<{ filiado: boolean; gestor: boolean; escritorio: boolean } | null> {
  try {
    const r = await fetch(`${BASE}/api/acesso/papeis`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!r.ok) {
      descartar(r);
      return null;
    }
    const d = await r.json();
    return {
      filiado: Boolean(d.filiado),
      gestor: Boolean(d.gestor),
      escritorio: Boolean(d.escritorio),
    };
  } catch {
    return null;
  }
}

/** "Sair": encerra a sessão NO SERVIDOR. Nunca levanta — quem está saindo
 *  não tem o que fazer com um erro, e a tela esquece o token de todo jeito. */
export async function sair(token: string): Promise<void> {
  if (!DECLARADA || !token) return;
  try {
    descartar(await fetch(`${BASE}/api/acesso/sair`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    }));
  } catch {
    // Sem rede: a sessão vence sozinha no servidor.
  }
}

export interface Recibo {
  protocolo: string;
  recebido_em: string;
  entidade: string;
  arquivos: Record<string, string>;
  substituiu_protocolo: string;
  /** Os arquivos que a máquina não leu (scanner, foto) e uma pessoa vai
   *  ler. Ausente em servidor antigo: aí é lista vazia, não erro. */
  aguardando_leitura?: string[];
  /** O envio veio de conta ainda não verificada: está guardado, sem
   *  protocolo, e só entra no cadastro quando a identidade for provada. */
  a_espera?: boolean;
}

/**
 * Manda o cadastro. `arquivos` traz os bytes de verdade.
 *
 * Os nomes vão do CONTRATO, nunca do nome que a pessoa deu ao arquivo: o
 * servidor recusa qualquer nome fora do contrato, e mandar "Scan (3).pdf"
 * seria pedir 422 em cima de um cadastro correto.
 */
export async function enviarCadastro(
  token: string,
  rascunho: Rascunho,
  arquivos: Map<number, File>,
): Promise<Recibo> {
  const corpo = new FormData();
  corpo.append("token", token);
  corpo.append("linha", JSON.stringify(linhaDoCadastro(rascunho)));

  // O nome vem do contrato e leva índice quando o tipo aceita vários — três
  // anos de contracheque são três arquivos do mesmo tipo, e mandar os três
  // como "contribuicao.pdf" faria o último apagar os outros no servidor.
  const nomes = nomearDocumentos(rascunho);
  rascunho.documentos.forEach((doc, posicao) => {
    const arquivo = arquivos.get(doc.chave);
    if (!arquivo) {
      throw new ErroDoServidor(
        `O arquivo "${doc.nomeOriginal}" não está mais na memória do ` +
          `navegador. Anexe de novo antes de enviar.`,
        0,
      );
    }
    corpo.append("arquivos", arquivo, nomes.get(posicao) ?? doc.nomeOriginal);
  });

  let resposta: Response;
  try {
    resposta = await fetch(`${BASE}/api/cadastro`, {
      method: "POST",
      body: corpo,
    });
  } catch {
    throw new ErroDoServidor(
      "O envio não completou. Confira a sua conexão e tente de novo — " +
        "nada foi gravado.",
      0,
    );
  }
  const dados = await resposta.json().catch(() => ({}));
  if (!resposta.ok) {
    const d = dados?.detail ?? {};
    throw new ErroDoServidor(
      d.erro ?? "O servidor recusou o cadastro.",
      resposta.status,
      Array.isArray(d.problemas) ? d.problemas : [],
    );
  }
  return dados as Recibo;
}

/** Documentos no rascunho cujos bytes já não estão na memória. */
export function documentosParaReanexar(
  enviados: DocumentoEnviado[],
  arquivos: Map<string, File>,
): DocumentoEnviado[] {
  return enviados.filter((d) => !arquivos.has(d.tipo));
}

// ------------------------------------------------------- consulta (Produto B)

export interface ProcessoAcompanhado {
  numero: string;
  tribunal: string;
  ultimo_movimento: { data: string; nome: string; grau: string } | null;
}

export interface MeusProcessos {
  nome: string;
  processos: ProcessoAcompanhado[];
  /** Quando a gente conferiu o tribunal pela última vez. VAZIO quer dizer
   *  que nunca conferimos — e a tela diz isso, em vez de calar. */
  conferido_em: string;
  limite: string;
}

/** O que o filiado logado acompanha. O CPF NÃO viaja: o servidor filtra pela
 *  sessão, e mandar CPF aqui transformaria a consulta em pesquisa de
 *  filiação. */
export async function meusProcessos(token: string): Promise<MeusProcessos> {
  const r = await fetch(`${BASE}/api/meus-processos`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  const corpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ErroDoServidor(
      corpo?.detail?.erro ?? "não foi possível consultar",
      r.status,
    );
  }
  return {
    nome: corpo.nome ?? "",
    processos: corpo.processos ?? [],
    conferido_em: corpo.conferido_em ?? "",
    limite: corpo.limite ?? "",
  };
}

export interface Retrato {
  linhas: number;
  total: number;
  alcancaveis: number;
  inalcancaveis: number;
  divergentes: number;
  cadastrados: number;
  sem_cadastro: number;
  fora_do_acervo: number;
  com_processo: number;
  nao_sabe_o_processo: number;
  sem_processo: number;
  acompanhando: number;
  processos_acompanhados: number;
  querem_aviso: number;
  falta_por_campo: Record<string, number>;
}

export interface Inalcancavel {
  chave: string;
  nome: string;
  motivo: string;
}

export interface PainelDoGestor {
  nome: string;
  manchete: string;
  retrato: Retrato;
  inalcancaveis: Inalcancavel[];
  tem_acervo: boolean;
  /** Quantos CPFs da planilha do sindicato já pediram apagamento. CONTAGEM,
   *  nunca nome: quem pediu para sair não volta a aparecer numa lista. */
  apagados_a_pedido: number;
}

/** O que a rota de apagamento devolve.
 *
 *  `vestigios` NÃO VAZIO NÃO É ERRO: é a resposta honesta de que sobrou
 *  coisa, e o servidor manda 200 com ela de propósito. Quem desenha a tela
 *  tem de resistir à tentação de pintar isso de verde. */
export interface ResultadoDoApagamento {
  marcador: string;
  banco: Record<string, number>;
  portao: number;
  diario: number;
  arquivos: number;
  rol: number;
  acervo: number;
  logs: number;
  email_conhecido: boolean;
  vestigios: string[];
}

/** Apaga um filiado a pedido (LGPD art. 18, VI).
 *
 *  QUEM ACIONA É O SINDICATO, e por isso isto vive no painel do gestor e
 *  não em tela de filiado: é o sindicato que tem a relação com o titular e
 *  que responde a ele.
 *
 *  O CORPO VAI COM `motivo` E `pedido_por` porque o servidor registra os
 *  dois, e um apagamento sem autor é o que o registro existe para impedir. */
export async function apagarFiliado(
  apelido: string,
  token: string,
  dados: { cpf: string; motivo: string; pedidoPor: string },
): Promise<ResultadoDoApagamento> {
  const r = await fetch(
    `${BASE}/api/entidade/${encodeURIComponent(apelido)}/apagar`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        cpf: dados.cpf,
        motivo: dados.motivo,
        pedido_por: dados.pedidoPor,
      }),
    },
  );
  const corpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ErroDoServidor(
      corpo?.detail?.erro ?? "não foi possível concluir o apagamento",
      r.status,
    );
  }
  return corpo as ResultadoDoApagamento;
}

export async function verCompletude(
  apelido: string,
  token: string,
): Promise<PainelDoGestor> {
  const r = await fetch(
    `${BASE}/api/entidade/${encodeURIComponent(apelido)}/completude`,
    { headers: { Authorization: `Bearer ${token}` } },
  );
  const corpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ErroDoServidor(
      corpo?.detail?.erro ?? "não foi possível abrir o painel",
      r.status,
    );
  }
  return {
    nome: corpo.nome ?? "",
    manchete: corpo.manchete ?? "",
    retrato: corpo.retrato,
    inalcancaveis: corpo.inalcancaveis ?? [],
    tem_acervo: Boolean(corpo.tem_acervo),
    apagados_a_pedido: Number(corpo.apagados_a_pedido ?? 0),
  };
}

/** As áreas do portal.
 *
 *  TRÊS DELAS EXISTIAM COMO ARQUIVO E NENHUMA ERA ALCANÇÁVEL: `main.tsx`
 *  renderiza só `App`, `App` só conhecia o cadastro, e esta própria função
 *  nunca era chamada por ninguém. Tela que não se consegue abrir é tela que
 *  não existe — e o pior é que ela passa por pronta na contagem.
 */
export const TELAS = [
  "cadastro", "area", "acoes", "processos", "atendimento", "painel",
  // Do sindicato: os escritórios que ele contratou.
  "parceiros",
  // As quatro do escritório contratado: início, tribunais, casos, sindicatos.
  "escritorio", "tribunais", "casos", "sindicatos",
] as const;
export type Tela = (typeof TELAS)[number];

/** A área que o link pede, ou `cadastro`.
 *
 *  `?tela=` é a forma canônica. `?painel` e `?consulta` continuam valendo
 *  porque podem estar em links já enviados a alguém, e quebrar o link de
 *  quem já o tem é mandar a pessoa ligar.
 *
 *  Valor desconhecido cai no cadastro: errar o endereço não pode levar a uma
 *  página em branco.
 *
 *  `busca` existe para o TESTE: a suíte roda sem `window`, e uma função que
 *  só se exercita com navegador é uma função que ninguém exercita. Em
 *  produção ninguém passa o argumento.
 */
export function telaDoLink(busca?: string): Tela {
  try {
    const q = new URLSearchParams(busca ?? window.location.search);
    const pedida = (q.get("tela") ?? "").trim().toLowerCase();
    if ((TELAS as readonly string[]).includes(pedida)) return pedida as Tela;
    if (q.has("painel")) return "painel";
    if (q.has("consulta")) return "processos";
  } catch {
    /* sem window: cai no cadastro, que é o padrão */
  }
  return "cadastro";
}

// ------------------------------------------------- minhas ações (checkpoint 7c)

export interface FaltaDoFiliado {
  /** VOCE | CONFERENCIA | TRIBUNAL — ver `nucleo/pendencia.py`. */
  quem: string;
  o_que: string;
}

export interface AcaoDoFiliado {
  id: string;
  rotulo: string;
  /** PARTICIPA | INDETERMINADO | NAO_PARTICIPA */
  estado: string;
  inicio: string;
  fim: string;
  meses: number;
  motivos: string[];
}

export interface OportunidadeDoFiliado {
  trilha: string;
  referencia: string;
  rotulo: string;
  categoria: string;
  /** PODE | FALTA | NAO_PODE */
  veredicto: string;
  periodo_inicio: string;
  periodo_fim: string;
  meses: number;
  motivos: string[];
  notas: string[];
  fonte: string;
  falta: FaltaDoFiliado[];
  /** A apuração, quando o servidor a mandou. `apurado` é texto decimal
   *  ("29000.00") ou `null` enquanto faltar insumo. */
  valor?: ValorApurado | null;
}

export interface PassoDaConta {
  o_que: string;
  resultado: string;
  fonte: string;
}

export interface ValorApurado {
  apurado: string | null;
  /** O que este número NÃO é. Fica junto dele, não no rodapé. */
  aviso: string;
  memoria: PassoDaConta[];
}

export interface GrupoDePendencia {
  quem: string;
  titulo: string;
  explicacao: string;
  itens: string[];
}

export interface MinhasAcoes {
  entidade: string;
  nome: string;
  filiado: string;
  categorias: string[];
  catalogo: string;
  acoes: AcaoDoFiliado[];
  oportunidades: OportunidadeDoFiliado[];
  pendencias: GrupoDePendencia[];
  /** Com qual escritório está cada caso da pessoa, e em que situação. */
  encaminhamentos?: Encaminhamento[];
  /** Inscrições abertas pelo sindicato que alcançam esta pessoa. */
  inscricoes?: Convite[];
  /** Se a pessoa recebe por e-mail os convites e lembretes de inscrição. */
  avisos_de_inscricao?: boolean;
  aviso: string;
}

/** O convite: o sindicato abriu inscrição para uma tese ou ação, com um
 *  escritório e uma data limite, e ela alcança esta pessoa. */
export interface Convite {
  id: string;
  rotulo: string;
  trilha: string;
  /** O NOME do escritório. */
  escritorio: string;
  /** AAAA-MM-DD: o último dia para se inscrever. */
  ate: string;
  aberta: boolean;
  inscrito: boolean;
  /** `true` só quando o veredicto da pessoa é PODE. Falso é "pode ser o seu
   *  caso" — a tela não afirma mais do que isto. */
  enquadra: boolean;
  /** O que depende dela mandar. */
  falta: string[];
  /** A pessoa ainda não enviou o cadastro: inscrever-se não basta. */
  sem_cadastro?: boolean;
}

/** O filiado diz se quer receber por e-mail os avisos de inscrição. */
export async function preferirAvisos(token: string, receber: boolean): Promise<void> {
  const r = await fetch(`${BASE}/api/avisos-de-inscricao`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ receber }),
  });
  if (!r.ok) throw new ErroDoServidor("não foi possível gravar a sua escolha", r.status);
}

/** Entra numa inscrição aberta, ou sai dela. */
export async function inscrever(token: string, chamada: string, sair = false): Promise<void> {
  const r = await fetch(`${BASE}/api/inscricao`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ chamada, sair }),
  });
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    throw new ErroDoServidor(d?.detail?.erro ?? "não foi possível registrar", r.status);
  }
}

/** "20/12/2026", de "2026-12-20". */
export function diaDito(iso: string): string {
  const [a, m, d] = iso.split("-");
  return a && m && d ? `${d}/${m}/${a}` : iso;
}

/** O caso de um filiado, encaminhado pelo sindicato a um escritório. */
export interface Encaminhamento {
  acao: string;
  rotulo: string;
  /** O NOME do escritório, como o sindicato o cadastrou. */
  escritorio: string;
  contato: string;
  /** ENCAMINHADO | RECEBIDO | PENDENTE | COMPLETO */
  situacao: string;
  /** Os documentos que faltam, já em palavras. */
  faltam: string[];
  encaminhado_em: string;
  /** Há modelo de procuração liberado pelo sindicato para este caso. */
  procuracao?: boolean;
}

// ------------------------------------------------- o escritório contratado

export interface EscritorioDoSindicato {
  id: string;
  nome: string;
  contato: string;
  acoes: string[];
  casos: number;
  encaminhados: number;
  recebidos: number;
  pendentes: number;
  completos: number;
  parados: number;
  /** Quem entra por ele. O `id` aponta a pessoa sem carregar o CPF. */
  pessoas?: { id: string; cpf: string; email: string }[];
}

export interface AcaoATriar {
  acao: string;
  rotulo: string;
  /** O escritório responsável pela ação, segundo o cadastro — ou nulo. */
  escritorio: string | null;
  participam: number;
  a_encaminhar: number;
}

export interface VisaoDosEscritorios {
  escritorios: EscritorioDoSindicato[];
  acoes: AcaoATriar[];
}

export interface CasoDoEscritorio {
  cpf: string;
  nome: string;
  email: string;
  telefone: string;
  documentos: { arquivo: string; rotulo: string }[];
  acao: string;
  rotulo: string;
  situacao: string;
  faltam: string[];
  encaminhado_em: string;
  atualizado_em: string;
  /** O caso, passo a passo — só o que aconteceu enquanto é deste escritório. */
  historico?: PassoDoCaso[];
  /** Na visão única: de qual sindicato é o caso. */
  entidade?: string;
  sindicato?: string;
}

export interface PassoDoCaso {
  quando: string;
  o_que: string;
}

/** Um caso, como o SINDICATO o vê: com quem está e o caminho inteiro. */
export interface CasoDoSindicato {
  nome: string;
  /** Mascarado. */
  cpf: string;
  escritorio_id: string;
  escritorio: string;
  rotulo: string;
  situacao: string;
  faltam_em_palavras: string[];
  encaminhado_em: string;
  historico: PassoDoCaso[];
}

/** Uma tese acompanhada (tema de tribunal ou ação coletiva), com o alcance
 *  na base de UM sindicato. O alcance é simulação: ver `lib/teses.ts`. */
export interface Tese {
  id: string;
  /** "tema" | "acao" */
  tipo: string;
  rotulo: string;
  tribunal: string;
  situacao: string;
  data: string;
  questao: string;
  tese: string;
  fonte: string;
  conferida: boolean;
  /** Quem conferiu, pelo portal (o nome do escritório) — vazio se ninguém,
   *  ou se a marca veio do próprio catálogo. */
  conferida_por?: string;
  conferida_em?: string;
  /** Quem está olhando pode marcar como conferida / desfazer. */
  pode_conferir?: boolean;
  pode_desfazer?: boolean;
  /** Por que não dá para conferir, nas palavras do servidor. */
  por_que_nao?: string;
  /** Os critérios em texto, para conferir caso a caso. */
  criterios?: string[];
  /** As condições que a MÁQUINA aplica pessoa por pessoa, já em palavras. */
  condicoes?: string[];
  /** Tema incluído pelo portal: o escritório que incluiu, e se quem olha
   *  pode retirá-lo. */
  incluida_por?: string;
  pode_retirar?: boolean;
  poderiam: number;
  dependem: number;
  fora: number;
  /** O que o TRIBUNAL publica sobre este tema hoje, lido do arquivo oficial
   *  dele. Vem ao lado do catálogo, sem alterá-lo. Ausente quando não há
   *  leitura desse tribunal. */
  no_tribunal?: NoTribunal;
}

export interface NoTribunal {
  /** O texto da tese como o tribunal publicou; vazio se ele não publicou. */
  tese?: string;
  /** A palavra do tribunal ("Mérito Julgado", "Em Julgamento"…). */
  situacao: string;
  decidido: boolean;
  julgado_em: string;
  afetado_em: string;
  lido_em: string;
  fonte: string;
  /** O catálogo e o tribunal não dizem a mesma coisa. */
  diverge: boolean;
  frase: string;
}

/** O que um tribunal julgou ou afetou nos últimos trinta dias, em frase. */
export interface NovidadeNosTribunais {
  id: string;
  evento: string;
  data: string;
  rotulo: string;
  frase: string;
  entidade?: string;
  sindicato?: string;
  /** Veio da leitura do tribunal, e o catálogo ainda não a registra. */
  do_tribunal?: boolean;
}

/** Um sindicato que contratou o escritório, como ele o vê na visão única. */
export interface SindicatoDoEscritorio {
  entidade: string;
  nome: string;
  /** Como ESTE sindicato chama o escritório. */
  escritorio: string;
  casos: number;
  aguardando: number;
  pendentes: number;
  teses?: Tese[];
  /** As carreiras que este sindicato contratou. */
  categorias?: string[];
  /** Quantas pessoas da base são de cada carreira, e em que situação. É o
   *  tamanho do sindicato, NÃO o alcance de um tema. `categoria` vazia é
   *  quem tem cargo que a tabela não reconhece. */
  carreiras?: {
    categoria: string; total: number; ativo: number; aposentado: number;
    pensionista: number; sem_situacao: number;
  }[];
}

/** Um tema novo, FORA do catálogo, que pode interessar. É sugestão para
 *  uma pessoa olhar: `casou` diz que palavras o trouxeram. */
export interface TemaNoRadar {
  tribunal: string;
  numero: string;
  /** "julgado" | "afetado" */
  evento: string;
  data: string;
  /** A palavra do tribunal. */
  situacao: string;
  questao: string;
  casou: string[];
  /** O tribunal não deu a data: vale o dia em que a leitura viu. */
  data_da_leitura?: boolean;
  /** O que ESTE escritório já disse do tema: "interessa", "nao_interessa"
   *  ou "" (ainda não disse). */
  marca?: string;
}

export interface VisaoUnicaDoEscritorio {
  sindicatos: SindicatoDoEscritorio[];
  novidades?: NovidadeNosTribunais[];
  radar?: TemaNoRadar[];
  casos: CasoDoEscritorio[];
  documentos_possiveis: { tipo: string; rotulo: string }[];
}

export interface CasosDoEscritorio {
  escritorio: { id: string; nome: string };
  casos: CasoDoEscritorio[];
  documentos_possiveis: { tipo: string; rotulo: string }[];
}

async function comSessao<T>(
  caminho: string,
  token: string,
  falha: string,
  corpo?: unknown,
): Promise<T> {
  const r = await fetch(`${BASE}${caminho}`, {
    method: corpo === undefined ? "GET" : "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      ...(corpo === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body: corpo === undefined ? undefined : JSON.stringify(corpo),
  });
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) throw new ErroDoServidor(dados?.detail?.erro ?? falha, r.status);
  return dados as T;
}

const ent = (apelido: string) => `/api/entidade/${encodeURIComponent(apelido)}`;

export const verEscritorios = (apelido: string, token: string) =>
  comSessao<VisaoDosEscritorios>(
    `${ent(apelido)}/escritorios`, token, "não foi possível abrir os escritórios",
  );

/** O sindicato mantém os escritórios parceiros: incluir, pessoas, ações,
 *  retirar. `corpo.ato` diz qual. */
export const manterEscritorios = (apelido: string, token: string, corpo: Record<string, unknown>) =>
  comSessao<{ id?: string; devolvidos?: number; completos?: number }>(
    `${ent(apelido)}/escritorios`, token, "não foi possível gravar", corpo,
  );

/** As teses acompanhadas para um sindicato — para a diretoria dele. */
export const verTeses = (apelido: string, token: string) =>
  comSessao<{ teses: Tese[]; novidades: NovidadeNosTribunais[] }>(
    `${ent(apelido)}/teses`, token, "não foi possível abrir as teses",
  );

export interface PessoasDaTese {
  pessoas: { nome: string; cpf: string; como: string }[];
  /** Alcançadas pela tese e ainda não encaminhadas a este escritório. */
  nao_encaminhadas: number;
}

/** Quem uma tese alcança num sindicato, pelo nome. O servidor decide quais
 *  nomes cada um pode ver. */
export const verPessoasDaTese = (apelido: string, token: string, tese: string) =>
  comSessao<PessoasDaTese>(
    `${ent(apelido)}/teses/${encodeURIComponent(tese)}/pessoas`, token,
    "não foi possível abrir as pessoas",
  );

export const verCasosDosEscritorios = (apelido: string, token: string) =>
  comSessao<{ casos: CasoDoSindicato[] }>(
    `${ent(apelido)}/escritorios/casos`, token, "não foi possível abrir os casos",
  );

export const encaminharAoEscritorio = (
  apelido: string, token: string, acao: string, escritorio: string,
) =>
  comSessao<{ encaminhados: number; ja_estavam: number; rotulo: string; avisados: number }>(
    `${ent(apelido)}/encaminhamentos`, token, "não foi possível encaminhar",
    { acao, escritorio },
  );

export const casosDoEscritorio = (apelido: string, token: string) =>
  comSessao<CasosDoEscritorio>(
    `${ent(apelido)}/escritorio/casos`, token, "não foi possível abrir os casos",
  );

/** A fila do escritório em TODOS os sindicatos que o cadastraram, com um
 *  login só. O servidor decide quais são — a tela não pede por nome. */
export const visaoUnicaDoEscritorio = (token: string) =>
  comSessao<VisaoUnicaDoEscritorio>(
    "/api/escritorio/casos", token, "não foi possível abrir os casos",
  );

/** O escritório diz se um tema do radar interessa. "" desfaz. */
export const triarRadar = (token: string, tribunal: string, numero: string, marca: string) =>
  comSessao<{ marca: string }>(
    "/api/escritorio/radar", token, "não foi possível registrar", { tribunal, numero, marca },
  );

export const situarCaso = (
  apelido: string, token: string, cpf: string, acao: string,
  situacao: string, faltam: string[] = [],
) =>
  comSessao<{ situacao: string; faltam: string[] }>(
    `${ent(apelido)}/escritorio/casos`, token, "não foi possível registrar",
    { cpf, acao, situacao, faltam },
  );

/** O PDF de um caso, como endereço temporário para abrir em outra aba. Vem
 *  por POST, com o CPF no corpo: num link ele ficaria no histórico do
 *  navegador e no log do servidor. */
export async function abrirDocumentoDoCaso(
  apelido: string, token: string, cpf: string, arquivo: string,
): Promise<string> {
  const r = await fetch(`${BASE}${ent(apelido)}/escritorio/documento`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ cpf, arquivo }),
  });
  if (!r.ok) {
    const dados = await r.json().catch(() => ({}));
    throw new ErroDoServidor(
      dados?.detail?.erro ?? "não foi possível abrir o documento", r.status,
    );
  }
  return URL.createObjectURL(await r.blob());
}


/** De quais ações o filiado logado faz parte, e o que cabe em cada uma.
 *
 *  O CPF NÃO VIAJA: o servidor filtra pela sessão. Mandar CPF aqui
 *  transformaria a consulta em pesquisa de filiação — exatamente o que o
 *  portão foi desenhado para não ser. */
export async function minhasAcoes(token: string): Promise<MinhasAcoes> {
  const r = await fetch(`${BASE}/api/minhas-acoes`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  const corpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ErroDoServidor(
      corpo?.detail?.erro ?? "não foi possível consultar",
      r.status,
    );
  }
  return {
    entidade: corpo.entidade ?? "",
    nome: corpo.nome ?? "",
    filiado: corpo.filiado ?? "",
    categorias: corpo.categorias ?? [],
    catalogo: corpo.catalogo ?? "",
    acoes: corpo.acoes ?? [],
    oportunidades: corpo.oportunidades ?? [],
    pendencias: corpo.pendencias ?? [],
    inscricoes: Array.isArray(corpo.inscricoes) ? corpo.inscricoes : [],
    avisos_de_inscricao: corpo.avisos_de_inscricao !== false,
    encaminhamentos: Array.isArray(corpo.encaminhamentos) ? corpo.encaminhamentos : [],
    aviso: corpo.aviso ?? "",
  };
}

// -------------------------------------------- panorama do sindicato (8)

export interface Gargalo {
  /** VOCE | CONFERENCIA | TRIBUNAL — ver `nucleo/pendencia.py`. */
  quem: string;
  titulo: string;
  explicacao: string;
  o_que: string;
  pessoas: number;
  exemplos: string[];
  /** Onde, no painel, isto se resolve — dito pelo servidor. Ausente em
   *  servidor anterior, e vazio quando não há lugar. */
  onde?: string;
}

export interface AcaoNaBase {
  acao: string;
  rotulo: string;
  participam: number;
  indeterminados: number;
  nao_participam: number;
  meses_somados: number;
}

/** Uma oportunidade que MUDOU de veredicto de um catálogo para o outro. */
export interface MudancaDeVeredicto {
  referencia: string;
  trilha: string;
  de: string;
  para: string;
  pessoas: number;
  /** Nomes, nunca CPF. "3 pessoas mudaram" não é acionável: o gestor liga
   *  para gente. */
  exemplos: string[];
}

export interface Mudancas {
  /** Qual catálogo produziu o veredicto de agora. */
  catalogo: string;
  total: number;
  /** `true` significa NÃO DÁ PARA SABER, e é diferente de `total: 0`.
   *  Um painel que diz "nada mudou" sem ter como saber é pior que um painel
   *  que não diz nada. */
  sem_banco: boolean;
  grupos: MudancaDeVeredicto[];
}

/** O que a planilha traz, ANTES de valer. `gravado: false` é a prévia. */
/** O que a planilha muda em QUEM CONSEGUE ENTRAR. Só contagens.
 *
 *  A planilha põe gente nova no acesso; ela NÃO troca o e-mail de quem já
 *  entra — isso fica pedido (`trocas_aguardando`) até quem opera o serviço
 *  conferir. É a trava que impede uma conta de gestor de virar todas. */
export interface AcessoPelaPlanilha {
  novos: number;
  /** Novos que vieram com um e-mail que OUTRA pessoa usa: não entram até
   *  quem opera o serviço conferir. Um endereço, uma pessoa. */
  novos_aguardando: number;
  /** Novos que usam um domínio de e-mail fora dos provedores comuns que
   *  já aparece em várias pessoas: esperam por quem opera o serviço. */
  novos_por_dominio: number;
  trocas_aguardando: number;
  trocas_recusadas: number;
  sem_email: number;
  divergentes: number;
  fora_da_planilha: number;
}

export interface PreviaDaPlanilha {
  sha256: string;
  arquivo: string;
  manchete: string;
  linhas: number;
  pessoas: number;
  alcancaveis: number;
  inalcancaveis: number;
  divergentes: number;
  colunas_ausentes: string[];
  /** QUANTOS pediram apagamento e serão pulados — nunca quem. */
  apagados_a_pedido: number;
  /** Ausente em servidor anterior a T26. */
  acesso?: AcessoPelaPlanilha;
  gravado: boolean;
  projetadas?: number;
}

export interface PreviaDosDocumentos {
  sha256: string;
  arquivos: number;
  casaram: number;
  pessoas: number;
  sobraram: { arquivo: string; motivo: string }[];
  sobraram_total: number;
  avisos: string[];
  gravado: boolean;
}

async function enviarFormulario<T>(
  url: string,
  token: string,
  corpo: FormData,
  falha: string,
): Promise<T> {
  // SEM `Content-Type` À MÃO. Num multipart é o navegador que escreve o
  // limite entre as partes; fixar o cabeçalho aqui faria o servidor não
  // achar arquivo nenhum.
  const r = await fetch(url, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: corpo,
  });
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) {
    const problemas: string[] = dados?.detail?.problemas ?? [];
    throw new ErroDoServidor(
      problemas.length ? problemas.join("; ") : (dados?.detail?.erro ?? falha),
      r.status,
    );
  }
  return dados as T;
}

/** O sindicato manda a lista de filiados — CSV ou .xlsx.
 *
 *  EM DUAS ETAPAS. Sem `confirmar`, o servidor só LÊ e devolve o que o
 *  arquivo traz; nada é gravado. Com `confirmar` igual ao `sha256` da
 *  prévia, grava — e recusa se o arquivo for outro. */
export function enviarPlanilha(
  apelido: string,
  token: string,
  arquivo: File,
  confirmar = "",
): Promise<PreviaDaPlanilha> {
  const corpo = new FormData();
  corpo.append("arquivo", arquivo);
  corpo.append("confirmar", confirmar);
  return enviarFormulario(
    `${BASE}/api/entidade/${encodeURIComponent(apelido)}/planilha`,
    token,
    corpo,
    "não foi possível enviar a planilha",
  );
}

/** Os documentos que o SINDICATO já guarda — PDFs, ou um .zip deles. As
 *  mesmas duas etapas da planilha. */
export function enviarDocumentosDoSindicato(
  apelido: string,
  token: string,
  arquivos: File[],
  confirmar = "",
): Promise<PreviaDosDocumentos> {
  const corpo = new FormData();
  for (const arquivo of arquivos) corpo.append("arquivos", arquivo);
  corpo.append("confirmar", confirmar);
  return enviarFormulario(
    `${BASE}/api/entidade/${encodeURIComponent(apelido)}/documentos-do-sindicato`,
    token,
    corpo,
    "não foi possível enviar os documentos",
  );
}

/** O que um envio de rol de substituídos muda — só contagens. */
export interface PreviaDoRol {
  acao: string;
  rotulo: string;
  sha256: string;
  /** A lista VALE como completa: foi declarada assim e lida inteira. */
  completo: boolean;
  /** O que o gestor declarou. Com linha ilegível, a declaração não vale. */
  declarado_completo: boolean;
  constam: number;
  /** Só é maior que zero em lista declarada completa. */
  nao_constam: number;
  /** Da base, fora de uma lista parcial: continuam sem resposta. */
  sem_resposta: number;
  /** CPFs da lista que não são desta base: contados, não guardados. */
  fora_da_base: number;
  invalidas: number;
  gravado: boolean;
}

/** O rol que vale hoje para uma ação. `sem_resposta` é contado contra a
 *  base de AGORA: inclui quem entrou depois do envio. */
export interface RolVigente {
  enviado_em: string;
  arquivo: string;
  completo: boolean;
  declarado_completo: boolean;
  constam: number;
  nao_constam: number;
  sem_resposta: number;
  fora_da_base: number;
  invalidas: number;
}

export interface AcaoComRol {
  acao: string;
  rotulo: string;
  rol: RolVigente | null;
}

function rolEm(apelido: string, resto = ""): string {
  return `${BASE}/api/entidade/${encodeURIComponent(apelido)}/rol-de-substituidos${resto}`;
}

/** O rol de substituídos de UMA ação coletiva — planilha com coluna de CPF,
 *  ou PDF com texto. As mesmas duas etapas da planilha de filiados.
 *
 *  `completo` vai junto nas DUAS etapas, e o servidor recusa a confirmação
 *  se ele mudar: é a declaração que põe gente fora do rol. */
export function enviarRol(
  apelido: string,
  token: string,
  acao: string,
  arquivo: File,
  completo: boolean,
  confirmar = "",
): Promise<PreviaDoRol> {
  const corpo = new FormData();
  corpo.append("arquivo", arquivo);
  corpo.append("acao", acao);
  corpo.append("completo", completo ? "sim" : "");
  corpo.append("confirmar", confirmar);
  return enviarFormulario(
    rolEm(apelido), token, corpo, "não foi possível enviar o rol",
  );
}

/** O que o servidor responde ao envio da ficha financeira. Só contagens:
 *  é remuneração, e valor nenhum volta para a tela do gestor. */
export interface PreviaDaFicha {
  sha256: string;
  pessoas: number;
  competencias: number;
  fora_da_base: number;
  invalidas: number;
  divergentes: number;
  gravado: boolean;
}

function fichaEm(apelido: string): string {
  return `${BASE}/api/entidade/${encodeURIComponent(apelido)}/ficha-financeira`;
}

/** A ficha financeira: a base de cálculo de cada filiado, mês a mês. As
 *  mesmas duas etapas da planilha e do rol — sem `confirmar`, só conta. */
export function enviarFicha(
  apelido: string,
  token: string,
  arquivo: File,
  confirmar = "",
): Promise<PreviaDaFicha> {
  const corpo = new FormData();
  corpo.append("arquivo", arquivo);
  corpo.append("confirmar", confirmar);
  return enviarFormulario(
    fichaEm(apelido), token, corpo, "não foi possível enviar a ficha financeira",
  );
}

export interface FichasRecebidas {
  pessoas: number;
  sem_ficha: number;
  enviado_em: string;
  arquivo: string;
}

export async function verFichas(
  apelido: string,
  token: string,
): Promise<FichasRecebidas> {
  const r = await fetch(fichaEm(apelido), {
    headers: { Authorization: `Bearer ${token}` },
  });
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ErroDoServidor(
      dados?.detail?.erro ?? "não foi possível abrir a ficha financeira", r.status,
    );
  }
  return dados as FichasRecebidas;
}

export async function verRois(
  apelido: string,
  token: string,
): Promise<AcaoComRol[]> {
  const r = await fetch(rolEm(apelido), {
    headers: { Authorization: `Bearer ${token}` },
  });
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ErroDoServidor(
      dados?.detail?.erro ?? "não foi possível abrir os róis", r.status,
    );
  }
  return (dados.acoes ?? []) as AcaoComRol[];
}

export async function retirarRol(
  apelido: string,
  token: string,
  acao: string,
): Promise<boolean> {
  const r = await fetch(rolEm(apelido, "/retirar"), {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ acao }),
  });
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ErroDoServidor(
      dados?.detail?.erro ?? "não foi possível retirar o rol", r.status,
    );
  }
  return Boolean(dados.retirado);
}

/** Uma pessoa na lista "nome por nome" do gestor. O CPF vem MASCARADO: o
 *  inteiro só sai na exportação, que é pedida de propósito e registrada. */
export interface PessoaNaLista {
  nome: string;
  cpf: string;
  cadastrou: boolean;
  pode: boolean;
  /** Os donos das pendências dela: VOCE, CONFERENCIA, TRIBUNAL. */
  depende_de: string[];
  acoes: { id: string; estado: string }[];
  oportunidades: {
    trilha: string;
    referencia: string;
    rotulo: string;
    veredicto: string;
    falta: { quem: string; o_que: string }[];
  }[];
}

function pessoasEm(apelido: string, sufixo = ""): string {
  return `${BASE}/api/entidade/${encodeURIComponent(apelido)}/pessoas${sufixo}`;
}

/** A base, nome por nome, para o gestor da própria entidade. */
export async function verPessoas(
  apelido: string,
  token: string,
): Promise<PessoaNaLista[]> {
  const r = await fetch(pessoasEm(apelido), {
    headers: { Authorization: `Bearer ${token}` },
  });
  const corpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ErroDoServidor(
      corpo?.detail?.erro ?? "não foi possível abrir a lista",
      r.status,
    );
  }
  return corpo.pessoas ?? [];
}

/** A planilha da base, com o CPF inteiro. Vem como `Blob` pelo mesmo motivo
 *  do documento da fila: a sessão vai no cabeçalho, nunca na URL. */
export async function exportarPessoas(
  apelido: string,
  token: string,
): Promise<Blob> {
  const r = await fetch(pessoasEm(apelido, ".csv"), {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!r.ok) {
    const corpo = await r.json().catch(() => ({}));
    throw new ErroDoServidor(
      corpo?.detail?.erro ?? "não foi possível exportar",
      r.status,
    );
  }
  return r.blob();
}

/** O que espera leitura por uma PESSOA: documentos que abrem mas que a
 *  máquina não lê (foto, scanner). `sem_banco` = não dá para saber. */
export interface FilaDeLeitura {
  documentos: number;
  pessoas: number;
  /** O que alguém abriu e NÃO conseguiu ler: a quem pedir de novo. */
  ilegiveis: number;
  sem_banco: boolean;
}

/** Um documento na fila de leitura do gestor. NOME, nunca CPF: o `id` é o
 *  que identifica o documento, e ele não traz o CPF em claro. */
export interface DocumentoNaFila {
  id: string;
  nome: string;
  tipo: string;
  rotulo: string;
  recebido_em: string;
}

export interface Conferencia {
  pendentes: DocumentoNaFila[];
  ilegiveis: DocumentoNaFila[];
  dispositivos: string[];
}

export interface LeituraHumana {
  resultado: "lido" | "ilegivel";
  fatos: Record<string, string>;
  observacao: string;
}

function conferenciaEm(apelido: string, resto = ""): string {
  return `${BASE}/api/entidade/${encodeURIComponent(apelido)}/conferencia${resto}`;
}

/** A fila de leitura, para o gestor da própria entidade. */
export async function verConferencia(
  apelido: string,
  token: string,
): Promise<Conferencia> {
  const r = await fetch(conferenciaEm(apelido), {
    headers: { Authorization: `Bearer ${token}` },
  });
  const corpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ErroDoServidor(
      corpo?.detail?.erro ?? "não foi possível abrir a fila de leitura",
      r.status,
    );
  }
  return {
    pendentes: corpo.pendentes ?? [],
    ilegiveis: corpo.ilegiveis ?? [],
    dispositivos: corpo.dispositivos ?? [],
  };
}

/** Os bytes do documento, para o gestor LER.
 *
 *  Vem como `Blob` e não como link: a sessão vai no cabeçalho
 *  `Authorization`, e um link comum não a levaria — pôr o token na URL o
 *  deixaria no histórico do navegador e em qualquer log de proxy. */
export async function abrirDocumento(
  apelido: string,
  token: string,
  id: string,
): Promise<Blob> {
  const r = await fetch(conferenciaEm(apelido, `/${id}/arquivo`), {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!r.ok) {
    const corpo = await r.json().catch(() => ({}));
    throw new ErroDoServidor(
      corpo?.detail?.erro ?? "não foi possível abrir o documento",
      r.status,
    );
  }
  return new Blob([await r.arrayBuffer()], { type: "application/pdf" });
}

/** O gestor registra o que leu — ou que não deu para ler.
 *
 *  O que vai aqui vira FATO no servidor. A recusa dele volta com a lista de
 *  problemas, e é ela que sobe: "a data está no futuro" diz ao gestor o que
 *  corrigir; "leitura não registrada" não diz nada. */
export async function registrarLeitura(
  apelido: string,
  token: string,
  id: string,
  leitura: LeituraHumana,
): Promise<void> {
  const r = await fetch(conferenciaEm(apelido, `/${id}`), {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      resultado: leitura.resultado,
      fatos: leitura.fatos,
      observacao: leitura.observacao,
    }),
  });
  if (!r.ok) {
    const corpo = await r.json().catch(() => ({}));
    const problemas: string[] = corpo?.detail?.problemas ?? [];
    throw new ErroDoServidor(
      problemas.length
        ? problemas.join("; ")
        : (corpo?.detail?.erro ?? "não foi possível registrar a leitura"),
      r.status,
    );
  }
}

export interface Panorama {
  entidade: string;
  nome: string;
  manchete: string;
  pessoas: number;
  /** Destes, quantos já mandaram documento pelo portal. São dois números
   *  diferentes e o gestor precisa dos dois. */
  cadastrados: number;
  aptos: number;
  categorias: string[];
  catalogo: string;
  leu_documentos: boolean;
  /** De quando são os números. Num sindicato grande podem ser de alguns
   *  minutos atrás; vazio em servidor antigo. */
  atualizado_em: string;
  por_acao: AcaoNaBase[];
  /** Do maior para o menor. A ORDEM É A INFORMAÇÃO. */
  gargalos: Gargalo[];
  limite: string;
  mudancas: Mudancas;
  aguardando_leitura: FilaDeLeitura;
}

/** O que o sindicato resolve primeiro. Só para gestor da própria entidade:
 *  o servidor confere a sessão antes de conferir se é gestor, e nessa
 *  ordem. */
export async function verPanorama(
  apelido: string,
  token: string,
  /** "Atualizar agora": pede os números exatos, mesmo que demore. */
  agora = false,
): Promise<Panorama> {
  const r = await fetch(
    `${BASE}/api/entidade/${encodeURIComponent(apelido)}/panorama${agora ? "?agora=1" : ""}`,
    { headers: { Authorization: `Bearer ${token}` } },
  );
  const corpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ErroDoServidor(
      corpo?.detail?.erro ?? "não foi possível abrir o panorama",
      r.status,
    );
  }
  return {
    entidade: corpo.entidade ?? "",
    nome: corpo.nome ?? "",
    manchete: corpo.manchete ?? "",
    pessoas: corpo.pessoas ?? 0,
    cadastrados: corpo.cadastrados ?? 0,
    aptos: corpo.aptos ?? 0,
    categorias: corpo.categorias ?? [],
    catalogo: corpo.catalogo ?? "",
    leu_documentos: Boolean(corpo.leu_documentos),
    atualizado_em: typeof corpo.atualizado_em === "string" ? corpo.atualizado_em : "",
    por_acao: corpo.por_acao ?? [],
    gargalos: corpo.gargalos ?? [],
    limite: corpo.limite ?? "",
    // SEM A CHAVE, "não dá para saber" — e não "nada mudou". Um servidor
    // mais antigo que não manda `mudancas` não deve fazer a tela afirmar
    // que está tudo igual.
    mudancas: corpo.mudancas ?? {
      catalogo: "", total: 0, sem_banco: true, grupos: [],
    },
    // Mesma regra: sem a chave, "não dá para saber", nunca "fila vazia".
    aguardando_leitura: {
      documentos: 0, pessoas: 0, ilegiveis: 0, sem_banco: true,
      ...(corpo.aguardando_leitura ?? {}),
    },
  };
}

// ------------------- o que o sindicato já sabe sobre a pessoa (etapa 2)

export type CamposConhecidos = Record<string, string>;

export interface MeuCadastro {
  conhecido: boolean;
  campos: CamposConhecidos;
  /** Tipos de documento que já temos desta pessoa. */
  documentos: string[];
  aviso: string;
}

/** O que já sabemos de quem abriu a sessão. O CPF NÃO viaja: o servidor
 *  filtra pela sessão, e o que esta rota devolve é o cadastro inteiro de uma
 *  pessoa — aceitar parâmetro aqui seria pior que nas outras. */
export async function meuCadastro(token: string): Promise<MeuCadastro> {
  const r = await fetch(`${BASE}/api/meu-cadastro`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  const corpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new ErroDoServidor(
      corpo?.detail?.erro ?? "não foi possível consultar",
      r.status,
    );
  }
  return {
    conhecido: Boolean(corpo.conhecido),
    campos: corpo.campos ?? {},
    documentos: corpo.documentos ?? [],
    aviso: corpo.aviso ?? "",
  };
}

// ------------------------------------------------------------ atendimento

export interface RespostaDoAtendimento {
  /** O assunto que o servidor entendeu — ou "nao_entendi". */
  assunto: string;
  /** Um parágrafo por item. */
  resposta: string[];
  /** Perguntas que ele sabe responder, para oferecer em seguida. */
  sugestoes: string[];
}

/** Pergunta ao Proto, o assistente automático. NÃO leva CPF: o servidor responde
 *  sobre quem abriu a sessão, e só sobre ela. */
export async function perguntar(
  token: string,
  pergunta: string,
): Promise<RespostaDoAtendimento> {
  return perguntarEm("/api/atendimento", token, pergunta);
}

/** Pergunta ao Proto DO GESTOR: responde sobre a base do sindicato, com o
 *  que o painel já diz. O servidor recusa quem não é gestor dele. */
/** O Proto do ESCRITÓRIO: responde com a fila dele, e só com ela. */
export async function perguntarComoEscritorio(
  entidade: string,
  token: string,
  pergunta: string,
): Promise<RespostaDoAtendimento> {
  return perguntarEm(
    `/api/entidade/${encodeURIComponent(entidade)}/escritorio/atendimento`,
    token, pergunta,
  );
}

/** O Proto do escritório, sobre a fila inteira dele (todos os sindicatos). */
export async function perguntarComoEscritorioEmTodos(
  token: string,
  pergunta: string,
): Promise<RespostaDoAtendimento> {
  return perguntarEm("/api/escritorio/atendimento", token, pergunta);
}

export async function perguntarComoGestor(
  entidade: string,
  token: string,
  pergunta: string,
): Promise<RespostaDoAtendimento> {
  return perguntarEm(
    `/api/entidade/${encodeURIComponent(entidade)}/atendimento`,
    token,
    pergunta,
  );
}

async function perguntarEm(
  caminho: string,
  token: string,
  pergunta: string,
): Promise<RespostaDoAtendimento> {
  const r = await fetch(`${BASE}${caminho}`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ pergunta }),
  });
  const corpo = await r.json().catch(() => ({}));
  if (!r.ok) {
    // COM O ESTADO, para a tela saber que a sessão morreu e voltar ao
    // portão — sem ele, sessão vencida virava "o Proto não respondeu".
    const detalhe = corpo?.detail;
    throw new ErroDoServidor(
      (typeof detalhe === "string" ? detalhe : detalhe?.erro) ??
        "o Proto não respondeu",
      r.status,
    );
  }
  return corpo as RespostaDoAtendimento;
}

// ---------------------------------------------------------------------------
// A VERIFICAÇÃO POR DOCUMENTO. A pessoa manda o RG ou a CNH; a máquina lê e
// aponta; quem confere é o gestor do sindicato.

export type LidoNoDocumento = "confere" | "nao_lido" | "nao_achado" | "outro";

export interface IdentidadeNaFila {
  /** Aponta a linha; não é o CPF. */
  id: string;
  nome: string;
  quando: string;
  /** Qual pedido é este; volta na decisão. */
  pedido: string;
  leitura: { cpf?: LidoNoDocumento; nome?: LidoNoDocumento };
}

export const MOTIVOS_DA_RECUSA: [string, string][] = [
  ["ilegivel", "Não dá para ler"],
  ["outra_pessoa", "É de outra pessoa"],
  ["nao_e_documento", "Não é documento de identidade"],
];

/** O que a máquina leu, em uma frase para quem vai conferir. */
export function leituraDita(l: IdentidadeNaFila["leitura"]): { frase: string; tom: "bom" | "alerta" | "neutro" } {
  if (l.cpf === "outro")
    return { frase: "Atenção: o CPF escrito no documento é de outra pessoa.", tom: "alerta" };
  if (l.cpf === "confere" && l.nome === "confere")
    return { frase: "A máquina leu o CPF e o nome no documento, e conferem.", tom: "bom" };
  if (l.cpf === "confere")
    return { frase: "A máquina leu o CPF no documento, e confere. O nome, confira olhando.", tom: "bom" };
  if (l.cpf === "nao_lido")
    return { frase: "É foto ou digitalização: a máquina não lê. Confira olhando.", tom: "neutro" };
  return { frase: "A máquina não achou o CPF desta pessoa no documento. Confira olhando.", tom: "alerta" };
}

function identidadesEm(apelido: string, resto = ""): string {
  return `${BASE}/api/entidade/${encodeURIComponent(apelido)}/identidades${resto}`;
}

export async function verIdentidades(apelido: string, token: string): Promise<IdentidadeNaFila[]> {
  const r = await fetch(identidadesEm(apelido), {
    headers: { Authorization: `Bearer ${token}` },
  });
  const corpo = await r.json().catch(() => ({}));
  if (!r.ok)
    throw new ErroDoServidor(corpo?.detail?.erro ?? "não foi possível abrir a fila", r.status);
  return corpo.esperando ?? [];
}

export async function abrirIdentidade(apelido: string, token: string, id: string, pedido: string): Promise<Blob> {
  const r = await fetch(identidadesEm(apelido, "/ver"), {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ id, pedido }),
  });
  if (!r.ok) {
    const corpo = await r.json().catch(() => ({}));
    throw new ErroDoServidor(corpo?.detail?.erro ?? "não foi possível abrir o documento", r.status);
  }
  return r.blob();
}

export async function decidirIdentidade(
  apelido: string,
  token: string,
  id: string,
  pedido: string,
  decisao: "confere" | "nao_confere",
  motivo = "",
): Promise<void> {
  const r = await fetch(identidadesEm(apelido, "/decidir"), {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    // `pedido` diz QUAL pedido foi aberto: a decisão só vale para ele.
    body: JSON.stringify({ id, pedido, decisao, motivo }),
  });
  if (!r.ok) {
    const corpo = await r.json().catch(() => ({}));
    throw new ErroDoServidor(corpo?.detail?.erro ?? "não foi possível registrar", r.status);
  }
}

/** O filiado manda o próprio documento de identidade (PDF). */
export async function mandarIdentidade(token: string, arquivo: File): Promise<void> {
  const corpo = new FormData();
  corpo.append("arquivo", arquivo, "identidade.pdf");
  const r = await fetch(`${BASE}/api/conta/identidade`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: corpo,
  });
  if (!r.ok) {
    const d = await r.json().catch(() => ({}));
    throw new ErroDoServidor(d?.detail?.erro ?? "não foi possível enviar o documento", r.status);
  }
}


// ---------------------------------------------------------------------------
// O QUE A MÁQUINA LEU de um documento digitalizado, para o gestor CONFERIR em
// vez de digitar. É sugestão: nada é gravado até ele registrar.

export interface SugestaoDeLeitura {
  /** O servidor tem o leitor de imagem instalado? */
  disponivel: boolean;
  /** Conseguiu tirar algum texto da imagem? */
  leu: boolean;
  campos: Record<string, { valor: string; trecho: string }>;
  /** Campos em que o documento traz mais de um valor: não se escolhe. */
  divergentes: string[];
}

/** Nunca falha para quem chama: sem sugestão, o gestor digita como antes. */
export async function sugerirLeitura(
  apelido: string,
  token: string,
  id: string,
): Promise<SugestaoDeLeitura | null> {
  try {
    const r = await fetch(
      `${BASE}/api/entidade/${encodeURIComponent(apelido)}/conferencia/${encodeURIComponent(id)}/sugestao`,
      { headers: { Authorization: `Bearer ${token}` } },
    );
    if (!r.ok) return null;
    const d = await r.json();
    return {
      disponivel: d.disponivel === true,
      leu: d.leu === true,
      campos: d.campos && typeof d.campos === "object" ? d.campos : {},
      divergentes: Array.isArray(d.divergentes) ? d.divergentes.map(String) : [],
    };
  } catch {
    return null;
  }
}


// ---------------------------------------------------------------------------
// A INSCRIÇÃO COM DATA LIMITE, para o sindicato.

export interface InscricaoAberta {
  id: string;
  referencia: string;
  rotulo: string;
  trilha: string;
  ate: string;
  escritorio: { id: string; nome: string };
  aberta: boolean;
  encerrada: boolean;
  /** "proposta" (o escritório pediu e o sindicato ainda não liberou),
   *  "aberta" ou "recusada". */
  situacao: string;
  inscritos: number;
  /** Quantos da base a tese ou ação alcança. */
  podem: number;
  /** Quantos convites por e-mail já saíram. */
  convidados: number;
  /** Quantos alcançados não têm e-mail no sindicato; nulo enquanto o envio
   *  não chegou ao fim. */
  sem_email: number | null;
}

/** O que o ESCRITÓRIO propôs num sindicato, e em que pé está. */
export interface PropostaDoEscritorio {
  id: string;
  referencia: string;
  rotulo: string;
  ate: string;
  situacao: string;
  aberta: boolean;
  encerrada: boolean;
  inscritos: number;
}

export const verPropostas = (apelido: string, token: string) =>
  comSessao<{ chamadas: PropostaDoEscritorio[]; opcoes: { referencia: string; rotulo: string }[] }>(
    `${ent(apelido)}/escritorio/chamadas`, token, "não foi possível abrir as inscrições",
  );

export const manterPropostas = (apelido: string, token: string, corpo: Record<string, unknown>) =>
  comSessao<{ id: string; situacao: string }>(
    `${ent(apelido)}/escritorio/chamadas`, token, "não foi possível gravar", corpo,
  );

// ------------------------------------------------ o modelo de procuração
//
// O escritório envia o modelo DELE, o sindicato libera, o filiado baixa para
// assinar. `sha` é a impressão digital do arquivo: quem libera diz qual
// arquivo abriu, e se o escritório trocou depois a liberação não vale.

export interface ArquivoDoModelo {
  sha: string;
  quando: string;
}

export interface ModeloDeProcuracao {
  /** "" é o modelo geral do escritório. */
  acao: string;
  rotulo: string;
  proposta: ArquivoDoModelo | null;
  vigente: ArquivoDoModelo | null;
}

export interface ModeloNaFila extends ModeloDeProcuracao {
  escritorio: string;
  nome: string;
}

async function pdfDaSessao(caminho: string, token: string, corpo: unknown, falha: string): Promise<Blob> {
  const r = await fetch(`${BASE}${caminho}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify(corpo),
  });
  if (!r.ok) {
    const dados = await r.json().catch(() => ({}));
    throw new ErroDoServidor(dados?.detail?.erro ?? falha, r.status);
  }
  return r.blob();
}

export const verModelosDoEscritorio = (apelido: string, token: string) =>
  comSessao<{ modelos: ModeloDeProcuracao[] }>(
    `${ent(apelido)}/escritorio/procuracao`, token, "não foi possível abrir os modelos",
  );

export async function enviarModeloDeProcuracao(
  apelido: string, token: string, acao: string, arquivo: File,
): Promise<{ sha: string; situacao: string }> {
  const corpo = new FormData();
  corpo.append("acao", acao);
  corpo.append("arquivo", arquivo);
  const r = await fetch(`${BASE}${ent(apelido)}/escritorio/procuracao`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: corpo,
  });
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) throw new ErroDoServidor(dados?.detail?.erro ?? "não foi possível enviar o modelo", r.status);
  return dados;
}

export const abrirModeloDoEscritorio = (apelido: string, token: string, acao: string, sha: string) =>
  pdfDaSessao(`${ent(apelido)}/escritorio/procuracao/ver`, token, { acao, sha }, "não foi possível abrir o modelo");

export const retirarModeloDoEscritorio = (apelido: string, token: string, acao: string) =>
  comSessao<{ retirado: boolean }>(
    `${ent(apelido)}/escritorio/procuracao/retirar`, token, "não foi possível retirar", { acao },
  );

export const verModelosDeProcuracao = (apelido: string, token: string) =>
  comSessao<{ modelos: ModeloNaFila[] }>(
    `${ent(apelido)}/procuracoes`, token, "não foi possível abrir os modelos",
  );

export const abrirModeloPeloGestor = (apelido: string, token: string, escritorio: string, acao: string, sha: string) =>
  pdfDaSessao(`${ent(apelido)}/procuracoes/ver`, token, { escritorio, acao, sha }, "não foi possível abrir o modelo");

export const decidirModeloDeProcuracao = (
  apelido: string, token: string,
  corpo: { ato: "liberar" | "nao_liberar" | "retirar"; escritorio: string; acao: string; sha?: string },
) => comSessao<{ situacao: string }>(`${ent(apelido)}/procuracoes`, token, "não foi possível gravar", corpo);

/** O modelo que o FILIADO baixa para assinar: o do escritório do caso dele. */
export const baixarMinhaProcuracao = (token: string, acao: string) =>
  pdfDaSessao("/api/minha-procuracao", token, { acao }, "não foi possível baixar o modelo");

/** O advogado inclui um tema do tribunal na lista de teses de um sindicato,
 *  com a carreira e os critérios que ele escreve — ou retira o que incluiu. */
export const manterTema = (
  apelido: string, token: string,
  corpo:
    | {
        ato: "incluir"; tribunal: string; numero: string; categoria: string; criterios: string[];
        /** `situacao` é lista; as datas são AAAA-MM-DD. Vazio = sem a condição. */
        condicoes?: Record<string, string | string[]>;
      }
    | { ato: "retirar"; tribunal: string; numero: string },
) => comSessao<{ id: string }>(`${ent(apelido)}/escritorio/temas`, token, "não foi possível gravar", corpo);

/** O sindicato só retira. */
export const retirarTemaPeloSindicato = (apelido: string, token: string, tribunal: string, numero: string) =>
  comSessao<{ id: string }>(`${ent(apelido)}/temas`, token, "não foi possível retirar",
    { ato: "retirar", tribunal, numero });

/** O advogado do escritório marca a tese como conferida (ou desfaz); o
 *  sindicato só desfaz. É o que faz o filiado alcançado ler "você pode". */
export const conferirTese = (apelido: string, token: string, id: string, ato: "conferir" | "desfazer") =>
  comSessao<{ id: string; conferida: boolean }>(
    `${ent(apelido)}/teses/conferir`, token, "não foi possível gravar", { id, ato },
  );

export interface VisaoDasInscricoes {
  chamadas: InscricaoAberta[];
  opcoes: { referencia: string; rotulo: string; trilha: string; podem?: number }[];
  escritorios: { id: string; nome: string }[];
}

export const verInscricoes = (apelido: string, token: string) =>
  comSessao<VisaoDasInscricoes>(
    `${ent(apelido)}/chamadas`, token, "não foi possível abrir as inscrições",
  );

export const manterInscricoes = (apelido: string, token: string, corpo: Record<string, unknown>) =>
  comSessao<{ id: string; ate: string; encerrada: boolean }>(
    `${ent(apelido)}/chamadas`, token, "não foi possível gravar", corpo,
  );
