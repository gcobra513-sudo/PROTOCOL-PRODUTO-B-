/**
 * A ENTRADA DO FILIADO: a conta dele, com o e-mail dele e uma senha.
 *
 * Decisão de 29/11/2026. Antes só havia o código que ia para o e-mail que o
 * sindicato tinha — e quem o sindicato não alcançava não entrava. Agora a
 * pessoa cria a própria conta. O código por e-mail continua aqui, como
 * quarta porta: é por ele que entram o gestor e o escritório, e serve a quem
 * prefere não ter senha.
 *
 * QUATRO MODOS, UM DE CADA VEZ NA TELA. Para quem tem pouca intimidade com
 * tela, dois formulários lado a lado são dois lugares para errar.
 *
 * A senha é conferida aqui só para a pessoa ver, enquanto digita, o que
 * falta. Quem decide é o servidor.
 */
import { useState } from "react";

import { Aviso, Botao, Campo, Cartao } from "../componentes/ui";
import { problemasDaSenha, SENHA_MINIMA } from "../lib/conta";
import * as armazenamento from "../lib/armazenamento";
import * as api from "../lib/envio";
import { ehImagemAceita, fotoParaPdf } from "../lib/foto";
import { conferirCpf, formatarCpf } from "../lib/validacao";
import { Portao } from "./Portao";

type Modo = "entrar" | "criar" | "esqueci" | "codigo";

export function Entrada({
  entidade,
  titulo,
  explicacao,
  onToken,
}: {
  entidade: string;
  titulo: string;
  explicacao: string;
  onToken: (token: string, cpf: string) => void;
}) {
  const [modo, setModo] = useState<Modo>("entrar");
  const [cpf, setCpf] = useState("");
  const [email, setEmail] = useState("");
  const [senha, setSenha] = useState("");
  // DESMARCADA de saída: continuar conectado é escolha de quem está no
  // próprio aparelho, nunca o padrão.
  const [lembrar, setLembrar] = useState(false);
  const [aVista, setAVista] = useState(false);
  const [codigo, setCodigo] = useState("");
  const [pedido, setPedido] = useState<api.CodigoPedido | null>(null);
  const [erro, setErro] = useState("");
  const [ocupado, setOcupado] = useState(false);

  if (!api.servidorLigado() || !entidade || modo === "codigo") {
    return (
      <div className="space-y-4">
        <Portao entidade={entidade} titulo={titulo} explicacao={explicacao} onToken={onToken} />
        {modo === "codigo" ? (
          <Botao tipo="secundario" onClick={() => trocarDeModo("entrar")}>
            Voltar para entrar com senha
          </Botao>
        ) : null}
      </div>
    );
  }

  function trocarDeModo(novo: Modo) {
    setModo(novo);
    setErro("");
    setPedido(null);
    setCodigo("");
    setSenha("");
  }

  async function fazer(passo: () => Promise<void>, falha: string) {
    setErro("");
    setOcupado(true);
    try {
      await passo();
    } catch (e) {
      setErro(e instanceof Error ? e.message : falha);
    } finally {
      setOcupado(false);
    }
  }

  const doCpf = cpf ? conferirCpf(cpf) : [];
  const cpfBom = cpf.length > 0 && doCpf.length === 0;
  const daSenha = problemasDaSenha(senha);
  const senhaBoa = senha.length > 0 && daSenha.length === 0;
  const emailBom = /^[^@\s]+@[^@\s]+\.[^@\s.]{2,}$/.test(email.trim());

  const campoDoCpf = (
    <Campo
      rotulo="Seu CPF"
      obrigatorio
      inputMode="numeric"
      autoComplete="username"
      placeholder="000.000.000-00"
      valor={formatarCpf(cpf)}
      onChange={(v) => setCpf(formatarCpf(v))}
      problemas={doCpf}
    />
  );
  const campoDaSenha = (rotulo: string, nova: boolean) => (
    <div>
      <Campo
        rotulo={rotulo}
        obrigatorio
        type={aVista ? "text" : "password"}
        autoComplete={nova ? "new-password" : "current-password"}
        valor={senha}
        onChange={setSenha}
        problemas={nova ? daSenha : []}
        ajuda={
          nova
            ? `Pelo menos ${SENHA_MINIMA} caracteres. Pode ser uma frase, como "meu neto pedro".`
            : undefined
        }
      />
      <button
        type="button"
        onClick={() => setAVista((v) => !v)}
        aria-pressed={aVista}
        className="mt-1 min-h-[44px] text-[15px] font-medium text-acento underline"
      >
        {aVista ? "Esconder a senha" : "Mostrar a senha"}
      </button>
    </div>
  );
  const avisoDoCodigo = pedido ? (
    <Aviso tom="bom">
      <p>{pedido.aviso}</p>
      <p className="mt-1">O código vale {pedido.minutos} minutos.</p>
      {pedido.codigoDoEnsaio ? (
        <p className="mt-2">
          <strong>Demonstração:</strong> o código é <code>{pedido.codigoDoEnsaio}</code>. Num
          servidor de verdade ele só chega por e-mail.
        </p>
      ) : null}
    </Aviso>
  ) : null;
  const campoDoCodigo = (
    <Campo
      rotulo="Código que chegou no seu e-mail"
      obrigatorio
      inputMode="numeric"
      autoComplete="one-time-code"
      placeholder="000000"
      valor={codigo}
      onChange={(v) => setCodigo(v.replace(/\D/g, "").slice(0, 6))}
    />
  );

  return (
    <Cartao titulo={titulo} explicacao={explicacao}>
      {/* DUAS PORTAS GRANDES, e a que está aberta fica marcada. */}
      <div className="grid grid-cols-2 gap-2 rounded-xl bg-papel p-1.5" role="tablist" aria-label="Como entrar">
        {(
          [
            ["entrar", "Já tenho conta"],
            ["criar", "Criar minha conta"],
          ] as [Modo, string][]
        ).map(([m, rotulo]) => (
          <button
            key={m}
            type="button"
            role="tab"
            aria-selected={modo === m || (m === "entrar" && modo === "esqueci")}
            onClick={() => trocarDeModo(m)}
            className={
              "min-h-[48px] rounded-lg px-2 text-[16px] font-semibold transition " +
              (modo === m || (m === "entrar" && modo === "esqueci")
                ? "bg-roxo text-white shadow-sm"
                : "text-tinta hover:bg-lilas")
            }
          >
            {rotulo}
          </button>
        ))}
      </div>

      {modo === "entrar" ? (
        <>
          {campoDoCpf}
          {campoDaSenha("Sua senha", false)}
          <label className="flex min-h-[44px] items-start gap-3 text-[16px] text-tinta">
            <input
              type="checkbox"
              className="mt-1 h-5 w-5 shrink-0 accent-acento"
              checked={lembrar}
              onChange={(e) => setLembrar(e.target.checked)}
            />
            <span>
              Continuar conectado neste aparelho
              <span className="block text-[15px] text-tinta/70">
                Só no seu celular ou computador. Não marque em aparelho que outras pessoas usam.
              </span>
            </span>
          </label>
          <Botao
            tipo="principal"
            disabled={!cpfBom || !senha || ocupado}
            onClick={() =>
              void fazer(async () => {
                const s = await api.entrarNaConta(entidade, cpf, senha, lembrar);
                if (lembrar) armazenamento.lembrarAparelho(cpf);
                else armazenamento.esquecerAparelho();
                onToken(s.token, cpf);
              }, "não foi possível entrar")
            }
          >
            {ocupado ? "Entrando..." : "Entrar"}
          </Botao>
          <div className="flex flex-wrap gap-x-6 gap-y-1">
            <button
              type="button"
              onClick={() => trocarDeModo("esqueci")}
              className="min-h-[44px] text-[16px] font-medium text-acento underline"
            >
              Esqueci a senha
            </button>
            <button
              type="button"
              onClick={() => trocarDeModo("codigo")}
              className="min-h-[44px] text-[16px] font-medium text-acento underline"
            >
              Entrar com código por e-mail
            </button>
          </div>
        </>
      ) : null}

      {modo === "criar" ? (
        pedido ? (
          <>
            {avisoDoCodigo}
            {campoDoCodigo}
            <Botao
              tipo="principal"
              disabled={codigo.length !== 6 || ocupado}
              onClick={() =>
                void fazer(async () => {
                  const s = await api.confirmarConta(entidade, cpf, codigo);
                  onToken(s.token, cpf);
                }, "código não aceito")
              }
            >
              {ocupado ? "Conferindo..." : "Confirmar e entrar"}
            </Botao>
          </>
        ) : (
          <>
            {campoDoCpf}
            <Campo
              rotulo="Seu e-mail"
              obrigatorio
              type="email"
              inputMode="email"
              autoComplete="email"
              placeholder="voce@exemplo.com"
              valor={email}
              onChange={setEmail}
              ajuda="Vamos mandar um código para ele, para confirmar que é seu."
            />
            {campoDaSenha("Crie uma senha", true)}
            <Botao
              tipo="principal"
              disabled={!cpfBom || !emailBom || !senhaBoa || ocupado}
              onClick={() =>
                void fazer(async () => {
                  setPedido(await api.criarConta(entidade, cpf, email.trim(), senha));
                }, "não foi possível criar a conta")
              }
            >
              {ocupado ? "Enviando..." : "Criar conta"}
            </Botao>
          </>
        )
      ) : null}

      {modo === "esqueci" ? (
        pedido ? (
          <>
            {avisoDoCodigo}
            {campoDoCodigo}
            {campoDaSenha("Nova senha", true)}
            <Botao
              tipo="principal"
              disabled={codigo.length !== 6 || !senhaBoa || ocupado}
              onClick={() =>
                void fazer(async () => {
                  await api.trocarASenha(entidade, cpf, codigo, senha);
                  // A pessoa acabou de provar o e-mail e escolher a senha:
                  // mandá-la digitar tudo de novo seria só mais um passo.
                  const s = await api.entrarNaConta(entidade, cpf, senha);
                  onToken(s.token, cpf);
                }, "não foi possível trocar a senha")
              }
            >
              {ocupado ? "Trocando..." : "Trocar a senha e entrar"}
            </Botao>
          </>
        ) : (
          <>
            <p className="text-[16px] text-tinta/80">
              Mandamos um código para o e-mail da sua conta. Com ele você escolhe outra senha.
            </p>
            {campoDoCpf}
            <Botao
              tipo="principal"
              disabled={!cpfBom || ocupado}
              onClick={() =>
                void fazer(async () => {
                  setPedido(await api.esqueciASenha(entidade, cpf));
                }, "não foi possível pedir o código")
              }
            >
              {ocupado ? "Enviando..." : "Receber código para trocar a senha"}
            </Botao>
            <button
              type="button"
              onClick={() => trocarDeModo("entrar")}
              className="min-h-[44px] text-[16px] font-medium text-acento underline"
            >
              Voltar
            </button>
          </>
        )
      ) : null}

      {erro ? <Aviso tom="alerta">{erro}</Aviso> : null}
    </Cartao>
  );
}

const MOTIVO_DITO: Record<string, string> = {
  ilegivel: "não deu para ler o documento. Tente uma foto mais nítida, com boa luz.",
  outra_pessoa: "o documento não é do titular deste CPF.",
  nao_e_documento: "o arquivo enviado não é um documento de identidade.",
};

/** O que a conta ainda não verificada vê no lugar das telas que mostram o
 *  que o sindicato sabe sobre a pessoa. UM PASSO DE CADA VEZ: primeiro a
 *  identidade (é o que destrava tudo), depois os documentos. */
export function ContaNaoVerificada({
  token,
  onEnviar,
  jaEnviou = 0,
  identidade = null,
  onMudou,
}: {
  token: string;
  onEnviar: () => void;
  /** Quantos arquivos ela mesma já enviou e esperam a verificação. */
  jaEnviou?: number;
  identidade?: { situacao: "esperando" | "recusada"; motivo?: string } | null;
  /** O documento foi enviado: a tela de fora pergunta o estado de novo. */
  onMudou: () => void;
}) {
  const [ocupado, setOcupado] = useState(false);
  const [erro, setErro] = useState("");

  async function escolheu(arquivo: File | undefined) {
    if (!arquivo) return;
    setErro("");
    setOcupado(true);
    try {
      // A FOTO VIRA PDF AQUI, no aparelho: é o que a maioria tem em mãos.
      const pdf = ehImagemAceita(arquivo) ? await fotoParaPdf(arquivo) : arquivo;
      await api.mandarIdentidade(token, pdf);
      onMudou();
    } catch (e) {
      setErro(e instanceof Error ? e.message : "não foi possível enviar o documento");
    } finally {
      setOcupado(false);
    }
  }

  const esperando = identidade?.situacao === "esperando";
  return (
    <Cartao titulo={esperando ? "Estamos conferindo a sua identidade" : "Falta verificar a sua identidade"}>
      {esperando ? (
        <p className="text-[17px] leading-relaxed text-tinta">
          <strong>Recebemos o seu documento.</strong> O sindicato confere e você recebe um e-mail
          quando estiver pronto. Não precisa fazer mais nada agora.
        </p>
      ) : (
        <>
          {identidade?.situacao === "recusada" ? (
            <Aviso tom="alerta">
              Não foi possível verificar com o documento enviado:{" "}
              {MOTIVO_DITO[identidade.motivo ?? ""] ?? "envie o documento de novo."}
            </Aviso>
          ) : null}
          <p className="text-[17px] leading-relaxed text-tinta">
            Envie uma foto do seu <strong>RG ou da sua CNH</strong> (ou o PDF). O sindicato confere
            e libera as suas ações e os seus processos.
          </p>
          <label
            className={
              "flex min-h-[52px] cursor-pointer items-center justify-center rounded-lg bg-acento px-5 py-2 text-center text-[17px] font-semibold text-carta " +
              (ocupado ? "opacity-60" : "hover:bg-acento/90")
            }
          >
            {ocupado ? "Enviando..." : "Enviar meu documento de identidade"}
            <input
              type="file"
              accept="application/pdf,image/jpeg,image/png"
              className="sr-only"
              disabled={ocupado}
              onChange={(e) => {
                void escolheu(e.target.files?.[0]);
                e.target.value = "";
              }}
            />
          </label>
        </>
      )}
      {erro ? <Aviso tom="alerta">{erro}</Aviso> : null}
      <p className="text-[16px] text-tinta/80">
        {jaEnviou > 0
          ? `Já recebemos ${jaEnviou === 1 ? "1 documento seu" : `${jaEnviou} documentos seus`}; ${jaEnviou === 1 ? "ele entra" : "eles entram"} no seu cadastro assim que a identidade for verificada.`
          : "Enquanto isso, você já pode enviar os documentos do seu cadastro."}
      </p>
      <Botao tipo="secundario" onClick={onEnviar}>
        {jaEnviou > 0 ? "Enviar os documentos de novo" : "Enviar os documentos do cadastro"}
      </Botao>
      <Aviso tom="neutro">
        A verificação impede que outra pessoa veja o que é seu, ou envie documentos no seu nome,
        usando só o seu CPF.
      </Aviso>
    </Cartao>
  );
}
