#!/usr/bin/env python3
"""
TEMA NOVO VIRA TESE ACOMPANHADA — pelo advogado do escritório, pelo portal.

O radar mostra temas dos tribunais que o catálogo não acompanha. Até aqui,
"interessa" só avisava quem opera o servidor, e o tema entrava no catálogo
por um arquivo no repositório. Decidido em 01/12/2026: o advogado do
escritório parceiro inclui o tema para o sindicato, com os critérios que ELE
escreve, e a máquina passa a dizer quem a tese alcançaria.

1. Só se inclui tema que o tribunal PUBLICA (está na leitura guardada), que
   não está cancelado e que o catálogo ainda não traz.
2. A questão, a tese, a situação e as datas vêm DO TRIBUNAL, a cada leitura
   — o advogado não redige a tese. Ele escreve os CRITÉRIOS e escolhe a
   carreira, entre as que o sindicato contratou.
3. Os critérios são sobre a tese, não sobre uma pessoa: sem CPF, e-mail ou
   número de processo.
4. Nasce NÃO CONFERIDA: aparece para o escritório e para o sindicato como
   simulação. O filiado só vê depois que o advogado conferir — e, se o
   tribunal mudar a tese, a conferência cai.
5. É de cada sindicato. Quem incluiu retira; o sindicato também. Escritório
   que sai do cadastro leva o tema junto.
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "tests"))

URL = os.environ.get("PROTOCOL_DATABASE_URL", "").strip()
if not URL:
    print("PULADO: defina PROTOCOL_DATABASE_URL (a base vem do banco). "
          "Suíte pulada não está testada.")
    raise SystemExit(0)

import testes_escritorios as tesc  # noqa: E402
import testes_espelho as te  # noqa: E402

from nucleo import entendimentos  # noqa: E402
from servidor import conferidas, temas_incluidos as ti, tribunais  # noqa: E402

falhas: list[str] = []
TESTES: list = []
AFRFB = "Auditor-Fiscal da Receita Federal do Brasil"


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)


def teste(f):
    TESTES.append(f)
    return f


def catalogo():
    return entendimentos.carregar_categorias(
        entendimentos.PASTA_PADRAO, ("auditor-fiscal-receita-federal",))


def tema(numero="9001", situacao="julgado", tese="Tese de exemplo, fictícia.", **mais):
    return tribunais.TemaLido(
        tribunal="STJ", numero=numero, situacao=situacao,
        situacao_no_tribunal={"julgado": "Acórdão Publicado", "afetado": "Afetado",
                              "cancelado": "Cancelado"}.get(situacao, situacao),
        afetado_em="2026-09-01", julgado_em="2026-11-20" if situacao == "julgado" else "",
        publicado_em="", questao="Questão de exemplo sobre servidores (fictícia).",
        tese=tese if situacao == "julgado" else "", **mais)


def leitura(raiz, temas):
    tribunais.guardar(raiz, "STJ", temas, lido_em="2026-12-01T06:00:00+00:00",
                      fonte="arquivo de teste")


def cenario(temas=None):
    raiz = pathlib.Path(tempfile.mkdtemp(prefix="temas-"))
    leitura(raiz, temas if temas is not None else [tema(), tema("9002", "afetado"),
                                                   tema("9003", "cancelado")])
    return raiz, tesc.pasta_nova()


def incluir(pasta, raiz, numero="9001", escritorio="exemplo-a", criterios=("servidor aposentado",),
            categoria=AFRFB):
    return ti.incluir(pasta, raiz, catalogo(), tribunal="STJ", numero=numero,
                      categoria=categoria, criterios=list(criterios), escritorio=escritorio)


def _recusa(fazer) -> str:
    try:
        fazer()
    except ti.Recusado as e:
        return str(e) or "recusou"
    return ""


@teste
def o_tema_incluido_entra_no_catalogo_do_sindicato_com_o_texto_do_tribunal():
    raiz, pasta = cenario()
    incluir(pasta, raiz)
    cat = ti.aplicar(catalogo(), pasta, raiz)
    novo = next((e for e in cat.entendimentos if e.id == "STJ-T9001"), None)
    checa(novo is not None, "o tema incluído não entrou no catálogo do sindicato")
    if novo is None:
        return
    checa(novo.tese == "Tese de exemplo, fictícia." and novo.situacao == "julgado"
          and novo.julgado_em == "2026-11-20" and novo.questao.startswith("Questão de exemplo"),
          f"a tese e as datas não são as do tribunal: {novo}")
    checa(novo.criterios == ("servidor aposentado",) and novo.categoria == AFRFB
          and novo.trilha == "ajuizar" and novo.fonte and not novo.esta_homologado,
          f"critérios, carreira, trilha, fonte ou conferência errados: {novo}")
    checa(len(catalogo().entendimentos) + 1 == len(cat.entendimentos),
          "mexeu no catálogo de todos, ou duplicou")
    # NÃO CONFERIDA: nasce simulação. E conferível, porque tem tese e fonte.
    checa(conferidas.impedimentos(cat, "STJ-T9001") == [], "não dá para conferir o tema incluído")


@teste
def so_o_que_o_tribunal_publica_e_o_catalogo_nao_traz():
    raiz, pasta = cenario()
    checa(_recusa(lambda: incluir(pasta, raiz, "7777")), "incluiu tema que o tribunal não publica")
    checa(_recusa(lambda: incluir(pasta, raiz, "9003")), "incluiu tema cancelado")
    leitura(raiz, [tema("1169")])
    checa(_recusa(lambda: incluir(pasta, raiz, "1169")), "incluiu tema que o catálogo já traz")
    leitura(raiz, [tema()])
    checa(_recusa(lambda: incluir(pasta, raiz, escritorio="nao-existe")),
          "escritório fora do cadastro incluiu tema")
    checa(_recusa(lambda: incluir(pasta, raiz, categoria="Carreira Que O Sindicato Não Contratou")),
          "incluiu para carreira que o sindicato não contratou")
    checa(_recusa(lambda: ti.incluir(pasta, raiz, catalogo(), tribunal="../x", numero="1",
                                     categoria=AFRFB, criterios=["x"], escritorio="exemplo-a")),
          "aceitou tribunal fora da forma")


@teste
def o_tribunal_e_um_dos_que_a_maquina_le_inclusive_o_da_demonstracao():
    """O tribunal de mentira da demonstração tem nome por extenso. A primeira
    versão só aceitava sigla, e a demonstração recusava a inclusão."""
    import dataclasses

    raiz, pasta = cenario()
    de_exemplo = dataclasses.replace(tema("9003", "julgado"), tribunal=tribunais.DE_EXEMPLO)
    tribunais.guardar(raiz, tribunais.DE_EXEMPLO, [de_exemplo],
                      lido_em="2026-12-01T06:00:00+00:00", fonte="arquivo de teste")
    ti.incluir(pasta, raiz, catalogo(), tribunal=tribunais.DE_EXEMPLO, numero="9003",
               categoria=AFRFB, criterios=["x"], escritorio="exemplo-a")
    novo = ti.aplicar(catalogo(), pasta, raiz).entendimentos[-1]
    checa(novo.id == "EXEMPLO-T9003" and novo.tribunal == tribunais.DE_EXEMPLO,
          f"o id do tema de exemplo: {novo.id!r}")
    checa(_recusa(lambda: ti.incluir(pasta, raiz, catalogo(), tribunal="TRIBUNAL QUE NAO LEMOS",
                                     numero="1", categoria=AFRFB, criterios=["x"],
                                     escritorio="exemplo-a")),
          "aceitou tribunal que a máquina não lê")


@teste
def a_leitura_do_stf_busca_a_tese_dos_temas_incluidos():
    """O STF publica a tese numa página por tema, e a leitura diária só
    busca a dos temas ACOMPANHADOS. Tema incluído pelo portal é acompanhado:
    sem isto, ficaria para sempre sem tese — e sem poder ser conferido."""
    import dataclasses

    raiz = pathlib.Path(tempfile.mkdtemp(prefix="temas-"))
    tribunais.guardar(raiz, "STF", [dataclasses.replace(tema("1500"), tribunal="STF")],
                      lido_em="2026-12-01T06:00:00+00:00", fonte="arquivo de teste")
    leitura(raiz, [tema()])
    um, outro = raiz / "sind-um", raiz / "sind-outro"
    for pasta in (um, outro):
        pasta.mkdir()
        (pasta / "escritorios.json").write_text(
            __import__("json").dumps(tesc.CADASTRO, ensure_ascii=False), encoding="utf-8")
    checa(ti.acompanhados_em_todos(raiz, "STF") == set(), "inventou tema acompanhado")
    ti.incluir(um, raiz, catalogo(), tribunal="STF", numero="1500", categoria=AFRFB,
               criterios=["x"], escritorio="exemplo-a")
    ti.incluir(outro, raiz, catalogo(), tribunal="STJ", numero="9001", categoria=AFRFB,
               criterios=["x"], escritorio="exemplo-a")
    checa(ti.acompanhados_em_todos(raiz, "STF") == {"1500"}
          and ti.acompanhados_em_todos(raiz, "STJ") == {"9001"},
          f"os temas incluídos não entram na lista do que se acompanha: "
          f"{ti.acompanhados_em_todos(raiz, 'STF')}")
    ti.retirar(um, "STF", "1500", escritorio=None)
    checa(ti.acompanhados_em_todos(raiz, "STF") == set(), "retirado e ainda acompanhado")


@teste
def o_advogado_poe_condicoes_que_a_maquina_aplica():
    """DECISÃO DE 02/12/2026. Além dos critérios em texto, o advogado marca
    condições de uma lista fechada (situação e datas), e a máquina passa a
    separar sozinha quem cumpre de quem não cumpre."""
    raiz, pasta = cenario()
    ti.incluir(pasta, raiz, catalogo(), tribunal="STJ", numero="9001", categoria=AFRFB,
               criterios=["x"], escritorio="exemplo-a",
               condicoes={"situacao": ["aposentado", "pensionista"],
                          "aposentadoria_ate": "2003-12-31", "ingresso_ate": ""})
    novo = ti.aplicar(catalogo(), pasta, raiz).entendimentos[-1]
    checa(novo.condicoes == (("aposentadoria_ate", "2003-12-31"),
                             ("situacao", "aposentado,pensionista")),
          f"as condições não chegaram à entrada: {novo.condicoes}")
    ti.retirar(pasta, "STJ", "9001", escritorio=None)
    for ruim, por_que in (({"situacao": ["desempregado"]}, "situação fora da lista"),
                          ({"aposentadoria_ate": "31/12/2003"}, "data fora do formato"),
                          ({"cor": "azul"}, "condição que não existe"),
                          ({"ingresso_desde": "2000-01-01", "ingresso_ate": "1999-01-01"},
                           "intervalo invertido"),
                          ("texto", "condições que não são um conjunto")):
        checa(_recusa(lambda r=ruim: ti.incluir(
            pasta, raiz, catalogo(), tribunal="STJ", numero="9001", categoria=AFRFB,
            criterios=["x"], escritorio="exemplo-a", condicoes=r)), f"aceitou {por_que}")
    # SÓ CONDIÇÕES, sem critério em texto, também serve: há contra o que conferir.
    ti.incluir(pasta, raiz, catalogo(), tribunal="STJ", numero="9001", categoria=AFRFB,
               criterios=[], escritorio="exemplo-a", condicoes={"situacao": ["ativo"]})
    checa(ti.aplicar(catalogo(), pasta, raiz).entendimentos[-1].condicoes
          == (("situacao", "ativo"),), "condição sem critério em texto foi recusada")


@teste
def tema_da_tnu_e_de_trf_tambem_se_inclui():
    """03/12/2026: a máquina passou a ler a TNU e os TRFs pelo banco do CNJ.
    O nome do tribunal leva a espécie ("TRF4 (IRDR)"), e o id não leva
    espaço nem parêntese."""
    import dataclasses

    raiz, pasta = cenario()
    for trib, numero, esperado in (("TNU", "401", "TNU-T401"), ("TRF4 (IRDR)", "12", "TRF4IRDR-T12")):
        tribunais.guardar(raiz, trib, [dataclasses.replace(tema(numero), tribunal=trib,
                                                           julgado_em="", afetado_em="")],
                          lido_em="2026-12-03T06:00:00+00:00", fonte=tribunais.FONTE_DO_BNP)
        ti.incluir(pasta, raiz, catalogo(), tribunal=trib, numero=numero, categoria=AFRFB,
                   criterios=["x"], escritorio="exemplo-a")
        novo = next((e for e in ti.aplicar(catalogo(), pasta, raiz).entendimentos if e.id == esperado), None)
        checa(novo is not None and novo.tribunal == trib and "Banco Nacional de Precedentes" in novo.fonte
              and novo.situacao == "julgado" and conferidas.impedimentos(ti.aplicar(catalogo(), pasta, raiz), esperado) == [],
              f"{trib} {numero}: {novo}")


@teste
def os_criterios_sao_sobre_a_tese_e_nao_sobre_uma_pessoa():
    raiz, pasta = cenario()
    for ruim, por_que in (
            ([], "sem critério nenhum"),
            (["  "], "critério vazio"),
            (["x" * (ti.TAMANHO_DO_CRITERIO + 1)], "critério comprido demais"),
            (["a"] * (ti.CRITERIOS_NO_MAXIMO + 1), "critérios demais"),
            (["falar com fulano@exemplo.invalid"], "e-mail"),
            (["CPF 111.444.777-35"], "CPF"),
            (["o processo 0010391-24.2006.4.01.3400"], "número de processo"),
            (["linha\nquebrada"], "quebra de linha")):
        checa(_recusa(lambda r=ruim: incluir(pasta, raiz, criterios=r)), f"aceitou {por_que}")
    incluir(pasta, raiz, criterios=["aposentado até 31/12/2003", "com paridade"])
    checa(ti.aplicar(catalogo(), pasta, raiz).entendimentos[-1].criterios
          == ("aposentado até 31/12/2003", "com paridade"), "os critérios bons não ficaram")


@teste
def o_tema_acompanha_o_tribunal_e_a_conferencia_cai_se_a_tese_muda():
    raiz, pasta = cenario([tema("9002", "afetado")])
    incluir(pasta, raiz, "9002")
    cat = ti.aplicar(catalogo(), pasta, raiz)
    e = cat.entendimentos[-1]
    checa(e.situacao == "afetado" and e.pendente and conferidas.impedimentos(cat, e.id),
          "tema ainda não julgado pôde ser conferido")
    # O TRIBUNAL JULGA: a entrada muda sozinha na leitura seguinte.
    leitura(raiz, [tema("9002", "julgado")])
    cat = ti.aplicar(catalogo(), pasta, raiz)
    checa(cat.entendimentos[-1].situacao == "julgado" and not cat.entendimentos[-1].pendente,
          "o julgamento no tribunal não chegou à entrada")
    conferidas.conferir(pasta, cat, "STJ-T9002", escritorio="exemplo-a")
    checa("STJ-T9002" in conferidas.vigentes(pasta, cat), "não conferiu")
    # O TRIBUNAL MUDA A REDAÇÃO DA TESE: ninguém conferiu o texto novo.
    leitura(raiz, [tema("9002", "julgado", tese="Tese com outra redação (fictícia).")])
    cat = ti.aplicar(catalogo(), pasta, raiz)
    checa("STJ-T9002" not in conferidas.vigentes(pasta, cat),
          "A CONFERÊNCIA SOBREVIVEU À MUDANÇA DA TESE NO TRIBUNAL")
    # SUMIU DA LEITURA (ou foi cancelado): a entrada sai, em vez de afirmar de memória.
    leitura(raiz, [tema("9002", "cancelado")])
    checa(all(e.id != "STJ-T9002" for e in ti.aplicar(catalogo(), pasta, raiz).entendimentos),
          "tema cancelado no tribunal continuou no catálogo do sindicato")


@teste
def retirar_e_incluir_de_novo_nao_ressuscita_a_conferencia():
    """REVISÃO DE 02/12/2026. A conferência é da impressão digital da
    entrada. Retirado o tema e incluído de novo com o mesmo texto, a
    impressão era a mesma — e a conferência antiga voltava a valer, sem
    ninguém conferir e sem aviso ao sindicato."""
    raiz, pasta = cenario()
    incluir(pasta, raiz)
    cat = ti.aplicar(catalogo(), pasta, raiz)
    conferidas.conferir(pasta, cat, "STJ-T9001", escritorio="exemplo-a")
    ti.retirar(pasta, "STJ", "9001", escritorio=None)
    import time
    time.sleep(1.1)
    incluir(pasta, raiz)
    cat = ti.aplicar(catalogo(), pasta, raiz)
    checa("STJ-T9001" not in conferidas.vigentes(pasta, cat),
          "A CONFERÊNCIA VOLTOU A VALER depois de retirar e incluir de novo")


@teste
def criterio_nao_e_lugar_de_contato():
    raiz, pasta = cenario()
    for ruim in ("mande os documentos para https://exemplo.invalid/x", "fale no wa.me/5511999998888",
                 "ligue (11) 99999-8888", "site www.exemplo.invalid", "zap 11999998888"):
        checa(_recusa(lambda r=ruim: incluir(pasta, raiz, criterios=[r])), f"aceitou contato no critério: {ruim}")
    incluir(pasta, raiz, criterios=["aposentado até 31/12/2003, nos termos da Lei n. 8.627/1993, art. 3º"])


@teste
def situacao_que_a_maquina_nao_conhece_nao_vira_vai_ser_julgado():
    """REVISÃO DE 02/12/2026. Tudo o que não era "julgado" virava "afetado",
    inclusive "desafetado" — e a tela dizia que o tribunal ia julgar."""
    raiz, pasta = cenario([tema("9005", "outra")])
    incluir(pasta, raiz, "9005")
    e = ti.aplicar(catalogo(), pasta, raiz).entendimentos[-1]
    checa(e.situacao == "a_conferir" and e.pendente, f"situação desconhecida virou {e.situacao!r}")


@teste
def o_escritorio_nao_inclui_e_retira_em_laco():
    raiz, pasta = cenario()
    for _ in range(ti.ATOS_POR_DIA // 2):
        incluir(pasta, raiz)
        ti.retirar(pasta, "STJ", "9001", escritorio="exemplo-a")
    checa(_recusa(lambda: incluir(pasta, raiz)), "o escritório incluiu e retirou sem limite no dia")


@teste
def quem_incluiu_retira_o_sindicato_tambem_e_escritorio_que_sai_leva_o_tema():
    raiz, pasta = cenario()
    incluir(pasta, raiz)
    checa(_recusa(lambda: ti.retirar(pasta, "STJ", "9001", escritorio="exemplo-b")),
          "um escritório retirou o tema do outro")
    checa(ti.retirar(pasta, "STJ", "9001", escritorio="exemplo-a") is True
          and len(ti.aplicar(catalogo(), pasta, raiz).entendimentos) == len(catalogo().entendimentos),
          "retirado e ainda no catálogo")
    incluir(pasta, raiz)
    checa(ti.retirar(pasta, "STJ", "9001", escritorio=None) is True, "o sindicato não retirou")
    incluir(pasta, raiz)
    from servidor import escritorios
    escritorios.retirar(pasta, "exemplo-a", quem="teste")
    checa(len(ti.aplicar(catalogo(), pasta, raiz).entendimentos) == len(catalogo().entendimentos),
          "o escritório saiu do cadastro e o tema dele continuou")


@teste
def pelas_portas_o_advogado_inclui_e_ve_quem_o_tema_alcanca():
    entidade = "demo-tema-1"
    cliente, ent, raiz = te._servidor(entidade)
    te._cadastrar_escritorios(ent, raiz)
    te._cadastrar_com_titulo(cliente, te.A, entidade)
    leitura(raiz, [tema()])
    adv_a = lambda: te._de(cliente, te.ADV_A, entidade)  # noqa: E731
    adv_b = lambda: te._de(cliente, te.ADV_B, entidade)  # noqa: E731
    g = lambda: te._gestor(cliente, entidade)  # noqa: E731
    fil = lambda: te._de(cliente, te.A, entidade)  # noqa: E731
    rota = f"/api/entidade/{entidade}/escritorio/temas"
    pedido = {"ato": "incluir", "tribunal": "STJ", "numero": "9001",
              "categoria": AFRFB, "criterios": ["servidor da carreira, ativo ou aposentado"],
              "condicoes": {"situacao": ["ativo", "aposentado"]}}

    # O TAMANHO DA CARREIRA vai junto da visão do escritório, para o radar.
    visao = cliente.get("/api/escritorio/casos", headers=adv_a()).json()
    daqui = next(x for x in visao["sindicatos"] if x["entidade"] == entidade)
    checa(any(c["categoria"] == AFRFB and c["total"] >= 1 for c in daqui.get("carreiras") or [])
          and te.A not in str(daqui.get("carreiras")),
          f"a visão do escritório não traz o tamanho da carreira: {daqui.get('carreiras')}")
    checa(cliente.post(rota, json=pedido).status_code == 401
          and cliente.post(rota, json=pedido, headers=fil()).status_code == 403
          and cliente.post(rota, json=pedido, headers=g()).status_code == 403,
          "quem não é do escritório incluiu tema")
    checa(cliente.post(rota, json={**pedido, "numero": "7777"}, headers=adv_a()).status_code == 422,
          "incluiu tema que o tribunal não publica")
    r = cliente.post(rota, json=pedido, headers=adv_a())
    checa(r.status_code == 200 and r.json()["id"] == "STJ-T9001", f"incluir: {r.status_code} {r.text[:200]}")

    def teses(cab):
        return {t["id"]: t for t in cliente.get(
            f"/api/entidade/{entidade}/teses", headers=cab).json()["teses"]}

    checa("aposentado" in " ".join(teses(g())["STJ-T9001"].get("condicoes") or [])
          and teses(g())["STJ-T9001"].get("criterios") == ["servidor da carreira, ativo ou aposentado"],
          f"a lista não mostra os critérios e as condições: {teses(g()).get('STJ-T9001')}")
    for cab, quem in ((adv_a(), "o escritório"), (g(), "o gestor")):
        t = teses(cab).get("STJ-T9001")
        checa(t is not None and t["conferida"] is False and t["tese"] == "Tese de exemplo, fictícia."
              and t["poderiam"] + t["dependem"] >= 1 and t.get("incluida_por") == "Escritório de Exemplo A (fictício)",
              f"{quem} não vê o tema incluído com o alcance: {t}")
    checa(teses(adv_a())["STJ-T9001"]["pode_retirar"] is True
          and teses(adv_b())["STJ-T9001"]["pode_retirar"] is False,
          "a tela não diz quem pode retirar o tema")
    # A LISTA DE PESSOAS do tema novo abre como a das outras teses.
    checa(cliente.get(f"/api/entidade/{entidade}/teses/STJ-T9001/pessoas", headers=g()).status_code == 200,
          "a lista de pessoas do tema incluído não abre")
    # O FILIADO NÃO VÊ NADA do tema enquanto ele não for conferido (revisão
    # de 02/12/2026): nem a oportunidade, nem a resposta de uma condição,
    # nem o texto que o advogado escreveu. Até lá é simulação, para o
    # escritório e para o sindicato.
    def do_filiado():
        return [o for o in cliente.get("/api/minhas-acoes", headers=fil()).json()["oportunidades"]
                if o["referencia"] == "STJ-T9001"]
    checa(do_filiado() == [],
          f"O FILIADO VIU UM TEMA INCLUÍDO E NÃO CONFERIDO: {do_filiado()}")
    r = cliente.post(f"/api/entidade/{entidade}/teses/conferir", headers=adv_a(),
                     json={"id": "STJ-T9001", "ato": "conferir"})
    checa(r.status_code == 200 and len(do_filiado()) == 1,
          f"conferido, o filiado continua sem ver: {r.status_code} {do_filiado()}")
    # CONFERIR DE NOVO não grava nem avisa de novo.
    from servidor import conferidas as conf
    antes = (ent.pasta(raiz) / conf.ARQUIVO).read_text("utf-8")
    cliente.post(f"/api/entidade/{entidade}/teses/conferir", headers=adv_a(),
                 json={"id": "STJ-T9001", "ato": "conferir"})
    checa((ent.pasta(raiz) / conf.ARQUIVO).read_text("utf-8") == antes,
          "conferir o que já está conferido gravou outra linha")
    # E A INSCRIÇÃO pode ser proposta para ele.
    opcoes = cliente.get(f"/api/entidade/{entidade}/escritorio/chamadas", headers=adv_a()).json()["opcoes"]
    checa(any(x["referencia"] == "STJ-T9001" for x in opcoes),
          "não dá para propor inscrição para o tema incluído")
    # RETIRAR: o outro escritório não; o sindicato sim.
    retirar = {"ato": "retirar", "tribunal": "STJ", "numero": "9001"}
    checa(cliente.post(rota, json=retirar, headers=adv_b()).status_code == 422,
          "um escritório retirou o tema do outro")
    r = cliente.post(f"/api/entidade/{entidade}/temas", json=retirar, headers=g())
    checa(r.status_code == 200 and "STJ-T9001" not in teses(g()),
          f"o sindicato não retirou: {r.status_code} {r.text[:120]}")
    # É DE CADA SINDICATO.
    cliente.post(rota, json=pedido, headers=adv_a())
    cliente2, ent2, raiz2 = te._servidor("demo-tema-2")
    te._cadastrar_escritorios(ent2, raiz2)
    leitura(raiz2, [tema()])
    outro = cliente2.get("/api/entidade/demo-tema-2/teses",
                         headers=te._gestor(cliente2, "demo-tema-2")).json()["teses"]
    checa(all(t["id"] != "STJ-T9001" for t in outro), "INCLUIR NUM SINDICATO INCLUIU NO OUTRO")


def main() -> int:
    print("=" * 70)
    print("TEMAS INCLUÍDOS — do radar para a lista de teses, pelo advogado")
    print("=" * 70)
    for t in TESTES:
        try:
            t()
        except Exception as exc:  # noqa: BLE001
            import traceback
            falhas.append(f"{t.__name__}: levantou {type(exc).__name__}: {exc} "
                          f"@ {traceback.extract_tb(exc.__traceback__)[-1].lineno}")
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
