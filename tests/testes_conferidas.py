#!/usr/bin/env python3
"""
QUEM MARCA A TESE COMO CONFERIDA É O ADVOGADO DO ESCRITÓRIO, PELO PORTAL.

Decidido em 01/12/2026. O catálogo diz o que a máquina acompanha e com que
critérios; "conferida" é o que separa o que o ADVOGADO vê (quem poderia, se
a tese valesse) do que o FILIADO lê ("você pode"). Até aqui a marca morava
num arquivo do repositório, mudada por quem opera o servidor. Agora:

1. Quem confere é uma pessoa de um escritório parceiro DAQUELE sindicato.
   Uma AÇÃO, só o escritório que cuida dela. Gestor e filiado não conferem.
2. A conferência vale para O TEXTO QUE FOI LIDO. Se a entrada do catálogo
   mudar (tese, critérios, período), a conferência cai sozinha.
3. Entrada que não tem de onde afirmar não se confere: sem fonte, sem a
   tese transcrita, ação sem período — a mesma recusa do carregamento.
4. É de cada sindicato: conferir aqui não confere no vizinho.
5. Quem conferiu desfaz; o sindicato também, porque quem fala com o filiado
   é ele. Escritório que sai do cadastro leva a conferência junto.
6. Enquanto não conferida, o filiado continua sem permissão. Conferida, a
   resposta dele muda — e o gestor é avisado.
"""
from __future__ import annotations

import dataclasses
import os
import sys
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
from servidor import conferidas as conf  # noqa: E402

falhas: list[str] = []
TESTES: list = []


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)


def teste(f):
    TESTES.append(f)
    return f


def catalogo():
    return entendimentos.carregar_categorias(
        entendimentos.PASTA_PADRAO, ("auditor-fiscal-receita-federal",))


def pasta_com_escritorios():
    """Dois escritórios; o A cuida da GIFA-2006."""
    cadastro = {"escritorios": [
        {**tesc.CADASTRO["escritorios"][0], "acoes": ["GIFA-2006"]},
        {**tesc.CADASTRO["escritorios"][1], "acoes": []},
    ]}
    return tesc.pasta_nova(cadastro)


def _recusa(fazer) -> str:
    try:
        fazer()
    except conf.Recusada as e:
        return str(e) or "recusou"
    return ""


@teste
def conferida_pelo_escritorio_vale_para_o_motor():
    pasta, cat = pasta_com_escritorios(), catalogo()
    checa(not conf.aplicar(cat, pasta).acoes[0].esta_homologado
          and conf.vigentes(pasta, cat) == {}, "nasceu conferida")
    conf.conferir(pasta, cat, "GIFA-2006", escritorio="exemplo-a")
    depois = conf.aplicar(cat, pasta)
    checa(next(a for a in depois.acoes if a.id == "GIFA-2006").esta_homologado,
          "conferida pelo escritório e o motor não sabe")
    checa(not any(e.esta_homologado for e in depois.entendimentos),
          "conferir uma entrada conferiu outra")
    checa(not cat.acoes[0].esta_homologado, "mexeu no catálogo de todos")
    visto = conf.vigentes(pasta, cat)["GIFA-2006"]
    checa(visto["escritorio"] == "exemplo-a" and visto["quando"], f"{visto}")


@teste
def so_quem_cuida_da_acao_confere_e_so_o_que_tem_de_onde_afirmar():
    pasta, cat = pasta_com_escritorios(), catalogo()
    checa(_recusa(lambda: conf.conferir(pasta, cat, "GIFA-2006", escritorio="exemplo-b")),
          "o escritório que NÃO cuida da ação a conferiu")
    checa(_recusa(lambda: conf.conferir(pasta, cat, "GIFA-2006", escritorio="nao-existe")),
          "escritório fora do cadastro conferiu")
    checa(_recusa(lambda: conf.conferir(pasta, cat, "NAO-EXISTE", escritorio="exemplo-a")),
          "conferiu o que não está no catálogo")
    # TEMA: qualquer escritório parceiro deste sindicato.
    conf.conferir(pasta, cat, "STJ-T1169", escritorio="exemplo-b")
    checa("STJ-T1169" in conf.vigentes(pasta, cat), "o tema não ficou conferido")
    # SEM TESE NÃO SE CONFERE — e a recusa diz por quê.
    motivo = _recusa(lambda: conf.conferir(pasta, cat, "STJ-T1302", escritorio="exemplo-a"))
    checa("tese" in motivo, f"conferiu tema sem tese fixada: {motivo!r}")
    checa(conf.impedimentos(cat, "STJ-T1302") and not conf.impedimentos(cat, "STJ-T1169"),
          "os impedimentos não dizem o que dá e o que não dá para conferir")


@teste
def a_conferencia_e_do_texto_que_foi_lido():
    pasta, cat = pasta_com_escritorios(), catalogo()
    conf.conferir(pasta, cat, "STJ-T1169", escritorio="exemplo-a")
    mudado = dataclasses.replace(cat, entendimentos=tuple(
        dataclasses.replace(e, tese=e.tese + " (redação nova)")
        if e.id == "STJ-T1169" else e for e in cat.entendimentos))
    checa("STJ-T1169" not in conf.vigentes(pasta, mudado)
          and not any(e.esta_homologado for e in conf.aplicar(mudado, pasta).entendimentos),
          "A CONFERÊNCIA SOBREVIVEU À MUDANÇA DO TEXTO CONFERIDO")
    checa("STJ-T1169" in conf.vigentes(pasta, cat), "caiu sem o texto mudar")


@teste
def quem_conferiu_desfaz_e_escritorio_que_sai_leva_a_conferencia():
    pasta, cat = pasta_com_escritorios(), catalogo()
    conf.conferir(pasta, cat, "STJ-T1169", escritorio="exemplo-a")
    checa(_recusa(lambda: conf.desfazer(pasta, "STJ-T1169", escritorio="exemplo-b")),
          "um escritório desfez a conferência do outro")
    conf.desfazer(pasta, "STJ-T1169", escritorio="exemplo-a")
    checa(conf.vigentes(pasta, cat) == {}, "desfeita e ainda vale")
    conf.conferir(pasta, cat, "STJ-T1169", escritorio="exemplo-a")
    conf.desfazer(pasta, "STJ-T1169", escritorio=None)      # o sindicato
    checa(conf.vigentes(pasta, cat) == {}, "o sindicato não conseguiu desfazer")
    conf.conferir(pasta, cat, "STJ-T1169", escritorio="exemplo-a")
    from servidor import escritorios
    escritorios.retirar(pasta, "exemplo-a", quem="teste")
    checa(conf.vigentes(pasta, cat) == {},
          "o escritório saiu do cadastro e a conferência dele continuou valendo")


@teste
def pelas_portas_o_advogado_confere_e_a_resposta_do_filiado_muda():
    from servidor import remetente

    entidade = "demo-conf-1"
    cliente, ent, raiz = te._servidor(entidade)
    te._cadastrar_escritorios(ent, raiz)
    te._cadastrar_com_titulo(cliente, te.A, entidade)
    adv_a = lambda: te._de(cliente, te.ADV_A, entidade)  # noqa: E731
    adv_b = lambda: te._de(cliente, te.ADV_B, entidade)  # noqa: E731
    g = lambda: te._gestor(cliente, entidade)  # noqa: E731
    fil = lambda: te._de(cliente, te.A, entidade)  # noqa: E731
    rota = f"/api/entidade/{entidade}/teses/conferir"
    pedido = {"id": "GIFA-2006", "ato": "conferir"}

    def da_gifa(cab):
        return {t["id"]: t for t in cliente.get(
            f"/api/entidade/{entidade}/teses", headers=cab).json()["teses"]}["GIFA-2006"]

    def do_filiado():
        o = [o for o in cliente.get("/api/minhas-acoes", headers=fil()).json()["oportunidades"]
             if o["referencia"] == "GIFA-2006"][0]
        return o["veredicto"], " ".join(o.get("motivos") or []) + " ".join(
            str(f) for f in (o.get("falta") or []))

    antes = da_gifa(adv_a())
    checa(antes["conferida"] is False and antes["pode_conferir"] is True
          and da_gifa(adv_b())["pode_conferir"] is False
          and da_gifa(g())["pode_conferir"] is False,
          f"a tela não diz quem pode conferir: {antes}")
    veredicto, texto = do_filiado()
    checa(veredicto != "PODE" and "homolog" in texto,
          f"O FILIADO TEM PERMISSÃO SEM A TESE CONFERIDA: {veredicto} {texto[:160]}")

    checa(cliente.post(rota, json=pedido).status_code == 401
          and cliente.post(rota, json=pedido, headers=fil()).status_code == 403
          and cliente.post(rota, json=pedido, headers=g()).status_code == 403,
          "quem não é do escritório conferiu a tese")
    checa(cliente.post(rota, json=pedido, headers=adv_b()).status_code == 422,
          "o escritório que não cuida da ação a conferiu")
    checa(cliente.post(rota, json={"id": "STJ-T1302", "ato": "conferir"},
                       headers=adv_a()).status_code == 422,
          "conferiu tema sem tese fixada")

    idos = []
    original = remetente.ParaArquivo.enviar_mensagem
    remetente.ParaArquivo.enviar_mensagem = (
        lambda self, destino, assunto, corpo: idos.append((destino, assunto + " " + corpo)))
    try:
        r = cliente.post(rota, json=pedido, headers=adv_a())
        checa(r.status_code == 200 and r.json()["conferida"] is True,
              f"conferir: {r.status_code} {r.text[:200]}")
        checa(any(d == "gestor@exemplo.org" for d, _ in idos),
              f"o gestor não foi avisado da conferência: {[d for d, _ in idos]}")
    finally:
        remetente.ParaArquivo.enviar_mensagem = original

    depois = da_gifa(g())
    checa(depois["conferida"] is True
          and depois["conferida_por"] == "Escritório de Exemplo A (fictício)",
          f"a tela não mostra quem conferiu: {depois}")
    veredicto, texto = do_filiado()
    checa("homolog" not in texto,
          f"conferida, e o filiado ainda lê que falta a homologação: {texto[:200]}")

    # DESFAZER: o outro escritório não; o sindicato sim.
    desfazer = {"id": "GIFA-2006", "ato": "desfazer"}
    checa(cliente.post(rota, json=desfazer, headers=adv_b()).status_code == 422,
          "um escritório desfez a conferência do outro")
    r = cliente.post(rota, json=desfazer, headers=g())
    checa(r.status_code == 200 and r.json()["conferida"] is False,
          f"o sindicato não desfez: {r.status_code} {r.text[:160]}")
    checa("homolog" in do_filiado()[1], "desfeita, e o filiado continua com a permissão")

    # É DE CADA SINDICATO.
    cliente2, ent2, raiz2 = te._servidor("demo-conf-2")
    te._cadastrar_escritorios(ent2, raiz2)
    cliente.post(rota, json=pedido, headers=adv_a())
    outro = {t["id"]: t for t in cliente2.get(
        "/api/entidade/demo-conf-2/teses",
        headers=te._gestor(cliente2, "demo-conf-2")).json()["teses"]}["GIFA-2006"]
    checa(outro["conferida"] is False, "CONFERIR NUM SINDICATO CONFERIU NO OUTRO")


def main() -> int:
    print("=" * 70)
    print("CONFERIDAS — o advogado do escritório marca a tese, pelo portal")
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
