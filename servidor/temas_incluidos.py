"""
TEMA NOVO VIRA TESE ACOMPANHADA — incluído pelo advogado, pelo portal.

O radar (`tribunais.radar`) mostra temas dos tribunais que o catálogo não
acompanha. Até 01/12/2026, incluir um deles era editar um arquivo do
repositório. Decidido nesse dia: o advogado do escritório parceiro inclui o
tema PARA O SINDICATO, pela tela dele, e a máquina passa a dizer quem a
tese alcançaria.

O QUE CADA UM ESCREVE:

- **O tribunal** escreve a questão, a tese, a situação e as datas. Elas são
  lidas da leitura guardada A CADA VEZ que o catálogo é montado — a entrada
  acompanha o tribunal sozinha, e ninguém redige tese aqui.
- **O advogado** escolhe a carreira (entre as que o sindicato contratou) e
  escreve os CRITÉRIOS: as condições da tese, para conferir caso a caso.
  São sobre a tese, nunca sobre uma pessoa — sem CPF, e-mail ou número de
  processo.

O QUE A MÁQUINA FAZ COM ISSO: a entrada vira um entendimento da trilha
"ajuizar" no catálogo DESTE sindicato. O motor a oferece a quem é da
carreira e não tem ação própria, com a nota "enquadramento a conferir
contra <critérios>". É uma régua larga, de propósito: os critérios são
texto para gente ler, e a máquina não finge que os aplica.

AS TRAVAS:

1. Só o que o tribunal publica hoje, não cancelado, e que o catálogo não
   traz. Sumiu da leitura ou foi cancelado: a entrada sai sozinha.
2. Nasce NÃO CONFERIDA (`conferidas.py`): simulação para o escritório e o
   sindicato; o filiado não vê permissão. Mudou a tese no tribunal, a
   conferência cai — a impressão digital da entrada mudou.
3. É de cada sindicato. Quem incluiu retira; o sindicato também.
   Escritório que sai do cadastro leva o tema junto.

O ARQUIVO (`temas_incluidos.jsonl`) é uma linha por ato, sem CPF.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import pathlib
import re

from nucleo import entendimentos

from . import deposito, escritorios, tribunais

ARQUIVO = "temas_incluidos.jsonl"
TRAVA = ".temas_incluidos.trava"
CRITERIOS_NO_MAXIMO = 6
TAMANHO_DO_CRITERIO = 240
#: Temas que um escritório mantém incluídos num sindicato. Cada um é
#: avaliado contra a base inteira a cada retrato.
TEMAS_NO_MAXIMO = 30

#: Inclusões e retiradas por escritório por dia, neste sindicato. Cada ato
#: avisa o gestor e refaz a conta da base inteira: mais que isto não é
#: trabalho de advogado, é laço (revisão de 02/12/2026).
ATOS_POR_DIA = 20

_NUMERO = re.compile(r"^[0-9]{1,5}$")
#: Nem endereço, nem telefone: o critério chega à tela do filiado depois de
#: conferido, e não é lugar de mandar ninguém para fora do portal.
_CONTATO = re.compile(
    r"https?://|www\.|\b[\w-]+\.(?:com|br|me|net|org|io|app|ly)\b"
    r"|\d{8,}|\(?\d{2}\)?\s?9?\d{4}[-\s]\d{4}", re.IGNORECASE)
#: O que não cabe num critério: e-mail, onze dígitos seguidos ou com a
#: pontuação de CPF, e a forma de um número de processo.
_DE_PESSOA = re.compile(
    r"@|\d{3}\.?\d{3}\.?\d{3}-?\d{2}|\d{7}-?\d{2}\.?\d{4}\.?\d\.?\d{2}\.?\d{4}")


class Recusado(ValueError):
    """O pedido não pode ser atendido, e a mensagem diz por quê."""


def _agora() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _atos_de_hoje(pasta: pathlib.Path, escritorio: str) -> int:
    hoje = _agora()[:10]
    return sum(1 for r in _linhas(pasta)
               if r.get("escritorio") == escritorio
               and str(r.get("quando") or "")[:10] == hoje)


def _dentro_do_dia(pasta: pathlib.Path, escritorio: str) -> None:
    if _atos_de_hoje(pasta, escritorio) >= ATOS_POR_DIA:
        raise Recusado("este escritório já incluiu e retirou temas demais "
                       "hoje neste sindicato; tente amanhã")


def ident(tribunal: str, numero: str) -> str:
    """"STJ-T1169". O tribunal de mentira da demonstração tem nome por
    extenso; no id entra a chave curta dele, a mesma do arquivo da leitura."""
    return f"{tribunais._CHAVE_DO_ARQUIVO.get(tribunal, tribunal)}-T{numero}"


def _linhas(pasta: pathlib.Path) -> list[dict]:
    caminho = pasta / ARQUIVO
    if not caminho.is_file():
        return []
    saida = []
    for bruta in caminho.read_text(encoding="utf-8").split("\n"):
        try:
            r = json.loads(bruta)
        except json.JSONDecodeError:
            continue
        if isinstance(r, dict):
            saida.append(r)
    return saida


def vigentes(pasta: pathlib.Path) -> dict[tuple[str, str], dict]:
    """(tribunal, número) -> a inclusão que vale: o último ato é "incluido"
    e o escritório continua no cadastro."""
    ultimas: dict[tuple[str, str], dict] = {}
    for r in _linhas(pasta):
        ultimas[(str(r.get("tribunal") or ""), str(r.get("numero") or ""))] = r
    parceiros = {e.id for e in escritorios.cadastrados(pasta)}
    return {k: r for k, r in ultimas.items()
            if r.get("ato") == "incluido" and r.get("escritorio") in parceiros}


def _condicoes(brutas) -> tuple[tuple[str, str], ...]:
    """As condições que a máquina aplica (`entendimentos.CONDICOES`), como
    vieram da tela: `{"situacao": [...], "aposentadoria_ate": "AAAA-MM-DD"}`.
    Valor vazio é "sem esta condição". A conferência é a do catálogo."""
    if brutas in (None, ""):
        return ()
    if not isinstance(brutas, dict):
        raise Recusado("as condições vieram fora da forma")
    pares = []
    for chave, valor in brutas.items():
        if isinstance(valor, (list, tuple)):
            valor = ",".join(str(v).strip() for v in valor if str(v).strip())
        valor = str(valor or "").strip()
        if valor:
            pares.append((str(chave), valor))
    pares = tuple(sorted(pares))
    erros = entendimentos._conferir_condicoes(
        entendimentos.Entendimento(id="a condição", condicoes=pares))
    if erros:
        raise Recusado("; ".join(e.split(": ", 1)[-1] for e in erros))
    return pares


def _criterios(brutos, *, pode_vazio: bool = False) -> tuple[str, ...]:
    if not isinstance(brutos, (list, tuple)):
        raise Recusado("diga os critérios, um por linha")
    limpos = [" ".join(str(c).split(" ")).strip() for c in brutos]
    if any("\n" in c or "\r" in c for c in limpos):
        raise Recusado("cada critério é uma linha só")
    limpos = [c for c in limpos if c]
    if not limpos and pode_vazio:
        return ()
    if not limpos:
        raise Recusado("escreva ao menos um critério: sem ele a máquina não "
                       "tem contra o que dizer que alguém se enquadra")
    if len(limpos) > CRITERIOS_NO_MAXIMO:
        raise Recusado(f"no máximo {CRITERIOS_NO_MAXIMO} critérios")
    for c in limpos:
        if len(c) > TAMANHO_DO_CRITERIO:
            raise Recusado(f"cada critério tem até {TAMANHO_DO_CRITERIO} "
                           f"caracteres")
        if _DE_PESSOA.search(c):
            raise Recusado("o critério é sobre a tese, não sobre uma pessoa: "
                           "sem CPF, e-mail ou número de processo")
        if _CONTATO.search(c):
            raise Recusado("o critério não leva endereço de site nem "
                           "telefone")
    return tuple(limpos)


def _do_tribunal(raiz: pathlib.Path, tribunal: str, numero: str):
    """O tema na leitura guardada, ou `None` (não lido, não existe)."""
    # LISTA FECHADA: só tribunal de que a máquina tem leitura. O nome que
    # vem do pedido não compõe caminho nenhum.
    if not tribunais.tem_fonte(tribunal) or not _NUMERO.fullmatch(
            numero or ""):
        return None
    try:
        leitura = tribunais.carregar(raiz, tribunal)
    except (ValueError, KeyError, TypeError, OSError):
        return None
    if leitura is None:
        return None
    return next((t for t in leitura.temas if t.numero == numero), None)


def incluir(pasta: pathlib.Path, raiz: pathlib.Path, catalogo, *,
            tribunal: str, numero: str, categoria: str, criterios,
            escritorio: str, condicoes=None) -> dict:
    if escritorios.por_id(pasta, escritorio) is None:
        raise Recusado("este escritório não está no cadastro do sindicato")
    lido = _do_tribunal(raiz, tribunal, numero)
    if lido is None:
        raise Recusado("este tema não está na leitura que temos do tribunal")
    if lido.situacao == "cancelado":
        raise Recusado("este tema foi cancelado pelo tribunal")
    if any((e.tribunal.strip(), str(e.tema).strip()) == (tribunal, numero)
           for e in catalogo.entendimentos):
        raise Recusado("este tema já é acompanhado para este sindicato")
    if categoria not in catalogo.categorias:
        raise Recusado("escolha uma das carreiras que este sindicato "
                       "contratou")
    aplicadas = _condicoes(condicoes)
    registro = {"ato": "incluido", "tribunal": tribunal, "numero": numero,
                "categoria": categoria,
                # Com condição marcada já há contra o que conferir: o
                # critério em texto deixa de ser obrigatório.
                "criterios": list(_criterios(criterios,
                                             pode_vazio=bool(aplicadas))),
                "condicoes": [list(par) for par in aplicadas],
                "escritorio": escritorio, "quando": _agora()}
    with deposito.travada(pasta, TRAVA):
        _dentro_do_dia(pasta, escritorio)
        ja = vigentes(pasta)
        if (tribunal, numero) in ja:
            raise Recusado("este tema já é acompanhado para este sindicato")
        if sum(1 for r in ja.values()
               if r.get("escritorio") == escritorio) >= TEMAS_NO_MAXIMO:
            raise Recusado("este escritório já acompanha temas demais neste "
                           "sindicato; retire algum antes de incluir outro")
        deposito.anexar_com_fsync(
            pasta / ARQUIVO,
            json.dumps(registro, ensure_ascii=False, sort_keys=True) + "\n")
    return registro


def retirar(pasta: pathlib.Path, tribunal: str, numero: str, *,
            escritorio: str | None) -> bool:
    """Tira o tema. `escritorio=None` é o SINDICATO retirando."""
    with deposito.travada(pasta, TRAVA):
        atual = vigentes(pasta).get((tribunal, numero))
        if atual is None:
            return False
        if escritorio is not None and atual.get("escritorio") != escritorio:
            raise Recusado("quem retira o tema é o escritório que o incluiu, "
                           "ou o sindicato")
        if escritorio is not None:
            _dentro_do_dia(pasta, escritorio)
        deposito.anexar_com_fsync(
            pasta / ARQUIVO,
            json.dumps({"ato": "retirado", "tribunal": tribunal,
                        "numero": numero, "escritorio": escritorio or "",
                        "quando": _agora()},
                       ensure_ascii=False, sort_keys=True) + "\n")
    return True


def acompanhados_em_todos(raiz: pathlib.Path, tribunal: str) -> set[str]:
    """Os números dos temas DESTE tribunal que algum sindicato tem incluído.

    É para a leitura diária (`ferramentas/ler_tribunais.py`): o STF publica
    a tese numa página por tema, e só se busca a dos temas acompanhados.
    Só o número sai daqui — é fato público, e de sindicato nenhum.
    """
    numeros: set[str] = set()
    for arquivo in pathlib.Path(raiz).glob(f"*/{ARQUIVO}"):
        try:
            valem = vigentes(arquivo.parent)
        except (OSError, ValueError):
            continue
        numeros |= {n for (t, n) in valem if t == tribunal}
    return numeros


def _entendimento(r: dict, lido) -> entendimentos.Entendimento:
    decidido = lido.situacao in ("julgado", "transitado")
    return entendimentos.Entendimento(
        id=ident(lido.tribunal, lido.numero),
        categoria=str(r.get("categoria") or ""),
        tribunal=lido.tribunal, tema=lido.numero,
        # As palavras do catálogo: decidido é "julgado"; afetado ou em
        # julgamento é "afetado" (vai ser julgado). O QUE A MÁQUINA NÃO
        # CONHECE ("desafetado", palavra nova do tribunal) é "a conferir" —
        # dizer que "vai ser julgado" seria palpite.
        situacao=("julgado" if decidido else
                  "afetado" if lido.situacao in ("afetado", "em_julgamento")
                  else "a_conferir"),
        julgado_em=lido.julgado_em if decidido else "",
        afetado_em=lido.afetado_em,
        questao=lido.questao, tese=lido.tese if decidido else "",
        trilha="ajuizar", efeito="",
        criterios=tuple(str(c) for c in r.get("criterios") or ()),
        condicoes=tuple(sorted(
            (str(par[0]), str(par[1])) for par in r.get("condicoes") or ()
            if isinstance(par, (list, tuple)) and len(par) == 2)),
        # A fonte é a leitura do próprio tribunal — dita como é, sem montar
        # endereço de página que ninguém conferiu.
        fonte=(f"{lido.tribunal}, Tema {lido.numero} — texto lido "
               + ("do Banco Nacional de Precedentes (CNJ)"
                  if lido.tribunal in tribunais.FONTES_DO_BNP.values()
                  else "do arquivo oficial do tribunal")),
        # COM O INSTANTE DA INCLUSÃO: ele entra na impressão digital que a
        # conferência guarda. Retirar e incluir de novo, com o mesmo texto,
        # é OUTRA inclusão — e ninguém a conferiu.
        observacoes=("Incluído pelo escritório parceiro, pelo portal, em "
                     f"{r.get('quando') or ''}."),
        homologado="N",
    )


def incluidos(pasta: pathlib.Path, raiz: pathlib.Path) -> dict[str, dict]:
    """id -> {escritorio, quando} dos temas incluídos que valem hoje."""
    return {ident(*chave): {"escritorio": r["escritorio"],
                            "quando": str(r.get("quando") or "")}
            for chave, r in vigentes(pasta).items()}


def aplicar(catalogo, pasta: pathlib.Path, raiz: pathlib.Path):
    """O catálogo com os temas que os escritórios DESTE sindicato incluíram,
    cada um com o texto que o tribunal publica hoje. O original não muda.

    FICA DE FORA, calado, o que não dá para afirmar: tema que saiu da
    leitura ou foi cancelado, carreira que o sindicato deixou de contratar,
    tema que o catálogo passou a trazer, e entrada que não passa na
    autópsia do catálogo.
    """
    valem = vigentes(pasta)
    if not valem:
        return catalogo
    ja = {(e.tribunal.strip(), str(e.tema).strip())
          for e in catalogo.entendimentos}
    novos = []
    for (tribunal, numero), r in sorted(valem.items()):
        if (tribunal, numero) in ja or r.get("categoria") not in catalogo.categorias:
            continue
        lido = _do_tribunal(raiz, tribunal, numero)
        if lido is None or lido.situacao == "cancelado":
            continue
        e = _entendimento(r, lido)
        if entendimentos._conferir(e):
            continue
        novos.append(e)
    if not novos:
        return catalogo
    return dataclasses.replace(
        catalogo, entendimentos=(*catalogo.entendimentos, *novos))
