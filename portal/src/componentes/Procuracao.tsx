/**
 * O MODELO DE PROCURAÇÃO — as duas pontas de quem cuida dele.
 *
 * O escritório envia o modelo DELE (um PDF); o sindicato abre e libera; só
 * então o filiado encaminhado baixa para assinar. O produto não redige
 * procuração: guarda e entrega o arquivo do escritório.
 *
 * QUEM LIBERA, LIBERA O QUE ABRIU. Os botões de decisão só acendem depois
 * de o gestor abrir AQUELE arquivo (pela impressão digital, não pela
 * linha): se o escritório trocar o arquivo, o botão volta a pedir que o
 * novo seja aberto — e o servidor recusa a liberação do antigo.
 */
import { useEffect, useRef, useState } from "react";

import * as api from "../lib/envio";
import { Botao } from "./ui";

function abrirEmAba(buscar: () => Promise<Blob>, onErro: (m: string) => void): Promise<boolean> {
  // Aberta dentro do clique, antes da rede: depois, o navegador bloqueia.
  const aba = window.open("", "_blank");
  return buscar()
    .then((pdf) => {
      const endereco = URL.createObjectURL(pdf);
      if (aba) aba.location.href = endereco;
      else window.location.href = endereco;
      setTimeout(() => URL.revokeObjectURL(endereco), 10 * 60 * 1000);
      return true;
    })
    .catch((e) => {
      aba?.close();
      onErro(e instanceof Error ? e.message : "não foi possível abrir");
      return false;
    });
}

/** Para o ESCRITÓRIO: os modelos dele neste sindicato. */
export function ModelosDoEscritorio({ entidade, token }: { entidade: string; token: string }) {
  const [modelos, setModelos] = useState<api.ModeloDeProcuracao[] | null>(null);
  const [versao, setVersao] = useState(0);
  const [indo, setIndo] = useState("");
  const [erro, setErro] = useState("");
  const [para, setPara] = useState("");
  const arquivo = useRef<HTMLInputElement>(null);

  useEffect(() => {
    void api.verModelosDoEscritorio(entidade, token).then((v) => setModelos(v.modelos)).catch(() => setModelos(null));
  }, [entidade, token, versao]);

  if (!modelos) return null;

  async function enviar(acao: string, escolhido: File | undefined) {
    if (!escolhido) return;
    setErro("");
    setIndo(acao || "geral");
    try {
      await api.enviarModeloDeProcuracao(entidade, token, acao, escolhido);
    } catch (e) {
      setErro(e instanceof Error ? e.message : "não foi possível enviar o modelo");
    } finally {
      setIndo("");
      setVersao((v) => v + 1);
      if (arquivo.current) arquivo.current.value = "";
    }
  }

  async function retirar(acao: string) {
    setErro("");
    setIndo(acao || "geral");
    try {
      await api.retirarModeloDoEscritorio(entidade, token, acao);
    } catch (e) {
      setErro(e instanceof Error ? e.message : "não foi possível retirar");
    } finally {
      setIndo("");
      setVersao((v) => v + 1);
    }
  }

  return (
    <div className="mt-5 border-t border-borda pt-4">
      <p className="font-semibold text-tinta">Modelo de procuração</p>
      <p className="mt-1 text-[15px] text-tinta/70">
        Envie o modelo do seu escritório em PDF. O sindicato libera, e os filiados encaminhados
        a vocês baixam, assinam e enviam de volta.
      </p>
      {/* Um campo de arquivo só, escondido: cada botão diz para qual ação é. */}
      <input ref={arquivo} type="file" accept="application/pdf" className="hidden"
             aria-label="Arquivo do modelo de procuração"
             onChange={(e) => void enviar(para, e.target.files?.[0])} />
      <ul className="mt-2 space-y-2">
        {modelos.map((m) => {
          const chave = m.acao || "geral";
          return (
            <li key={chave} className="rounded-lg border border-borda p-3">
              <p className="text-[15px] font-medium text-tinta">{m.rotulo}</p>
              <p className="text-[14px] text-tinta/75">
                {m.proposta
                  ? "Enviado. Esperando o sindicato liberar."
                  : m.vigente
                    ? "Liberado: os filiados já baixam este modelo."
                    : "Sem modelo."}
                {m.proposta && m.vigente ? " Até lá, os filiados baixam o anterior." : ""}
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                <Botao tipo="secundario" tamanho="pequeno" disabled={indo === chave}
                       onClick={() => { setPara(m.acao); arquivo.current?.click(); }}>
                  {indo === chave ? "Enviando..." : m.proposta || m.vigente ? "Trocar o modelo" : "Enviar modelo"}
                </Botao>
                {m.proposta || m.vigente ? (
                  <>
                    <Botao tipo="secundario" tamanho="pequeno"
                           onClick={() => {
                             const a = (m.proposta ?? m.vigente)!;
                             void abrirEmAba(() => api.abrirModeloDoEscritorio(entidade, token, m.acao, a.sha), setErro);
                           }}>
                      Abrir
                    </Botao>
                    <Botao tipo="secundario" tamanho="pequeno" disabled={indo === chave}
                           onClick={() => void retirar(m.acao)}>
                      Retirar
                    </Botao>
                  </>
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
      {erro ? <p className="mt-2 text-[15px] text-alerta" role="alert">{erro}</p> : null}
    </div>
  );
}

/** Para o SINDICATO: os modelos que os escritórios enviaram. */
export function ModelosParaLiberar({ entidade, token }: { entidade: string; token: string }) {
  const [fila, setFila] = useState<api.ModeloNaFila[]>([]);
  const [versao, setVersao] = useState(0);
  // Pela impressão digital do ARQUIVO: abrir um não acende o botão de outro.
  const [abertos, setAbertos] = useState<string[]>([]);
  const [indo, setIndo] = useState("");
  const [erro, setErro] = useState("");

  useEffect(() => {
    void api.verModelosDeProcuracao(entidade, token).then((v) => setFila(v.modelos)).catch(() => setFila([]));
  }, [entidade, token, versao]);

  if (!fila.length) return null;

  async function decidir(m: api.ModeloNaFila, ato: "liberar" | "nao_liberar" | "retirar") {
    const chave = `${m.escritorio}|${m.acao}`;
    setErro("");
    setIndo(chave);
    try {
      await api.decidirModeloDeProcuracao(entidade, token, {
        ato, escritorio: m.escritorio, acao: m.acao, sha: m.proposta?.sha,
      });
    } catch (e) {
      setErro(e instanceof Error ? e.message : "não foi possível gravar");
    } finally {
      setIndo("");
      setVersao((v) => v + 1);
    }
  }

  return (
    <section className="rounded-xl bg-carta p-5 shadow-cartao sm:p-6" aria-label="Modelos de procuração">
      <h2 className="text-lg font-semibold text-tinta">Modelos de procuração</h2>
      <p className="mt-1 text-[15px] text-tinta/70">
        Cada escritório envia o modelo dele. O filiado só baixa depois que o sindicato abre e libera.
      </p>
      <ul className="mt-3 space-y-2">
        {fila.map((m) => {
          const chave = `${m.escritorio}|${m.acao}`;
          const viu = m.proposta ? abertos.includes(m.proposta.sha) : false;
          return (
            <li key={chave} className="rounded-lg border border-borda p-3">
              <p className="text-[15px] font-medium text-tinta">{m.nome}</p>
              <p className="text-[14px] text-tinta/75">
                {m.rotulo} ·{" "}
                {m.proposta
                  ? m.vigente ? "modelo novo esperando a sua liberação" : "esperando a sua liberação"
                  : "liberado"}
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                {m.proposta ? (
                  <>
                    <Botao tipo="secundario" tamanho="pequeno"
                           onClick={() => {
                             const sha = m.proposta!.sha;
                             void abrirEmAba(
                               () => api.abrirModeloPeloGestor(entidade, token, m.escritorio, m.acao, sha), setErro,
                             ).then((ok) => { if (ok) setAbertos((a) => [...a, sha]); });
                           }}>
                      Abrir o modelo
                    </Botao>
                    <Botao tamanho="pequeno" disabled={!viu || indo === chave} onClick={() => void decidir(m, "liberar")}>
                      Liberar
                    </Botao>
                    <Botao tipo="secundario" tamanho="pequeno" disabled={!viu || indo === chave}
                           onClick={() => void decidir(m, "nao_liberar")}>
                      Não liberar
                    </Botao>
                  </>
                ) : (
                  <>
                    <Botao tipo="secundario" tamanho="pequeno"
                           onClick={() => void abrirEmAba(
                             () => api.abrirModeloPeloGestor(entidade, token, m.escritorio, m.acao, m.vigente!.sha), setErro,
                           )}>
                      Abrir o modelo
                    </Botao>
                    <Botao tipo="secundario" tamanho="pequeno" disabled={indo === chave}
                           onClick={() => void decidir(m, "retirar")}>
                      Retirar
                    </Botao>
                  </>
                )}
              </div>
              {m.proposta && !viu ? (
                <p className="mt-1 text-[13px] text-tinta/60">Abra o modelo para poder decidir.</p>
              ) : null}
            </li>
          );
        })}
      </ul>
      {erro ? <p className="mt-2 text-[15px] text-alerta" role="alert">{erro}</p> : null}
    </section>
  );
}
