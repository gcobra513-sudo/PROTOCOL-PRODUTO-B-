"""
O portão: emitir um código, conferir o código, abrir uma sessão.

O QUE ESTE BANCO GUARDA, E O QUE NÃO GUARDA

Nada aqui é reversível para a pessoa. O CPF entra como HMAC, o código entra
como HMAC, o token de sessão entra como HMAC — todos com `PROTOCOL_SEGREDO`.
Quem levar este arquivo não sai com uma lista de CPFs nem com um código
utilizável.

Isso NÃO é para esconder o CPF do servidor: a entrega guarda o CPF em claro,
porque ela é o cadastro e tem que ser legível por quem confere. É para que a
tabela de autenticação, que é a que um atacante quer, não seja também um
despejo de dados pessoais.

AS TRÊS CONTAGENS, e o que cada uma impede

1. **tentativas por código** (5): impede adivinhar seis dígitos por força
   bruta. Na 5ª errada o código morre — não "espera um pouco", morre. Pedir
   outro é barato para quem é dono do e-mail e caro para quem não é;
2. **emissões por CPF por hora** (3): impede usar o portal como máquina de
   mandar e-mail para a caixa de outra pessoa. Esgotada a cota, a recusa
   vale **só enquanto existe um código vivo** para aquele CPF — porque a
   rota é anônima e o teto é contado pelo CPF da VÍTIMA: três pedidos de um
   terceiro trancavam uma pessoa nomeada fora da única porta do produto.
   Com código vivo, recusar é honesto (ela o tem na caixa); sem código
   vivo, recusar não protege ninguém;
3. **emissões por origem por hora** (20): impede varrer CPFs para descobrir
   quem é filiado. Sem ela, a resposta "não está no rol" entrega o rol inteiro
   a quem tiver paciência.

E, pelo mesmo motivo da 3: a resposta de emissão é **a mesma** para quem está
no rol e para quem não está. Quem não está simplesmente não recebe e-mail.
Dizer "este CPF não é filiado" seria responder a pergunta que o atacante veio
fazer.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import pathlib
import secrets
import sqlite3
from dataclasses import dataclass

from .config import (
    EMISSOES_POR_CPF_HORA,
    EMISSOES_POR_ORIGEM_HORA,
    MINUTOS_DO_CODIGO,
    TENTATIVAS_DO_CODIGO,
)
from .validacao import so_digitos

ARQUIVO = "acesso.sqlite3"
#: Códigos ERRADOS por CPF por hora, somando todos os códigos emitidos — DE
#: UM MESMO ENDEREÇO. Somar os de todos fazia da tranca uma arma: quem
#: soubesse o CPF de um gestor errava quinze vezes e ele ficava uma hora de
#: fora, com o código certo na mão (auditoria de 01/12/2026).
ERRADAS_POR_CPF_HORA = 15
#: E o teto de TODOS os endereços juntos, para quem troca de endereço a cada
#: chute. É o que sobra de tranca alheia: custa quatro endereços, não um.
#: Sem ele, mil endereços com quinze chutes cada varrem 1,5% dos códigos por
#: hora. Sessenta é 0,006%. Botão, não medição.
ERRADAS_POR_CPF_HORA_DE_TODOS = 60
#: Erradas que UM código aguenta somando todos os endereços (cada endereço
#: tem as suas `TENTATIVAS_DO_CODIGO`). Vinte chutes num milhão.
TENTATIVAS_DO_CODIGO_DE_TODOS = 20
HORAS_DA_SESSAO = 4
#: Por quantos dias SEM USO o aparelho em que o filiado marcou "continuar
#: conectado" ainda entra sozinho. Cada visita renova. Botão, não medição:
#: um mês cobre quem entra uma vez para ver o andamento e volta no seguinte.
DIAS_DA_LEMBRANCA = 30
#: E o prazo TOTAL, contado da entrada com a senha. Sem ele, quem levasse a
#: lembrança de alguém e a usasse antes do dono a renovaria para sempre.
#: Passado isto, o aparelho pede a senha de novo.
DIAS_NO_MAXIMO_DA_LEMBRANCA = 90

ESQUEMA = """
CREATE TABLE IF NOT EXISTS codigos (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  entidade      TEXT NOT NULL,
  cpf_hash      TEXT NOT NULL,
  codigo_hash   TEXT NOT NULL,
  criado_em     TEXT NOT NULL,
  expira_em     TEXT NOT NULL,
  tentativas    INTEGER NOT NULL DEFAULT 0,
  usado_em      TEXT
);
CREATE INDEX IF NOT EXISTS ix_codigos_busca
  ON codigos (entidade, cpf_hash, expira_em);

CREATE TABLE IF NOT EXISTS sessoes (
  token_hash    TEXT PRIMARY KEY,
  entidade      TEXT NOT NULL,
  cpf_hash      TEXT NOT NULL,
  criado_em     TEXT NOT NULL,
  expira_em     TEXT NOT NULL,
  usado_em      TEXT
);

-- "CONTINUAR CONECTADO" (30/11/2026). NÃO É SESSÃO: é o direito de abrir
-- UMA sessão nova, e cada uso troca a lembrança por outra. Guarda o
-- marcador da lembrança, nunca ela; é da CONTA com aquela série (aquela
-- senha), e só existe para conta de filiado.
CREATE TABLE IF NOT EXISTS lembrancas (
  token_hash    TEXT PRIMARY KEY,
  entidade      TEXT NOT NULL,
  cpf_hash      TEXT NOT NULL,
  conta_serie   TEXT NOT NULL,
  criado_em     TEXT NOT NULL,
  expira_em     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS emissoes (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  origem_hash   TEXT NOT NULL,
  criado_em     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_emissoes_origem
  ON emissoes (origem_hash, criado_em);

-- CÓDIGOS ERRADOS, por CPF. Cinco erradas matam UM código; sem esta conta
-- bastava pedir outro, e o teto por origem não segura quem troca de
-- endereço a cada pedido (auditoria de 29/11/2026).
CREATE TABLE IF NOT EXISTS erradas (
  entidade      TEXT NOT NULL,
  cpf_hash      TEXT NOT NULL,
  criado_em     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_erradas ON erradas (entidade, cpf_hash, criado_em);

CREATE TABLE IF NOT EXISTS conferencias (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  origem_hash   TEXT NOT NULL,
  criado_em     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_conferencias_origem
  ON conferencias (origem_hash, criado_em);
"""


class ExcessoDeTentativas(PermissionError):
    """Barrado por contagem. A mensagem diz qual, sem dizer se o CPF existe."""


class CodigoInvalido(PermissionError):
    """Não existe, expirou, já foi usado ou errou. De propósito indistinguível."""


class SessaoInvalida(PermissionError):
    """Token ausente, expirado ou já gasto."""


@dataclass(frozen=True)
class Sessao:
    entidade: str
    cpf_hash: str
    #: Esta sessão nasceu de uma CONTA (CPF + senha), e não do código que
    #: vai para o e-mail que o sindicato cadastrou. A diferença importa: a
    #: conta pode não ser verificada, e sessão de conta nunca é de gestor
    #: nem de escritório.
    por_conta: bool = False
    #: A série da conta com que a sessão nasceu. A sessão é da CONTA, não do
    #: CPF: conta trocada ou senha trocada, a série muda e esta deixa de
    #: casar. Vazia nas sessões do código.
    conta_serie: str = ""
    #: O marcador do E-MAIL para onde foi o código que abriu a sessão. É o
    #: que a sessão PROVA: o controle daquela caixa, e de nenhuma outra. Sem
    #: isto, "esta pessoa é do escritório X" era lido num arquivo, e o
    #: código podia ter ido para outro endereço.
    destino_hash: str = ""


def _agora() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _iso(momento: dt.datetime) -> str:
    return momento.isoformat(timespec="seconds")


class SegredoTrocado(RuntimeError):
    """O segredo deste servidor não é o mesmo com que os dados nasceram."""


#: Onde fica a impressão do segredo (não o segredo).
MARCA_DO_SEGREDO = "segredo.marca"


def fixar_segredo(raiz, segredo: str) -> None:
    """Grava a impressão do segredo na primeira subida; nas seguintes,
    RECUSA se ela mudou.

    TODO MARCADOR DE CPF SAI DO SEGREDO: o de quem pediu para ser apagado
    (é ele que impede a pessoa de voltar na próxima planilha), o da conta
    com senha, o da sessão. Com outro segredo nenhum casa mais — e nada
    avisava. Trocar o segredo é possível, mas é uma migração, não uma
    variável de ambiente editada.
    """
    import pathlib

    caminho = pathlib.Path(raiz) / MARCA_DO_SEGREDO
    marca = marcar_com(segredo, "impressão do segredo do portão")
    try:
        gravada = caminho.read_text("utf-8").strip()
    except FileNotFoundError:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(marca + "\n", "utf-8")
        os.chmod(caminho, 0o600)
        return
    if not hmac.compare_digest(gravada, marca):
        raise SegredoTrocado(
            "PROTOCOL_SEGREDO não é o mesmo com que estes dados foram "
            "gravados. Com outro segredo, quem pediu para ser apagado deixa "
            "de ser reconhecido e pode voltar na próxima planilha, e ninguém "
            "entra na própria conta. Restaure o segredo anterior. (Se a "
            f"troca é intencional, é uma migração: não apague {caminho.name} "
            "sem refazer os marcadores.)")


def marcar_com(segredo, valor: str) -> str:
    """HMAC do valor com o segredo. Aceita `str` ou `bytes` no segredo."""
    if isinstance(segredo, str):
        segredo = segredo.encode("utf-8")
    return hmac.new(
        segredo, (valor or "").encode("utf-8"), hashlib.sha256
    ).hexdigest()


def marcador_de_cpf(segredo, cpf: str) -> str:
    """O marcador de um CPF, sem abrir nem CRIAR banco de acesso.

    POR QUE ISTO É FUNÇÃO DE MÓDULO: `Portao.__init__` faz `mkdir` e roda o
    esquema SQLite. Quem só precisa reconhecer um tombstone — a ingestão da
    planilha, por exemplo — pagava um diretório e um banco por um HMAC, no
    disco do sindicato. E pior: o hábito de construir um portão descartável
    para "ter o marcador" levou a ferramenta de apagamento a REVOGAR SESSÃO
    NO BANCO ERRADO, deixando a sessão da pessoa viva enquanto imprimia que
    nada sobrou. O marcador depende só do segredo; o resto do portão, não.
    """
    return marcar_com(segredo, so_digitos(cpf))


class Portao:
    def __init__(
        self,
        raiz: pathlib.Path,
        segredo: str,
        emissoes_por_cpf_hora: int = EMISSOES_POR_CPF_HORA,
        emissoes_por_origem_hora: int = EMISSOES_POR_ORIGEM_HORA,
    ) -> None:
        self.raiz = raiz
        self._segredo = segredo.encode("utf-8")
        self._por_cpf = emissoes_por_cpf_hora
        self._por_origem = emissoes_por_origem_hora
        raiz.mkdir(parents=True, exist_ok=True)
        self._caminho = raiz / ARQUIVO
        with self._conectar() as cx:
            cx.executescript(ESQUEMA)
            # A coluna nasceu depois (29/11/2026). `CREATE TABLE IF NOT
            # EXISTS` não mexe em tabela que já existe, e um arquivo antigo
            # ficaria sem ela — toda sessão viraria erro.
            for tabela, coluna, tipo in (
                    ("sessoes", "por_conta", "INTEGER NOT NULL DEFAULT 0"),
                    ("sessoes", "conta_serie", "TEXT NOT NULL DEFAULT ''"),
                    ("sessoes", "destino_hash", "TEXT NOT NULL DEFAULT ''"),
                    ("codigos", "destino_hash", "TEXT NOT NULL DEFAULT ''"),
                    ("codigos", "link_hash", "TEXT NOT NULL DEFAULT ''"),
                    ("erradas", "origem_hash", "TEXT NOT NULL DEFAULT ''"),
                    ("erradas", "codigo_id", "INTEGER NOT NULL DEFAULT 0")):
                tem = {l[1] for l in cx.execute(f"PRAGMA table_info({tabela})")}
                if coluna not in tem:
                    cx.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {tipo}")

    def _conectar(self) -> sqlite3.Connection:
        cx = sqlite3.connect(self._caminho, timeout=10, isolation_level=None)
        # WAL para dois processos do uvicorn não se trancarem na leitura.
        cx.execute("PRAGMA journal_mode=WAL")
        cx.execute("PRAGMA synchronous=FULL")
        return cx

    def marcar(self, valor: str) -> str:
        """HMAC com o segredo. Sem o segredo não se recalcula o marcador."""
        return marcar_com(self._segredo, valor)

    def marcar_cpf(self, cpf: str) -> str:
        """O marcador de um CPF, SEMPRE pelos 11 dígitos.

        Delega a `marcador_de_cpf` para haver UM cálculo só. Dois jeitos de
        calcular o mesmo HMAC é um jeito a mais de errar, e marcador
        diferente faz o tombstone não casar com o CPF que chega.

        Existe porque não existir custou um defeito: a emissão marcava
        "52601815906" e a conferência marcava "526.018.159-06". Mesmo CPF,
        marcador diferente, e o portão recusava a pessoa certa — ou seja,
        recusaria todo mundo que digitasse com ponto, que é como as pessoas
        digitam. Marcar CPF por este método é a única forma permitida.
        """
        return marcador_de_cpf(self._segredo, cpf)

    # ---------------------------------------------------------------- emitir

    def _contar(self, cx, sql: str, parametros: tuple) -> int:
        return int(cx.execute(sql, parametros).fetchone()[0])

    def emitir(
        self, entidade: str, cpf: str, origem: str
    ) -> str:
        """Gera e devolve o código. Quem chama decide a quem entregar.

        Devolver o código aqui é de propósito: este módulo não sabe e não quer
        saber o e-mail da pessoa. Quem sabe é o rol, e quem entrega é o
        remetente. Juntar as três coisas num método só seria o jeito mais
        rápido de, num refatoramento futuro, mandar o código para o e-mail que
        o navegador pediu.
        """
        agora = _agora()
        limite = _iso(agora - dt.timedelta(hours=1))
        cpf_hash = self.marcar_cpf(cpf)
        origem_hash = self.marcar(origem)

        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            self._podar(cx, agora)
            por_origem = self._contar(
                cx,
                "SELECT COUNT(*) FROM emissoes "
                "WHERE origem_hash = ? AND criado_em >= ?",
                (origem_hash, limite),
            )
            if por_origem >= self._por_origem:
                raise ExcessoDeTentativas(
                    "muitos pedidos de código desta conexão na última hora"
                )
            por_cpf = self._contar(
                cx,
                "SELECT COUNT(*) FROM codigos "
                "WHERE entidade = ? AND cpf_hash = ? AND criado_em >= ?",
                (entidade, cpf_hash, limite),
            )
            if por_cpf >= self._por_cpf:
                # RECUSA SÓ ENQUANTO EXISTE CÓDIGO VIVO.
                #
                # Este teto é contado por `cpf_hash`, e a rota que o aciona
                # é anônima: quem pede não prova relação nenhuma com aquele
                # CPF. Então um terceiro gastava a cota de um filiado
                # nomeado com três pedidos — e o bloqueio era completo, não
                # uma corrida, porque as janelas não se encaixavam: o
                # código vale 15 minutos e a contagem olha 60. Do minuto 15
                # ao 60 a pessoa não tinha código válido E não conseguia
                # emitir outro. Este portão é a única porta do produto.
                #
                # Recusar com um código vivo na caixa dela é honesto: ela
                # TEM o que precisa, e o teto segue protegendo a caixa de
                # ser usada como máquina de mandar e-mail — que é o que o
                # cabeçalho deste módulo diz que ele protege. Recusar SEM
                # código vivo não protege ninguém: só tranca o dono.
                vivos = self._contar(
                    cx,
                    "SELECT COUNT(*) FROM codigos WHERE entidade = ? "
                    "AND cpf_hash = ? AND usado_em IS NULL AND expira_em >= ?",
                    (entidade, cpf_hash, _iso(agora)),
                )
                # QUEM GASTOU AS SUAS TENTATIVAS NO CÓDIGO VIVO PEDE OUTRO.
                # O código não morre mais na quinta errada de um endereço
                # (morreria para o dono também), então sem esta passagem
                # quem errou de verdade esperaria o código vencer.
                gastou = self._contar(
                    cx,
                    "SELECT COUNT(*) FROM erradas e JOIN codigos c "
                    "ON c.id = e.codigo_id WHERE c.entidade = ? AND "
                    "c.cpf_hash = ? AND c.usado_em IS NULL AND "
                    "c.expira_em >= ? AND e.origem_hash = ?",
                    (entidade, cpf_hash, _iso(agora), origem_hash),
                ) >= TENTATIVAS_DO_CODIGO
                if vivos and not gastou:
                    raise ExcessoDeTentativas(
                        "já enviamos um código para o e-mail que o cadastro "
                        "tem, e ele ainda vale; confira a sua caixa de "
                        "entrada e o spam"
                    )

            # Seis dígitos, sorteados com secrets. `randint` do módulo random
            # é previsível e aqui o número é credencial.
            codigo = f"{secrets.randbelow(1_000_000):06d}"
            # Os códigos anteriores do mesmo CPF morrem: dois códigos válidos
            # ao mesmo tempo dobram a chance de acerto de quem adivinha.
            cx.execute(
                "UPDATE codigos SET usado_em = ? "
                "WHERE entidade = ? AND cpf_hash = ? AND usado_em IS NULL",
                (_iso(agora), entidade, cpf_hash),
            )
            cx.execute(
                "INSERT INTO codigos "
                "(entidade, cpf_hash, codigo_hash, criado_em, expira_em) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    entidade,
                    cpf_hash,
                    self.marcar(codigo),
                    _iso(agora),
                    _iso(agora + dt.timedelta(minutes=MINUTOS_DO_CODIGO)),
                ),
            )
            cx.execute(
                "INSERT INTO emissoes (origem_hash, criado_em) VALUES (?, ?)",
                (origem_hash, _iso(agora)),
            )
            cx.execute("COMMIT")
        return codigo

    # --------------------------------------------------------------- conferir

    def _podar(self, cx, agora: dt.datetime) -> None:
        """Apaga o que já não conta para nada.

        Estas tabelas só cresciam, e quem as alimenta é rota ANÔNIMA: cada
        pedido de código de qualquer CPF válido deixava uma linha para
        sempre. As contagens olham uma hora; código e sessão vencidos há
        mais de um dia não servem nem para diagnóstico. A poda roda dentro
        da transação de quem emite — não há tarefa de fundo para esquecer.
        """
        hora = _iso(agora - dt.timedelta(hours=1))
        dia = _iso(agora - dt.timedelta(days=1))
        cx.execute("DELETE FROM emissoes WHERE criado_em < ?", (hora,))
        cx.execute("DELETE FROM conferencias WHERE criado_em < ?", (hora,))
        cx.execute("DELETE FROM erradas WHERE criado_em < ?", (hora,))
        cx.execute("DELETE FROM codigos WHERE expira_em < ?", (dia,))
        cx.execute("DELETE FROM sessoes WHERE expira_em < ?", (dia,))
        cx.execute("DELETE FROM lembrancas WHERE expira_em < ?",
                   (_iso(agora),))

    def conferir(self, entidade: str, cpf: str, codigo: str,
                 origem: str | None = None) -> str:
        """Confere o código e devolve o token da sessão.

        COM `origem`, CONTA A TENTATIVA. Esta rota só tinha o contador de 5
        do próprio código — e quem tenta códigos em série troca de CPF, não
        insiste no mesmo. O teto é 5 por código que aquela origem pode
        pedir na hora: mais tentativas que isso não é gente errando o
        código. Sem `origem` (ferramenta, teste de unidade), não conta.
        """
        agora = _agora()
        cpf_hash = self.marcar_cpf(cpf)
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            if origem is not None:
                origem_hash = self.marcar(origem)
                feitas = self._contar(
                    cx,
                    "SELECT COUNT(*) FROM conferencias "
                    "WHERE origem_hash = ? AND criado_em >= ?",
                    (origem_hash, _iso(agora - dt.timedelta(hours=1))),
                )
                if feitas >= self._por_origem * TENTATIVAS_DO_CODIGO:
                    cx.execute("COMMIT")
                    raise ExcessoDeTentativas(
                        "muitas tentativas de código desta conexão na "
                        "última hora"
                    )
                cx.execute(
                    "INSERT INTO conferencias (origem_hash, criado_em) "
                    "VALUES (?, ?)", (origem_hash, _iso(agora)))
            # AS ERRADAS SOMAM POR CPF, entre códigos. Queimar um código não
            # zera a conta de quem está chutando. Mas a conta é DE QUEM
            # ERROU: quinze de um endereço param aquele endereço — nem com
            # o código certo — e só o teto de todos para todo mundo.
            de_quem = self.marcar(origem) if origem is not None else ""
            hora = _iso(agora - dt.timedelta(hours=1))
            daqui = self._contar(
                cx,
                "SELECT COUNT(*) FROM erradas WHERE entidade = ? AND "
                "cpf_hash = ? AND origem_hash = ? AND criado_em >= ?",
                (entidade, cpf_hash, de_quem, hora),
            )
            de_todos = self._contar(
                cx,
                "SELECT COUNT(*) FROM erradas WHERE entidade = ? AND "
                "cpf_hash = ? AND criado_em >= ?",
                (entidade, cpf_hash, hora),
            )
            if (daqui >= ERRADAS_POR_CPF_HORA
                    or de_todos >= ERRADAS_POR_CPF_HORA_DE_TODOS):
                cx.execute("COMMIT")
                raise ExcessoDeTentativas(
                    "código errado vezes demais para este CPF; tente de "
                    "novo mais tarde"
                )
            linha = cx.execute(
                "SELECT id, codigo_hash, tentativas, destino_hash FROM codigos "
                "WHERE entidade = ? AND cpf_hash = ? AND usado_em IS NULL "
                "AND expira_em >= ? ORDER BY id DESC LIMIT 1",
                (entidade, cpf_hash, _iso(agora)),
            ).fetchone()
            if linha is None:
                cx.execute("COMMIT")
                raise CodigoInvalido("código inválido ou expirado")

            ident, esperado, tentativas, destino_hash = linha
            # CINCO POR ENDEREÇO, neste código. Decidido ANTES de comparar:
            # quem gastou as suas não ganha a sexta nem acertando. O código
            # continua vivo para os outros — a quinta errada de um terceiro
            # não pode matar o código que o dono acabou de receber.
            neste = self._contar(
                cx,
                "SELECT COUNT(*) FROM erradas WHERE codigo_id = ? AND "
                "origem_hash = ?", (ident, de_quem))
            if neste >= TENTATIVAS_DO_CODIGO:
                cx.execute("COMMIT")
                raise ExcessoDeTentativas(
                    "código errado vezes demais; peça um novo")
            if not hmac.compare_digest(esperado, self.marcar(codigo)):
                cx.execute(
                    "INSERT INTO erradas (entidade, cpf_hash, criado_em, "
                    "origem_hash, codigo_id) VALUES (?, ?, ?, ?, ?)",
                    (entidade, cpf_hash, _iso(agora), de_quem, ident))
                morreu = tentativas + 1 >= TENTATIVAS_DO_CODIGO_DE_TODOS
                cx.execute(
                    "UPDATE codigos SET tentativas = ?, usado_em = ? "
                    "WHERE id = ?",
                    (tentativas + 1, _iso(agora) if morreu else None, ident))
                cx.execute("COMMIT")
                if morreu or neste + 1 >= TENTATIVAS_DO_CODIGO:
                    raise ExcessoDeTentativas(
                        "código errado vezes demais; peça um novo")
                raise CodigoInvalido("código inválido ou expirado")

            token = secrets.token_urlsafe(32)
            cx.execute(
                "UPDATE codigos SET usado_em = ? WHERE id = ?",
                (_iso(agora), ident),
            )
            cx.execute(
                "INSERT INTO sessoes "
                "(token_hash, entidade, cpf_hash, criado_em, expira_em, "
                "destino_hash) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    self.marcar(token),
                    entidade,
                    cpf_hash,
                    _iso(agora),
                    _iso(agora + dt.timedelta(hours=HORAS_DA_SESSAO)),
                    destino_hash or "",
                ),
            )
            cx.execute("COMMIT")
        return token

    # ---------------------------------------------------------------- sessão

    def abrir_sessao(self, token: str, *, para_enviar: bool = False) -> Sessao:
        """A sessão deste token, ou `SessaoInvalida`.

        `para_enviar` é a pergunta do cadastro: esta sessão ainda pode
        ENVIAR? Uma sessão que já enviou continua valendo para LER até
        expirar. Antes ela morria inteira, e quem acabava de se cadastrar
        precisava de outro código para ver as próprias ações — medido em
        12/11/2026: quatro áreas, quatro códigos, contra um limite de três
        por hora.
        """
        agora = _iso(_agora())
        ainda_nao_enviou = " AND usado_em IS NULL" if para_enviar else ""
        with self._conectar() as cx:
            linha = cx.execute(
                "SELECT entidade, cpf_hash, por_conta, conta_serie, "
                "destino_hash FROM sessoes "
                "WHERE token_hash = ? AND expira_em >= ?" + ainda_nao_enviou,
                (self.marcar(token or ""), agora),
            ).fetchone()
        if linha is None:
            raise SessaoInvalida("sessão inválida ou expirada")
        return Sessao(entidade=linha[0], cpf_hash=linha[1],
                      por_conta=bool(linha[2]), conta_serie=linha[3] or "",
                      destino_hash=linha[4] or "")

    def marcar_destino(self, email: str) -> str:
        """O marcador de um e-mail de destino. Um jeito só de calcular."""
        return self.marcar("destino|" + (email or "").strip().casefold())

    # ------------------------------------------------------- o link de entrada
    #
    # O CÓDIGO TEM SEIS DÍGITOS, e por isso precisa de teto de erradas — e o
    # teto é o que deixa um estranho trancar alguém de fora (auditoria de
    # 01/12/2026: de um endereço, depois de quatro). O LINK leva um segredo
    # de 256 bits: não se adivinha, então NÃO TEM TETO POR CPF e ninguém o
    # tranca. Quem chuta só gasta a cota do próprio endereço. Decidido em
    # 02/12/2026.
    #
    # É O MESMO PEDIDO, com duas chaves: o segredo fica na linha do código,
    # vale o mesmo tempo, e usar um mata o outro. Só o hash é guardado.

    def criar_link(self, entidade: str, cpf: str, codigo: str) -> str:
        """O segredo do link para ESTE código, que acabou de ser emitido.
        Quem chama é a rota que manda o e-mail. "" se o código já não vale."""
        segredo = secrets.token_urlsafe(32)
        with self._conectar() as cx:
            feito = cx.execute(
                "UPDATE codigos SET link_hash = ? WHERE entidade = ? AND "
                "cpf_hash = ? AND codigo_hash = ? AND usado_em IS NULL",
                (self.marcar("link|" + segredo), entidade,
                 self.marcar_cpf(cpf), self.marcar(codigo))).rowcount
        return segredo if feito else ""

    def entrar_por_link(self, entidade: str, segredo: str,
                        origem: str | None = None) -> str:
        """Abre a sessão de quem trouxe o segredo do link. Uma vez só.

        A resposta para segredo errado, vencido, usado ou de outro sindicato
        é a MESMA. Conta a tentativa por origem, como `conferir` — e nada
        por CPF: não há CPF neste pedido, e é esse o ponto.
        """
        agora = _agora()
        nao_vale = CodigoInvalido("este link não vale mais; peça outro código")
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            if origem is not None:
                origem_hash = self.marcar(origem)
                feitas = self._contar(
                    cx,
                    "SELECT COUNT(*) FROM conferencias "
                    "WHERE origem_hash = ? AND criado_em >= ?",
                    (origem_hash, _iso(agora - dt.timedelta(hours=1))),
                )
                if feitas >= self._por_origem * TENTATIVAS_DO_CODIGO:
                    cx.execute("COMMIT")
                    raise ExcessoDeTentativas(
                        "muitas tentativas desta conexão na última hora")
                cx.execute(
                    "INSERT INTO conferencias (origem_hash, criado_em) "
                    "VALUES (?, ?)", (origem_hash, _iso(agora)))
            # Curto demais não é segredo nosso: nem consulta.
            linha = None
            if isinstance(segredo, str) and 40 <= len(segredo) <= 64:
                linha = cx.execute(
                    "SELECT id, cpf_hash, destino_hash FROM codigos WHERE "
                    "link_hash = ? AND entidade = ? AND usado_em IS NULL "
                    "AND expira_em >= ? ORDER BY id DESC LIMIT 1",
                    (self.marcar("link|" + segredo), entidade, _iso(agora)),
                ).fetchone()
            if linha is None:
                cx.execute("COMMIT")
                raise nao_vale
            ident, cpf_hash, destino_hash = linha
            token = secrets.token_urlsafe(32)
            cx.execute("UPDATE codigos SET usado_em = ? WHERE id = ?",
                       (_iso(agora), ident))
            cx.execute(
                "INSERT INTO sessoes "
                "(token_hash, entidade, cpf_hash, criado_em, expira_em, "
                "destino_hash) VALUES (?, ?, ?, ?, ?, ?)",
                (self.marcar(token), entidade, cpf_hash, _iso(agora),
                 _iso(agora + dt.timedelta(hours=HORAS_DA_SESSAO)),
                 destino_hash or ""))
            cx.execute("COMMIT")
        return token

    def anotar_destino(self, entidade: str, cpf: str, codigo: str,
                       destino: str) -> None:
        """Anota PARA ONDE este código foi. Quem chama é a rota que o envia;
        a sessão aberta com ele herda a anotação."""
        with self._conectar() as cx:
            cx.execute(
                "UPDATE codigos SET destino_hash = ? WHERE entidade = ? AND "
                "cpf_hash = ? AND codigo_hash = ? AND usado_em IS NULL",
                (self.marcar_destino(destino), entidade,
                 self.marcar_cpf(cpf), self.marcar(codigo)))

    def abrir_para(self, entidade: str, cpf: str, serie: str = "") -> str:
        """Abre uma sessão para quem entrou com a SENHA da própria conta.

        Não confere nada: quem chama já conferiu a senha em `contas.py`. A
        sessão sai marcada `por_conta`, e é essa marca que o resto do
        servidor usa para não tratá-la como a de quem provou o e-mail do
        sindicato.
        """
        agora = _agora()
        token = secrets.token_urlsafe(32)
        with self._conectar() as cx:
            cx.execute(
                "INSERT INTO sessoes (token_hash, entidade, cpf_hash, "
                "criado_em, expira_em, por_conta, conta_serie) "
                "VALUES (?, ?, ?, ?, ?, 1, ?)",
                (self.marcar(token), entidade, self.marcar_cpf(cpf),
                 _iso(agora),
                 _iso(agora + dt.timedelta(hours=HORAS_DA_SESSAO)), serie))
        return token

    # ------------------------------------------------ continuar conectado

    def _nova_lembranca(self, cx, entidade: str, cpf_hash: str,
                        serie: str, nascida_em: str = "") -> str:
        """`nascida_em` é de quando a pessoa entrou COM A SENHA: a troca a
        cada uso carrega essa data, e é dela que o prazo total se conta."""
        agora = _agora()
        nascida = nascida_em or _iso(agora)
        fim = min(_iso(agora + dt.timedelta(days=DIAS_DA_LEMBRANCA)),
                  _iso(dt.datetime.fromisoformat(nascida)
                       + dt.timedelta(days=DIAS_NO_MAXIMO_DA_LEMBRANCA)))
        lembranca = secrets.token_urlsafe(32)
        cx.execute(
            "INSERT INTO lembrancas (token_hash, entidade, cpf_hash, "
            "conta_serie, criado_em, expira_em) VALUES (?, ?, ?, ?, ?, ?)",
            (self.marcar("lembranca|" + lembranca), entidade, cpf_hash,
             serie, nascida, fim))
        return lembranca

    def lembrar(self, entidade: str, cpf: str, serie: str) -> str:
        """Uma lembrança para o aparelho de quem acabou de entrar COM A
        SENHA e marcou "continuar conectado". Quem chama já conferiu a
        senha."""
        with self._conectar() as cx:
            return self._nova_lembranca(cx, entidade, self.marcar_cpf(cpf),
                                        serie)

    def retomar(self, lembranca: str) -> tuple[str, str, Sessao]:
        """(token da sessão nova, lembrança nova, a sessão), ou
        `SessaoInvalida`.

        A LEMBRANÇA VALE UMA VEZ. Usada, é apagada e nasce outra: quem
        copiou a antiga não entra depois do dono. A sessão sai marcada
        `por_conta` com a série da conta — e quem chama ainda confere se a
        conta é a mesma (`app._abrir_sessao`)."""
        marca = self.marcar("lembranca|" + (lembranca or ""))
        agora = _agora()
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            linha = cx.execute(
                "SELECT entidade, cpf_hash, conta_serie, criado_em "
                "FROM lembrancas WHERE token_hash = ? AND expira_em >= ?",
                (marca, _iso(agora))).fetchone()
            cx.execute("DELETE FROM lembrancas WHERE token_hash = ?", (marca,))
            if linha is None:
                cx.execute("COMMIT")
                raise SessaoInvalida("sessão inválida ou expirada")
            entidade, cpf_hash, serie, nascida = linha
            token = secrets.token_urlsafe(32)
            cx.execute(
                "INSERT INTO sessoes (token_hash, entidade, cpf_hash, "
                "criado_em, expira_em, por_conta, conta_serie) "
                "VALUES (?, ?, ?, ?, ?, 1, ?)",
                (self.marcar(token), entidade, cpf_hash, _iso(agora),
                 _iso(agora + dt.timedelta(hours=HORAS_DA_SESSAO)), serie))
            nova = self._nova_lembranca(cx, entidade, cpf_hash, serie,
                                        nascida)
            cx.execute("COMMIT")
        return token, nova, Sessao(entidade=entidade, cpf_hash=cpf_hash,
                                   por_conta=True, conta_serie=serie,
                                   destino_hash="")

    def esquecer_lembranca(self, lembranca: str) -> None:
        """"Sair" neste aparelho: a lembrança dele deixa de valer."""
        with self._conectar() as cx:
            cx.execute("DELETE FROM lembrancas WHERE token_hash = ?",
                       (self.marcar("lembranca|" + (lembranca or "")),))

    def encerrar_sessao(self, token: str) -> None:
        """"Sair". Apaga a sessão no servidor: tirar o token só da tela
        deixaria a credencial valendo por horas para quem a achasse. Token
        que não existe não é erro — e não pode ser, senão a rota vira jeito
        de testar se um token vale."""
        with self._conectar() as cx:
            cx.execute("DELETE FROM sessoes WHERE token_hash = ?",
                       (self.marcar(token or ""),))

    def gastar_sessao(self, token: str) -> None:
        """Um token vale um ENVIO. Reenvio começa de novo pelo código.

        Sem isto, um token vazado permite reenviar o cadastro de alguém quantas
        vezes quiser pelas próximas quatro horas — e cada reenvio substitui os
        documentos da pessoa. O que se gasta é o envio, não a leitura: ver
        `abrir_sessao`.
        """
        with self._conectar() as cx:
            cx.execute(
                "UPDATE sessoes SET usado_em = ? WHERE token_hash = ?",
                (_iso(_agora()), self.marcar(token or "")),
            )

    def confere_com(self, sessao: Sessao, cpf: str) -> bool:
        """O CPF enviado é o mesmo que abriu a sessão?

        O token diz quem a pessoa é. O formulário diz de quem é o cadastro. Se
        os dois não baterem, alguém entrou com o próprio código e está
        cadastrando outra pessoa.
        """
        return hmac.compare_digest(sessao.cpf_hash, self.marcar_cpf(cpf))


    def esquecer(self, entidade: str, cpf: str) -> int:
        """Apaga do portão tudo o que aponta para esta pessoa, e REVOGA a
        sessão aberta dela. Devolve quantas linhas saíram.

        A REVOGAÇÃO É O PONTO, não a limpeza. Um token de sessão vale 4
        horas (`HORAS_DA_SESSAO`), e sem isto ele continuava valendo depois
        do apagamento: quem o tivesse na mão mandava um cadastro novo, e
        `POST /api/cadastro` reprojetava a pessoa inteira. O mecanismo
        escolhido para o apagamento — não entregar código NOVO — era
        contornável por até quatro horas com a credencial já emitida.

        `emissoes` não entra: ela é indexada por origem (a conexão), não por
        pessoa, e não guarda nada que aponte para alguém.
        """
        marca = self.marcar_cpf(cpf)
        saiu = 0
        with self._conectar() as cx:
            cx.execute("BEGIN IMMEDIATE")
            for tabela in ("codigos", "sessoes", "lembrancas"):
                cur = cx.execute(
                    f"DELETE FROM {tabela} "
                    f"WHERE entidade = ? AND cpf_hash = ?",
                    (entidade, marca),
                )
                saiu += cur.rowcount
            cx.execute("COMMIT")
        return saiu


    def marcadores_de(self, entidade: str, cpf: str) -> int:
        """Quantas linhas do portão ainda apontam para esta pessoa.

        Existe para a varredura do apagamento poder MEDIR o portão sem
        importar este módulo nem conhecer o esquema dele.
        """
        marca = self.marcar_cpf(cpf)
        with self._conectar() as cx:
            return sum(
                cx.execute(
                    f"SELECT count(*) FROM {t} "
                    f"WHERE entidade = ? AND cpf_hash = ?",
                    (entidade, marca),
                ).fetchone()[0]
                for t in ("codigos", "sessoes", "lembrancas")
            )
