/**
 * COM QUEM ESTÁ O SEU CASO — o que o filiado perguntava por telefone.
 *
 * O sindicato encaminha o filiado a um escritório contratado, e até aqui
 * isso acontecia por fora: a pessoa não sabia a quem tinha sido
 * encaminhada, nem se o documento tinha chegado. Este cartão é a resposta
 * inteira: o nome do escritório, a situação, e o que ELA precisa fazer —
 * quase sempre, nada.
 */
import { useState } from "react";

import type { Encaminhamento } from "../lib/envio";
import { fraseParaOFiliado, rotuloDaSituacao, tomDaSituacao } from "../lib/escritorio";
import { Botao, Cartao } from "./ui";

const CORES = {
  bom: "border-bom/40 bg-bom/10 text-bom",
  neutro: "border-borda bg-papel text-tinta/80",
  alerta: "border-alerta/40 bg-alerta/10 text-alerta",
} as const;

/**
 * A PROCURAÇÃO: o escritório precisa dela assinada para representar a
 * pessoa. O modelo é do escritório e foi liberado pelo sindicato; a pessoa
 * baixa, assina por fora e envia como qualquer documento.
 */
function Procuracao({ acao, baixar }: { acao: string; baixar: (acao: string) => Promise<Blob> }) {
  const [indo, setIndo] = useState(false);
  const [erro, setErro] = useState("");

  async function clicar() {
    setErro("");
    setIndo(true);
    try {
      const endereco = URL.createObjectURL(await baixar(acao));
      const link = document.createElement("a");
      link.href = endereco;
      link.download = "procuracao-para-assinar.pdf";
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(endereco), 60 * 1000);
    } catch (e) {
      setErro(e instanceof Error ? e.message : "não foi possível baixar");
    } finally {
      setIndo(false);
    }
  }

  return (
    <div className="mt-3 rounded-md border border-borda bg-carta p-3">
      <p className="text-[15px] font-semibold text-tinta">Procuração</p>
      <p className="mt-1 text-[15px] leading-relaxed text-tinta/80">
        Para o escritório representar você, ele precisa da procuração assinada. Baixe o modelo,
        assine (à mão ou pelo gov.br) e envie junto com os seus documentos.
      </p>
      <div className="mt-2">
        <Botao tipo="secundario" tamanho="pequeno" disabled={indo} onClick={() => void clicar()}>
          {indo ? "Baixando..." : "Baixar a procuração para assinar"}
        </Botao>
      </div>
      {erro ? <p className="mt-2 text-[15px] text-alerta" role="alert">{erro}</p> : null}
    </div>
  );
}

export function ComQuemEsta({
  casos,
  baixarProcuracao,
}: {
  casos: Encaminhamento[];
  baixarProcuracao?: (acao: string) => Promise<Blob>;
}) {
  // Situação que a tela não conhece não aparece: frase inventada sobre o
  // caso de alguém é pior que frase nenhuma.
  const visiveis = casos.filter((c) => fraseParaOFiliado(c));
  if (!visiveis.length) return null;
  return (
    <Cartao
      titulo="Com quem está o seu caso"
      explicacao="O seu sindicato encaminha cada caso ao escritório que cuida daquela ação. Aqui você acompanha, sem precisar ligar."
    >
      {visiveis.map((c) => (
        <div key={c.acao} className="rounded-md border border-borda bg-papel p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <p className="text-sm text-tinta/70">{c.rotulo}</p>
              <p className="text-[17px] font-semibold text-tinta">{c.escritorio}</p>
            </div>
            <span
              className={`inline-block shrink-0 rounded-full border px-3 py-1 text-[13px] font-semibold ${CORES[tomDaSituacao(c.situacao)]}`}
            >
              {rotuloDaSituacao(c.situacao)}
            </span>
          </div>
          <p className="mt-3 text-[16px] leading-relaxed text-tinta">{fraseParaOFiliado(c)}</p>
          {c.contato ? (
            <p className="mt-2 text-[15px] text-tinta/70">
              Contato do escritório: <strong className="text-tinta">{c.contato}</strong>
            </p>
          ) : null}
          {/* Com a documentação completa o escritório já tem a procuração:
              pedir de novo contradiria o "não falta nada" logo acima. */}
          {c.procuracao && baixarProcuracao && c.situacao !== "COMPLETO" ? <Procuracao acao={c.acao} baixar={baixarProcuracao} /> : null}
        </div>
      ))}
    </Cartao>
  );
}
