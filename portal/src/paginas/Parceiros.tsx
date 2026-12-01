/**
 * ESCRITÓRIOS PARCEIROS — a lista que o SINDICATO mantém.
 *
 * Quem contrata e dispensa escritório é o sindicato. Aqui o gestor vê quem
 * está com ele, quem entra por cada escritório e de que ações cada um
 * cuida; inclui um novo, põe e tira pessoas, e retira.
 *
 * UMA COISA DE CADA VEZ NA TELA: a lista, e um formulário só quando pedido.
 * E toda ação que tira o acesso de alguém pede confirmação dizendo O QUE
 * acontece — "os casos em aberto voltam para o sindicato" não se descobre
 * depois.
 */
import { useEffect, useState } from "react";

import { Aviso, Botao, Campo, Cartao } from "../componentes/ui";
import { ModelosParaLiberar } from "../componentes/Procuracao";
import * as api from "../lib/envio";
import { convitesDitos, emailsDaInscricao } from "../lib/painel";
import { conferirCpf, formatarCpf } from "../lib/validacao";

export function Parceiros({ entidade, token }: { entidade: string; token: string }) {
  const [visao, setVisao] = useState<api.VisaoDosEscritorios | null>(null);
  const [erro, setErro] = useState("");
  const [aviso, setAviso] = useState("");
  const [versao, setVersao] = useState(0);
  const [incluindo, setIncluindo] = useState(false);
  const [aberto, setAberto] = useState("");
  const [retirando, setRetirando] = useState("");
  const [indo, setIndo] = useState(false);

  useEffect(() => {
    void api
      .verEscritorios(entidade, token)
      .then(setVisao)
      .catch((e) => setErro(e instanceof Error ? e.message : "não foi possível abrir"));
  }, [entidade, token, versao]);

  async function fazer(corpo: Record<string, unknown>, dito: string) {
    setErro("");
    setAviso("");
    setIndo(true);
    try {
      const r = await api.manterEscritorios(entidade, token, corpo);
      setAviso(typeof r.devolvidos === "number" && r.devolvidos > 0
        ? `${dito} ${r.devolvidos === 1 ? "1 caso em aberto voltou" : `${r.devolvidos} casos em aberto voltaram`} para você encaminhar a outro escritório.`
        : dito);
      setIncluindo(false);
      setRetirando("");
      setVersao((v) => v + 1);
      return true;
    } catch (e) {
      setErro(e instanceof Error ? e.message : "não foi possível gravar");
      return false;
    } finally {
      setIndo(false);
    }
  }

  if (!visao) {
    return (
      <Cartao titulo="Escritórios parceiros">
        {erro ? <Aviso tom="alerta">{erro}</Aviso> : <p className="text-tinta/70">Abrindo…</p>}
      </Cartao>
    );
  }

  const rotuloDaAcao = (id: string) => visao.acoes.find((a) => a.acao === id)?.rotulo ?? id;
  const livres = (meu: string) =>
    visao.acoes.filter((a) => a.escritorio === null || a.escritorio === meu);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-tinta">Escritórios parceiros</h1>
          <p className="mt-1 text-[15px] text-tinta/70">
            {visao.escritorios.length === 0
              ? "Nenhum escritório cadastrado ainda."
              : visao.escritorios.length === 1
                ? "1 escritório recebe os casos que você encaminha."
                : `${visao.escritorios.length} escritórios recebem os casos que você encaminha.`}
          </p>
        </div>
        {!incluindo ? (
          <Botao tipo="principal" onClick={() => { setIncluindo(true); setAviso(""); }}>
            Incluir escritório
          </Botao>
        ) : null}
      </div>

      {aviso ? <Aviso tom="bom">{aviso}</Aviso> : null}
      {erro ? <Aviso tom="alerta">{erro}</Aviso> : null}

      <Inscricoes key={versao} entidade={entidade} token={token} />
      <ModelosParaLiberar entidade={entidade} token={token} />

      {incluindo ? (
        <NovoEscritorio
          acoes={livres("")}
          indo={indo}
          onCancelar={() => setIncluindo(false)}
          onGravar={(corpo) => fazer({ ato: "incluir", ...corpo }, "Escritório incluído. A pessoa foi avisada por e-mail e já pode entrar.")}
        />
      ) : null}

      {visao.escritorios.map((e) => (
        <section key={e.id} className="rounded-xl bg-carta p-5 shadow-cartao sm:p-6">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <h2 className="text-lg font-semibold text-tinta">{e.nome}</h2>
              {e.contato ? <p className="text-[15px] text-tinta/70">{e.contato}</p> : null}
            </div>
            <Botao tipo="secundario" tamanho="pequeno"
                   onClick={() => setAberto(aberto === e.id ? "" : e.id)}>
              {aberto === e.id ? "Fechar" : "Gerenciar"}
            </Botao>
          </div>

          <dl className="mt-4 grid grid-cols-3 gap-3 text-center">
            {([
              ["casos", e.casos],
              ["aguardando o escritório", e.encaminhados],
              ["com documento faltando", e.pendentes],
            ] as [string, number][]).map(([rotulo, n]) => (
              <div key={rotulo} className="rounded-lg bg-papel px-2 py-3">
                <dd className="text-2xl font-semibold text-tinta">{n}</dd>
                <dt className="text-[13px] leading-tight text-tinta/70">{rotulo}</dt>
              </div>
            ))}
          </dl>

          <p className="mt-4 text-[15px] text-tinta">
            <span className="text-tinta/60">Cuida de: </span>
            {e.acoes.length ? e.acoes.map(rotuloDaAcao).join(" · ") : "nenhuma ação ainda"}
          </p>
          <p className="mt-1 text-[15px] text-tinta">
            <span className="text-tinta/60">Entram por ele: </span>
            {(e.pessoas ?? []).map((p) => p.email).join(" · ")}
          </p>

          {aberto === e.id ? (
            <div className="mt-5 space-y-5 border-t border-borda pt-5">
              <div>
                <h3 className="font-semibold text-tinta">Ações de que ele cuida</h3>
                <div className="mt-2 flex flex-wrap gap-2">
                  {livres(e.id).length === 0 ? (
                    <p className="text-[15px] text-tinta/70">Todas as ações já estão com outro escritório.</p>
                  ) : null}
                  {livres(e.id).map((a) => {
                    const dele = e.acoes.includes(a.acao);
                    return (
                      <button
                        key={a.acao}
                        type="button"
                        aria-pressed={dele}
                        disabled={indo}
                        onClick={() =>
                          void fazer({
                            ato: "acoes", id: e.id,
                            acoes: dele ? e.acoes.filter((x) => x !== a.acao) : [...e.acoes, a.acao],
                          }, "Ações atualizadas.")
                        }
                        className={
                          "min-h-[44px] rounded-full border px-4 text-[15px] font-medium sm:min-h-[36px] " +
                          (dele ? "border-acento bg-acento text-carta" : "border-borda bg-carta text-tinta hover:bg-papel")
                        }
                      >
                        {a.rotulo}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <h3 className="font-semibold text-tinta">Quem entra por este escritório</h3>
                <ul className="mt-2 space-y-2">
                  {(e.pessoas ?? []).map((p) => (
                    <li key={p.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-borda px-3 py-2">
                      <span className="min-w-0 break-all text-[15px] text-tinta">
                        {p.email} <span className="text-tinta/60">· CPF {p.cpf}</span>
                      </span>
                      <Botao tipo="secundario" tamanho="pequeno"
                             disabled={indo || (e.pessoas ?? []).length === 1}
                             title={(e.pessoas ?? []).length === 1 ? "É a única pessoa: ponha outra antes" : undefined}
                             onClick={() => void fazer({ ato: "tirar_pessoa", id: e.id, pessoa: p.id }, "Pessoa retirada: ela não entra mais.")}>
                        Tirar
                      </Botao>
                    </li>
                  ))}
                </ul>
                <NovaPessoa indo={indo}
                            onGravar={(cpf, email) => fazer({ ato: "por_pessoa", id: e.id, cpf, email }, "Pessoa incluída e avisada por e-mail.")} />
              </div>

              <div className="rounded-lg border border-alerta/30 p-4">
                {retirando === e.id ? (
                  <>
                    <p className="text-[15px] text-tinta">
                      <strong>Retirar {e.nome}?</strong> Quem entra por ele deixa de entrar agora.{" "}
                      {e.casos - e.completos > 0
                        ? `${e.casos - e.completos === 1 ? "1 caso em aberto volta" : `${e.casos - e.completos} casos em aberto voltam`} para você encaminhar a outro escritório.`
                        : "Ele não tem caso em aberto."}{" "}
                      O que já foi concluído fica no histórico.
                    </p>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <Botao tipo="principal" tamanho="pequeno" disabled={indo}
                             onClick={() => void fazer({ ato: "retirar", id: e.id }, `${e.nome} não é mais parceiro.`)}>
                        Sim, retirar
                      </Botao>
                      <Botao tipo="secundario" tamanho="pequeno" onClick={() => setRetirando("")}>
                        Cancelar
                      </Botao>
                    </div>
                  </>
                ) : (
                  <Botao tipo="secundario" tamanho="pequeno" onClick={() => setRetirando(e.id)}>
                    Retirar este escritório
                  </Botao>
                )}
              </div>
            </div>
          ) : null}
        </section>
      ))}
    </div>
  );
}

/** AS INSCRIÇÕES COM DATA LIMITE. O sindicato abre: para qual tese ou ação,
 *  com qual escritório, até que dia. Quem é alcançado vê o convite na tela
 *  dele. O prazo só anda para a frente; para acabar antes, encerra-se. */
function Inscricoes({ entidade, token }: { entidade: string; token: string }) {
  const [visao, setVisao] = useState<api.VisaoDasInscricoes | null>(null);
  const [versao, setVersao] = useState(0);
  const [abrindo, setAbrindo] = useState(false);
  const [referencia, setReferencia] = useState("");
  const [escritorio, setEscritorio] = useState("");
  const [ate, setAte] = useState("");
  const [novoPrazo, setNovoPrazo] = useState<Record<string, string>>({});
  const [encerrando, setEncerrando] = useState("");
  const [indo, setIndo] = useState(false);
  const [erro, setErro] = useState("");

  useEffect(() => {
    void api.verInscricoes(entidade, token).then(setVisao).catch(() => setVisao(null));
  }, [entidade, token, versao]);

  async function fazer(corpo: Record<string, unknown>) {
    setErro("");
    setIndo(true);
    try {
      await api.manterInscricoes(entidade, token, corpo);
      setAbrindo(false);
      setEncerrando("");
      setReferencia(""); setEscritorio(""); setAte("");
      setVersao((v) => v + 1);
    } catch (e) {
      setErro(e instanceof Error ? e.message : "não foi possível gravar");
    } finally {
      setIndo(false);
    }
  }

  if (!visao) return null;
  const semEscritorio = visao.escritorios.length === 0;
  const escolha = "h-12 w-full rounded-lg border border-borda bg-carta px-3 text-[16px] text-tinta";

  return (
    <section className="rounded-xl bg-carta p-5 shadow-cartao sm:p-6" aria-label="Inscrições">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-tinta">Inscrições com data limite</h2>
          <p className="mt-1 text-[15px] text-tinta/70">
            Quando um escritório vai entrar com uma ação, abra a inscrição: os filiados alcançados
            veem o convite e têm até a data para se inscrever e mandar os documentos.
          </p>
        </div>
        {!abrindo ? (
          <Botao tipo="principal" disabled={semEscritorio} onClick={() => setAbrindo(true)}>
            Abrir inscrição
          </Botao>
        ) : null}
      </div>
      {semEscritorio ? (
        <p className="mt-3 text-[15px] text-tinta/70">Inclua um escritório parceiro antes de abrir uma inscrição.</p>
      ) : null}

      {abrindo ? (
        <div className="mt-4 space-y-4 rounded-lg border border-borda p-4">
          <label className="block">
            <span className="mb-1 block text-[15px] font-medium text-tinta">Para qual tese ou ação</span>
            <select className={escolha} value={referencia} onChange={(e) => setReferencia(e.target.value)}>
              <option value="">Escolha…</option>
              {visao.opcoes.map((o) => (
                <option key={o.referencia} value={o.referencia}>{o.rotulo}</option>
              ))}
            </select>
          </label>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="block">
              <span className="mb-1 block text-[15px] font-medium text-tinta">Escritório que vai entrar com a ação</span>
              <select className={escolha} value={escritorio} onChange={(e) => setEscritorio(e.target.value)}>
                <option value="">Escolha…</option>
                {visao.escritorios.map((e) => <option key={e.id} value={e.id}>{e.nome}</option>)}
              </select>
            </label>
            <Campo rotulo="Inscrições até (inclusive)" type="date" valor={ate} onChange={setAte} />
          </div>
          <div className="flex flex-wrap gap-2">
            <Botao tipo="principal" disabled={!referencia || !escritorio || !ate || indo}
                   onClick={() => void fazer({ ato: "abrir", referencia, escritorio, ate })}>
              {indo ? "Abrindo..." : "Abrir inscrição"}
            </Botao>
            <Botao tipo="secundario" onClick={() => setAbrindo(false)}>Cancelar</Botao>
          </div>
          <p className="text-[15px] text-tinta/80">
            Ao abrir, os filiados alcançados que têm e-mail no cadastro do sindicato são avisados por e-mail.
            A cinco dias do prazo, quem não se inscreveu recebe um lembrete, uma vez.{" "}
            <strong>{emailsDaInscricao(visao.opcoes.find((o) => o.referencia === referencia)?.podem ?? 0)}</strong>
          </p>
        </div>
      ) : null}
      {erro ? <div className="mt-3"><Aviso tom="alerta">{erro}</Aviso></div> : null}

      <ul className="mt-4 space-y-3">
        {visao.chamadas.map((c) => (
          <li key={c.id} className="rounded-lg border border-borda p-4">
            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
              <p className="font-semibold text-tinta">{c.rotulo}</p>
              <p className={"text-[15px] font-medium " + (c.aberta || c.situacao === "proposta" ? "text-acento" : "text-tinta/60")}>
                {c.situacao === "proposta"
                  ? `Proposta do escritório — até ${api.diaDito(c.ate)}`
                  : c.situacao === "recusada"
                    ? "Não liberada"
                    : c.aberta
                      ? `Aberta até ${api.diaDito(c.ate)}`
                      : `Encerrada (prazo: ${api.diaDito(c.ate)})`}
              </p>
            </div>
            {c.situacao === "proposta" ? (
              // O ESCRITÓRIO PROPÔS; QUEM FALA COM O FILIADO É O SINDICATO.
              // Enquanto não liberar, nenhum filiado vê o convite.
              <div className="mt-3 space-y-2">
                <p className="text-[15px] text-tinta">
                  {c.escritorio.nome} quer abrir esta inscrição. Se você liberar,{" "}
                  <strong>{c.podem}</strong> {c.podem === 1 ? "filiado vê" : "filiados veem"} o convite
                  e podem se inscrever até {api.diaDito(c.ate)}. Quem tem e-mail no cadastro do
                  sindicato é avisado por e-mail, em nome do sindicato, e lembrado uma vez perto do prazo.{" "}
                  <strong>{emailsDaInscricao(c.podem)}</strong>
                </p>
                <div className="flex flex-wrap gap-2">
                  <Botao tipo="principal" tamanho="pequeno" disabled={indo}
                         onClick={() => void fazer({ ato: "liberar", id: c.id })}>
                    Liberar
                  </Botao>
                  <Botao tipo="secundario" tamanho="pequeno" disabled={indo}
                         onClick={() => void fazer({ ato: "nao_liberar", id: c.id })}>
                    Não liberar
                  </Botao>
                </div>
              </div>
            ) : null}
            <p className={"mt-1 text-[15px] text-tinta/80" + (c.situacao === "aberta" ? "" : " hidden")}>
              Com {c.escritorio.nome} · <strong>{c.inscritos}</strong> {c.inscritos === 1 ? "inscrito" : "inscritos"} de{" "}
              {c.podem} que a base alcança
            </p>
            {c.situacao === "aberta" && convitesDitos(c) ? (
              <p className="mt-1 text-[15px] text-tinta/80">{convitesDitos(c)}</p>
            ) : null}
            {c.aberta ? (
              <div className="mt-3 flex flex-wrap items-end gap-2">
                <Campo rotulo="Prorrogar até" type="date" valor={novoPrazo[c.id] ?? ""}
                       onChange={(v) => setNovoPrazo((a) => ({ ...a, [c.id]: v }))} />
                <Botao tipo="secundario" tamanho="pequeno" disabled={!novoPrazo[c.id] || indo}
                       onClick={() => void fazer({ ato: "prorrogar", id: c.id, ate: novoPrazo[c.id] })}>
                  Prorrogar
                </Botao>
                {encerrando === c.id ? (
                  <>
                    <Botao tipo="principal" tamanho="pequeno" disabled={indo}
                           onClick={() => void fazer({ ato: "encerrar", id: c.id })}>
                      Sim, encerrar agora
                    </Botao>
                    <Botao tipo="secundario" tamanho="pequeno" onClick={() => setEncerrando("")}>Cancelar</Botao>
                  </>
                ) : (
                  <Botao tipo="secundario" tamanho="pequeno" onClick={() => setEncerrando(c.id)}>
                    Encerrar
                  </Botao>
                )}
              </div>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

function NovaPessoa({ indo, onGravar }: { indo: boolean; onGravar: (cpf: string, email: string) => Promise<boolean> }) {
  const [cpf, setCpf] = useState("");
  const [email, setEmail] = useState("");
  const doCpf = cpf ? conferirCpf(cpf) : [];
  const pronto = cpf.length > 0 && doCpf.length === 0 && /^[^@\s]+@[^@\s]+\.[^@\s.]{2,}$/.test(email.trim());
  return (
    <div className="mt-3 grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
      <Campo rotulo="CPF da pessoa" inputMode="numeric" placeholder="000.000.000-00"
             valor={formatarCpf(cpf)} onChange={(v) => setCpf(formatarCpf(v))} problemas={doCpf} />
      <Campo rotulo="E-mail dela" type="email" inputMode="email" placeholder="nome@escritorio.com.br"
             valor={email} onChange={setEmail} />
      <Botao tipo="secundario" disabled={!pronto || indo}
             onClick={() => void onGravar(cpf, email.trim()).then((ok) => { if (ok) { setCpf(""); setEmail(""); } })}>
        Incluir pessoa
      </Botao>
    </div>
  );
}

function NovoEscritorio({
  acoes, indo, onCancelar, onGravar,
}: {
  acoes: api.AcaoATriar[];
  indo: boolean;
  onCancelar: () => void;
  onGravar: (corpo: Record<string, unknown>) => Promise<boolean>;
}) {
  const [nome, setNome] = useState("");
  const [contato, setContato] = useState("");
  const [cpf, setCpf] = useState("");
  const [email, setEmail] = useState("");
  const [escolhidas, setEscolhidas] = useState<string[]>([]);
  const doCpf = cpf ? conferirCpf(cpf) : [];
  const pronto = nome.trim().length > 1 && cpf.length > 0 && doCpf.length === 0
    && /^[^@\s]+@[^@\s]+\.[^@\s.]{2,}$/.test(email.trim());
  return (
    <Cartao titulo="Incluir escritório"
            explicacao="O escritório só verá os filiados que você encaminhar a ele.">
      <Campo rotulo="Nome do escritório" obrigatorio valor={nome} onChange={setNome} />
      <Campo rotulo="Contato (telefone ou e-mail geral)" valor={contato} onChange={setContato} />
      <div className="grid gap-4 sm:grid-cols-2">
        <Campo rotulo="CPF de quem vai entrar" obrigatorio inputMode="numeric" placeholder="000.000.000-00"
               valor={formatarCpf(cpf)} onChange={(v) => setCpf(formatarCpf(v))} problemas={doCpf} />
        <Campo rotulo="E-mail dessa pessoa" obrigatorio type="email" inputMode="email"
               valor={email} onChange={setEmail}
               ajuda="O código de acesso dela chega aqui." />
      </div>
      {acoes.length ? (
        <div>
          <p className="text-[15px] font-medium text-tinta">De que ações ele cuida? (pode marcar depois)</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {acoes.map((a) => {
              const marcada = escolhidas.includes(a.acao);
              return (
                <button key={a.acao} type="button" aria-pressed={marcada}
                        onClick={() => setEscolhidas(marcada ? escolhidas.filter((x) => x !== a.acao) : [...escolhidas, a.acao])}
                        className={"min-h-[44px] rounded-full border px-4 text-[15px] font-medium sm:min-h-[36px] " +
                          (marcada ? "border-acento bg-acento text-carta" : "border-borda bg-carta text-tinta hover:bg-papel")}>
                  {a.rotulo}
                </button>
              );
            })}
          </div>
        </div>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Botao tipo="principal" disabled={!pronto || indo}
               onClick={() => void onGravar({ nome: nome.trim(), contato: contato.trim(), cpf, email: email.trim(), acoes: escolhidas })}>
          {indo ? "Gravando..." : "Incluir"}
        </Botao>
        <Botao tipo="secundario" onClick={onCancelar}>Cancelar</Botao>
      </div>
    </Cartao>
  );
}
