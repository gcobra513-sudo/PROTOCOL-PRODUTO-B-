#!/usr/bin/env python3
"""
Os três avisos por e-mail da inscrição com data limite.

A inscrição só alcança todo mundo até o prazo se as pessoas souberem dela
sem precisar entrar no portal por acaso (decidido em 30/11/2026):

1. O CONVITE: liberada a inscrição, quem ela alcança é avisado — uma vez,
   no e-mail que o SINDICATO tem, sem dado da pessoa no texto.
2. O LEMBRETE: perto do prazo, quem se inscreveu e ainda deve documento.
3. O RESUMO AO ESCRITÓRIO: quantos se inscreveram desde o último aviso.

O QUE ESTES TESTES FIXAM, além de "o e-mail sai":

- ninguém recebe duas vezes, nem quando a ferramenta roda de novo;
- quem não é alcançado, quem já se inscreveu e proposta não liberada: nada;
- o envio em massa PARA quando o tempo acaba ou o correio cai, e continua
  de onde parou;
- o que fica gravado de uma pessoa sai com o apagamento, e não é gravado
  para quem já saiu da base;
- nenhum e-mail leva CPF.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from servidor import chamadas, convocacao, escritorios  # noqa: E402

falhas: list[str] = []
TESTES: list = []


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)


def secao(titulo: str) -> None:
    print(f"\n-- {titulo}")


def cpf(base: int) -> str:
    nove = f"000009{base:03d}"
    d = [int(c) for c in nove]
    for corte in (9, 10):
        soma = sum(d[i] * (corte + 1 - i) for i in range(corte))
        d.append((soma * 10) % 11 % 10)
    return "".join(str(x) for x in d)


A, B, C, D = (cpf(n) for n in (100, 101, 102, 103))
ADV = cpf(801)
EMAILS = {A: "a@exemplo.invalid", B: "b@exemplo.invalid",
          C: "c@exemplo.invalid"}          # D não tem e-mail no sindicato
CHAVE = ("ajuizar", "STJ-T1")


class Correio:
    def __init__(self, falha_para=()):
        self.idos: list[tuple[str, str, str]] = []
        self.falha_para = set(falha_para)

    def enviar_mensagem(self, destino, assunto, corpo):
        if destino in self.falha_para or "*" in self.falha_para:
            raise OSError("correio fora")
        self.idos.append((destino, assunto, corpo))

    def para(self) -> list[str]:
        return sorted(d for d, _, _ in self.idos)

    def aos_filiados(self) -> list[tuple[str, str, str]]:
        """Sem o resumo ao escritório, que sai na mesma rodada."""
        return [x for x in self.idos if x[0] != "adv@exemplo-a.invalid"]


def pasta_nova() -> Path:
    pasta = Path(tempfile.mkdtemp(prefix="convocacao-"))
    escritorios.incluir(pasta, nome="Escritório de Exemplo A (fictício)",
                        contato="", cpf=ADV, email="adv@exemplo-a.invalid",
                        acoes=[], nao_pode=set())
    return pasta


def _id_do_escritorio(pasta) -> str:
    return escritorios.cadastrados(pasta)[0].id


def abrir(pasta, **mais):
    return chamadas.abrir(pasta, **{
        "referencia": "STJ-T1", "trilha": "ajuizar", "rotulo": "STJ, Tema 1",
        "escritorio": _id_do_escritorio(pasta), "ate": "2026-12-20",
        "quem": "gestor", "hoje": "2026-11-30", **mais})


def avisar(pasta, correio, quadro, *, hoje="2026-12-01", **mais):
    return convocacao.avisar(
        pasta, sindicato="Sindicato de Exemplo", onde="o portal",
        correio=correio, quadro=quadro, email_de=EMAILS.get,
        ainda_na_base=mais.pop("ainda_na_base", lambda cpfs: set(cpfs)),
        hoje=hoje, **mais)


def teste_o_convite_sai_uma_vez_para_quem_e_alcancado():
    secao("o convite")
    pasta = pasta_nova()
    c = abrir(pasta)
    chamadas.inscrever(pasta, c.id, C, base_de=lambda: {A, B, C, D},
                       hoje="2026-11-30")
    # A e B alcançados; C já se inscreveu; D não tem e-mail no sindicato.
    quadro = {CHAVE: {A: False, B: True, C: True, D: False}}
    correio = Correio()
    r = avisar(pasta, correio, quadro)
    checa(sorted(d for d, _, _ in correio.aos_filiados()) == [EMAILS[A], EMAILS[B]],
          f"convidou quem não devia, ou deixou alguém: {correio.para()}")
    checa(r["convites"] == 2 and r["sem_email"] == 1 and r["falharam"] == 0
          and r["restam"] == 0, f"a conta do convite: {r}")
    _, assunto, corpo = correio.aos_filiados()[0]
    checa("STJ, Tema 1" in corpo and "20/12/2026" in assunto + corpo
          and "Escritório de Exemplo A" in corpo and "Sindicato de Exemplo" in assunto,
          f"o convite não diz o quê, com quem e até quando: {assunto} / {corpo}")
    checa(not any(x in a + t for _, a, t in correio.idos for x in (A, B, C, D)),
          "O CONVITE LEVOU CPF")
    # NÃO PROMETE: quem é alcançado pode estar em FALTA.
    checa("você se enquadra" not in corpo.lower(),
          "o convite afirma o enquadramento, e a dúvida não vira permissão")
    # DE NOVO: ninguém recebe duas vezes.
    de_novo = Correio()
    r2 = avisar(pasta, de_novo, quadro)
    checa(de_novo.idos == [] and r2["convites"] == 0, f"CONVIDOU DUAS VEZES: {de_novo.para()}")
    checa(chamadas.envio(pasta, c.id) == {"convidados": 2, "sem_email": 1},
          f"o gestor não tem como ver o que saiu: {chamadas.envio(pasta, c.id)}")
    print("  ok     alcançado recebe uma vez; inscrito, sem e-mail e repetição não")


TESTES.append(teste_o_convite_sai_uma_vez_para_quem_e_alcancado)


def teste_proposta_e_inscricao_fechada_nao_convidam():
    secao("o que não convida")
    pasta = pasta_nova()
    quadro = {CHAVE: {A: False}}
    p = chamadas.propor(pasta, referencia="STJ-T1", trilha="ajuizar",
                        rotulo="STJ, Tema 1", escritorio=_id_do_escritorio(pasta),
                        ate="2026-12-20", quem="adv", hoje="2026-11-30")
    correio = Correio()
    avisar(pasta, correio, quadro)
    checa(correio.idos == [], "CONVIDOU POR UMA PROPOSTA QUE O SINDICATO NÃO LIBEROU")
    chamadas.liberar(pasta, p.id, quem="gestor", hoje="2026-12-01")
    avisar(pasta, correio, {("executar", "STJ-T1"): {A: False}, CHAVE: {}})
    checa(correio.idos == [], "convidou quem a tese não alcança")
    avisar(pasta, correio, quadro, hoje="2026-12-21")
    checa(correio.idos == [], "convidou depois do prazo")
    chamadas.encerrar(pasta, p.id)
    avisar(pasta, correio, quadro)
    checa(correio.idos == [], "convidou para inscrição encerrada")
    print("  ok     proposta, fora do alcance, vencida e encerrada: ninguém")


TESTES.append(teste_proposta_e_inscricao_fechada_nao_convidam)


def teste_o_envio_em_massa_para_e_continua():
    secao("o envio em massa")
    pasta = pasta_nova()
    c = abrir(pasta)
    muitos = {cpf(200 + n): False for n in range(30)}
    emails = {k: f"p{n}@exemplo.invalid" for n, k in enumerate(sorted(muitos))}
    quadro = {CHAVE: muitos}

    def rodar(correio, **mais):
        return convocacao.avisar(
            pasta, sindicato="S", onde="o portal", correio=correio,
            quadro=quadro, email_de=emails.get,
            ainda_na_base=lambda cpfs: set(cpfs), hoje="2026-12-01", **mais)

    # O TEMPO ACABA no meio: para, diz quantos restam, e NÃO esquece quem já foi.
    correio = Correio()
    contagem = iter(range(1000))
    r = rodar(correio, acabou=lambda: next(contagem) >= 12, lote=5)
    checa(0 < len(correio.idos) < 30 and r["restam"] == 30 - len(correio.idos),
          f"não parou quando o tempo acabou: {len(correio.idos)} idos, {r}")
    antes = set(correio.para())
    segundo = Correio()
    r = rodar(segundo)
    checa(not antes & set(segundo.para()) and len(antes) + len(segundo.idos) == 30
          and r["restam"] == 0, f"não continuou de onde parou: {r}")

    # O CORREIO CAI: não insiste com 40 mil; para e conta como falha.
    pasta = pasta_nova()
    c = abrir(pasta)
    caido = Correio(falha_para={"*"})
    r = rodar(caido)
    checa(r["falharam"] == convocacao.FALHAS_SEGUIDAS and r["restam"] > 0
          and chamadas.envio(pasta, c.id)["convidados"] == 0,
          f"com o correio fora: {r}")
    # UM endereço ruim não para os outros, e fica para a próxima.
    um_ruim = Correio(falha_para={emails[sorted(muitos)[3]]})
    r = rodar(um_ruim)
    checa(len(um_ruim.idos) == 29 and r["falharam"] == 1, f"um endereço ruim: {r}")
    print("  ok     para no tempo, continua depois; correio fora não insiste")


TESTES.append(teste_o_envio_em_massa_para_e_continua)


def teste_o_que_fica_gravado_sai_com_o_apagamento():
    secao("o convite e o apagamento")
    pasta = pasta_nova()
    c = abrir(pasta)
    # B PEDIU PARA SAIR entre a conta de quem é alcançado e o envio: o
    # convite dela não deixa o CPF de volta no arquivo.
    avisar(pasta, Correio(), {CHAVE: {A: False, B: False}},
           ainda_na_base=lambda cpfs: set(cpfs) - {B})
    texto = (pasta / chamadas.ARQUIVO).read_text("utf-8")
    checa(A in texto and B not in texto, "GRAVOU O CPF DE QUEM JÁ SAIU DA BASE")
    checa(chamadas.remover_pessoa(pasta, A) == 1
          and A not in (pasta / chamadas.ARQUIVO).read_text("utf-8")
          and chamadas.envio(pasta, c.id)["convidados"] == 0,
          "o convite ficou no arquivo depois do apagamento")
    print("  ok     quem saiu não é gravado; quem é apagado some daqui")


TESTES.append(teste_o_que_fica_gravado_sai_com_o_apagamento)


def teste_o_lembrete_perto_do_prazo():
    secao("o lembrete")
    pasta = pasta_nova()
    c = abrir(pasta)
    base = lambda: {A, B, C}  # noqa: E731
    for quem in (A, B):
        chamadas.inscrever(pasta, c.id, quem, base_de=base, hoje="2026-12-01")
    # A deve documento; B está completo; C nem se inscreveu.
    quadro = {CHAVE: {A: True, B: False, C: True}}
    chamadas.anotar_avisos(pasta, "convite", c.id, [C],
                           ainda_na_base=lambda cpfs: set(cpfs))
    longe = Correio()
    avisar(pasta, longe, quadro, hoje="2026-12-10")
    checa(longe.aos_filiados() == [], f"lembrou a dez dias do prazo: {longe.para()}")
    perto = Correio()
    r = avisar(pasta, perto, quadro, hoje="2026-12-16")
    # (C, convidada e não inscrita, recebe o OUTRO lembrete — o de quem não
    # se inscreveu. Aqui interessa o de quem deve documento.)
    dos_documentos = lambda c: sorted(d for d, a, _ in c.idos if "documentos" in a)  # noqa: E731
    checa(dos_documentos(perto) == [EMAILS[A]] and r["lembretes"] == 1,
          f"o lembrete foi para quem não devia: {perto.para()} {r}")
    _, assunto, corpo = next(x for x in perto.idos if "documentos" in x[1])
    checa("20/12/2026" in assunto + corpo and "STJ, Tema 1" in corpo and A not in assunto + corpo,
          f"o lembrete: {assunto} / {corpo}")
    amanha = Correio()
    avisar(pasta, amanha, quadro, hoje="2026-12-17")
    checa(amanha.idos == [], "lembrou duas vezes do mesmo prazo")
    # PRORROGADA: é outro prazo, e ele ganha o lembrete dele.
    chamadas.prorrogar(pasta, c.id, "2026-12-30", hoje="2026-12-17")
    avisar(pasta, amanha, quadro, hoje="2026-12-18")
    checa(amanha.idos == [], "lembrou longe do prazo novo")
    avisar(pasta, amanha, quadro, hoje="2026-12-27")
    checa(dos_documentos(amanha) == [EMAILS[A]], f"o prazo novo não teve lembrete: {amanha.para()}")
    depois = Correio()
    avisar(pasta, depois, quadro, hoje="2026-12-31")
    checa(depois.idos == [], "lembrou depois do prazo")
    print("  ok     só quem se inscreveu e deve documento, uma vez por prazo")


TESTES.append(teste_o_lembrete_perto_do_prazo)


def teste_o_escritorio_recebe_o_resumo_dos_inscritos():
    secao("o resumo ao escritório")
    pasta = pasta_nova()
    c = abrir(pasta)
    base = lambda: {A, B, C}  # noqa: E731
    quadro = {CHAVE: {}}
    nada = Correio()
    avisar(pasta, nada, quadro)
    checa(nada.idos == [], "avisou o escritório sem inscrito nenhum")
    chamadas.inscrever(pasta, c.id, A, base_de=base, hoje="2026-12-01")
    chamadas.inscrever(pasta, c.id, B, base_de=base, hoje="2026-12-01")
    correio = Correio()
    r = avisar(pasta, correio, quadro)
    checa(correio.para() == ["adv@exemplo-a.invalid"] and r["escritorios"] == 1,
          f"o escritório não recebeu o resumo: {correio.para()} {r}")
    _, assunto, corpo = correio.idos[0]
    checa("2 novos inscritos" in assunto + corpo and "STJ, Tema 1" in corpo
          and not any(x in assunto + corpo for x in (A, B)),
          f"o resumo: {assunto} / {corpo}")
    de_novo = Correio()
    avisar(pasta, de_novo, quadro)
    checa(de_novo.idos == [], "repetiu o resumo sem inscrito novo")
    # Quem saiu não conta; o próximo resumo é só do que entrou depois.
    chamadas.sair(pasta, c.id, A)
    chamadas.inscrever(pasta, c.id, C, base_de=base, hoje="2026-12-02")
    avisar(pasta, de_novo, quadro, hoje="2026-12-02")
    checa(len(de_novo.idos) == 1 and "1 novo inscrito" in de_novo.idos[0][1] + de_novo.idos[0][2]
          and "2 inscritos" in de_novo.idos[0][2],
          f"o segundo resumo: {de_novo.idos}")
    # O CORREIO FALHOU: não anota, e o resumo sai na próxima.
    chamadas.inscrever(pasta, c.id, A, base_de=base, hoje="2026-12-03")
    r = avisar(pasta, Correio(falha_para={"*"}), quadro, hoje="2026-12-03")
    checa(r["falharam"] >= 1, f"a falha do resumo não foi contada: {r}")
    volta = Correio()
    avisar(pasta, volta, quadro, hoje="2026-12-03")
    checa(len(volta.idos) == 1, "o resumo que falhou não saiu na rodada seguinte")
    print("  ok     contagem do que é novo, sem nome; falhou, sai depois")


TESTES.append(teste_o_escritorio_recebe_o_resumo_dos_inscritos)


def teste_quem_foi_convidado_e_nao_se_inscreveu_e_lembrado_uma_vez():
    """30/11/2026. O convite sai uma vez, e quem não abriu aquele e-mail
    perde o prazo sem saber. Perto do fim, quem foi convidado e ainda não se
    inscreveu recebe UM lembrete — e só um por prazo."""
    secao("o lembrete a quem não se inscreveu")
    pasta = pasta_nova()
    c = abrir(pasta)
    quadro = {CHAVE: {A: False, B: False, C: False, D: False}}
    avisar(pasta, Correio(), quadro, hoje="2026-12-01")        # os convites
    chamadas.inscrever(pasta, c.id, A, base_de=lambda: {A, B, C, D}, hoje="2026-12-02")
    quadro_depois = {CHAVE: {A: False, B: False, D: False}}   # C deixou de ser alcançada

    longe = Correio()
    r = avisar(pasta, longe, quadro_depois, hoje="2026-12-10")
    checa(longe.aos_filiados() == [] and r["ultimas"] == 0, f"lembrou longe do prazo: {longe.para()}")
    perto = Correio()
    r = avisar(pasta, perto, quadro_depois, hoje="2026-12-16")
    # A já se inscreveu; C não é mais alcançada; D não tem e-mail. Sobra B.
    checa(sorted(d for d, _, _ in perto.aos_filiados()) == [EMAILS[B]] and r["ultimas"] == 1,
          f"o lembrete foi para quem não devia: {perto.para()} {r}")
    _, assunto, corpo = perto.aos_filiados()[0]
    checa("20/12/2026" in assunto + corpo and "STJ, Tema 1" in corpo
          and "não precisa fazer nada" in corpo and "você se enquadra" not in corpo.lower()
          and not any(x in assunto + corpo for x in (A, B, C, D)),
          f"o texto do lembrete: {assunto} / {corpo}")
    de_novo = Correio()
    avisar(pasta, de_novo, quadro_depois, hoje="2026-12-17")
    checa(de_novo.aos_filiados() == [], "LEMBROU DUAS VEZES quem não se inscreveu")
    # PRORROGADA: o prazo novo tem o lembrete dele.
    chamadas.prorrogar(pasta, c.id, "2026-12-30", hoje="2026-12-17")
    avisar(pasta, de_novo, quadro_depois, hoje="2026-12-27")
    checa(sorted(d for d, _, _ in de_novo.aos_filiados()) == [EMAILS[B]],
          f"o prazo novo não teve lembrete: {de_novo.para()}")

    # CONVIDADO HOJE não é lembrado hoje: seriam dois e-mails seguidos.
    pasta = pasta_nova()
    abrir(pasta, hoje="2026-12-17")
    junto = Correio()
    r = avisar(pasta, junto, {CHAVE: {A: False}}, hoje="2026-12-17")
    checa(len(junto.aos_filiados()) == 1 and r["convites"] == 1 and r["ultimas"] == 0,
          f"convidou e lembrou na mesma rodada: {[a for _, a, _ in junto.idos]}")
    amanha = Correio()
    r = avisar(pasta, amanha, {CHAVE: {A: False}}, hoje="2026-12-18")
    checa(r["ultimas"] == 1, f"no dia seguinte ao convite, perto do prazo, não lembrou: {r}")

    # É ENVIO EM MASSA: para quando o tempo acaba, e continua depois.
    pasta = pasta_nova()
    c = abrir(pasta)
    muitos = {cpf(300 + n): False for n in range(20)}
    emails = {k: f"q{n}@exemplo.invalid" for n, k in enumerate(sorted(muitos))}
    def rodar(correio, hoje, **mais):
        return convocacao.avisar(
            pasta, sindicato="S", onde="o portal", correio=correio, quadro={CHAVE: muitos},
            email_de=emails.get, ainda_na_base=lambda cpfs: set(cpfs), hoje=hoje, **mais)
    rodar(Correio(), "2026-12-01")
    conta = iter(range(1000))
    primeiro = Correio()
    r = rodar(primeiro, "2026-12-16", acabou=lambda: next(conta) >= 8, lote=3)
    checa(0 < len(primeiro.idos) < 20 and r["restam"] == 20 - len(primeiro.idos),
          f"o lembrete em massa não parou no tempo: {len(primeiro.idos)} {r}")
    segundo = Correio()
    r = rodar(segundo, "2026-12-16")
    checa(len(primeiro.idos) + len(segundo.idos) == 20 and not set(primeiro.para()) & set(segundo.para())
          and r["restam"] == 0, f"não continuou de onde parou: {r}")
    print("  ok     só quem foi convidado antes e não entrou; uma vez por prazo; com freio")


TESTES.append(teste_quem_foi_convidado_e_nao_se_inscreveu_e_lembrado_uma_vez)


def teste_o_passo_conta_o_tempo_do_proprio_envio():
    """30/11/2026, medido: com a pausa SOMADA ao tempo de cada envio, "2 por
    segundo" virava bem menos com um servidor de e-mail de verdade, e 40 mil
    convites não cabiam nas voltas do dia. O passo é o intervalo entre o
    COMEÇO de um envio e o do seguinte."""
    secao("o passo do envio")
    pasta = pasta_nova()
    abrir(pasta)
    relogio = [0.0]
    dormidas = []

    class Lento(Correio):
        def enviar_mensagem(self, destino, assunto, corpo):
            relogio[0] += 0.3            # o servidor de e-mail leva 0,3 s
            super().enviar_mensagem(destino, assunto, corpo)

    def dormir(s):
        dormidas.append(round(s, 3))
        relogio[0] += s

    avisar(pasta, Lento(), {CHAVE: {A: False, B: False, C: False}}, pausa=0.5,
           relogio=lambda: relogio[0], dormir=dormir)
    checa(dormidas == [0.2, 0.2], f"a pausa não descontou o tempo do envio: {dormidas}")
    # ENVIO MAIS LENTO QUE O PASSO: não dorme, e não dorme negativo.
    pasta = pasta_nova()
    abrir(pasta)
    dormidas.clear()
    avisar(pasta, Lento(), {CHAVE: {A: False, B: False}}, pausa=0.1,
           relogio=lambda: relogio[0], dormir=dormir)
    checa(dormidas == [], f"dormiu com o envio já mais lento que o passo: {dormidas}")
    print("  ok     o intervalo é entre começos; envio lento não soma pausa")


TESTES.append(teste_o_passo_conta_o_tempo_do_proprio_envio)


def teste_quem_nao_quer_os_avisos_nao_recebe():
    """30/11/2026. O convite e os lembretes são do sindicato para o filiado
    dele, mas quem diz "não quero receber" tem de ser atendido — e pode
    mudar de ideia. A escolha é da pessoa, e sai com o apagamento."""
    secao("não quero receber")
    pasta = pasta_nova()
    c = abrir(pasta)
    base = lambda: {A, B, C}  # noqa: E731
    checa(chamadas.nao_querem(pasta) == set(), "alguém já nasce sem querer")
    checa(chamadas.preferir(pasta, B, receber=False, base_de=base) is True
          and chamadas.preferir(pasta, B, receber=False, base_de=base) is False
          and chamadas.nao_querem(pasta) == {B}, "dizer que não quer")
    try:
        chamadas.preferir(pasta, D, receber=False, base_de=base)
        checa(False, "guardou a preferência de quem não é da base")
    except chamadas.Recusada:
        pass
    quadro = {CHAVE: {A: False, B: False}}
    correio = Correio()
    r = avisar(pasta, correio, quadro, hoje="2026-12-01")
    checa(correio.para() == [EMAILS[A]] and r["convites"] == 1 and r["sem_email"] == 0,
          f"CONVIDOU QUEM DISSE QUE NÃO QUER: {correio.para()} {r}")
    checa("Minhas ações" in correio.idos[0][2] and "não receber" in correio.idos[0][2],
          f"o convite não diz como parar de receber: {correio.idos[0][2]}")
    # NEM O LEMBRETE de quem não se inscreveu, nem o de documentos.
    chamadas.preferir(pasta, A, receber=False, base_de=base)
    chamadas.inscrever(pasta, c.id, C, base_de=base, hoje="2026-12-02")
    chamadas.preferir(pasta, C, receber=False, base_de=base)
    perto = Correio()
    avisar(pasta, perto, {CHAVE: {A: False, B: False, C: True}}, hoje="2026-12-16")
    checa(perto.aos_filiados() == [], f"LEMBROU QUEM DISSE QUE NÃO QUER: {perto.para()}")
    # MUDOU DE IDEIA: volta a receber.
    chamadas.preferir(pasta, B, receber=True, base_de=base)
    volta = Correio()
    avisar(pasta, volta, quadro, hoje="2026-12-03")
    checa([d for d, _, _ in volta.aos_filiados()] == [EMAILS[B]], f"voltou a querer e não recebeu: {volta.para()}")
    # O APAGAMENTO leva a preferência junto.
    chamadas.remover_pessoa(pasta, A)
    checa(A not in (pasta / chamadas.ARQUIVO).read_text("utf-8") and A not in chamadas.nao_querem(pasta),
          "a preferência de quem foi apagado ficou no arquivo")
    print("  ok     quem não quer não recebe nenhum dos três; volta atrás; sai com o apagamento")


TESTES.append(teste_quem_nao_quer_os_avisos_nao_recebe)


def teste_achados_da_revisao_de_seguranca():
    """Revisão independente de 30/11/2026."""
    secao("a revisão de segurança")
    # 1. QUEM PEDIU PARA SAIR DURANTE A RODADA NÃO RECEBE. A fila é montada
    # no começo e o envio leva horas: a base é conferida de novo antes de
    # CADA lote, e não só na hora de anotar.
    pasta = pasta_nova()
    abrir(pasta)
    muitos = {cpf(400 + n): False for n in range(9)}
    emails = {k: f"r{n}@exemplo.invalid" for n, k in enumerate(sorted(muitos))}
    saiu = sorted(muitos)[7]
    conferencias = []

    def ainda(cpfs):
        conferencias.append(list(cpfs))
        # Depois do primeiro lote, uma pessoa do terceiro é apagada.
        return set(cpfs) - ({saiu} if len(conferencias) > 1 else set())

    correio = Correio()
    convocacao.avisar(pasta, sindicato="S", onde="o portal", correio=correio,
                      quadro={CHAVE: muitos}, email_de=emails.get, ainda_na_base=ainda,
                      hoje="2026-12-01", lote=3)
    checa(emails[saiu] not in correio.para() and len(correio.idos) == 8,
          f"MANDOU E-MAIL A QUEM JÁ TINHA SIDO APAGADO: {len(correio.idos)} idos")

    # 2. O LEMBRETE DE DOCUMENTOS TEM O MESMO FREIO do convite: anota por
    # lote, para no tempo e não insiste com o correio fora.
    pasta = pasta_nova()
    c = abrir(pasta)
    base = lambda: set(muitos)  # noqa: E731
    for k in muitos:
        chamadas.inscrever(pasta, c.id, k, base_de=base, hoje="2026-12-01")
    devem = {CHAVE: {k: True for k in muitos}}
    def rodar(correio, **mais):
        return convocacao.avisar(pasta, sindicato="S", onde="o portal", correio=correio, quadro=devem,
                                 email_de=emails.get, ainda_na_base=lambda cpfs: set(cpfs),
                                 hoje="2026-12-16", **mais)
    conta = iter(range(1000))
    primeiro = Correio()
    r = rodar(primeiro, acabou=lambda: next(conta) >= 4, lote=2)
    dos_filiados = lambda c: [d for d, _, _ in c.idos if d in emails.values()]  # noqa: E731
    checa(0 < len(dos_filiados(primeiro)) < 9 and r["restam"] > 0,
          f"o lembrete de documentos não parou no tempo: {len(dos_filiados(primeiro))} {r}")
    checa(len(chamadas.lembrados(pasta, c.id, c.ate)) == len(dos_filiados(primeiro)),
          "o que saiu antes de parar não ficou anotado: seria mandado de novo")
    segundo = Correio()
    rodar(segundo)
    checa(len(dos_filiados(primeiro)) + len(dos_filiados(segundo)) == 9
          and not set(dos_filiados(primeiro)) & set(dos_filiados(segundo)),
          "o lembrete de documentos repetiu ou deixou alguém")
    pasta = pasta_nova()
    c = abrir(pasta)
    for k in muitos:
        chamadas.inscrever(pasta, c.id, k, base_de=base, hoje="2026-12-01")
    r = rodar(Correio(falha_para={"*"}))
    checa(r["falharam"] <= convocacao.FALHAS_SEGUIDAS + 1, f"insistiu com o correio fora: {r}")

    # 6. O RESUMO E A RODADA anotam com a trava do apagamento: sem ela, o
    # apagamento que reescreve o arquivo no mesmo instante perde a linha.
    import inspect
    for f in (chamadas.anotar_resumo, chamadas.anotar_rodada):
        checa("TRAVA_DO_APAGAMENTO" in inspect.getsource(f), f"{f.__name__} escreve sem a trava")
    print("  ok     confere a base antes de cada lote; o lembrete tem freio; anota com a trava")


TESTES.append(teste_achados_da_revisao_de_seguranca)


def main() -> int:
    print("=" * 70)
    print("CONVOCAÇÃO — os avisos por e-mail da inscrição com data limite")
    print("=" * 70)
    for teste in TESTES:
        try:
            teste()
        except Exception as exc:  # noqa: BLE001
            falhas.append(f"{teste.__name__}: levantou "
                          f"{type(exc).__name__}: {exc}")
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
