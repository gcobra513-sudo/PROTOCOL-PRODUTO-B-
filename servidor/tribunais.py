"""
A leitura dos tribunais: o que cada um publica sobre os seus temas.

HOJE, O STJ. A fonte é o conjunto "Precedentes qualificados" do Portal de
Dados Abertos do tribunal — um CSV oficial, com licença aberta (CC-BY), que
o próprio STJ atualiza. Não é raspagem de página: é o arquivo que ele publica
para programa ler. O STF entra aqui quando houver fonte dele que um programa
possa ler sem se disfarçar de navegador.

O QUE ESTE MÓDULO FAZ, E O QUE NÃO FAZ:

- LÊ o fato público: número do tema, situação, datas, questão e tese, do
  jeito que o tribunal escreveu.
- COMPARA duas leituras e diz o que mudou.
- CONFRONTA o catálogo com o tribunal e MOSTRA a divergência.

- NÃO decide quem um tema alcança. Isso é o catálogo, escrito e conferido
  por gente. A máquina sabe que o Tema 1.302 foi julgado ontem; não sabe se
  ele serve ao auditor aposentado em 2009.
- NÃO corrige o catálogo. "Divergência não se resolve sozinha": aponta, e
  quem muda é uma pessoa.

TRÊS RECUSAS, pelo mesmo motivo — a dúvida não vira afirmação:

**Formato.** Se o arquivo vier sem uma coluna, com data em outro formato ou
sem tema nenhum, a leitura INTEIRA é recusada. Ler o que deu e seguir faria
um tema julgado parecer parado, sem erro nenhum na tela.

**Situação desconhecida.** A palavra do tribunal que não está na nossa
tabela vira "outra", e a palavra original é guardada. Nunca um palpite.

**Primeira leitura.** Sem leitura anterior não há o que comparar. Tratar o
arquivo inteiro como novidade avisaria o escritório de um julgamento de 2009.
"""

from __future__ import annotations

import csv
import io
import json
import os
import pathlib
import re
from dataclasses import asdict, dataclass

#: O que o STJ escreve → as poucas palavras que o resto do sistema entende.
#: O QUE NÃO ESTÁ AQUI É "outra". Acrescentar uma linha é decisão, tomada
#: depois de ler o que a situação nova quer dizer.
_SITUACOES_DO_STJ = {
    "afetado": "afetado",
    "em julgamento": "em_julgamento",
    "mérito julgado": "julgado",
    "acórdão publicado": "julgado",
    "acórdão publicado - re pendente": "julgado",
    "trânsito em julgado": "transitado",
    "cancelado": "cancelado",
    "cancelada": "cancelado",
}

#: Um tema já decidido, para efeito de comparar com o catálogo.
_DECIDIDO = frozenset({"julgado", "transitado"})

_COLUNAS = ("tipoPrecedente", "numeroPrecedente", "dataPrimeiraAfetacao",
            "dataJulgamento", "dataPublicacaoAcordao", "situacao",
            "questaoSubmetidaAJulgamento", "teseFirmada")

_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}\Z")
_TRIBUNAL = re.compile(r"^[A-Z]{2,6}\Z")

PASTA = "tribunais"


class FonteIlegivel(ValueError):
    """O arquivo do tribunal não tem a forma esperada. Nada foi lido."""


@dataclass(frozen=True)
class TemaLido:
    tribunal: str
    numero: str
    #: Uma de: afetado, em_julgamento, julgado, transitado, cancelado, outra.
    situacao: str
    #: A palavra do tribunal, como veio. É ela que vai para a tela.
    situacao_no_tribunal: str
    afetado_em: str
    julgado_em: str
    publicado_em: str
    questao: str
    tese: str


@dataclass(frozen=True)
class Mudanca:
    tribunal: str
    numero: str
    #: afetado, julgado, tese, transitado, cancelado.
    evento: str
    #: A data do fato, quando o tribunal a dá; senão, vazia.
    data: str
    tema: TemaLido


@dataclass(frozen=True)
class Achado:
    tribunal: str
    tema: str
    #: situacao, data, nao_existe.
    tipo: str
    frase: str


@dataclass(frozen=True)
class Leitura:
    tribunal: str
    lido_em: str
    fonte: str
    temas: list[TemaLido]


def _data(valor: str, coluna: str, numero: str) -> str:
    valor = (valor or "").strip()
    # O STJ às vezes manda a hora junto ("2026-05-07 00:00:00").
    valor = valor.split(" ")[0].split("T")[0]
    if valor and not _DATA.match(valor):
        raise FonteIlegivel(
            f"tema {numero}: {coluna}={valor!r} não é AAAA-MM-DD — o formato "
            "do arquivo mudou")
    return valor


def _tese(valor: str) -> str:
    valor = (valor or "").strip()
    # "*Aguardando a publicação do acórdão…" é aviso do tribunal, não tese.
    # Mostrá-lo como tese faria a tela dizer que há tese fixada.
    return "" if valor.startswith("*") else valor


def ler_stj(corpo: bytes) -> list[TemaLido]:
    """Os temas repetitivos do STJ, do CSV que ele publica."""
    try:
        texto = corpo.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise FonteIlegivel("o arquivo não está em UTF-8") from None
    primeira = texto.split("\n", 1)[0]
    if "numeroPrecedente" not in primeira:
        raise FonteIlegivel(
            "isto não é o arquivo de temas do STJ (falta o cabeçalho) — pode "
            "ser uma página de erro")
    separador = ";" if primeira.count(";") >= primeira.count(",") else ","
    leitor = csv.DictReader(io.StringIO(texto), delimiter=separador)
    faltam = [c for c in _COLUNAS if c not in (leitor.fieldnames or [])]
    if faltam:
        raise FonteIlegivel(
            "o arquivo do STJ veio sem a(s) coluna(s) " + ", ".join(faltam))

    temas: dict[str, TemaLido] = {}
    for bruta in leitor:
        # O arquivo traz também controvérsias, IAC, PUIL. Só o tema
        # repetitivo é o que o catálogo acompanha como "STJ, Tema N".
        if (bruta.get("tipoPrecedente") or "").strip() != "Tema":
            continue
        numero = (bruta.get("numeroPrecedente") or "").strip()
        if not numero.isdigit():
            raise FonteIlegivel(f"número de tema que não é número: {numero!r}")
        palavra = (bruta.get("situacao") or "").strip()
        lido = TemaLido(
            tribunal="STJ",
            numero=numero,
            situacao=_SITUACOES_DO_STJ.get(palavra.casefold(), "outra"),
            situacao_no_tribunal=palavra,
            afetado_em=_data(bruta.get("dataPrimeiraAfetacao", ""),
                             "dataPrimeiraAfetacao", numero),
            julgado_em=_data(bruta.get("dataJulgamento", ""),
                             "dataJulgamento", numero),
            publicado_em=_data(bruta.get("dataPublicacaoAcordao", ""),
                               "dataPublicacaoAcordao", numero),
            questao=(bruta.get("questaoSubmetidaAJulgamento") or "").strip(),
            tese=_tese(bruta.get("teseFirmada", "")),
        )
        # O ARQUIVO REPETE TEMA (29 vezes em 27/11/2026), com as duas linhas
        # iguais no que importa. Repetição que concorda é uma só. A que
        # discorda derruba a leitura: escolher uma seria sortear qual
        # situação é a verdadeira.
        if numero in temas and temas[numero] != lido:
            raise FonteIlegivel(
                f"o tema {numero} aparece duas vezes, com dados diferentes")
        temas[numero] = lido
    if not temas:
        raise FonteIlegivel("o arquivo do STJ veio sem nenhum tema repetitivo")
    return list(temas.values())


def mudancas(antes: list[TemaLido] | None,
             depois: list[TemaLido]) -> list[Mudanca]:
    """O que mudou da leitura anterior para esta. Sem anterior, nada."""
    if antes is None:
        return []
    velho = {(t.tribunal, t.numero): t for t in antes}
    eventos: list[Mudanca] = []

    def evento(t: TemaLido, qual: str, data: str = "") -> None:
        eventos.append(Mudanca(t.tribunal, t.numero, qual, data, t))

    for t in depois:
        a = velho.get((t.tribunal, t.numero))
        if a is None:
            # Tema que não existia: o fato novo é a afetação — a não ser que
            # já tenha nascido em outra situação, e aí é ela.
            evento(t, t.situacao if t.situacao in ("julgado", "transitado",
                                                   "cancelado") else "afetado",
                   t.julgado_em or t.afetado_em)
            continue
        era_decidido, e_decidido = a.situacao in _DECIDIDO, t.situacao in _DECIDIDO
        if e_decidido and not era_decidido:
            evento(t, "julgado", t.julgado_em)
        if t.situacao == "transitado" and a.situacao == "julgado":
            evento(t, "transitado")
        if t.situacao == "cancelado" and a.situacao != "cancelado":
            evento(t, "cancelado")
        if t.tese and not a.tese:
            evento(t, "tese", t.publicado_em or t.julgado_em)
    return eventos


def confrontar(temas_do_catalogo, lidos: list[TemaLido]) -> list[Achado]:
    """Onde o catálogo e o tribunal não dizem a mesma coisa.

    `temas_do_catalogo` são dicionários com `tribunal`, `tema`, `situacao` e
    as datas — o que o catálogo declara. Só os do tribunal lido são
    confrontados: o silêncio sobre um tema do STF não é "está certo".
    """
    por_numero = {(t.tribunal, t.numero): t for t in lidos}
    tribunais_lidos = {t.tribunal for t in lidos}
    achados: list[Achado] = []
    for c in temas_do_catalogo:
        tribunal = str(c.get("tribunal", "")).strip()
        numero = str(c.get("tema", "")).strip()
        if tribunal not in tribunais_lidos or not numero:
            continue
        t = por_numero.get((tribunal, numero))
        if t is None:
            achados.append(Achado(tribunal, numero, "nao_existe",
                                  f"O catálogo cita o Tema {numero}, e o "
                                  f"{tribunal} não tem tema repetitivo com "
                                  "esse número."))
            continue
        nossa = str(c.get("situacao", "")).strip()
        equivalente = ("julgado" if t.situacao in _DECIDIDO else t.situacao)
        quando = f", julgado em {t.julgado_em}" if t.julgado_em else ""
        if nossa != equivalente:
            achados.append(Achado(
                tribunal, numero, "situacao",
                f"O catálogo diz \"{nossa or 'nada'}\"; o {tribunal} diz "
                f"\"{t.situacao_no_tribunal}\"{quando}."))
        elif equivalente == "julgado" and t.julgado_em \
                and str(c.get("julgado_em", "")).strip() != t.julgado_em:
            achados.append(Achado(
                tribunal, numero, "data",
                f"O catálogo traz o julgamento em "
                f"\"{c.get('julgado_em') or 'data nenhuma'}\"; o {tribunal} "
                f"diz {t.julgado_em}."))
    return achados


# ------------------------------------------------------------- a fonte

#: A página do conjunto de dados. É ela que lista o endereço atual do
#: arquivo — que o STJ troca de tempos em tempos.
PAGINA_DO_STJ = ("https://dadosabertos.web.stj.jus.br/dataset/"
                 "precedentes-qualificados")

_LINK_DO_STJ = re.compile(
    r'href="(https://dadosabertos\.web\.stj\.jus\.br/[^"\s]*/download/temas\.csv)"')


def enderecos_dos_temas_do_stj(html: str) -> list[str]:
    """Os endereços de `temas.csv` que a página do conjunto lista.

    SÓ DO PRÓPRIO PORTAL, EM HTTPS. O endereço sai de uma página da
    internet; aceitar qualquer link seria deixar a página escolher de onde
    este servidor baixa arquivo.
    """
    vistos: list[str] = []
    for endereco in _LINK_DO_STJ.findall(html):
        if endereco not in vistos:
            vistos.append(endereco)
    return vistos


def mais_recente(leituras: list[list[TemaLido]]) -> list[TemaLido]:
    """Entre os arquivos que a página lista, o que traz o fato mais novo."""
    def marca(temas: list[TemaLido]) -> tuple[str, int]:
        datas = [d for t in temas
                 for d in (t.afetado_em, t.julgado_em, t.publicado_em) if d]
        return (max(datas, default=""), len(temas))
    return max(leituras, key=marca)


# ------------------------------------------------------------ a guarda


#: Os tribunais de que há fonte que um programa possa ler.
COM_FONTE = frozenset({"STJ"})


def tem_fonte(tribunal: str) -> bool:
    return tribunal in COM_FONTE


def _arquivo(raiz: pathlib.Path, tribunal: str) -> pathlib.Path:
    # O nome do tribunal vira nome de arquivo: só maiúsculas.
    if not isinstance(tribunal, str) or not _TRIBUNAL.match(tribunal):
        raise ValueError("tribunal fora da forma")
    return pathlib.Path(raiz) / PASTA / f"{tribunal}.json"


def guardar(raiz: pathlib.Path, tribunal: str, temas: list[TemaLido], *,
            lido_em: str, fonte: str) -> None:
    destino = _arquivo(raiz, tribunal)
    destino.parent.mkdir(parents=True, exist_ok=True)
    corpo = json.dumps({"tribunal": tribunal, "lido_em": lido_em,
                        "fonte": fonte,
                        "temas": [asdict(t) for t in temas]},
                       ensure_ascii=False)
    # De lado e trocado: uma queda no meio não deixa leitura pela metade,
    # que na comparação seguinte pareceria centenas de temas "novos".
    parcial = destino.with_suffix(".parcial")
    parcial.write_text(corpo, encoding="utf-8")
    os.replace(parcial, destino)


#: De quantas em quantas horas vale a pena bater de novo na porta do
#: tribunal. O arquivo é atualizado por ele em dias, não em minutos.
HORAS_ENTRE_LEITURAS = 20


def precisa_ler(raiz: pathlib.Path, tribunal: str, *, agora: str) -> bool:
    """Já passou tempo bastante desde a última leitura guardada?

    O agendador chama a leitura uma vez POR SINDICATO, e ela é uma só para
    todos: sem isto, cem sindicatos seriam cem downloads por dia.
    """
    import datetime as dt

    guardada = carregar(raiz, tribunal)
    if guardada is None:
        return True
    try:
        passou = (dt.datetime.fromisoformat(agora)
                  - dt.datetime.fromisoformat(guardada.lido_em))
    except ValueError:
        return True
    return passou >= dt.timedelta(hours=HORAS_ENTRE_LEITURAS)


def carregar(raiz: pathlib.Path, tribunal: str) -> Leitura | None:
    origem = _arquivo(raiz, tribunal)
    if not origem.is_file():
        return None
    bruto = json.loads(origem.read_text(encoding="utf-8"))
    return Leitura(tribunal=bruto["tribunal"], lido_em=bruto["lido_em"],
                   fonte=bruto["fonte"],
                   temas=[TemaLido(**t) for t in bruto["temas"]])
