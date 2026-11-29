"""
As contas dos filiados: o próprio e-mail, uma senha, e a verificação.

A REGRA MUDOU EM 29/11/2026, por decisão do dono do produto. Antes, o e-mail
do portão vinha só da planilha do sindicato, e não havia senha: quem o
sindicato não alcançava não entrava, e esperar o sindicato conferir cada um
seria um gargalo. Agora o filiado cria a própria conta, com o e-mail DELE.

O QUE ISSO CUSTA, E COMO SE PAGA. O CPF não é segredo. Com o e-mail vindo de
quem digita, saber o CPF do João basta para abrir uma conta "do João". Por
isso a conta nasce NÃO VERIFICADA, e este módulo só responde a duas
perguntas — "esta senha é desta conta?" e "esta conta é verificada?". O que
uma conta não verificada pode VER é decisão de quem serve a tela, e a regra
de lá é: nada que o sindicato sabe sobre a pessoa.

A conta vira verificada por uma PROVA, e o jeito fica registrado:
`email_do_sindicato` (o e-mail da conta é o que o sindicato tem na planilha)
ou `documento` (o documento de identidade conferiu).

O QUE ESTE ARQUIVO GUARDA:

- o CPF, só como marcador (HMAC com o segredo do servidor) — como o portão;
- a senha, só como `scrypt` com sal. Nem nós a lemos;
- o E-MAIL, EM CLARO. É o único dado legível aqui, e não tem como não ser:
  é para ele que vai o código de "esqueci a senha".

TRÊS COISAS QUE PARECEM DETALHE E NÃO SÃO:

**A recusa é uma só.** "Não existe conta" e "senha errada" devolvem a mesma
frase, e fazem o mesmo trabalho de conta (o `scrypt` roda nos dois casos):
senão a tela de entrada vira um jeito de perguntar quem é filiado.

**Conta não verificada não segura o CPF.** Se segurasse, quem cadastrasse
primeiro o CPF de outra pessoa a deixaria de fora para sempre. Um cadastro
novo, confirmado pelo e-mail, substitui a conta não verificada. A
VERIFICADA ninguém substitui.

**A tranca é por tempo, e por conta.** Cinco senhas erradas trancam a conta
por alguns minutos — o bastante para adivinhar ficar inviável, e pouco o
bastante para um terceiro não conseguir deixar alguém de fora o dia todo.
Trocar a senha pelo e-mail destranca.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import pathlib
import re
import secrets
import sqlite3
from dataclasses import dataclass

from .acesso import marcador_de_cpf, marcar_com
from .validacao import so_digitos

ARQUIVO = "contas.sqlite3"

SENHA_MINIMA = 10
SENHA_MAXIMA = 128
TENTATIVAS_DE_SENHA = 5
MINUTOS_DE_TRANCA = 15
TENTATIVAS_DO_CODIGO = 5
MINUTOS_DO_CODIGO = 15
PEDIDOS_POR_ORIGEM_HORA = 20

#: As provas que tornam uma conta verificada. Lista fechada.
PROVAS = ("email_do_sindicato", "documento")

# scrypt: ~32 MB e ~0,1 s por conferência. Caro o bastante para quem levar o
# arquivo não testar bilhões de senhas; barato o bastante para a máquina de
# 1 GB atender várias entradas ao mesmo tempo.
_N, _R, _P, _TAMANHO = 2 ** 15, 8, 1, 32

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s.]{2,24}\Z")

#: As que todo mundo tenta primeiro. A lista é curta de propósito: a defesa
#: de verdade é o comprimento e a tranca, não um dicionário.
_COMUNS = frozenset({
    "1234567890", "0123456789", "12345678910", "123456789a", "senha12345",
    "senha123456", "password123", "qwertyuiop", "1q2w3e4r5t", "abcdefghij",
    "aaaaaaaaaa", "1111111111", "0000000000", "brasil2026", "sindicato1",
    "12345678", "senha123", "password",
})

ESQUEMA = """
CREATE TABLE IF NOT EXISTS contas (
    entidade TEXT NOT NULL,
    cpf_hash TEXT NOT NULL,
    email TEXT NOT NULL,
    senha TEXT NOT NULL,
    verificada INTEGER NOT NULL DEFAULT 0,
    como_verificou TEXT NOT NULL DEFAULT '',
    criada_em TEXT NOT NULL,
    erradas INTEGER NOT NULL DEFAULT 0,
    trancada_ate TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (entidade, cpf_hash)
);
CREATE TABLE IF NOT EXISTS pedidos (
    entidade TEXT NOT NULL,
    cpf_hash TEXT NOT NULL,
    -- 'criar' ou 'trocar'
    para TEXT NOT NULL,
    email TEXT NOT NULL,
    senha TEXT NOT NULL,
    codigo_hash TEXT NOT NULL,
    expira_em TEXT NOT NULL,
    tentativas INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (entidade, cpf_hash, para)
);
CREATE TABLE IF NOT EXISTS origens (
    origem_hash TEXT NOT NULL,
    quando TEXT NOT NULL
);
"""


class Recusa(PermissionError):
    """Não deu. A frase é a mesma para todo motivo que revelaria algo."""


class Excesso(Recusa):
    """Tentativas demais. Espere e tente de novo."""


class SenhaFraca(ValueError):
    """A senha não serve; a mensagem diz por quê."""


NAO_CONFERE = "CPF ou senha não conferem."
CODIGO_NAO_VALE = "Este código não vale. Peça outro."


@dataclass(frozen=True)
class Conta:
    entidade: str
    email: str
    verificada: bool
    como_verificou: str
    criada_em: str


def _embaralhar(senha: str, sal: bytes | None = None) -> str:
    sal = sal or secrets.token_bytes(16)
    resumo = hashlib.scrypt(senha.encode("utf-8"), salt=sal, n=_N, r=_R, p=_P,
                            dklen=_TAMANHO, maxmem=2 ** 27)
    def b(x): return base64.b64encode(x).decode("ascii")
    return f"scrypt${_N}${_R}${_P}${b(sal)}${b(resumo)}"


def _confere(senha: str, guardada: str) -> bool:
    try:
        _, n, r, p, sal, resumo = guardada.split("$")
        esperado = base64.b64decode(resumo)
        obtido = hashlib.scrypt(senha.encode("utf-8"),
                                salt=base64.b64decode(sal), n=int(n),
                                r=int(r), p=int(p), dklen=len(esperado),
                                maxmem=2 ** 27)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(obtido, esperado)


#: Para a conta que não existe gastar o mesmo tempo da que existe.
_SENHA_DE_NINGUEM = _embaralhar(secrets.token_urlsafe(16))


def conferir_senha(senha: str, *, cpf: str, email: str) -> None:
    """Levanta `SenhaFraca` se não servir. A REGRA É COMPRIMENTO: uma frase
    simples e comprida é mais forte, e mais fácil de lembrar, do que oito
    caracteres com símbolo — e quem vai usar isto inclui gente de idade."""
    if not isinstance(senha, str) or len(senha.strip()) < SENHA_MINIMA:
        raise SenhaFraca(f"A senha precisa de pelo menos {SENHA_MINIMA} "
                         "caracteres. Pode ser uma frase.")
    if len(senha) > SENHA_MAXIMA:
        raise SenhaFraca(f"A senha pode ter no máximo {SENHA_MAXIMA} caracteres.")
    baixa = senha.casefold().strip()
    if baixa in _COMUNS or len(set(baixa)) < 4:
        raise SenhaFraca("Esta senha é das mais usadas. Escolha outra.")
    if so_digitos(senha) == so_digitos(cpf) and len(so_digitos(senha)) >= 9:
        raise SenhaFraca("A senha não pode ser o seu CPF.")
    if baixa == email.casefold() or baixa == email.casefold().split("@")[0]:
        raise SenhaFraca("A senha não pode ser o seu e-mail.")


class Contas:
    def __init__(self, raiz: pathlib.Path, segredo: str, *, agora=None) -> None:
        self._segredo = segredo.encode("utf-8")
        self._agora = agora or (lambda: dt.datetime.now(dt.UTC))
        raiz.mkdir(parents=True, exist_ok=True)
        self._caminho = raiz / ARQUIVO
        with self._conectar() as cx:
            cx.executescript(ESQUEMA)

    def _conectar(self) -> sqlite3.Connection:
        cx = sqlite3.connect(self._caminho, timeout=10, isolation_level=None)
        cx.execute("PRAGMA journal_mode=WAL")
        cx.execute("PRAGMA synchronous=FULL")
        # Apagar tem de apagar: sem isto o e-mail de quem pediu para sair
        # continuaria legível nas páginas livres do arquivo.
        cx.execute("PRAGMA secure_delete=ON")
        return cx

    def _cpf(self, cpf: str) -> str:
        if len(so_digitos(cpf or "")) != 11:
            raise Recusa("CPF inválido.")
        return marcador_de_cpf(self._segredo, cpf)

    def _iso(self, mais_minutos: int = 0) -> str:
        return (self._agora() + dt.timedelta(minutes=mais_minutos)).isoformat()

    def _codigo(self) -> str:
        return f"{secrets.randbelow(10 ** 6):06d}"

    def _contar_origem(self, cx, origem: str) -> None:
        marca = marcar_com(self._segredo, "origem|" + origem)
        desde = (self._agora() - dt.timedelta(hours=1)).isoformat()
        cx.execute("DELETE FROM origens WHERE quando < ?", (desde,))
        # E OS PEDIDOS QUE NINGUÉM CONFIRMOU. A rota que os cria é anônima:
        # sem esta poda o arquivo cresceria para sempre, guardando o e-mail
        # que cada um digitou.
        cx.execute("DELETE FROM pedidos WHERE expira_em < ?", (self._iso(),))
        feitos = cx.execute("SELECT count(*) FROM origens WHERE origem_hash = ?",
                            (marca,)).fetchone()[0]
        if feitos >= PEDIDOS_POR_ORIGEM_HORA:
            raise Excesso("Pedidos demais vindos daqui. Tente mais tarde.")
        cx.execute("INSERT INTO origens VALUES (?, ?)", (marca, self._iso()))

    # ------------------------------------------------------------- criar

    def pedir(self, entidade: str, cpf: str, email: str, senha: str, *,
              origem: str) -> str:
        """Primeiro tempo: guarda o pedido e devolve o código que vai para o
        e-mail informado. A conta só existe depois de `confirmar`."""
        chave = self._cpf(cpf)
        email = (email or "").strip().lower()
        if not _EMAIL.match(email):
            raise Recusa("E-mail inválido.")
        conferir_senha(senha, cpf=cpf, email=email)
        codigo = self._codigo()
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            ja = cx.execute("SELECT verificada FROM contas WHERE entidade = ? "
                            "AND cpf_hash = ?", (entidade, chave)).fetchone()
            if ja and ja[0]:
                cx.execute("ROLLBACK")
                # A VERIFICADA NINGUÉM SUBSTITUI. Quem é dono dela entra, ou
                # troca a senha pelo e-mail.
                raise Recusa("Já existe uma conta verificada para este CPF. "
                             "Entre com a sua senha, ou use \"esqueci a senha\".")
            self._contar_origem(cx, origem)
            cx.execute(
                "INSERT OR REPLACE INTO pedidos VALUES (?,?,?,?,?,?,?,0)",
                (entidade, chave, "criar", email, _embaralhar(senha),
                 marcar_com(self._segredo, "codigo|" + codigo),
                 self._iso(MINUTOS_DO_CODIGO)))
            cx.execute("COMMIT")
        return codigo

    def _gastar_codigo(self, cx, entidade: str, chave: str, para: str,
                       codigo: str):
        """Devolve a linha do pedido se o código vale; senão levanta. O
        pedido morre na 5ª errada e no primeiro acerto."""
        linha = cx.execute(
            "SELECT email, senha, codigo_hash, expira_em, tentativas "
            "FROM pedidos WHERE entidade = ? AND cpf_hash = ? AND para = ?",
            (entidade, chave, para)).fetchone()
        onde = (entidade, chave, para)
        if linha is None or linha[3] < self._iso() \
                or linha[4] >= TENTATIVAS_DO_CODIGO:
            cx.execute("DELETE FROM pedidos WHERE entidade = ? AND "
                       "cpf_hash = ? AND para = ?", onde)
            raise Recusa(CODIGO_NAO_VALE)
        certo = hmac.compare_digest(
            linha[2], marcar_com(self._segredo, "codigo|" + (codigo or "")))
        if not certo:
            cx.execute("UPDATE pedidos SET tentativas = tentativas + 1 WHERE "
                       "entidade = ? AND cpf_hash = ? AND para = ?", onde)
            raise Recusa(CODIGO_NAO_VALE)
        cx.execute("DELETE FROM pedidos WHERE entidade = ? AND cpf_hash = ? "
                   "AND para = ?", onde)
        return linha

    def confirmar(self, entidade: str, cpf: str, codigo: str) -> Conta:
        """Segundo tempo: o código prova que o e-mail é de quem pediu."""
        chave = self._cpf(cpf)
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            try:
                email, senha, *_ = self._gastar_codigo(
                    cx, entidade, chave, "criar", codigo)
            except Recusa:
                cx.execute("COMMIT")      # a tentativa errada fica contada
                raise
            ja = cx.execute("SELECT verificada FROM contas WHERE entidade = ? "
                            "AND cpf_hash = ?", (entidade, chave)).fetchone()
            if ja and ja[0]:
                cx.execute("COMMIT")
                raise Recusa(CODIGO_NAO_VALE)
            # SUBSTITUI a não verificada que houver: ver o cabeçalho.
            cx.execute(
                "INSERT OR REPLACE INTO contas (entidade, cpf_hash, email, "
                "senha, verificada, como_verificou, criada_em) "
                "VALUES (?,?,?,?,0,'',?)",
                (entidade, chave, email, senha, self._iso()))
            cx.execute("COMMIT")
        return self.de(entidade, cpf)

    # ------------------------------------------------------------- entrar

    def entrar(self, entidade: str, cpf: str, senha: str, *,
               origem: str) -> Conta:
        chave = self._cpf(cpf)
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            linha = cx.execute(
                "SELECT senha, erradas, trancada_ate FROM contas "
                "WHERE entidade = ? AND cpf_hash = ?", (entidade, chave)).fetchone()
            if linha and linha[2] and linha[2] > self._iso():
                cx.execute("COMMIT")
                raise Excesso("Senha errada vezes demais. Espere alguns "
                              "minutos, ou use \"esqueci a senha\".")
            # O MESMO TRABALHO para quem existe e para quem não existe.
            certo = _confere(senha or "", linha[0] if linha else _SENHA_DE_NINGUEM)
            if not linha or not certo:
                if linha:
                    erradas = linha[1] + 1
                    tranca = (self._iso(MINUTOS_DE_TRANCA)
                              if erradas >= TENTATIVAS_DE_SENHA else "")
                    cx.execute(
                        "UPDATE contas SET erradas = ?, trancada_ate = ? "
                        "WHERE entidade = ? AND cpf_hash = ?",
                        (0 if tranca else erradas, tranca, entidade, chave))
                cx.execute("COMMIT")
                raise Recusa(NAO_CONFERE)
            cx.execute("UPDATE contas SET erradas = 0, trancada_ate = '' "
                       "WHERE entidade = ? AND cpf_hash = ?", (entidade, chave))
            cx.execute("COMMIT")
        return self.de(entidade, cpf)

    def de(self, entidade: str, cpf: str) -> Conta | None:
        with self._conectar() as cx:
            linha = cx.execute(
                "SELECT email, verificada, como_verificou, criada_em FROM "
                "contas WHERE entidade = ? AND cpf_hash = ?",
                (entidade, self._cpf(cpf))).fetchone()
        if linha is None:
            return None
        return Conta(entidade, linha[0], bool(linha[1]), linha[2], linha[3])

    def verificada_pelo_marcador(self, entidade: str,
                                 cpf_hash: str) -> bool | None:
        """`True`/`False` para a conta deste marcador de CPF; `None` se não
        há conta. É a pergunta da SESSÃO, que nunca guardou o CPF em claro —
        o marcador é o mesmo do portão, de propósito."""
        with self._conectar() as cx:
            linha = cx.execute(
                "SELECT verificada FROM contas WHERE entidade = ? AND "
                "cpf_hash = ?", (entidade, cpf_hash)).fetchone()
        return None if linha is None else bool(linha[0])

    def verificar(self, entidade: str, cpf: str, *, como: str) -> None:
        if como not in PROVAS:
            raise ValueError(f"prova desconhecida: {como!r}")
        with self._conectar() as cx:
            feito = cx.execute(
                "UPDATE contas SET verificada = 1, como_verificou = ? "
                "WHERE entidade = ? AND cpf_hash = ?",
                (como, entidade, self._cpf(cpf))).rowcount
        if not feito:
            raise Recusa("Não há conta para verificar.")

    # ------------------------------------------------------ esqueci a senha

    def pedir_troca_de_senha(self, entidade: str, cpf: str, *,
                             origem: str) -> tuple[str, str] | None:
        """`(e-mail da conta, código)`, ou `None` se não há conta. Quem
        chama responde IGUAL nos dois casos: só o dono do e-mail fica
        sabendo se a conta existe."""
        chave = self._cpf(cpf)
        codigo = self._codigo()
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            self._contar_origem(cx, origem)
            linha = cx.execute("SELECT email FROM contas WHERE entidade = ? "
                               "AND cpf_hash = ?", (entidade, chave)).fetchone()
            if linha:
                cx.execute(
                    "INSERT OR REPLACE INTO pedidos VALUES (?,?,?,?,?,?,?,0)",
                    (entidade, chave, "trocar", linha[0], "",
                     marcar_com(self._segredo, "codigo|" + codigo),
                     self._iso(MINUTOS_DO_CODIGO)))
            cx.execute("COMMIT")
        return (linha[0], codigo) if linha else None

    def trocar_senha(self, entidade: str, cpf: str, codigo: str,
                     nova: str) -> None:
        chave = self._cpf(cpf)
        conta = self.de(entidade, cpf)
        # A senha é conferida ANTES de gastar o código: recusar por senha
        # fraca não pode custar à pessoa o código que ela acabou de receber.
        conferir_senha(nova, cpf=cpf, email=conta.email if conta else "")
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            try:
                self._gastar_codigo(cx, entidade, chave, "trocar", codigo)
            except Recusa:
                cx.execute("COMMIT")
                raise
            cx.execute(
                "UPDATE contas SET senha = ?, erradas = 0, trancada_ate = '' "
                "WHERE entidade = ? AND cpf_hash = ?",
                (_embaralhar(nova), entidade, chave))
            cx.execute("COMMIT")

    # --------------------------------------------------------------- sair

    def esquecer(self, entidade: str, cpf: str) -> int:
        """Apaga a conta e os pedidos desta pessoa neste sindicato."""
        chave = self._cpf(cpf)
        with self._conectar() as cx:
            n = cx.execute("DELETE FROM contas WHERE entidade = ? AND "
                           "cpf_hash = ?", (entidade, chave)).rowcount
            n += cx.execute("DELETE FROM pedidos WHERE entidade = ? AND "
                            "cpf_hash = ?", (entidade, chave)).rowcount
        return n
