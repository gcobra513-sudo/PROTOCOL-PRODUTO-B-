/**
 * A tela que o cadastro promete.
 *
 * O último passo do cadastro diz, com estas palavras: "a gente lê os seus
 * documentos e mostra de quais ações você faz parte e o que pode ser feito em
 * cada uma". Até o checkpoint 7c o motor calculava isso e ninguém via.
 *
 * A ORDEM DOS BLOCOS É A DECISÃO DE DESENHO, e ela é o contrário da ordem em
 * que o motor pensa:
 *
 *   1. PENDÊNCIAS, separadas por quem destrava. Vem primeiro porque é a
 *      única parte sobre a qual a pessoa pode AGIR hoje — e porque é o que
 *      corta o telefonema. "Depende do tribunal" é resposta completa;
 *   2. DE QUAIS AÇÕES VOCÊ FAZ PARTE, com o período. O período não é detalhe
 *      técnico: é a pessoa poder conferir a nossa conta dos anos dela antes
 *      de qualquer valor existir;
 *   3. O QUE CABE EM CADA UMA, nas duas trilhas.
 *
 * E O QUE ESTA TELA NÃO FAZ: não promete dinheiro, não esconde "não cabe", e
 * não chama de erro o estado em que não há nada homologado. Hoje o catálogo
 * tem `homologado = "N"` em tudo, então a tela mostra muita conferência
 * pendente — e isso é o retrato certo, não defeito de tela.
 */
import { useEffect, useState } from "react";

import { Aviso, Botao, Cartao } from "../componentes/ui";
import { sessaoMorreu } from "../lib/sessao";
import { Entrada } from "./Entrada";
import { ComQuemEsta } from "../componentes/ComQuemEsta";
import * as api from "../lib/envio";
import {
  comoFrase,
  explicacaoDaTrilha,
  periodo,
  emReais,
  fonteQueViraLink,
  resumo,
  rotuloDaTrilha,
  rotuloDoEstado,
  rotuloDoVeredicto,
  semPrefixo,
  tomDoEstado,
  tomDoVeredicto,
  type Tom,
} from "../lib/veredicto";

const CORES: Record<Tom, string> = {
  bom: "border-bom/40 bg-bom/10 text-bom",
  neutro: "border-borda bg-papel text-tinta/80",
  alerta: "border-alerta/40 bg-alerta/10 text-alerta",
};

function Selo({ tom, children }: { tom: Tom; children: React.ReactNode }) {
  return (
    <span
      className={`inline-block shrink-0 rounded-full border px-3 py-1 text-[13px] font-semibold ${CORES[tom]}`}
    >
      {children}
    </span>
  );
}

/** As pendências, por quem destrava. É o bloco que existe para a pessoa não
 *  precisar ligar: cada grupo diz de quem é e o que esperar.
 *
 *  EM DOIS LUGARES (01/12/2026). O que depende DELA sobe para o começo da
 *  tela, à vista. O que depende do sindicato e do tribunal vai para o fim,
 *  recolhido: era uma lista longa de termos jurídicos sobre os quais ela não
 *  pode fazer nada, na frente da notícia que ela veio ver. */
function Pendencias({ grupos, de }: { grupos: api.GrupoDePendencia[]; de: "voce" | "outros" }) {
  const comItens = grupos.filter(
    (g) => g.itens.length > 0 && (g.quem === "VOCE") === (de === "voce"),
  );
  if (comItens.length === 0) return null;
  const lista = comItens.map((g) => (
    <div key={g.quem} className="rounded-md border border-borda bg-papel p-4">
      <p className="font-semibold text-tinta">{g.titulo}</p>
      <p className="mt-1 text-[14px] leading-relaxed text-tinta/70">{g.explicacao}</p>
      <ul className="mt-3 list-disc space-y-1 pl-5 text-[15px] text-tinta">
        {g.itens.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  ));
  if (de === "voce") {
    return <Cartao titulo="O que depende de você">{lista}</Cartao>;
  }
  const quantos = comItens.reduce((n, g) => n + g.itens.length, 0);
  return (
    <Cartao
      titulo="O que não depende de você"
      explicacao="Está com o sindicato ou com o tribunal. Não é preciso fazer nada nem ligar."
    >
      <details>
        <summary className="min-h-[44px] cursor-pointer text-[16px] font-medium text-acento underline">
          {quantos === 1 ? "Ver o item que está com eles" : `Ver os ${quantos} itens que estão com eles`}
        </summary>
        <div className="mt-3 space-y-4">{lista}</div>
      </details>
    </Cartao>
  );
}

function Acoes({ acoes, semCadastro, onCadastrar }: {
  acoes: api.AcaoDoFiliado[];
  /** A pessoa ainda não enviou o cadastro: não há o que cruzar AINDA. */
  semCadastro: boolean;
  onCadastrar?: () => void;
}) {
  return (
    <Cartao
      titulo="De quais ações você faz parte"
      explicacao="O que decide é o seu tempo de filiação dentro do período da ação. Por isso os comprovantes de contribuição valem tanto."
    >
      {acoes.length === 0 && semCadastro ? (
        // NÃO É "não há ação para a sua categoria": é que ela ainda não
        // mandou o cadastro, e dizer a primeira coisa a faria desistir.
        <>
          <Aviso tom="neutro">
            Para sabermos de quais ações você faz parte, falta o seu cadastro com os
            documentos.
          </Aviso>
          {onCadastrar ? (
            <Botao tipo="principal" onClick={onCadastrar}>Enviar meu cadastro</Botao>
          ) : null}
        </>
      ) : acoes.length === 0 ? (
        <Aviso tom="neutro">
          Ainda não há ação cadastrada para a sua categoria. Isso não quer
          dizer que você não tenha direito a nada — quer dizer que não há o
          que cruzar com os seus dados hoje.
        </Aviso>
      ) : (
        acoes.map((a) => {
          const faixa = periodo(a.inicio, a.fim, a.meses);
          return (
            <div
              key={a.id}
              className="rounded-md border border-borda bg-papel p-4"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <p className="font-semibold text-tinta">{a.rotulo}</p>
                <Selo tom={tomDoEstado(a.estado)}>
                  {rotuloDoEstado(a.estado)}
                </Selo>
              </div>
              {faixa ? (
                <p className="mt-2 text-[15px] text-tinta">
                  Você entra <strong>{faixa}</strong>.{" "}
                  <span className="text-tinta/70">
                    Filiação parcial é participação parcial: conta só o que
                    você viveu.
                  </span>
                </p>
              ) : null}
              {a.motivos.length > 0 ? (
                <ul className="mt-2 space-y-1 text-[14px] leading-relaxed text-tinta/70">
                  {a.motivos.map((m) => (
                    <li key={m}>{comoFrase(semPrefixo(m, a.rotulo))}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          );
        })
      )}
    </Cartao>
  );
}

function Trilha({
  trilha,
  oportunidades,
}: {
  trilha: string;
  oportunidades: api.OportunidadeDoFiliado[];
}) {
  if (oportunidades.length === 0) return null;
  return (
    <Cartao titulo={rotuloDaTrilha(trilha)} explicacao={explicacaoDaTrilha(trilha)}>
      {oportunidades.map((o) => {
        const faixa = periodo(o.periodo_inicio, o.periodo_fim, o.meses);
        return (
          <div
            key={`${o.trilha}-${o.referencia}`}
            className="rounded-md border border-borda bg-papel p-4"
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <p className="font-semibold text-tinta">
                {/* O rótulo do motor já vem prefixado com a trilha, e aqui
                    isso repetiria o título do cartão. */}
                {o.rotulo.replace(/^(Executar|Ajuizar):\s*/, "")}
              </p>
              <Selo tom={tomDoVeredicto(o.veredicto)}>
                {rotuloDoVeredicto(o.veredicto)}
              </Selo>
            </div>
            {faixa ? (
              <p className="mt-2 text-[15px] text-tinta">
                Período considerado: <strong>{faixa}</strong>.
              </p>
            ) : null}
            {/* QUANDO NÃO PODE AINDA, O PORQUÊ FICA À VISTA: é a resposta.
                Quando pode, os motivos e as ressalvas são o apoio da
                resposta — a um toque, e não na frente do resultado. */}
            {o.veredicto !== "PODE" && o.motivos.length > 0 ? (
              <ul className="mt-2 space-y-1 text-[14px] leading-relaxed text-tinta/70">
                {o.motivos.map((m) => (
                  <li key={m}>{comoFrase(semPrefixo(m, o.rotulo))}</li>
                ))}
              </ul>
            ) : null}
            {(o.veredicto === "PODE" ? o.motivos.length : 0) + o.notas.length > 0 ? (
              <details className="mt-2">
                <summary className="min-h-[44px] cursor-pointer text-[15px] font-medium text-acento underline">
                  Em que esta resposta se apoia
                </summary>
                <ul className="mt-1 space-y-1 text-[14px] leading-relaxed text-tinta/70">
                  {(o.veredicto === "PODE" ? o.motivos : []).concat(o.notas).map((m) => (
                    <li key={m}>{comoFrase(semPrefixo(m, o.rotulo))}</li>
                  ))}
                </ul>
              </details>
            ) : null}
            {/* A CONTA, quando ela existe. O número vem com o que ele NÃO
                é escrito logo abaixo, no mesmo quadro: separado dele, o
                aviso viraria rodapé e o número viraria promessa. */}
            {emReais(o.valor?.apurado) ? (
              <div className="mt-3 rounded-md border border-borda bg-carta p-4">
                <p className="text-sm font-semibold uppercase tracking-wide text-tinta/60">
                  Apuração preliminar e bruta
                </p>
                <p className="mt-1 text-2xl font-bold text-tinta">
                  {emReais(o.valor?.apurado)}
                </p>
                <p className="mt-2 text-[14px] leading-relaxed text-tinta/75">
                  {o.valor?.aviso}
                </p>
                {o.valor?.memoria.length ? (
                  <details className="mt-3">
                    <summary className="cursor-pointer text-[15px] font-medium text-acento underline">
                      Ver como a conta foi feita
                    </summary>
                    <ol className="mt-2 list-decimal space-y-2 pl-5 text-[14px] leading-relaxed text-tinta/80">
                      {o.valor.memoria.map((p) => (
                        <li key={`${p.o_que}-${p.resultado}`}>
                          <strong>{p.o_que}:</strong> {p.resultado}
                          {p.fonte ? <span className="text-tinta/60"> — {p.fonte}</span> : null}
                        </li>
                      ))}
                    </ol>
                  </details>
                ) : null}
              </div>
            ) : null}
            {/* A fonte fica na tela, não no rodapé: quem quiser conferir o
                que dizemos tem de poder ir ao texto do tribunal. */}
            {fonteQueViraLink(o.fonte) ? (
              <p className="mt-3 text-[14px]">
                <a
                  href={fonteQueViraLink(o.fonte)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-medium text-tinta underline"
                >
                  Ver a fonte desta informação
                </a>
              </p>
            ) : null}
          </div>
        );
      })}
    </Cartao>
  );
}

/** O CONVITE: o sindicato abriu inscrição, com um escritório e um prazo.
 *
 * DIZ "VOCÊ SE ENQUADRA" SÓ QUANDO O SERVIDOR DIZ (`enquadra`). Na dúvida é
 * "pode ser o seu caso" — um prazo correndo não transforma dúvida em
 * promessa. E diz, ANTES do botão, o que se inscrever autoriza: o escritório
 * passa a ver os documentos e o contato da pessoa. */
function Convites({
  convites,
  token,
  onMudou,
  onCadastrar,
}: {
  convites: api.Convite[];
  token: string;
  onMudou: () => void;
  onCadastrar?: () => void;
}) {
  const [indo, setIndo] = useState("");
  const [erro, setErro] = useState("");
  if (!convites.length) return null;

  async function fazer(id: string, sair: boolean) {
    setErro("");
    setIndo(id);
    try {
      await api.inscrever(token, id, sair);
      onMudou();
    } catch (e) {
      setErro(e instanceof Error ? e.message : "não foi possível registrar");
    } finally {
      setIndo("");
    }
  }

  return (
    <>
      {convites.map((c) => (
        <section key={c.id} className="rounded-xl border-2 border-acento/40 bg-carta p-5 shadow-cartao sm:p-7">
          <p className="text-[14px] font-semibold uppercase tracking-wide text-acento">
            {c.inscrito ? "Você está inscrito" : c.aberta ? `Inscrição aberta até ${api.diaDito(c.ate)}` : "Inscrição encerrada"}
          </p>
          <h2 className="mt-1 text-xl font-semibold text-tinta">{c.rotulo}</h2>
          <p className="mt-2 text-[17px] leading-relaxed text-tinta">
            {c.enquadra ? "Pelo que temos, você se enquadra. " : "Pode ser o seu caso. "}
            O escritório <strong>{c.escritorio}</strong> vai{" "}
            {c.trilha === "executar" ? "pedir a execução" : "entrar com a ação"}
            {c.aberta ? (
              <> e recebe inscrições até <strong>{api.diaDito(c.ate)}</strong>.</>
            ) : (
              <>. As inscrições encerraram em {api.diaDito(c.ate)}.</>
            )}
          </p>
          {c.falta.length ? (
            <div className="mt-3">
              <p className="text-[16px] font-medium text-tinta">
                {c.inscrito ? "Para completar, envie até o prazo:" : "Você vai precisar enviar:"}
              </p>
              <ul className="mt-1 list-disc space-y-1 pl-5 text-[16px] text-tinta/85">
                {c.falta.map((f) => <li key={f}>{f}</li>)}
              </ul>
            </div>
          ) : null}
          {c.inscrito && c.sem_cadastro ? (
            // INSCREVER-SE NÃO BASTA: sem o cadastro o escritório não tem o
            // que analisar. É o próximo passo, e tem o mesmo prazo.
            <div className="mt-4 space-y-3">
              <Aviso tom="alerta">
                <strong>Falta enviar o seu cadastro com os documentos</strong>
                {c.aberta ? <> — até {api.diaDito(c.ate)}.</> : "."} Sem eles o escritório não tem
                como analisar o seu caso.
              </Aviso>
              {onCadastrar ? (
                <Botao tipo="principal" onClick={onCadastrar}>Enviar meus documentos</Botao>
              ) : null}
            </div>
          ) : null}
          {c.inscrito ? (
            <div className="mt-4 flex flex-wrap items-center gap-3">
              <Aviso tom="bom">
                {c.sem_cadastro
                  ? "Inscrição feita."
                  : "Inscrição feita. O escritório já vê os seus documentos e o seu contato."}
              </Aviso>
              <button type="button" disabled={indo === c.id} onClick={() => void fazer(c.id, true)}
                      className="min-h-[44px] text-[15px] font-medium text-tinta/70 underline">
                Sair desta inscrição
              </button>
            </div>
          ) : c.aberta ? (
            <div className="mt-4 space-y-2">
              <Botao tipo="principal" disabled={indo === c.id} onClick={() => void fazer(c.id, false)}>
                {indo === c.id ? "Inscrevendo…" : "Quero participar"}
              </Botao>
              <p className="text-[14px] text-tinta/70">
                Ao se inscrever, o escritório {c.escritorio} passa a ver os seus documentos e o seu
                contato. Você pode sair quando quiser. Isto não é garantia de resultado.
              </p>
            </div>
          ) : null}
        </section>
      ))}
      {erro ? <Aviso tom="alerta">{erro}</Aviso> : null}
    </>
  );
}

export function MinhasAcoes({
  entidade,
  token,
  onToken,
  onSessaoMorta,
  onCadastrar,
}: {
  entidade: string;
  /** A sessão é do `App`, e vale em todas as áreas: vazio = ninguém entrou. */
  token: string;
  onToken: (token: string, cpf: string) => void;
  /** O servidor não aceita mais esta sessão: a tela volta ao portão. */
  onSessaoMorta: () => void;
  /** Leva ao cadastro SEM recarregar a página (a sessão mora nela). */
  onCadastrar?: () => void;
}) {
  const [dados, setDados] = useState<api.MinhasAcoes | null>(null);
  const [erro, setErro] = useState("");
  const [versao, setVersao] = useState(0);

  useEffect(() => {
    if (!token) return;
    void api
      .minhasAcoes(token)
      .then(setDados)
      .catch((e) => {
        if (sessaoMorreu(e)) onSessaoMorta();
        else setErro(e instanceof Error ? e.message : "não foi possível consultar");
      });
  }, [token, versao]);

  if (!token) {
    return (
      <Entrada
        entidade={entidade}
        titulo="Minhas ações"
        explicacao="Veja de quais ações você faz parte e o que cabe em cada uma."
        onToken={onToken}
      />
    );
  }

  if (erro) {
    return (
      <Cartao titulo="Minhas ações">
        <Aviso tom="alerta">{erro}</Aviso>
      </Cartao>
    );
  }

  if (!dados) {
    return (
      <Cartao titulo="Minhas ações">
        <Aviso tom="neutro">Carregando…</Aviso>
      </Cartao>
    );
  }

  const doFiliado =
    dados.pendencias.find((g) => g.quem === "VOCE")?.itens.length ?? 0;

  return (
    <div className="space-y-6">
      {/* O CONVITE VEM PRIMEIRO: tem prazo, e é a única coisa desta tela
          que pede uma decisão da pessoa. */}
      <Convites convites={dados.inscricoes ?? []} token={token}
                onMudou={() => setVersao((v) => v + 1)} onCadastrar={onCadastrar} />
      <Cartao
        titulo={dados.filiado ? `Olá, ${dados.filiado}` : "Minhas ações"}
        explicacao={resumo(dados.acoes, doFiliado)}
      >
        {/* O limite vem do servidor e aparece na tela, não no rodapé: a
            pessoa que lê "não é parecer" é a que não cria expectativa. */}
        {/* NEUTRO: é o limite do que a tela afirma, não um erro. */}
        <Aviso tom="neutro">{dados.aviso}</Aviso>
      </Cartao>

      {/* A ORDEM É A DE QUEM LÊ (01/12/2026): com quem o caso está e o que
          depende dela; depois o que já dá para fazer; depois o resto. A boa
          notícia ficava a mais da metade da tela, abaixo de uma lista do
          que o sindicato e o tribunal ainda vão fazer. */}
      <ComQuemEsta casos={dados.encaminhamentos ?? []}
                   baixarProcuracao={(acao) => api.baixarMinhaProcuracao(token, acao)} />
      <Pendencias grupos={dados.pendencias} de="voce" />
      <Trilha
        trilha="executar"
        oportunidades={dados.oportunidades.filter(
          (o) => o.trilha === "executar",
        )}
      />
      <Acoes acoes={dados.acoes} semCadastro={!dados.filiado} onCadastrar={onCadastrar} />
      <Trilha
        trilha="ajuizar"
        oportunidades={dados.oportunidades.filter(
          (o) => o.trilha === "ajuizar",
        )}
      />
      <Pendencias grupos={dados.pendencias} de="outros" />
      {/* A ESCOLHA É DELA: os convites e lembretes de inscrição chegam por
          e-mail, e quem não quer desliga aqui. O convite continua na tela. */}
      <p className="text-[15px] text-tinta/70">
        {dados.categorias.length > 0 ? `Categoria considerada: ${dados.categorias.join(", ")}. ` : ""}
        {dados.avisos_de_inscricao === false
          ? "Você não recebe por e-mail os avisos de inscrição do sindicato. "
          : "O sindicato avisa você por e-mail quando abre uma inscrição. "}
        <button
          type="button"
          className="min-h-[44px] font-medium text-acento underline"
          onClick={() =>
            void api
              .preferirAvisos(token, dados.avisos_de_inscricao === false)
              .then(() => setVersao((v) => v + 1))
              .catch(() => undefined)
          }
        >
          {dados.avisos_de_inscricao === false ? "Voltar a receber" : "Não quero receber"}
        </button>
      </p>
    </div>
  );
}
