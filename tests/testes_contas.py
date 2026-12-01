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


def _visto(c, marca) -> str:
    """O pedido que está na fila agora — é o que quem decide diz ter visto."""
    p = c.identidade_pelo_marcador(ENT, marca)
    return p.quando if p else "nenhum"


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
    # Trancada PARA QUEM ERROU: dali, nem a senha certa entra.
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


@teste
def o_envio_de_quem_nao_provou_ser_a_pessoa_espera_com_o_email_de_quem_enviou(c, raiz):
    """AUDITORIA DE 29/11/2026. O primeiro envio de uma conta não verificada
    entrava como cadastro DA PESSOA. Agora espera — e o que o amarra a quem
    enviou é o E-MAIL daquela conta: só a verificação de uma conta com o
    mesmo e-mail o libera."""
    recusa(contas.Recusa, lambda: c.guardar_envio(ENT, A, '{"x":1}', []),
           "guardou envio de quem não tem conta")
    criar(c, email="intruso@exemplo.invalid")
    c.guardar_envio(ENT, A, '{"x":1}', ["rg.pdf"])
    e = c.envio_a_espera(ENT, "000.009.100-66")
    checa(e is not None and e.email == "intruso@exemplo.invalid"
          and e.linha == '{"x":1}' and e.aguardando == ["rg.pdf"] and e.quando,
          f"o envio: {e}")
    checa(c.envio_a_espera(ENT, B) is None and c.envio_a_espera("sind-b", A) is None,
          "de mais ninguém")
    # Mandar de novo troca.
    c.guardar_envio(ENT, A, '{"x":2}', [])
    checa(c.envio_a_espera(ENT, A).linha == '{"x":2}', "o segundo troca o primeiro")
    # Trocar a senha é a MESMA conta: o envio continua esperando.
    c.trocar_senha(ENT, A, c.pedir_troca_de_senha(ENT, A, origem="o1")[1],
                   "outra frase bem comprida")
    checa(c.envio_a_espera(ENT, A) is not None, "trocar a senha jogou o envio fora")
    # A DONA cria a conta dela, com outro e-mail: o envio do intruso morre.
    criar(c, email="ana@exemplo.invalid")
    checa(c.envio_a_espera(ENT, A) is None,
          "o envio de uma conta sobreviveu à troca por outra, de outro e-mail")
    # A MESMA pessoa recriando a conta (mesmo e-mail): o envio dela fica.
    c.guardar_envio(ENT, A, '{"x":3}', [])
    criar(c, email="ana@exemplo.invalid")
    checa(c.envio_a_espera(ENT, A).linha == '{"x":3}', "mesmo e-mail: fica")
    checa(c.soltar_envio(ENT, A) is True and c.envio_a_espera(ENT, A) is None
          and c.soltar_envio(ENT, A) is False, "soltar")
    # E O APAGAMENTO LEVA, e a medição enxerga.
    c.guardar_envio(ENT, A, '{"nome":"FULANA (CADASTRO DE EXEMPLO)"}', [])
    marca = c.marcador(A)
    with sqlite3.connect(raiz / contas.ARQUIVO) as cx:
        cx.execute("DELETE FROM contas")
    checa(contas.ha_pelo_marcador(raiz, ENT, marca),
          "a medição não enxerga o envio que espera")
    contas.esquecer_pelo_marcador(raiz, ENT, marca)
    checa(c.envio_a_espera(ENT, A) is None
          and not contas.ha_pelo_marcador(raiz, ENT, marca), "apagado")
    bruto = b"".join(p.read_bytes() for p in raiz.iterdir() if p.is_file())
    checa(b"FULANA (CADASTRO" not in bruto, "a linha apagada ainda está no arquivo")


@teste
def o_pedido_de_verificacao_por_documento(c, raiz):
    """A pessoa manda o documento de identidade; o pedido espera a
    conferência de uma pessoa. Amarrado ao E-MAIL da conta que pediu: quem
    é verificado é quem mandou o documento, nunca quem assumiu o CPF depois."""
    recusa(contas.Recusa, lambda: c.pedir_identidade(ENT, A, {"cpf": "confere"}),
           "pedido de quem não tem conta")
    criar(c, email="ana@exemplo.invalid")
    c.pedir_identidade(ENT, A, {"cpf": "confere", "nome": "nao_lido"})
    marca = c.marcador(A)
    p = c.identidade_pelo_marcador(ENT, marca)
    checa(p is not None and p.situacao == "esperando" and p.email == "ana@exemplo.invalid"
          and p.leitura == {"cpf": "confere", "nome": "nao_lido"} and p.quando,
          f"o pedido: {p}")
    checa([x.cpf_hash for x in c.identidades_esperando(ENT)] == [marca]
          and c.identidades_esperando("sind-b") == [], "a fila é do sindicato")
    # RECUSAR: sai da fila, a pessoa fica sabendo por quê, e pode mandar outro.
    recusa(ValueError, lambda: c.recusar_identidade(ENT, marca, "porque sim", _visto(c, marca)),
           "motivo fora da lista fechada")
    checa(c.recusar_identidade(ENT, marca, "ilegivel", _visto(c, marca)) is True, "recusar")
    p = c.identidade_pelo_marcador(ENT, marca)
    checa(p.situacao == "recusada" and p.motivo == "ilegivel"
          and c.identidades_esperando(ENT) == [], f"recusada: {p}")
    checa(c.recusar_identidade(ENT, marca, "ilegivel", _visto(c, marca)) is False, "recusar duas vezes")
    c.pedir_identidade(ENT, A, {})
    checa(c.identidade_pelo_marcador(ENT, marca).situacao == "esperando", "mandou outro")
    # ACEITAR: verifica a conta DAQUELE e-mail, e o pedido some.
    checa(c.aceitar_identidade(ENT, marca, _visto(c, marca)) is True, "aceitar")
    checa(c.de(ENT, A).verificada and c.de(ENT, A).como_verificou == "documento"
          and c.identidade_pelo_marcador(ENT, marca) is None, f"verificada: {c.de(ENT, A)}")
    checa(c.aceitar_identidade(ENT, marca, _visto(c, marca)) is False, "aceitar sem pedido")
    recusa(contas.Recusa, lambda: c.pedir_identidade(ENT, A, {}),
           "conta já verificada pediu verificação")
    # O INTRUSO pede; a dona assume o CPF com outro e-mail; o gestor clica
    # "confere" no pedido antigo: NINGUÉM é verificado.
    criar(c, cpf=B, email="intruso@exemplo.invalid")
    c.pedir_identidade(ENT, B, {})
    criar(c, cpf=B, email="bia@exemplo.invalid")
    checa(c.identidade_pelo_marcador(ENT, c.marcador(B)) is None,
          "o pedido do intruso sobreviveu à troca da conta")
    checa(c.aceitar_identidade(ENT, c.marcador(B), _visto(c, c.marcador(B))) is False
          and not c.de(ENT, B).verificada, "a dona saiu verificada pelo documento do intruso")
    # E o apagamento leva o pedido.
    c.pedir_identidade(ENT, B, {})
    contas.esquecer_pelo_marcador(raiz, ENT, c.marcador(B))
    checa(c.identidade_pelo_marcador(ENT, c.marcador(B)) is None, "apagado")


@teste
def a_maquina_le_o_documento_mas_nao_decide(c, raiz):
    from servidor import identidade as i

    cpf = "111.444.777-35"
    checa(i.ler(None, cpf, "x") == {"cpf": "nao_lido", "nome": "nao_lido"},
          "foto não tem texto: 'não li', nunca 'não confere'")
    checa(i.ler("REPÚBLICA FULANA DE TAL CPF 111.444.777-35", cpf, "Fulana de Tál")
          == {"cpf": "confere", "nome": "confere"}, "confere, com acento e caixa")
    checa(i.ler("FULANA TAL cpf 529.982.247-25", cpf, "FULANA DE TAL")
          == {"cpf": "outro", "nome": "confere"}, "o CPF de OUTRA pessoa é marcado")
    checa(i.ler("registro 123.456.789-00 BELTRANA", cpf, "FULANA DE TAL")
          == {"cpf": "nao_achado", "nome": "nao_achado"},
          "número que não fecha o dígito não é CPF de ninguém")
    checa(i.ler("FULANATAL 11144477735", cpf, "")
          == {"cpf": "confere", "nome": "nao_lido"}, "sem nome no sindicato, nada a comparar")
    checa(i.ler("ANA TALARICO 111.444.777-35", cpf, "ANA TAL")["nome"] == "nao_achado",
          "pedaço de palavra não é a palavra")


@teste
def trocar_o_segredo_nao_passa_calado(c, raiz):
    """AUDITORIA DE 29/11/2026, item 14. Todo marcador de CPF sai do
    segredo: o de quem pediu para ser apagado, o da conta, o da sessão. Com
    outro segredo nenhum deles casa mais — quem foi apagado volta na próxima
    planilha, e ninguém entra na própria conta. O servidor não sobe assim."""
    from servidor import acesso

    pasta = raiz / "outra"
    pasta.mkdir()
    acesso.fixar_segredo(pasta, "segredo-numero-um-bem-comprido")
    acesso.fixar_segredo(pasta, "segredo-numero-um-bem-comprido")   # o mesmo: passa
    recusa(acesso.SegredoTrocado,
           lambda: acesso.fixar_segredo(pasta, "segredo-numero-dois-bem-comprido"),
           "subiu com o segredo trocado")
    bruto = b"".join(p.read_bytes() for p in pasta.iterdir() if p.is_file())
    checa(b"segredo-numero-um" not in bruto, "o segredo foi gravado em claro")


# ---------------------------------------------------------------------
# AUDITORIA DE 29/11/2026. Um revisor independente leu este módulo no dia em
# que ele nasceu e achou dois jeitos de quem só sabe o CPF acabar dentro da
# conta VERIFICADA de outra pessoa. Cada teste abaixo é um achado dele.
# ---------------------------------------------------------------------

@teste
def a_conta_tem_uma_serie_e_ela_muda_quando_a_conta_e_trocada(c, raiz):
    """A1. A sessão era amarrada ao CPF, não à CONTA. O intruso criava a
    conta dele com o CPF da vítima e guardava a sessão; quando a vítima
    criava a conta DELA e era verificada, a sessão do intruso passava a
    valer como verificada. A conta agora tem uma série — nova a cada conta
    — e é com ela que a sessão se compara."""
    do_intruso = criar(c, email="intruso@exemplo.invalid", senha="senha-do-intruso")
    checa(bool(do_intruso.serie), "a conta tem série")
    checa(c.estado_pelo_marcador(ENT, c.marcador(A)) == (do_intruso.serie, False),
          "a sessão pergunta pela série e pela verificação")
    da_dona = criar(c, email="ana@exemplo.invalid")
    checa(da_dona.serie and da_dona.serie != do_intruso.serie,
          "conta nova, série nova: a sessão da conta antiga deixa de casar")
    c.verificar(ENT, A, como="documento")
    checa(c.de(ENT, A).serie == da_dona.serie,
          "verificar NÃO troca a série: quem se verificou continua dentro")
    # Trocar a senha troca a série: quem estava dentro com a senha velha sai.
    _, codigo = c.pedir_troca_de_senha(ENT, A, origem="o1")
    c.trocar_senha(ENT, A, codigo, "outra frase longa")
    checa(c.de(ENT, A).serie != da_dona.serie, "senha nova, série nova")
    checa(c.estado_pelo_marcador(ENT, c.marcador(B)) is None, "sem conta, None")


@teste
def o_codigo_de_troca_de_senha_morre_com_a_conta_para_a_qual_foi_pedido(c, raiz):
    """A2. O intruso, com a conta dele no CPF da vítima, pedia "esqueci a
    senha" e guardava o código. A vítima criava a conta dela, verificada. O
    código antigo ainda valia — e trocava a senha da conta DELA."""
    criar(c, email="intruso@exemplo.invalid", senha="senha-do-intruso")
    _, codigo_do_intruso = c.pedir_troca_de_senha(ENT, A, origem="o9")
    criar(c, email="ana@exemplo.invalid")
    c.verificar(ENT, A, como="email_do_sindicato")
    recusa(contas.Recusa,
           lambda: c.trocar_senha(ENT, A, codigo_do_intruso, "senha nova do intruso"),
           "o código pedido para a conta ANTIGA trocou a senha da conta nova")
    checa(c.entrar(ENT, A, BOA, origem="o1").verificada, "a senha da dona continua valendo")


@teste
def verificar_pelo_email_so_vale_para_a_conta_daquele_email(c, raiz):
    """B1. Confirmar e verificar eram dois passos soltos. Uma conta trocada
    entre um e outro sairia verificada com o e-mail errado."""
    criar(c, email="intruso@exemplo.invalid", senha="senha-do-intruso")
    checa(c.verificar(ENT, A, como="email_do_sindicato",
                      se_o_email_for="ana@exemplo.invalid") is False,
          "verificou uma conta cujo e-mail não é o que provou")
    checa(c.de(ENT, A).verificada is False, "continua não verificada")
    criar(c, email="ana@exemplo.invalid")
    checa(c.verificar(ENT, A, como="email_do_sindicato",
                      se_o_email_for="ana@exemplo.invalid") is True, "a certa verifica")


@teste
def ninguem_tranca_outra_pessoa_fora_da_propria_conta(c, raiz):
    """A5. Cinco senhas erradas trancavam A CONTA — para todo mundo, até
    para a senha certa. Quem soubesse o CPF mantinha a pessoa do lado de
    fora para sempre, com cinco pedidos a cada quinze minutos. A tranca
    agora é de quem errou (a origem), não da conta."""
    criar(c)
    for _ in range(contas.TENTATIVAS_DE_SENHA):
        recusa(contas.Recusa, lambda: c.entrar(ENT, A, "chute-de-terceiro", origem="atacante"), "")
    recusa(contas.Excesso, lambda: c.entrar(ENT, A, BOA, origem="atacante"),
           "a origem que errou cinco vezes continua tentando")
    checa(c.entrar(ENT, A, BOA, origem="casa-da-dona").email,
          "a dona, de outro lugar, entra com a senha certa")
    # E A CONTA QUE NÃO EXISTE tranca do mesmo jeito: senão "cinco 401 e um
    # 429" quer dizer "tem conta", e "seis 401" quer dizer "não tem".
    vistos = []
    for _ in range(contas.TENTATIVAS_DE_SENHA + 1):
        try:
            c.entrar(ENT, B, "qualquer-coisa-1", origem="curioso")
            vistos.append("entrou")
        except contas.Excesso:
            vistos.append("excesso")
        except contas.Recusa:
            vistos.append("recusa")
    checa(vistos == ["recusa"] * contas.TENTATIVAS_DE_SENHA + ["excesso"],
          f"quem não tem conta responde igual a quem tem: {vistos}")


@teste
def criar_por_cima_de_verificada_custa_e_responde_como_qualquer_outro(c, raiz):
    """A6. O pedido por cima de conta verificada era recusado ANTES de
    contar a origem: depois de gastar a cota, só CPF com conta verificada
    respondia sem "excesso" — uma consulta de quem tem conta, sem limite."""
    criar(c)
    c.verificar(ENT, A, como="documento")
    for i in range(contas.PEDIDOS_POR_ORIGEM_HORA):
        try:
            c.pedir(ENT, A, f"x{i}@exemplo.invalid", "outra-senha-boa", origem="sonda")
        except contas.Excesso:
            checa(False, f"excesso cedo demais, no pedido {i}")
        except contas.Recusa:
            pass
    recusa(contas.Excesso,
           lambda: c.pedir(ENT, A, "y@exemplo.invalid", "outra-senha-boa", origem="sonda"),
           "pedir por cima de verificada não gastava a cota da origem")


@teste
def trocar_senha_nao_serve_para_adivinhar_o_email_da_conta(c, raiz):
    """A8. A regra "a senha não pode ser o seu e-mail" era conferida ANTES
    do código — e respondia diferente quando o chute era o e-mail certo."""
    criar(c)
    def resposta(senha):
        try:
            c.trocar_senha(ENT, A, "000000", senha)
        except Exception as e:  # noqa: BLE001
            return type(e).__name__
    checa(resposta("ana@exemplo.invalid") == resposta("bia@exemplo.invalid") == "Recusa",
          "sem código válido, o chute certo do e-mail responde diferente")
    # Com o código CERTO, senha fraca é recusada e o código NÃO é gasto.
    _, codigo = c.pedir_troca_de_senha(ENT, A, origem="o1")
    recusa(contas.SenhaFraca, lambda: c.trocar_senha(ENT, A, codigo, "curta"), "senha fraca passou")
    c.trocar_senha(ENT, A, codigo, "outra frase longa")
    checa(c.entrar(ENT, A, "outra frase longa", origem="o1").email, "o código não foi gasto pela recusa")


@teste
def o_esqueci_nao_e_maquina_de_mandar_email(c, raiz):
    """A4. Sem teto por CPF, "esqueci a senha" mandava e-mail para a caixa
    da pessoa quantas vezes um terceiro quisesse."""
    criar(c)
    daqui = sum(1 for _ in range(contas.TROCAS_POR_CPF_HORA + 3)
                if c.pedir_troca_de_senha(ENT, A, origem="um-so") is not None)
    checa(daqui == contas.TROCAS_POR_CPF_HORA,
          f"saíram {daqui} códigos de troca de um endereço só; o teto é "
          f"{contas.TROCAS_POR_CPF_HORA}")
    # Trocando de endereço a cada pedido, o teto é o de todos.
    for i in range(contas.TROCAS_POR_CPF_HORA_DE_TODOS + 3):
        if c.pedir_troca_de_senha(ENT, A, origem=f"o{i}") is not None:
            daqui += 1
    checa(daqui == contas.TROCAS_POR_CPF_HORA_DE_TODOS,
          f"saíram {daqui} códigos de troca; o teto de todos é "
          f"{contas.TROCAS_POR_CPF_HORA_DE_TODOS}")


@teste
def o_esqueci_de_um_terceiro_nao_cala_o_do_dono(c, raiz):
    """AUDITORIA DE 01/12/2026. O teto de trocas era por CPF, de qualquer
    endereço: três pedidos de um terceiro e o dono ficava uma hora sem
    conseguir o código para trocar a própria senha — em silêncio."""
    criar(c)
    for _ in range(contas.TROCAS_POR_CPF_HORA + 2):
        c.pedir_troca_de_senha(ENT, A, origem="terceiro")
    checa(c.pedir_troca_de_senha(ENT, A, origem="dono") is not None,
          "os pedidos de um terceiro calaram o esqueci-a-senha do dono")


@teste
def as_erradas_de_um_terceiro_nao_trancam_o_codigo_do_dono(c, raiz):
    """AUDITORIA DE 01/12/2026. As erradas somavam por CPF e matavam o
    pedido na quinta, de qualquer endereço. Quem soubesse o CPF errava
    cinco vezes e o código que o dono acabou de receber não valia mais;
    quinze, e nenhum valia por uma hora."""
    codigo = c.pedir(ENT, A, "ana@exemplo.invalid", BOA, origem="dono")
    errado = "000000" if codigo != "000000" else "111111"
    for _ in range(contas.TENTATIVAS_DO_CODIGO + 2):
        recusa(contas.Recusa,
               lambda: c.confirmar(ENT, A, errado, origem="terceiro"), "")
    try:
        c.confirmar(ENT, A, codigo, origem="dono")
    except contas.Recusa as e:
        checa(False, f"cinco erradas de um terceiro mataram o código: {e}")
    # Quinze na hora, de um endereço: param AQUELE endereço.
    _, troca = c.pedir_troca_de_senha(ENT, A, origem="dono")
    errado = "000000" if troca != "000000" else "111111"
    # (cinco por pedido; o terceiro pede outro e segue errando)
    for _ in range(3):
        for _ in range(contas.TENTATIVAS_DO_CODIGO):
            recusa(contas.Recusa, lambda: c.trocar_senha(
                ENT, A, errado, "senha do atacante 1", origem="terceiro"), "")
        _, troca = c.pedir_troca_de_senha(ENT, A, origem="terceiro")
        errado = "000000" if troca != "000000" else "111111"
    try:
        c.trocar_senha(ENT, A, troca, "frase nova do dono", origem="dono")
    except contas.Recusa as e:
        checa(False, f"as erradas de um terceiro trancaram o dono: {e}")
    # E quem errou não entra nem com o código certo.
    _, outra = c.pedir_troca_de_senha(ENT, A, origem="dono")
    recusa(contas.Recusa, lambda: c.trocar_senha(
        ENT, A, outra, "senha do atacante 2", origem="terceiro"),
        "quem errou quinze vezes trocou a senha em seguida")


@teste
def muitos_enderecos_chutando_matam_o_codigo(c, raiz):
    """O outro lado: cinco por endereço não pode virar chute sem fim para
    quem tem muitos endereços. O pedido morre pelo teto de todos."""
    criar(c)
    _, troca = c.pedir_troca_de_senha(ENT, A, origem="dono")
    errado = "000000" if troca != "000000" else "111111"
    aceitas = 0
    for i in range(contas.TENTATIVAS_DO_CODIGO_DE_TODOS + 10):
        try:
            c.trocar_senha(ENT, A, errado, "senha do atacante 3",
                           origem=f"bot{i}")
        except contas.Recusa:
            aceitas += 1
    recusa(contas.Recusa, lambda: c.trocar_senha(
        ENT, A, troca, "frase nova do dono", origem="dono"),
        "o código sobreviveu a chutes de muitos endereços")


@teste
def codigo_de_seis_digitos_nao_se_adivinha_trocando_de_codigo(c, raiz):
    """A4. Cinco erradas matavam o CÓDIGO, e bastava pedir outro: cinco
    chutes por pedido, sem teto por CPF. Agora as erradas somam por CPF."""
    criar(c)
    erradas = 0
    for i in range(10):
        achado = c.pedir_troca_de_senha(ENT, A, origem=f"bot{i}")
        if achado is None:
            break
        for _ in range(contas.TENTATIVAS_DO_CODIGO):
            try:
                c.trocar_senha(ENT, A, "000000" if achado[1] != "000000" else "111111",
                               "senha nova do atacante")
            except contas.Excesso:
                break
            except contas.Recusa:
                erradas += 1
    checa(erradas <= contas.ERRADAS_POR_CPF_HORA,
          f"{erradas} chutes de código numa hora para o mesmo CPF")


@teste
def apagar_pelo_marcador_sem_precisar_do_segredo_em_claro(c, raiz):
    """A3. O apagamento a pedido não apagava a conta: quem pediu para sair
    continuava entrando com a senha. O apagamento só tem o MARCADOR do CPF
    (o do portão) — e é com ele que apaga e confere."""
    criar(c)
    _, _codigo = c.pedir_troca_de_senha(ENT, A, origem="o1")
    marca = c.marcador(A)
    checa(contas.ha_pelo_marcador(raiz, ENT, marca) is True, "há")
    checa(contas.esquecer_pelo_marcador(raiz, ENT, marca) >= 1, "apagou")
    checa(contas.ha_pelo_marcador(raiz, ENT, marca) is False and c.de(ENT, A) is None,
          "não há mais")
    bruto = b"".join(p.read_bytes() for p in raiz.iterdir() if p.is_file())
    checa(b"ana@exemplo.invalid" not in bruto, "o e-mail dela ficou no arquivo")
    with tempfile.TemporaryDirectory() as vazio:
        checa(contas.ha_pelo_marcador(pathlib.Path(vazio), ENT, marca) is False,
              "sem arquivo de contas, não há — e não cria o arquivo")
        checa(list(pathlib.Path(vazio).iterdir()) == [], "conferir criou arquivo")


@teste
def so_o_pedido_e_esquecido_nunca_a_conta(c, raiz):
    """A11. Para "não guardar o pedido" de quem não é da base, apagava-se a
    CONTA inteira daquele CPF."""
    criar(c)
    c.pedir(ENT, A, "outro@exemplo.invalid", "outra-senha-boa", origem="o2")
    c.esquecer_pedido(ENT, A)
    checa(c.de(ENT, A) is not None and c.entrar(ENT, A, BOA, origem="o1").email,
          "esquecer o pedido levou a conta junto")


@teste
def o_teto_por_origem_vem_antes_do_embaralhamento(c, _raiz):
    """Auditoria de 01/12/2026. `pedir` embaralhava a senha (scrypt: 32 MiB
    e um décimo de segundo) e só depois conferia o teto por origem: quem já
    tinha estourado o teto continuava fazendo o servidor pagar um scrypt
    inteiro a cada pedido recusado."""
    feitos = []
    original = contas._embaralhar
    contas._embaralhar = lambda senha, sal=None: (feitos.append(1), original(senha, sal))[1]
    try:
        for n in range(contas.PEDIDOS_POR_ORIGEM_HORA):
            c.pedir(ENT, (A, B)[n % 2], f"p{n}@exemplo.invalid", "frase longa de teste", origem="203.0.113.9")
        antes = len(feitos)
        for n in range(5):
            try:
                c.pedir(ENT, A, "x@exemplo.invalid", "frase longa de teste", origem="203.0.113.9")
                checa(False, "passou do teto por origem")
            except contas.Excesso:
                pass
        checa(len(feitos) == antes, f"PEDIDO RECUSADO PELO TETO PAGOU O SCRYPT: {len(feitos) - antes} vez(es)")
        # Outra origem continua sendo atendida — e paga o embaralhamento dela.
        c.pedir(ENT, A, "y@exemplo.invalid", "frase longa de teste", origem="198.51.100.4")
        checa(len(feitos) == antes + 1, "o pedido legítimo deixou de embaralhar a senha")
    finally:
        contas._embaralhar = original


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
