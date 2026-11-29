#!/usr/bin/env python3
"""
As contas dos filiados — criar com o próprio e-mail, senha, e verificação.

DECISÃO DO DONO DO PRODUTO, em 29/11/2026: o filiado cria a própria conta,
com o e-mail DELE e uma senha, sem esperar o sindicato conferir nada. Antes
o e-mail vinha só da planilha do sindicato e não havia senha; quem não
estava na planilha com e-mail não entrava.

O que segura a porta, agora que o e-mail é de quem digita, são DOIS DEGRAUS:
a conta nasce NÃO VERIFICADA (o resto do sistema decide o que ela enxerga) e
só vira verificada por uma prova — o e-mail bater com o do sindicato, ou o
documento de identidade.

O QUE ESTES TESTES FIXAM:

1. Criar é em dois tempos: pede, recebe o código no e-mail, confirma.
2. A senha nunca é guardada legível, e nem o CPF.
3. Senha fraca é recusada — e a regra é comprimento, não símbolo.
4. Errar a senha várias vezes TRANCA por um tempo; quem não tem conta
   recebe a MESMA recusa de quem errou a senha.
5. Conta não verificada não "sequestra" o CPF: outro cadastro confirmado a
   substitui. Conta VERIFICADA não é substituída por ninguém.
6. Esqueci a senha: código no e-mail da conta, e só nele.
7. Quem pede para sair some daqui também.
"""
from __future__ import annotations

import pathlib
import sqlite3
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from servidor import contas  # noqa: E402

falhas: list[str] = []
TESTES: list = []
SEGREDO = "segredo-de-teste-com-mais-de-trinta-e-dois-caracteres"
ENT, A, B = "sind-a", "00000910066", "00000910147"
BOA = "cavalo-azul-2026"


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)


#: O relógio dos testes: a tranca de senha é por tempo, e teste não espera.
RELOGIO = {"agora": None}


def _agora():
    import datetime as dt
    return RELOGIO["agora"] or dt.datetime.now(dt.UTC)


def teste(f):
    def rodar():
        RELOGIO["agora"] = None
        with tempfile.TemporaryDirectory() as d:
            f(contas.Contas(pathlib.Path(d), SEGREDO, agora=_agora), pathlib.Path(d))
    rodar.__name__ = f.__name__
    TESTES.append(rodar)
    return rodar


def recusa(tipo, acao, msg):
    try:
        acao()
        checa(False, msg)
    except tipo:
        pass


def criar(c, cpf=A, email="ana@exemplo.invalid", senha=BOA, ent=ENT, origem="o1"):
    codigo = c.pedir(ent, cpf, email, senha, origem=origem)
    return c.confirmar(ent, cpf, codigo)


@teste
def criar_e_em_dois_tempos(c, raiz):
    codigo = c.pedir(ENT, "000.009.100-66", " Ana@Exemplo.invalid ", BOA, origem="o1")
    checa(len(codigo) == 6 and codigo.isdigit(), f"código de seis dígitos: {codigo!r}")
    recusa(contas.Recusa, lambda: c.entrar(ENT, A, BOA, origem="o1"),
           "entrou antes de confirmar o e-mail")
    recusa(contas.Recusa, lambda: c.confirmar(ENT, A, "000000" if codigo != "000000" else "111111"),
           "código errado confirmou")
    conta = c.confirmar(ENT, A, codigo)
    checa(conta.email == "ana@exemplo.invalid" and conta.verificada is False,
          f"a conta nasce NÃO verificada, com o e-mail normalizado: {conta}")
    checa(c.entrar(ENT, "000.009.100-66", BOA, origem="o1").email == conta.email,
          "entra com CPF pontuado e a senha")
    recusa(contas.Recusa, lambda: c.confirmar(ENT, A, codigo), "o código serviu duas vezes")
    # A conta é do sindicato em que foi criada, e só dele.
    recusa(contas.Recusa, lambda: c.entrar("sind-b", A, BOA, origem="o1"),
           "a conta de um sindicato abriu outro")


@teste
def nada_legivel_no_arquivo(c, raiz):
    criar(c)
    bruto = b"".join(p.read_bytes() for p in raiz.iterdir() if p.is_file())
    checa(BOA.encode() not in bruto, "a senha está legível no arquivo")
    checa(A.encode() not in bruto, "o CPF está legível no arquivo")
    with sqlite3.connect(raiz / contas.ARQUIVO) as cx:
        senha = cx.execute("select senha from contas").fetchone()[0]
    checa(senha.startswith("scrypt$") and BOA not in senha, f"formato da senha: {senha[:20]}")
    # Duas contas com a MESMA senha não guardam o mesmo valor (sal).
    criar(c, cpf=B, email="bia@exemplo.invalid")
    with sqlite3.connect(raiz / contas.ARQUIVO) as cx:
        duas = [r[0] for r in cx.execute("select senha from contas")]
    checa(len(set(duas)) == 2, "mesma senha, mesmo valor guardado: falta sal")


@teste
def senha_fraca_e_recusada(c, raiz):
    for ruim, porque in [("curta1", "curta"), ("12345678", "comum"),
                         ("senha123", "comum"), ("00000910066", "é o CPF"),
                         ("x" * 200, "longa demais"), ("        ", "só espaço"),
                         ("ana@exemplo.invalid", "é o e-mail")]:
        recusa(contas.SenhaFraca,
               lambda r=ruim: c.pedir(ENT, A, "ana@exemplo.invalid", r, origem="o1"),
               f"aceitou senha {porque}: {ruim[:12]!r}")
    # COMUM E COMPRIDA também não: o comprimento sozinho deixaria passar
    # as que todo mundo tenta primeiro.
    for ruim in ["1234567890", "aaaaaaaaaaaa", "Senha12345"]:
        recusa(contas.SenhaFraca,
               lambda r=ruim: c.pedir(ENT, A, "ana@exemplo.invalid", r, origem="o1"),
               f"aceitou senha comum de {len(ruim)} caracteres: {ruim!r}")
    # Frase comprida e simples, sem símbolo nem maiúscula, SERVE: é o que um
    # idoso consegue lembrar, e comprimento vale mais que enfeite.
    c.pedir(ENT, A, "ana@exemplo.invalid", "meu neto pedro", origem="o1")
    for ruim in ["", "sem-arroba", "a@b", "a b@c.d", "x" * 300 + "@e.f"]:
        recusa(contas.Recusa,
               lambda r=ruim: c.pedir(ENT, B, r, BOA, origem="o1"),
               f"aceitou e-mail {ruim[:20]!r}")
    recusa(contas.Recusa, lambda: c.pedir(ENT, "123", "a@exemplo.invalid", BOA, origem="o1"),
           "aceitou CPF de 3 dígitos")


@teste
def errar_a_senha_tranca_e_a_recusa_nao_conta_nada(c, raiz):
    criar(c)
    for _ in range(contas.TENTATIVAS_DE_SENHA):
        recusa(contas.Recusa, lambda: c.entrar(ENT, A, "senha-errada-1", origem="o1"),
               "senha errada entrou")
    # Trancada: nem a senha CERTA entra, e o erro diz que é excesso.
    recusa(contas.Excesso, lambda: c.entrar(ENT, A, BOA, origem="o1"),
           "depois de tantas erradas, a certa ainda entrou")
    # Passado o tempo, volta.
    import datetime as dt
    RELOGIO["agora"] = dt.datetime.now(dt.UTC) + dt.timedelta(
        minutes=contas.MINUTOS_DE_TRANCA + 1)
    checa(c.entrar(ENT, A, BOA, origem="o1").email, "depois da tranca, a certa entra")
    # QUEM NÃO TEM CONTA recebe a mesma recusa de quem errou a senha — a
    # mensagem não pode servir para descobrir quem é filiado com conta.
    def msg(acao):
        try:
            acao()
        except contas.Recusa as e:
            return type(e).__name__, str(e)
    checa(msg(lambda: c.entrar(ENT, B, "qualquer-coisa-1", origem="o2"))
          == msg(lambda: c.entrar(ENT, A, "senha-errada-2", origem="o2")),
          "a recusa de 'não existe' é diferente da de 'senha errada'")


@teste
def conta_nao_verificada_nao_sequestra_o_cpf(c, raiz):
    # Um terceiro, que só sabe o CPF, cadastra primeiro com o e-mail DELE.
    criar(c, email="impostor@exemplo.invalid", senha="senha-do-impostor")
    # A pessoa de verdade ainda consegue se cadastrar…
    conta = criar(c, email="ana@exemplo.invalid", senha=BOA)
    checa(conta.email == "ana@exemplo.invalid", "o segundo cadastro confirmado vale")
    # …e a conta anterior deixou de existir.
    recusa(contas.Recusa, lambda: c.entrar(ENT, A, "senha-do-impostor", origem="o1"),
           "a conta substituída ainda entra")
    # VERIFICADA, ninguém substitui.
    c.verificar(ENT, A, como="documento")
    checa(c.entrar(ENT, A, BOA, origem="o1").verificada is True
          and c.de(ENT, A).como_verificou == "documento", "verificada")
    recusa(contas.Recusa,
           lambda: c.pedir(ENT, A, "impostor@exemplo.invalid", "outra-senha-boa", origem="o3"),
           "pediram cadastro por cima de conta VERIFICADA")
    recusa(ValueError, lambda: c.verificar(ENT, A, como="porque sim"),
           "aceitou um jeito de verificar que não existe")
    recusa(contas.Recusa, lambda: c.verificar(ENT, B, como="documento"),
           "verificou conta que não existe")


@teste
def o_codigo_vence_e_nao_passa_por_cima_de_quem_se_verificou(c, raiz):
    import datetime as dt

    # VENCE: quinze minutos, e depois não vale mais.
    codigo = c.pedir(ENT, B, "bia@exemplo.invalid", BOA, origem="o1")
    RELOGIO["agora"] = dt.datetime.now(dt.UTC) + dt.timedelta(
        minutes=contas.MINUTOS_DO_CODIGO + 1)
    recusa(contas.Recusa, lambda: c.confirmar(ENT, B, codigo), "código vencido valeu")
    RELOGIO["agora"] = None

    # A CORRIDA: a pessoa tem conta ainda não verificada; um terceiro pede
    # cadastro por cima (permitido, até aí) e guarda o código; ela se
    # verifica; o terceiro confirma. A verificada NÃO pode ser trocada.
    criar(c)
    do_terceiro = c.pedir(ENT, A, "impostor@exemplo.invalid", "senha-do-impostor", origem="o9")
    c.verificar(ENT, A, como="documento")
    recusa(contas.Recusa, lambda: c.confirmar(ENT, A, do_terceiro),
           "um código pedido antes da verificação derrubou a conta verificada")
    checa(c.de(ENT, A).email == "ana@exemplo.invalid" and c.de(ENT, A).verificada,
          f"a conta verificada ficou intacta: {c.de(ENT, A)}")


@teste
def esqueci_a_senha(c, raiz):
    criar(c)
    checa(c.pedir_troca_de_senha(ENT, B, origem="o1") is None,
          "quem não tem conta não recebe código — e a chamada não falha")
    email, codigo = c.pedir_troca_de_senha(ENT, A, origem="o1")
    checa(email == "ana@exemplo.invalid", "o código vai para o e-mail DA CONTA")
    recusa(contas.SenhaFraca, lambda: c.trocar_senha(ENT, A, codigo, "curta"),
           "trocou por senha fraca")
    c.trocar_senha(ENT, A, codigo, "outra frase longa")
    recusa(contas.Recusa, lambda: c.entrar(ENT, A, BOA, origem="o1"), "a senha velha ainda entra")
    checa(c.entrar(ENT, A, "outra frase longa", origem="o1").email, "a nova entra")
    recusa(contas.Recusa, lambda: c.trocar_senha(ENT, A, codigo, "terceira frase longa"),
           "o código de troca serviu duas vezes")
    # Trocar a senha destranca: é o caminho de quem se trancou por esquecer.
    for _ in range(contas.TENTATIVAS_DE_SENHA):
        recusa(contas.Recusa, lambda: c.entrar(ENT, A, "errada-de-novo", origem="o1"), "")
    _, codigo = c.pedir_troca_de_senha(ENT, A, origem="o1")
    c.trocar_senha(ENT, A, codigo, "quarta frase longa")
    checa(c.entrar(ENT, A, "quarta frase longa", origem="o1").email, "trocar destranca")


@teste
def os_limites_de_pedido(c, raiz):
    # O código errado cinco vezes MORRE (seis dígitos não se adivinham).
    codigo = c.pedir(ENT, A, "ana@exemplo.invalid", BOA, origem="o1")
    errado = "000000" if codigo != "000000" else "111111"
    for _ in range(contas.TENTATIVAS_DO_CODIGO):
        recusa(contas.Recusa, lambda: c.confirmar(ENT, A, errado), "")
    recusa(contas.Recusa, lambda: c.confirmar(ENT, A, codigo),
           "depois de cinco erradas o código certo ainda valeu")
    # Uma origem não pede cadastro sem parar (é máquina de mandar e-mail).
    for i in range(contas.PEDIDOS_POR_ORIGEM_HORA):
        try:
            c.pedir(ENT, f"{i:011d}", f"p{i}@exemplo.invalid", BOA, origem="varredor")
        except contas.Excesso:
            checa(False, f"recusou cedo demais, no pedido {i}")
    recusa(contas.Excesso,
           lambda: c.pedir(ENT, B, "bia@exemplo.invalid", BOA, origem="varredor"),
           "uma origem pediu cadastro sem limite")
    c.pedir(ENT, B, "bia@exemplo.invalid", BOA, origem="outra-casa")


@teste
def pedido_que_ninguem_confirmou_nao_fica_para_sempre(c, raiz):
    """A rota que cria pedido é ANÔNIMA. Sem poda, o arquivo cresceria para
    sempre com pedidos de qualquer um — cada um com o e-mail que digitaram."""
    import datetime as dt

    c.pedir(ENT, A, "ana@exemplo.invalid", BOA, origem="o1")
    RELOGIO["agora"] = dt.datetime.now(dt.UTC) + dt.timedelta(hours=2)
    c.pedir(ENT, B, "bia@exemplo.invalid", BOA, origem="o2")
    with sqlite3.connect(raiz / contas.ARQUIVO) as cx:
        emails = [r[0] for r in cx.execute("select email from pedidos")]
        origens = cx.execute("select count(*) from origens").fetchone()[0]
    checa(emails == ["bia@exemplo.invalid"], f"o pedido vencido ficou: {emails}")
    checa(origens == 1, f"a contagem de origem de duas horas atrás ficou: {origens}")


@teste
def quem_pede_para_sair_some_daqui(c, raiz):
    criar(c)
    criar(c, cpf=B, email="bia@exemplo.invalid")
    criar(c, ent="sind-b")
    checa(c.esquecer(ENT, A) >= 1, "apagou")
    checa(c.de(ENT, A) is None and c.de(ENT, B) is not None
          and c.de("sind-b", A) is not None, "só a dela, só neste sindicato")
    recusa(contas.Recusa, lambda: c.entrar(ENT, A, BOA, origem="o1"), "apagada ainda entra")
    bruto = b"".join(p.read_bytes() for p in raiz.iterdir() if p.is_file())
    checa(b"ana@exemplo.invalid" in bruto, "a conta dela no OUTRO sindicato fica")
    c.esquecer("sind-b", A)
    with sqlite3.connect(raiz / contas.ARQUIVO) as cx:
        cx.execute("vacuum")
        sobrou = [r[0] for r in cx.execute("select email from contas")]
    checa(sobrou == ["bia@exemplo.invalid"], f"sobrou: {sobrou}")
    checa(c.esquecer(ENT, A) == 0, "apagar de novo é zero")


def main() -> int:
    print("=" * 70)
    print("CONTAS — o filiado cria a própria, com e-mail e senha")
    print("=" * 70)
    for t in TESTES:
        try:
            t()
        except Exception as exc:  # noqa: BLE001
            falhas.append(f"{t.__name__}: levantou {type(exc).__name__}: {exc}")
    print("-" * 70)
    if falhas:
        print(f"{len(falhas)} falha(s):")
        for f in falhas:
            print(f"  - {f}")
        return 1
    print(f"{len(TESTES)} grupos de teste passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
