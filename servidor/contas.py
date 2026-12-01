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

**A tranca é de QUEM ERROU, não da conta.** Cinco senhas erradas vindas de
um lugar trancam aquele lugar por alguns minutos. Trancar a CONTA — como
era na primeira versão — deixava qualquer um que soubesse o CPF manter a
pessoa do lado de fora para sempre. E a contagem existe também para o CPF
que não tem conta: senão "cinco recusas e um excesso" quereria dizer "tem
conta".

**A sessão é da CONTA, não do CPF.** Cada conta tem uma `serie`, nova a cada
conta criada e a cada troca de senha. A sessão guarda a série com que
nasceu; conta trocada ou senha trocada, a sessão antiga deixa de casar.
Sem isso, quem abrisse uma conta com o CPF de outra pessoa e guardasse a
sessão passaria a ser "verificado" no instante em que a dona se verificasse.

**O código é de um pedido, e o pedido é de um e-mail.** Um código de troca
de senha pedido para a conta antiga não troca a senha da conta nova.

(As quatro regras acima nasceram da auditoria de 29/11/2026, feita no dia em
que este módulo entrou. Os testes em `tests/testes_contas.py` dizem qual
achado cada uma fecha.)
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import pathlib
import re
import secrets
import sqlite3
from dataclasses import dataclass, field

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
#: Entradas (certas ou erradas) de um mesmo lugar, por hora. Cada uma custa
#: ~0,1 s e ~32 MB de `scrypt`: sem teto, é um jeito barato de parar a casa.
ENTRADAS_POR_ORIGEM_HORA = 60
#: Códigos de "esqueci a senha" por CPF por hora — senão a rota vira máquina
#: de mandar e-mail para a caixa de outra pessoa.
TROCAS_POR_CPF_HORA = 3
#: Códigos ERRADOS por CPF por hora, somando todos os pedidos. Cinco erradas
#: matam UM código; sem este teto bastava pedir outro, e seis dígitos são um
#: milhão de possibilidades, não mais.
#: DE UM MESMO ENDEREÇO: a tranca é de quem errou, como na senha. Somando os
#: de todos, um terceiro que soubesse o CPF trancava o dono (auditoria de
#: 01/12/2026).
ERRADAS_POR_CPF_HORA = 15
#: O teto de todos os endereços juntos, para quem troca de endereço a cada
#: chute: sessenta num milhão por hora. Botão, não medição.
ERRADAS_POR_CPF_HORA_DE_TODOS = 60
#: Erradas que UM pedido aguenta somando todos os endereços; cada endereço
#: tem as suas `TENTATIVAS_DO_CODIGO`.
TENTATIVAS_DO_CODIGO_DE_TODOS = 20
#: Pedidos de troca de senha por CPF por hora, de todos os endereços. O de
#: um endereço só é `TROCAS_POR_CPF_HORA`: três pedidos de um terceiro não
#: podem calar o "esqueci a senha" do dono.
TROCAS_POR_CPF_HORA_DE_TODOS = 12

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
    serie TEXT NOT NULL DEFAULT '',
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
-- O QUE SE CONTA POR HORA. `tipo` diz o quê: 'entrada' (por origem),
-- 'senha' (errada, por CPF e origem), 'codigo' (errado, por CPF) e 'troca'
-- (código de troca de senha emitido, por CPF).
CREATE TABLE IF NOT EXISTS contagens (
    tipo TEXT NOT NULL,
    chave TEXT NOT NULL,
    quando TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_contagens ON contagens (tipo, chave, quando);
-- O ENVIO DE QUEM AINDA NÃO PROVOU SER A PESSOA. O formulário fica aqui (os
-- documentos, no cofre, na área de espera) e não entra no cadastro de
-- ninguém. `email` é o da conta que enviou: é ele que amarra o envio a quem
-- o fez, e só a verificação de uma conta com o MESMO e-mail o libera.
-- O PEDIDO DE VERIFICAÇÃO POR DOCUMENTO. O arquivo fica no cofre; aqui, a
-- situação. `email` é o da conta que pediu — é ela, e só ela, que o "confere"
-- do gestor verifica. `leitura` é o que a máquina leu do documento, para
-- ajudar quem confere; nunca decide nada.
CREATE TABLE IF NOT EXISTS identidades (
    entidade TEXT NOT NULL,
    cpf_hash TEXT NOT NULL,
    email TEXT NOT NULL,
    situacao TEXT NOT NULL,
    motivo TEXT NOT NULL DEFAULT '',
    leitura TEXT NOT NULL DEFAULT '{}',
    quando TEXT NOT NULL,
    PRIMARY KEY (entidade, cpf_hash)
);
CREATE TABLE IF NOT EXISTS envios (
    entidade TEXT NOT NULL,
    cpf_hash TEXT NOT NULL,
    email TEXT NOT NULL,
    linha TEXT NOT NULL,
    aguardando TEXT NOT NULL DEFAULT '[]',
    -- só os NOMES dos arquivos, para a pessoa ver o que ela enviou
    arquivos TEXT NOT NULL DEFAULT '[]',
    quando TEXT NOT NULL,
    PRIMARY KEY (entidade, cpf_hash)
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


#: Por que o documento não serviu. LISTA FECHADA: quem confere não escreve
#: texto livre sobre uma pessoa.
MOTIVOS_DA_RECUSA = ("ilegivel", "outra_pessoa", "nao_e_documento")


@dataclass(frozen=True)
class Identidade:
    """O pedido de verificação por documento."""
    cpf_hash: str
    email: str
    situacao: str           # "esperando" | "recusada"
    motivo: str
    leitura: dict
    quando: str


@dataclass(frozen=True)
class Envio:
    """O que uma conta não verificada enviou, e espera."""
    email: str
    linha: str
    aguardando: list
    quando: str
    arquivos: list = field(default_factory=list)


@dataclass(frozen=True)
class Conta:
    entidade: str
    email: str
    verificada: bool
    como_verificou: str
    criada_em: str
    #: Muda a cada conta nova e a cada troca de senha. A sessão guarda a
    #: série com que nasceu.
    serie: str = ""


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


def _abrir(caminho: pathlib.Path) -> sqlite3.Connection:
    cx = sqlite3.connect(caminho, timeout=10, isolation_level=None)
    cx.execute("PRAGMA journal_mode=WAL")
    cx.execute("PRAGMA synchronous=FULL")
    # Apagar tem de apagar: sem isto o e-mail de quem pediu para sair
    # continuaria legível nas páginas livres do arquivo.
    cx.execute("PRAGMA secure_delete=ON")
    return cx


_TABELAS_DA_PESSOA = ("contas", "pedidos", "envios", "identidades")


def _apagar_do_marcador(cx, entidade: str, cpf_hash: str) -> int:
    n = 0
    for tabela in _TABELAS_DA_PESSOA:
        n += cx.execute(f"DELETE FROM {tabela} WHERE entidade = ? AND "
                        "cpf_hash = ?", (entidade, cpf_hash)).rowcount
    # As contagens guardam o marcador na chave ("entidade|marcador…").
    cx.execute("DELETE FROM contagens WHERE chave LIKE ?",
               (f"{entidade}|{cpf_hash}%",))
    # O DIÁRIO DO SQLITE (o arquivo `-wal`) guarda as páginas antigas até a
    # próxima limpeza — com o e-mail de quem acabou de ser apagado dentro.
    # Apagar é apagar agora, não "quando o SQLite achar conveniente".
    cx.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return n


def ha_pelo_marcador(raiz: pathlib.Path, entidade: str, cpf_hash: str) -> bool:
    """Há conta, ou pedido de conta, para este marcador de CPF?

    É A PERGUNTA DO APAGAMENTO, que tem o marcador (o do portão) e não o
    segredo. Sem arquivo de contas não há conta — e conferir não cria o
    arquivo: uma medição que deixa rastro não é medição.
    """
    caminho = pathlib.Path(raiz) / ARQUIVO
    if not caminho.is_file():
        return False
    with _abrir(caminho) as cx:
        for tabela in _TABELAS_DA_PESSOA:
            if cx.execute(f"SELECT 1 FROM {tabela} WHERE entidade = ? AND "
                          "cpf_hash = ? LIMIT 1",
                          (entidade, cpf_hash)).fetchone():
                return True
    return False


def emails_verificados(raiz: pathlib.Path, entidade: str) -> dict[str, str]:
    """`{marcador do CPF: e-mail}` das contas VERIFICADAS deste sindicato.

    É A PERGUNTA DA PLANILHA: quem já tem conta verificada tem destino, e o
    e-mail que o gestor escreve não pode abrir outra porta para o mesmo CPF
    (auditoria de 01/12/2026). Como `ha_pelo_marcador`, não precisa do
    segredo e não cria o arquivo. Só as verificadas: a que não é não segura
    o CPF de ninguém.
    """
    caminho = pathlib.Path(raiz) / ARQUIVO
    if not caminho.is_file():
        return {}
    with _abrir(caminho) as cx:
        return dict(cx.execute(
            "SELECT cpf_hash, email FROM contas WHERE entidade = ? AND "
            "verificada = 1", (entidade,)).fetchall())


def esquecer_pelo_marcador(raiz: pathlib.Path, entidade: str,
                           cpf_hash: str) -> int:
    """Apaga a conta e os pedidos deste marcador. Para o apagamento a
    pedido: quem pediu para sair não pode continuar entrando com a senha."""
    caminho = pathlib.Path(raiz) / ARQUIVO
    if not caminho.is_file():
        return 0
    with _abrir(caminho) as cx:
        return _apagar_do_marcador(cx, entidade, cpf_hash)


class Contas:
    def __init__(self, raiz: pathlib.Path, segredo: str, *, agora=None) -> None:
        self._segredo = segredo.encode("utf-8")
        self._agora = agora or (lambda: dt.datetime.now(dt.UTC))
        raiz.mkdir(parents=True, exist_ok=True)
        self._caminho = raiz / ARQUIVO
        with self._conectar() as cx:
            cx.executescript(ESQUEMA)
            colunas = {l[1] for l in cx.execute("PRAGMA table_info(contas)")}
            if "serie" not in colunas:
                cx.execute("ALTER TABLE contas ADD COLUMN serie "
                           "TEXT NOT NULL DEFAULT ''")

    def _conectar(self) -> sqlite3.Connection:
        return _abrir(self._caminho)

    def marcador(self, cpf: str) -> str:
        """O marcador do CPF — o MESMO do portão, de propósito: é com ele
        que a sessão e o apagamento perguntam por uma conta."""
        return self._cpf(cpf)

    # ----------------------------------------------------------- contagens

    def _quantos(self, cx, tipo: str, chave: str, minutos: int) -> int:
        desde = (self._agora() - dt.timedelta(minutes=minutos)).isoformat()
        return cx.execute(
            "SELECT count(*) FROM contagens WHERE tipo = ? AND chave = ? "
            "AND quando >= ?", (tipo, chave, desde)).fetchone()[0]

    def _contar(self, cx, tipo: str, chave: str) -> None:
        cx.execute("INSERT INTO contagens VALUES (?, ?, ?)",
                   (tipo, chave, self._iso()))

    def _origem(self, origem: str) -> str:
        return marcar_com(self._segredo, "origem|" + (origem or ""))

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
        cx.execute("DELETE FROM contagens WHERE quando < ?", (desde,))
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
        # A ORIGEM É CONTADA PRIMEIRO, numa transação curta só dela — antes
        # do `scrypt`. Recusar a conta verificada antes de contar fazia dela
        # a única resposta que não gastava a cota; e embaralhar antes de
        # contar fazia quem já estourou o teto continuar custando 32 MiB e
        # um décimo de segundo por pedido recusado (auditoria de 01/12/2026).
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            try:
                self._contar_origem(cx, origem)
            except Excesso:
                cx.execute("ROLLBACK")
                raise
            cx.execute("COMMIT")
        # FORA DA TRANSAÇÃO: o `scrypt` leva ~0,1 s, e segurá-lo com a trava
        # de escrita deixava dez pedidos anônimos por segundo pararem todas
        # as contas. E ANTES de saber se há conta verificada: o pedido custa
        # o mesmo tempo nos dois casos.
        embaralhada = _embaralhar(senha)
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            ja = cx.execute("SELECT verificada FROM contas WHERE entidade = ? "
                            "AND cpf_hash = ?", (entidade, chave)).fetchone()
            if ja and ja[0]:
                cx.execute("COMMIT")
                # A VERIFICADA NINGUÉM SUBSTITUI. Quem é dono dela entra, ou
                # troca a senha pelo e-mail.
                raise Recusa("Já existe uma conta verificada para este CPF. "
                             "Entre com a sua senha, ou use \"esqueci a senha\".")
            cx.execute(
                "INSERT OR REPLACE INTO pedidos VALUES (?,?,?,?,?,?,?,0)",
                (entidade, chave, "criar", email, embaralhada,
                 marcar_com(self._segredo, "codigo|" + codigo),
                 self._iso(MINUTOS_DO_CODIGO)))
            self._pedido_novo(cx, entidade, chave, "criar")
            cx.execute("COMMIT")
        return codigo

    def esquecer_pedido(self, entidade: str, cpf: str) -> None:
        """Joga fora o pedido de conta deste CPF — e SÓ o pedido. A conta
        que já exista fica."""
        with self._conectar() as cx:
            cx.execute("DELETE FROM pedidos WHERE entidade = ? AND "
                       "cpf_hash = ? AND para = 'criar'",
                       (entidade, self._cpf(cpf)))

    def _conferir_codigo(self, cx, entidade: str, chave: str, para: str,
                         codigo: str, *, gastar: bool, origem: str = ""):
        """A linha do pedido, se o código vale; senão levanta.

        CADA ENDEREÇO TEM AS SUAS CINCO, e as suas quinze por hora entre
        pedidos: matar o código não zera a conta de quem está chutando, e a
        conta de quem chuta não tranca o dono. Para quem troca de endereço a
        cada chute há o teto de todos — do pedido e da hora.
        `gastar=False` confere sem consumir — para quem ainda vai conferir
        outra coisa antes de usar o código.
        """
        por_cpf = f"{entidade}|{chave}"
        daqui = f"{por_cpf}|{self._origem(origem)}"
        neste = f"{entidade}|{chave}|{para}|{self._origem(origem)}"
        if (self._quantos(cx, "codigo", daqui, 60) >= ERRADAS_POR_CPF_HORA
                or self._quantos(cx, "codigo", por_cpf, 60)
                >= ERRADAS_POR_CPF_HORA_DE_TODOS):
            raise Excesso("Códigos errados demais. Tente de novo mais tarde.")
        linha = cx.execute(
            "SELECT email, senha, codigo_hash, expira_em, tentativas "
            "FROM pedidos WHERE entidade = ? AND cpf_hash = ? AND para = ?",
            (entidade, chave, para)).fetchone()
        onde = (entidade, chave, para)
        if linha is None or linha[3] < self._iso() \
                or linha[4] >= TENTATIVAS_DO_CODIGO_DE_TODOS:
            cx.execute("DELETE FROM pedidos WHERE entidade = ? AND "
                       "cpf_hash = ? AND para = ?", onde)
            raise Recusa(CODIGO_NAO_VALE)
        # Decidido ANTES de comparar: quem gastou as suas cinco não ganha a
        # sexta nem acertando. O pedido continua vivo para os outros.
        if self._quantos(cx, "tentativa", neste,
                         MINUTOS_DO_CODIGO) >= TENTATIVAS_DO_CODIGO:
            raise Recusa(CODIGO_NAO_VALE)
        certo = hmac.compare_digest(
            linha[2], marcar_com(self._segredo, "codigo|" + (codigo or "")))
        if not certo:
            cx.execute("UPDATE pedidos SET tentativas = tentativas + 1 WHERE "
                       "entidade = ? AND cpf_hash = ? AND para = ?", onde)
            self._contar(cx, "codigo", por_cpf)
            self._contar(cx, "codigo", daqui)
            self._contar(cx, "tentativa", neste)
            raise Recusa(CODIGO_NAO_VALE)
        if gastar:
            cx.execute("DELETE FROM pedidos WHERE entidade = ? AND "
                       "cpf_hash = ? AND para = ?", onde)
        return linha

    def _pedido_novo(self, cx, entidade: str, chave: str, para: str) -> None:
        """As cinco de cada endereço são DESTE pedido: pedido novo, conta
        nova. O que impede pedir e chutar sem parar são as quinze por hora
        do endereço e os tetos de quem pede."""
        cx.execute("DELETE FROM contagens WHERE tipo = 'tentativa' AND "
                   "chave LIKE ?", (f"{entidade}|{chave}|{para}|%",))

    def confirmar(self, entidade: str, cpf: str, codigo: str, *,
                  origem: str = "") -> Conta:
        """Segundo tempo: o código prova que o e-mail é de quem pediu."""
        chave = self._cpf(cpf)
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            try:
                email, senha, *_ = self._conferir_codigo(
                    cx, entidade, chave, "criar", codigo, gastar=True,
                    origem=origem)
            except Recusa:
                cx.execute("COMMIT")      # a tentativa errada fica contada
                raise
            ja = cx.execute("SELECT verificada FROM contas WHERE entidade = ? "
                            "AND cpf_hash = ?", (entidade, chave)).fetchone()
            if ja and ja[0]:
                cx.execute("COMMIT")
                raise Recusa(CODIGO_NAO_VALE)
            # SUBSTITUI a não verificada que houver: ver o cabeçalho. A
            # conta nova tem SÉRIE NOVA — as sessões da antiga não casam
            # mais — e leva junto TODO pedido pendente daquele CPF: um
            # código de troca de senha pedido para a conta antiga não pode
            # sobrar valendo para esta.
            cx.execute("DELETE FROM pedidos WHERE entidade = ? AND "
                       "cpf_hash = ?", (entidade, chave))
            # E O ENVIO QUE ESPERAVA, se era de OUTRO e-mail: quem o fez
            # não é quem está criando esta conta. (Do mesmo e-mail, fica: é
            # a mesma caixa de correio, provada de novo agora.)
            cx.execute("DELETE FROM envios WHERE entidade = ? AND "
                       "cpf_hash = ? AND email <> ?", (entidade, chave, email))
            # O PEDIDO DE VERIFICAÇÃO morre sempre: é de uma conta que não
            # existe mais, e o "confere" nele verificaria outra.
            cx.execute("DELETE FROM identidades WHERE entidade = ? AND "
                       "cpf_hash = ?", (entidade, chave))
            cx.execute(
                "INSERT OR REPLACE INTO contas (entidade, cpf_hash, email, "
                "senha, verificada, como_verificou, criada_em, serie) "
                "VALUES (?,?,?,?,0,'',?,?)",
                (entidade, chave, email, senha, self._iso(),
                 secrets.token_hex(12)))
            cx.execute("COMMIT")
        return self.de(entidade, cpf)

    # ------------------------------------------------------------- entrar

    def entrar(self, entidade: str, cpf: str, senha: str, *,
               origem: str) -> Conta:
        chave = self._cpf(cpf)
        de_onde = self._origem(origem)
        da_senha = f"{entidade}|{chave}|{de_onde}"
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            # A TRANCA É DE QUEM ERROU (este lugar, para este CPF) — e vale
            # igual para o CPF que não tem conta.
            trancado = self._quantos(cx, "senha", da_senha,
                                     MINUTOS_DE_TRANCA) >= TENTATIVAS_DE_SENHA
            demais = self._quantos(cx, "entrada", de_onde,
                                   60) >= ENTRADAS_POR_ORIGEM_HORA
            if not trancado and not demais:
                self._contar(cx, "entrada", de_onde)
            linha = cx.execute(
                "SELECT senha FROM contas WHERE entidade = ? AND cpf_hash = ?",
                (entidade, chave)).fetchone()
            cx.execute("COMMIT")
        if trancado:
            raise Excesso("Senha errada vezes demais. Espere alguns "
                          "minutos, ou use \"esqueci a senha\".")
        if demais:
            raise Excesso("Tentativas demais vindas daqui. Tente mais tarde.")
        # O `scrypt` FORA DA TRANSAÇÃO, e o MESMO trabalho para quem existe
        # e para quem não existe.
        certo = _confere(senha or "", linha[0] if linha else _SENHA_DE_NINGUEM)
        with self._conectar() as cx:
            if not linha or not certo:
                self._contar(cx, "senha", da_senha)
                raise Recusa(NAO_CONFERE)
            cx.execute("DELETE FROM contagens WHERE tipo = 'senha' AND "
                       "chave = ?", (da_senha,))
        conta = self.de(entidade, cpf)
        if conta is None:              # apagada entre a conferência e aqui
            raise Recusa(NAO_CONFERE)
        return conta

    def de(self, entidade: str, cpf: str) -> Conta | None:
        with self._conectar() as cx:
            linha = cx.execute(
                "SELECT email, verificada, como_verificou, criada_em, serie "
                "FROM contas WHERE entidade = ? AND cpf_hash = ?",
                (entidade, self._cpf(cpf))).fetchone()
        if linha is None:
            return None
        return Conta(entidade, linha[0], bool(linha[1]), linha[2], linha[3],
                     linha[4])

    # ------------------------------------- a verificação por documento

    def pedir_identidade(self, entidade: str, cpf: str, leitura: dict) -> None:
        chave = self._cpf(cpf)
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            conta = cx.execute(
                "SELECT email, verificada FROM contas WHERE entidade = ? "
                "AND cpf_hash = ?", (entidade, chave)).fetchone()
            if conta is None or conta[1]:
                cx.execute("COMMIT")
                raise Recusa("Não há o que verificar.")
            cx.execute(
                "INSERT OR REPLACE INTO identidades (entidade, cpf_hash, "
                "email, situacao, motivo, leitura, quando) "
                "VALUES (?,?,?,'esperando','',?,?)",
                (entidade, chave, conta[0], json.dumps(leitura), self._iso()))
            cx.execute("COMMIT")

    def e_hora_de_avisar_o_gestor(self, entidade: str) -> bool:
        """`True` UMA vez por dia por sindicato — e já anota que avisou.

        O aviso ao gestor é disparado por quem manda documento, que é
        qualquer pessoa com uma conta. Sem este teto, criar contas em série
        seria um jeito de encher a caixa do gestor em nome do sindicato."""
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            ja = self._quantos(cx, "aviso_identidade", entidade, 24 * 60)
            if not ja:
                self._contar(cx, "aviso_identidade", entidade)
            cx.execute("COMMIT")
        return not ja

    @staticmethod
    def _identidade(linha) -> Identidade:
        return Identidade(linha[0], linha[1], linha[2], linha[3],
                          json.loads(linha[4]), linha[5])

    _COLUNAS_DA_IDENTIDADE = "cpf_hash, email, situacao, motivo, leitura, quando"

    def identidade_pelo_marcador(self, entidade: str,
                                 cpf_hash: str) -> Identidade | None:
        with self._conectar() as cx:
            linha = cx.execute(
                f"SELECT {self._COLUNAS_DA_IDENTIDADE} FROM identidades "
                "WHERE entidade = ? AND cpf_hash = ?",
                (entidade, cpf_hash)).fetchone()
        return None if linha is None else self._identidade(linha)

    def identidades_esperando(self, entidade: str) -> list[Identidade]:
        with self._conectar() as cx:
            linhas = cx.execute(
                f"SELECT {self._COLUNAS_DA_IDENTIDADE} FROM identidades "
                "WHERE entidade = ? AND situacao = 'esperando' "
                "ORDER BY quando", (entidade,)).fetchall()
        return [self._identidade(l) for l in linhas]

    # A DECISÃO É SOBRE O PEDIDO QUE FOI VISTO (`visto` é o `quando` dele,
    # devolvido na fila). O pedido é chaveado pelo CPF, e quem troca a conta
    # e manda outro documento cria um pedido NOVO na mesma chave: sem dizer
    # qual foi visto, o "confere" dado ao documento verdadeiro verificava a
    # conta de quem o trocou depois (auditoria de 01/12/2026).

    def recusar_identidade(self, entidade: str, cpf_hash: str,
                           motivo: str, visto: str) -> bool:
        if motivo not in MOTIVOS_DA_RECUSA:
            raise ValueError(f"motivo desconhecido: {motivo!r}")
        with self._conectar() as cx:
            return bool(cx.execute(
                "UPDATE identidades SET situacao = 'recusada', motivo = ? "
                "WHERE entidade = ? AND cpf_hash = ? AND "
                "situacao = 'esperando' AND quando = ?",
                (motivo, entidade, cpf_hash, visto)).rowcount)

    def aceitar_identidade(self, entidade: str, cpf_hash: str,
                           visto: str) -> bool:
        """O "confere" de quem olhou o documento. Verifica a conta que
        PEDIU (a do mesmo e-mail), no mesmo comando — uma conta trocada
        entre o pedido e o clique não sai verificada no lugar dela."""
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            pedido = cx.execute(
                "SELECT email FROM identidades WHERE entidade = ? AND "
                "cpf_hash = ? AND situacao = 'esperando' AND quando = ?",
                (entidade, cpf_hash, visto)).fetchone()
            feito = 0
            if pedido is not None:
                feito = cx.execute(
                    "UPDATE contas SET verificada = 1, como_verificou = "
                    "'documento' WHERE entidade = ? AND cpf_hash = ? AND "
                    "email = ? AND verificada = 0",
                    (entidade, cpf_hash, pedido[0])).rowcount
                cx.execute("DELETE FROM identidades WHERE entidade = ? AND "
                           "cpf_hash = ?", (entidade, cpf_hash))
            cx.execute("COMMIT")
        return bool(feito)

    # ------------------------------------------------- o envio que espera

    def guardar_envio(self, entidade: str, cpf: str, linha: str,
                      aguardando, arquivos=()) -> None:
        """Guarda o formulário de quem ainda não provou ser a pessoa. Um por
        CPF: mandar de novo troca."""
        chave = self._cpf(cpf)
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            conta = cx.execute(
                "SELECT email FROM contas WHERE entidade = ? AND cpf_hash = ?",
                (entidade, chave)).fetchone()
            if conta is None:
                cx.execute("COMMIT")
                raise Recusa(NAO_CONFERE)
            cx.execute(
                "INSERT OR REPLACE INTO envios (entidade, cpf_hash, email, "
                "linha, aguardando, arquivos, quando) VALUES (?,?,?,?,?,?,?)",
                (entidade, chave, conta[0], linha,
                 json.dumps(list(aguardando)),
                 json.dumps(sorted(arquivos)), self._iso()))
            cx.execute("COMMIT")

    def envio_a_espera(self, entidade: str, cpf: str) -> Envio | None:
        return self.envio_pelo_marcador(entidade, self._cpf(cpf))

    def envio_pelo_marcador(self, entidade: str,
                            cpf_hash: str) -> Envio | None:
        with self._conectar() as cx:
            linha = cx.execute(
                "SELECT email, linha, aguardando, quando, arquivos FROM "
                "envios WHERE entidade = ? AND cpf_hash = ?",
                (entidade, cpf_hash)).fetchone()
        if linha is None:
            return None
        return Envio(linha[0], linha[1], json.loads(linha[2]), linha[3],
                     json.loads(linha[4]))

    def soltar_envio(self, entidade: str, cpf: str) -> bool:
        with self._conectar() as cx:
            n = cx.execute("DELETE FROM envios WHERE entidade = ? AND "
                           "cpf_hash = ?", (entidade, self._cpf(cpf))).rowcount
            cx.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return bool(n)

    def estado_pelo_marcador(self, entidade: str,
                             cpf_hash: str) -> tuple[str, bool] | None:
        """`(série, verificada)` da conta deste marcador de CPF; `None` se
        não há conta. É a pergunta da SESSÃO, feita a cada pedido: a sessão
        só vale se a série for a mesma com que ela nasceu."""
        with self._conectar() as cx:
            linha = cx.execute(
                "SELECT serie, verificada FROM contas WHERE entidade = ? AND "
                "cpf_hash = ?", (entidade, cpf_hash)).fetchone()
        return None if linha is None else (linha[0], bool(linha[1]))

    def verificar(self, entidade: str, cpf: str, *, como: str,
                  se_o_email_for: str | None = None) -> bool:
        """Marca a conta como verificada.

        `se_o_email_for` amarra a prova à conta que a deu: a verificação
        pelo e-mail do sindicato só vale para a conta que TEM aquele e-mail
        — conferido no mesmo comando que grava, para uma conta trocada no
        meio do caminho não sair verificada no lugar da certa.
        """
        if como not in PROVAS:
            raise ValueError(f"prova desconhecida: {como!r}")
        sql = ("UPDATE contas SET verificada = 1, como_verificou = ? "
               "WHERE entidade = ? AND cpf_hash = ?")
        parametros: tuple = (como, entidade, self._cpf(cpf))
        if se_o_email_for is not None:
            sql += " AND email = ?"
            parametros += (se_o_email_for.strip().lower(),)
        with self._conectar() as cx:
            feito = cx.execute(sql, parametros).rowcount
        if not feito and se_o_email_for is None:
            raise Recusa("Não há conta para verificar.")
        return bool(feito)

    # ------------------------------------------------------ esqueci a senha

    def pedir_troca_de_senha(self, entidade: str, cpf: str, *,
                             origem: str) -> tuple[str, str] | None:
        """`(e-mail da conta, código)`, ou `None` se não há conta — ou se
        este CPF já pediu vezes demais nesta hora. Quem chama responde IGUAL
        em todos os casos: só o dono do e-mail fica sabendo."""
        chave = self._cpf(cpf)
        codigo = self._codigo()
        por_cpf = f"{entidade}|{chave}"
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            try:
                self._contar_origem(cx, origem)
            except Excesso:
                cx.execute("ROLLBACK")
                raise
            linha = cx.execute("SELECT email FROM contas WHERE entidade = ? "
                               "AND cpf_hash = ?", (entidade, chave)).fetchone()
            daqui = f"{por_cpf}|{self._origem(origem)}"
            if linha and (
                    self._quantos(cx, "troca", daqui, 60)
                    >= TROCAS_POR_CPF_HORA
                    or self._quantos(cx, "troca", por_cpf, 60)
                    >= TROCAS_POR_CPF_HORA_DE_TODOS):
                linha = None           # em silêncio: não é máquina de e-mail
            if linha:
                self._contar(cx, "troca", por_cpf)
                self._contar(cx, "troca", daqui)
                self._pedido_novo(cx, entidade, chave, "trocar")
                cx.execute(
                    "INSERT OR REPLACE INTO pedidos VALUES (?,?,?,?,?,?,?,0)",
                    (entidade, chave, "trocar", linha[0], "",
                     marcar_com(self._segredo, "codigo|" + codigo),
                     self._iso(MINUTOS_DO_CODIGO)))
            cx.execute("COMMIT")
        return (linha[0], codigo) if linha else None

    def trocar_senha(self, entidade: str, cpf: str, codigo: str,
                     nova: str, *, origem: str = "") -> None:
        chave = self._cpf(cpf)
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            try:
                # 1. O CÓDIGO, sem gastar. Antes de qualquer outra coisa: a
                #    regra "a senha não pode ser o seu e-mail", conferida
                #    antes, respondia diferente a quem chutasse o e-mail
                #    certo — sem código nenhum.
                pedido = self._conferir_codigo(
                    cx, entidade, chave, "trocar", codigo, gastar=False,
                    origem=origem)
            except Recusa:
                cx.execute("COMMIT")
                raise
            conta = cx.execute("SELECT email FROM contas WHERE entidade = ? "
                               "AND cpf_hash = ?", (entidade, chave)).fetchone()
            # 2. O PEDIDO É DAQUELA CONTA? O e-mail para onde o código foi
            #    tem de ser o da conta de agora.
            if conta is None or conta[0] != pedido[0]:
                cx.execute("DELETE FROM pedidos WHERE entidade = ? AND "
                           "cpf_hash = ? AND para = 'trocar'", (entidade, chave))
                cx.execute("COMMIT")
                raise Recusa(CODIGO_NAO_VALE)
            cx.execute("COMMIT")
        # 3. A SENHA. Recusada por fraca, o código NÃO foi gasto.
        conferir_senha(nova, cpf=cpf, email=conta[0])
        embaralhada = _embaralhar(nova)
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            try:
                self._conferir_codigo(cx, entidade, chave, "trocar", codigo,
                                      gastar=True, origem=origem)
            except Recusa:
                cx.execute("COMMIT")
                raise
            # SENHA NOVA, SÉRIE NOVA: quem estava dentro com a antiga sai.
            feito = cx.execute(
                "UPDATE contas SET senha = ?, serie = ? WHERE entidade = ? "
                "AND cpf_hash = ? AND email = ?",
                (embaralhada, secrets.token_hex(12), entidade, chave,
                 conta[0])).rowcount
            # E destranca: é o caminho de quem se trancou por esquecer.
            cx.execute("DELETE FROM contagens WHERE tipo = 'senha' AND "
                       "chave LIKE ?", (f"{entidade}|{chave}|%",))
            cx.execute("COMMIT")
        if not feito:
            raise Recusa(CODIGO_NAO_VALE)

    # --------------------------------------------------------------- sair

    def esquecer(self, entidade: str, cpf: str) -> int:
        """Apaga a conta e os pedidos desta pessoa neste sindicato."""
        with self._conectar() as cx:
            return _apagar_do_marcador(cx, entidade, self._cpf(cpf))
