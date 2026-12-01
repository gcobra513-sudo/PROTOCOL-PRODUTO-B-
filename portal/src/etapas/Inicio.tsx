/**
 * A primeira tela. Ela existe para a pessoa saber onde está e por que vale
 * a pena seguir.
 *
 * O QUE ELA PROMETE É O QUE O PRODUTO ENTREGA: você manda os seus
 * documentos, a gente lê, e te diz de quais ações você faz parte e o que
 * pode ser feito em cada uma. Nem mais — não prometemos dinheiro, nem
 * parecer — nem menos.
 *
 * E quem fala aqui é o SINDICATO. Se existe escritório na relação, foi o
 * sindicato que o contratou; isso é contrato, não é assunto desta tela.
 */
import { Aviso, Botao, Cartao } from "../componentes/ui";

// CURTOS DE PROPÓSITO (01/12/2026): no celular, os quatro passos com três
// linhas cada empurravam o botão "Começar" para a segunda tela.
const PASSOS = [
  { titulo: "Entra na sua conta", texto: "Com o seu CPF e uma senha." },
  { titulo: "Diz desde quando é filiado", texto: "É isso que define de quais ações você faz parte." },
  {
    titulo: "Anexa o que tem",
    texto: "Comprovantes de contribuição e, se tiver, sentença e certidão. Quem não tem também recebe resposta.",
  },
  { titulo: "Recebe a resposta", texto: "De quais ações participa e o que dá para fazer em cada uma." },
];

export function Inicio({
  entidade,
  onComecar,
  onVerPrivacidade,
}: {
  entidade?: string;
  onComecar: () => void;
  onVerPrivacidade: () => void;
}) {
  return (
    <Cartao
      titulo={
        entidade
          ? `Seus direitos, organizados — ${entidade}`
          : "Seus direitos, organizados"
      }
      explicacao={
        <>
          Você manda os seus documentos, a gente lê, e te diz{" "}
          <strong>de quais ações você faz parte</strong> e o que pode ser
          feito em cada uma. Leva poucos minutos.
        </>
      }
    >
      {/* O BOTÃO ANTES DA EXPLICAÇÃO: quem já sabe o que veio fazer não
          precisa rolar a tela para começar. */}
      <Botao tipo="principal" onClick={onComecar}>
        Começar
      </Botao>

      <ol className="space-y-3">
        {PASSOS.map((p, i) => (
          <li key={p.titulo} className="flex gap-3">
            <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-borda text-sm text-tinta/70">
              {i + 1}
            </span>
            <div>
              <p className="text-[15px] font-medium text-tinta">{p.titulo}</p>
              <p className="mt-0.5 text-[15px] leading-relaxed text-tinta/75">
                {p.texto}
              </p>
            </div>
          </li>
        ))}
      </ol>

      <Aviso tom="neutro">
        <strong>O que isto não é:</strong> não é parecer e não promete
        dinheiro. Nada é apresentado em juízo com base neste cadastro — o que
        a gente faz é organizar o que você tem e mostrar o que dá para fazer.{" "}
        <button
          type="button"
          onClick={onVerPrivacidade}
          className="underline hover:text-tinta"
        >
          Como tratamos os seus dados
        </button>
        .
      </Aviso>
    </Cartao>
  );
}
