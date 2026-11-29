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
import * as api from "../lib/envio";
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
          <Botao
            tipo="principal"
            disabled={!cpfBom || !senha || ocupado}
            onClick={() =>
              void fazer(async () => {
                const s = await api.entrarNaConta(entidade, cpf, senha);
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

/** O que a conta ainda não verificada vê no lugar das telas que mostram o
 *  que o sindicato sabe sobre a pessoa. Diz o que ela JÁ pode fazer, antes
 *  do que falta. */
export function ContaNaoVerificada({
  onEnviar,
  jaEnviou = 0,
}: {
  onEnviar: () => void;
  /** Quantos arquivos ela mesma já enviou e esperam a verificação. */
  jaEnviou?: number;
}) {
  return (
    <Cartao titulo="Falta verificar a sua identidade">
      {jaEnviou > 0 ? (
        <p className="text-[17px] leading-relaxed text-tinta">
          <strong>
            Recebemos {jaEnviou === 1 ? "1 documento seu" : `${jaEnviou} documentos seus`}.
          </strong>{" "}
          Eles ficam guardados e entram no seu cadastro quando a sua identidade for verificada.
        </p>
      ) : (
        <p className="text-[17px] leading-relaxed text-tinta">
          Sua conta está criada. <strong>Você já pode enviar os seus documentos.</strong>
        </p>
      )}
      <Botao tipo={jaEnviou > 0 ? "secundario" : "principal"} onClick={onEnviar}>
        {jaEnviou > 0 ? "Enviar de novo" : "Enviar meus documentos"}
      </Botao>
      <Aviso tom="neutro">
        Suas ações, seus processos e os valores só aparecem depois da verificação — é o que
        impede outra pessoa de ver o que é seu usando só o seu CPF. Se o seu sindicato tem o seu
        e-mail, crie a conta com esse mesmo e-mail e ela já nasce verificada. A verificação pelo
        documento de identidade está sendo preparada.
      </Aviso>
    </Cartao>
  );
}
