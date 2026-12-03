"""
As teses de UM sindicato, com o alcance na base dele — e o aviso das
novidades a quem decide.

`nucleo/teses.py` sabe listar as teses de um catálogo e simular quem cada uma
alcança. Aqui isso é juntado com a base de um sindicato, para as três
superfícies que mostram a mesma coisa: o painel do escritório, o painel da
diretoria e o e-mail da manhã. Uma função só, para os três darem o mesmo
número.

O AVISO É DIÁRIO E NÃO REPETE: cada novidade é avisada uma vez, e o que já
foi avisado fica em `teses_avisadas.json`, na pasta do sindicato. E é
cartão-postal, como os outros: tribunal, tema e contagens — nunca nome.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib

from nucleo import entendimentos, teses

from . import (banco, conferidas, deposito, escritorios, fichas, rol,
               substituidos, tribunais)

AVISADAS = "teses_avisadas.json"


def da_entidade(ent, raiz: pathlib.Path, *, banco_url: str = "",
                ambiente: dict | None = None,
                hoje: str | None = None, base=None) -> dict:
    """`{"teses": [...], "novidades": [...]}` deste sindicato. Só contagens.

    O ALCANCE É SIMULAÇÃO: quantos poderiam SE a tese fosse conferida.

    `base` é `(registros, lidos)` de quem JÁ buscou a base inteira e não
    quer que ela seja buscada de novo.
    """
    catalogo = conferidas.para_simular(ent, raiz, ambiente)
    pasta = ent.pasta(raiz)
    if base is not None:
        registros, lidos = base
    elif banco_url:
        registros = banco.base(banco_url, ent.apelido)
        lidos = banco.fatos_lidos_da_entidade(banco_url, ent.apelido)
    else:
        registros, lidos = deposito.ler_diario(pasta), None
    lista = teses.do_catalogo(catalogo)
    alcance = teses.impacto(
        catalogo, registros, lidos_por_cpf=lidos,
        rol_por_cpf=substituidos.por_cpf(pasta),
        fichas_por_cpf=fichas.por_cpf(pasta))
    conferida = {t.id: t.conferida for t in lista}
    hoje = hoje or dt.datetime.now(dt.UTC).date().isoformat()
    do_tribunal = _lido_dos_tribunais(catalogo, raiz)
    saida = {
        "teses": [{
            "id": t.id, "tipo": t.tipo, "rotulo": t.rotulo,
            "tribunal": t.tribunal, "situacao": t.situacao, "data": t.data,
            "questao": t.questao, "tese": t.tese, "fonte": t.fonte,
            "conferida": t.conferida, **alcance[t.id],
            "criterios": list(t.criterios), "condicoes": list(t.condicoes),
            **({"no_tribunal": do_tribunal[t.id]} if t.id in do_tribunal else {}),
        } for t in lista],
        "novidades": [{
            "id": n.id, "evento": n.evento, "data": n.data,
            "rotulo": n.rotulo,
            "frase": teses.frase_da_novidade(
                n, sindicato=ent.nome,
                poderiam=alcance[n.id]["poderiam"],
                dependem=alcance[n.id]["dependem"],
                conferida=conferida[n.id]),
        } for n in teses.novidades(lista, hoje=hoje)],
    }

    # O QUE O TRIBUNAL JULGOU E O CATÁLOGO AINDA NÃO REGISTRA. A novidade
    # nasce da leitura do arquivo oficial — mas SEM número de quem "poderia":
    # esse número depende de a tese ser lida e conferida por advogado, e o
    # catálogo ainda trata o tema como pendente. Diz-se o que se sabe: foi
    # julgado, e tantas pessoas são da carreira que ele alcança.
    ja = {(n["id"], n["evento"]) for n in saida["novidades"]}
    agora = dt.date.fromisoformat(hoje[:10])
    por_id = {t.id: t for t in lista}
    for tid, nt in do_tribunal.items():
        if not (nt["diverge"] and nt["decidido"] and nt["julgado_em"]):
            continue
        if (tid, "julgado") in ja:
            continue
        try:
            passou = agora - dt.date.fromisoformat(nt["julgado_em"])
        except ValueError:
            continue
        if not dt.timedelta(0) <= passou <= dt.timedelta(
                days=teses.DIAS_DE_NOVIDADE):
            continue
        t = por_id[tid]
        # A NOTÍCIA DO TEMA PASSA A SER O JULGAMENTO. A afetação de doze dias
        # atrás, que o catálogo ainda anunciava, sai: duas notícias do mesmo
        # tema lado a lado, uma dizendo "vai julgar" e outra "julgou", é o
        # tipo de tela que ninguém sabe em qual acreditar.
        saida["novidades"] = [n for n in saida["novidades"] if n["id"] != tid]
        da_carreira = alcance[tid]["poderiam"] + alcance[tid]["dependem"]
        tema = t.rotulo.split(", ", 1)[-1]
        dia = nt["julgado_em"]
        saida["novidades"].append({
            "id": tid, "evento": "julgado", "data": dia, "rotulo": t.rotulo,
            "do_tribunal": True,
            "frase": (
                f"O {t.tribunal} julgou o {tema} em "
                f"{dia[8:10]}/{dia[5:7]}/{dia[:4]}, segundo o arquivo oficial "
                f"do tribunal. No {ent.nome}, "
                f"{'1 pessoa é' if da_carreira == 1 else f'{da_carreira} pessoas são'} "
                "da carreira que ele alcança. O catálogo ainda não registra "
                "o julgamento: o alcance só é calculado depois que um "
                "advogado conferir a tese."),
        })
    saida["novidades"].sort(key=lambda n: n["data"], reverse=True)
    saida["radar"] = _radar(catalogo, raiz, hoje)
    return saida


def _radar(catalogo, raiz: pathlib.Path, hoje: str) -> list[dict]:
    """Temas novos, fora do catálogo deste sindicato, que podem interessar.

    O STJ e o STF são olhados para todo mundo. O tribunal de mentira só para quem o
    cita no catálogo — isto é, só para a demonstração.
    """
    citados = {(e.tribunal.strip(), str(e.tema).strip())
               for e in catalogo.entendimentos}
    onde = {"STJ", "STF", *tribunais.FONTES_DO_BNP.values()} | (
        {tribunais.DE_EXEMPLO}
                      if any(t == tribunais.DE_EXEMPLO for t, _ in citados)
                      else set())
    achados: list[dict] = []
    for tribunal in sorted(onde):
        leitura = tribunais.carregar(raiz, tribunal)
        if leitura is not None:
            achados += tribunais.radar(
                leitura.temas, fora_do_catalogo_de=citados, hoje=hoje,
                vistos=tribunais.vistos(raiz, tribunal))
    return sorted(achados, key=lambda a: a["data"], reverse=True)


def _lido_dos_tribunais(catalogo, raiz: pathlib.Path) -> dict[str, dict]:
    """id do tema -> o que o tribunal diz dele hoje, para os temas do
    catálogo cujo tribunal tem leitura guardada. Não altera o catálogo: põe
    o fato do tribunal AO LADO do que o catálogo declara, e diz se batem."""
    saida: dict[str, dict] = {}
    leituras: dict[str, tribunais.Leitura | None] = {}
    for e in catalogo.entendimentos:
        tribunal, numero = e.tribunal.strip(), str(e.tema).strip()
        if not numero or not tribunais.tem_fonte(tribunal):
            continue
        if tribunal not in leituras:
            leituras[tribunal] = tribunais.carregar(raiz, tribunal)
        leitura = leituras[tribunal]
        if leitura is None:
            continue
        lido = next((t for t in leitura.temas if t.numero == numero), None)
        achados = tribunais.confrontar(
            [{"tribunal": tribunal, "tema": numero, "situacao": e.situacao,
              "julgado_em": e.julgado_em, "afetado_em": e.afetado_em}],
            leitura.temas)
        saida[e.id] = {
            "situacao": lido.situacao_no_tribunal if lido else "",
            "decidido": bool(lido and lido.situacao in ("julgado", "transitado")),
            "julgado_em": lido.julgado_em if lido else "",
            "afetado_em": lido.afetado_em if lido else "",
            # A TESE COMO O TRIBUNAL PUBLICOU. Vai AO LADO da do catálogo:
            # a do catálogo é a que um advogado conferiu, e esta não a troca.
            "tese": lido.tese if lido else "",
            "lido_em": leitura.lido_em,
            "fonte": leitura.fonte,
            "diverge": bool(achados),
            "frase": achados[0].frase if achados else "",
        }
    return saida


def pessoas_da_tese(ent, raiz: pathlib.Path, tese_id: str, *,
                    banco_url: str = "",
                    ambiente: dict | None = None) -> list[dict] | None:
    """Quem esta tese alcança na base deste sindicato: `[{cpf, nome, como}]`.
    `None` se a tese não é do catálogo dele. Quem chama decide QUEM pode ver
    QUAIS nomes — aqui sai a lista inteira."""
    catalogo = conferidas.para_simular(ent, raiz, ambiente)
    if tese_id not in {t.id for t in teses.do_catalogo(catalogo)}:
        return None
    pasta = ent.pasta(raiz)
    if banco_url:
        registros = banco.base(banco_url, ent.apelido)
        lidos = banco.fatos_lidos_da_entidade(banco_url, ent.apelido)
    else:
        registros, lidos = deposito.ler_diario(pasta), None
    return teses.alcancadas(
        catalogo, registros, tese_id, lidos_por_cpf=lidos,
        rol_por_cpf=substituidos.por_cpf(pasta),
        fichas_por_cpf=fichas.por_cpf(pasta))


def _ja_avisadas(pasta: pathlib.Path) -> set[str]:
    try:
        return set(json.loads((pasta / AVISADAS).read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return set()


def mensagem(sindicato: str, frases: list[str]) -> tuple[str, str]:
    """(assunto, corpo) do aviso da manhã."""
    quantas = ("1 novidade" if len(frases) == 1
               else f"{len(frases)} novidades")
    corpo = (f"Bom dia. Há {quantas} nos tribunais para o {sindicato}:\n\n"
             + "\n\n".join(f"- {f}" for f in frases)
             + "\n\nOs números são uma simulação: quantas pessoas teriam o "
               "caminho aberto se a tese for conferida por advogado. Nada "
               "muda para o filiado antes disso.\n\nA lista das teses e o "
               "alcance de cada uma estão no portal do sindicato. Este "
               "aviso não traz o nome nem os dados de ninguém.\n")
    return f"{sindicato}: {quantas} nos tribunais", corpo


def avisar_novidades(ent, raiz: pathlib.Path, *, correio, banco_url: str = "",
                     ambiente: dict | None = None,
                     hoje: str | None = None) -> dict:
    """Avisa por e-mail as novidades que ainda não foram avisadas: a quem é
    de cada escritório contratado, e aos gestores do sindicato.

    Devolve `{novas, avisados, falharam}`. Só marca como avisada a novidade
    cujo e-mail saiu para ALGUÉM — a que não saiu é tentada na rodada
    seguinte.
    """
    pasta = ent.pasta(raiz)
    todas = da_entidade(ent, raiz, banco_url=banco_url, ambiente=ambiente,
                        hoje=hoje)["novidades"]
    vistas = _ja_avisadas(pasta)
    novas = [n for n in todas
             if f"{n['id']}|{n['evento']}|{n['data']}" not in vistas]
    resultado = {"novas": len(novas), "avisados": 0, "falharam": 0}
    if not novas:
        return resultado
    destinos = {email for e in escritorios.cadastrados(pasta)
                for email in e.pessoas.values()}
    try:
        destinos |= set(rol.carregar_gestores(pasta).por_cpf.values())
    except (rol.RolAusente, ValueError):
        pass
    assunto, corpo = mensagem(ent.nome, [n["frase"] for n in novas])
    for destino in sorted(d for d in destinos if d):
        try:
            correio.enviar_mensagem(destino, assunto, corpo)
            resultado["avisados"] += 1
        except Exception:  # noqa: BLE001 — a conta volta para quem chama
            resultado["falharam"] += 1
    if resultado["avisados"]:
        vistas |= {f"{n['id']}|{n['evento']}|{n['data']}" for n in novas}
        (pasta / AVISADAS).write_text(
            json.dumps(sorted(vistas), ensure_ascii=False), encoding="utf-8")
    return resultado
