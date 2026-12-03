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
import datetime as dt
import unicodedata
from dataclasses import asdict, dataclass, fields, replace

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
_TRIBUNAL = re.compile(r"^[A-Z][A-Z0-9]{1,9}\Z")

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
    #: Os assuntos que o tribunal atribui ao tema ("10219- Servidor Público
    #: Civil, …"). Só o radar usa. Vazio em leitura guardada antes de o campo
    #: existir.
    assuntos: str = ""


_CAMPOS = frozenset(f.name for f in fields(TemaLido))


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
            # Coluna OPCIONAL: se o STJ a tirar, o radar fica cego, mas a
            # leitura do que importa (situação, datas, tese) continua.
            assuntos=(bruta.get("Assuntos") or "").strip(),
        )
        # O ARQUIVO REPETE TEMA (29 vezes em 27/11/2026), com as duas linhas
        # iguais no que importa. Repetição que concorda é uma só. A que
        # discorda derruba a leitura: escolher uma seria sortear qual
        # situação é a verdadeira.
        if numero in temas:
            ja = temas[numero]
            # Os assuntos podem variar entre as linhas repetidas sem que o
            # FATO mude; juntam-se. O resto tem de ser idêntico.
            if replace(ja, assuntos="") != replace(lido, assuntos=""):
                raise FonteIlegivel(
                    f"o tema {numero} aparece duas vezes, com dados diferentes")
            if lido.assuntos and lido.assuntos not in ja.assuntos:
                lido = replace(lido, assuntos=", ".join(
                    x for x in (ja.assuntos, lido.assuntos) if x))
            else:
                lido = ja
        temas[numero] = lido
    if not temas:
        raise FonteIlegivel("o arquivo do STJ veio sem nenhum tema repetitivo")
    return list(temas.values())


# ---------------------------------------------------------------- o STF
#
# A FONTE é a página "todos os temas" do portal do STF: UMA tabela com os
# temas de repercussão geral, uma linha por tema. Uma leitura por dia, um
# pedido só. (O `robots.txt` do portal só fecha `/processos`.)
#
# O QUE A PÁGINA NÃO DÁ é o TEXTO da tese — só a data. Então `tese` fica
# vazia: o que se sabe do STF é a situação e as datas, e é isso que a tela
# diz. Não se põe título no lugar de tese.

PAGINA_DO_STF = ("https://portal.stf.jus.br/jurisprudenciaRepercussao/"
                 "todostemas.asp")

_SITUACOES_DO_STF = {
    "em julgamento": "em_julgamento",
    "analisada preliminar de repercussão geral": "afetado",
    "acórdão de repercussão geral publicado": "afetado",
    "mérito julgado": "julgado",
    "acórdão de mérito publicado": "julgado",
    "trânsito em julgado": "transitado",
    "cancelado": "cancelado",
}
_CABECALHO_DO_STF = ("Tema", "Título", "Leading Case", "Relator",
                     "Situação Atual", "Tese / Data Tese")
#: Menos temas que isto é página pela metade (são mais de 1.500).
MINIMO_DO_STF = 1000

_ETIQUETA = re.compile(r"<[^>]+>")
_DIA = re.compile(r"\b(\d{2})/(\d{2})/(\d{4})\b")


def _texto(pedaco: str) -> str:
    import html

    limpo = _ETIQUETA.sub(" ", pedaco.replace("<br>", " | "))
    return re.sub(r"\s+", " ", html.unescape(limpo)).strip()


def _dia(pedaco: str, numero: str, campo: str) -> str:
    """A primeira data dd/mm/aaaa do pedaço, em AAAA-MM-DD; vazio se não há."""
    texto = _texto(pedaco)
    achada = _DIA.search(texto)
    if achada is None:
        if re.search(r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2}\b", texto):
            raise FonteIlegivel(
                f"tema {numero}: {campo} não está em dd/mm/aaaa — o formato "
                "da página mudou")
        return ""
    dia, mes, ano = achada.groups()
    return f"{ano}-{mes}-{dia}"


def ler_stf(corpo: bytes, *, minimo: int = MINIMO_DO_STF) -> list[TemaLido]:
    """Os temas de repercussão geral, da página que o STF publica."""
    import html

    pagina = corpo.decode("utf-8", "replace")
    inicio = pagina.find('id="listagem-repercussao-geral"')
    if inicio < 0:
        raise FonteIlegivel("a página do STF veio sem a tabela dos temas")
    tabela = pagina[inicio:]
    cabecalho = tuple(_texto(c) for c in
                      re.findall(r"<th[^>]*>(.*?)</th>", tabela, flags=re.S))
    if cabecalho[:6] != _CABECALHO_DO_STF:
        raise FonteIlegivel(
            f"as colunas da tabela do STF mudaram: {list(cabecalho[:6])}")
    miolo = tabela[tabela.find("<tbody"):]
    temas: dict[str, TemaLido] = {}
    for linha in re.findall(r"<tr>(.*?)</tr>", miolo, flags=re.S):
        celulas = re.findall(r"<td>(.*?)</td>", linha, flags=re.S)
        if len(celulas) != 6:
            raise FonteIlegivel(
                f"linha da tabela do STF com {len(celulas)} colunas")
        numero = _texto(celulas[0]).lstrip("0")
        if not numero.isdigit():
            raise FonteIlegivel(
                f"linha da tabela do STF sem número de tema: "
                f"{_texto(celulas[0])[:40]!r}")
        dicas = [html.unescape(d) for d in
                 re.findall(r'data-bs-toggle="tooltip" title="([^"]*)"',
                            celulas[1])]
        titulo = _texto(re.split(r"<p\b", celulas[1], maxsplit=1)[0])
        descricao = _texto(dicas[0]) if dicas else ""
        assuntos = _texto(dicas[1]) if len(dicas) > 1 else ""

        situacao_bruta = re.search(
            r'<span[^>]*data-bs-toggle="tooltip"[^>]*>\s*<strong>(.*?)</strong>',
            celulas[4], flags=re.S)
        if situacao_bruta is None:
            raise FonteIlegivel(f"tema {numero}: a situação não veio")
        palavra = _texto(situacao_bruta.group(1))
        situacao = _SITUACOES_DO_STF.get(palavra.casefold(), "outra")
        antes_da_situacao = celulas[4][:situacao_bruta.start()]
        reconhecida = _texto(antes_da_situacao)
        afetado = _dia(antes_da_situacao, numero, "a data da repercussão geral")
        julgado = _dia(celulas[5], numero, "a data da tese")

        # SEM REPERCUSSÃO GERAL: o STF decidiu que NÃO julga a questão. Não
        # é tema "decidido" no sentido que interessa aqui, e marcá-lo assim
        # faria a tela dizer "julgado no STF" de uma tese que não existe.
        if reconhecida.casefold().startswith("não há repercussão geral"):
            situacao, afetado, julgado = "outra", "", ""
            palavra = f"Não há repercussão geral ({palavra})"

        if numero in temas:
            raise FonteIlegivel(f"o tema {numero} aparece duas vezes")
        temas[numero] = TemaLido(
            tribunal="STF", numero=numero, situacao=situacao,
            situacao_no_tribunal=palavra, afetado_em=afetado,
            julgado_em=julgado, publicado_em="",
            questao=" — ".join(x for x in (titulo, descricao) if x),
            tese="", assuntos=assuntos)
    if len(temas) < minimo:
        raise FonteIlegivel(
            f"a página do STF veio com {len(temas)} tema(s), e são mais de "
            f"{minimo}: leitura pela metade não substitui a inteira")
    return list(temas.values())


# A TESE DO STF. A tabela "todos os temas" traz a DATA da tese; o texto fica
# numa página por tema. Mil e quinhentos pedidos por dia seriam abuso da
# porta do tribunal: só se busca a tese dos temas que os catálogos
# ACOMPANHAM, e só enquanto não a temos.

PAGINA_DA_TESE_DO_STF = ("https://portal.stf.jus.br/jurisprudenciaRepercussao/"
                         "verTeseTema.asp?numTema={numero}")


def ler_tese_do_stf(corpo: bytes, numero: str) -> str:
    """O texto da tese de UM tema, como o tribunal escreveu. Vazio se o
    tema ainda não tem tese. Página que não é a deste tema, ou que mudou de
    forma, é recusada: tese de um tema atribuída a outro é pior que tese
    nenhuma."""
    # A PÁGINA VEM EM LATIN-1 (medido em 30/11/2026), sem dizer. Lida como
    # UTF-8, "É desnecessária" vira "� desnecess�ria".
    pagina = corpo.decode("cp1252", "replace")
    cabecalho = tuple(_texto(c) for c in
                      re.findall(r"<th[^>]*>(.*?)</th>", pagina, flags=re.S))
    if cabecalho != ("Tema", "Leading Case", "Tese"):
        raise FonteIlegivel(
            f"a página da tese do STF mudou de forma: {list(cabecalho)[:6]}")
    miolo = pagina[pagina.find("<tbody"):]
    celulas = re.findall(r"<td[^>]*>(.*?)</td>", miolo, flags=re.S)
    if len(celulas) != 3:
        raise FonteIlegivel(
            f"a página da tese do STF veio com {len(celulas)} colunas")
    if _texto(celulas[0]).lstrip("0") != str(numero).lstrip("0"):
        raise FonteIlegivel(
            f"pedi a tese do tema {numero} e a página é de outro tema")
    return _texto(celulas[2])


def completar_teses_do_stf(temas: list[TemaLido], *, acompanhados: set[str],
                           anteriores: list[TemaLido] | None,
                           baixar) -> tuple[list[TemaLido], int]:
    """(os temas, com a tese dos acompanhados; quantas buscas falharam).

    `baixar(numero)` devolve a página da tese. A tese já guardada é
    aproveitada enquanto o julgamento for o mesmo (a mesma data). Falha na
    busca não derruba a leitura: o tema fica sem tese, e a conta volta."""
    import dataclasses
    import http.client

    guardadas = {t.numero: t for t in anteriores or () if t.tese}
    saida, falharam = [], 0
    for t in temas:
        if t.numero in acompanhados and t.julgado_em and not t.tese:
            antes = guardadas.get(t.numero)
            if antes is not None and antes.julgado_em == t.julgado_em:
                t = dataclasses.replace(t, tese=antes.tese)
            else:
                try:
                    t = dataclasses.replace(
                        t, tese=ler_tese_do_stf(baixar(t.numero), t.numero))
                # `HTTPException` é a resposta cortada no meio, que não
                # é `OSError`: sem ela aqui, a leitura inteira caía.
                except (FonteIlegivel, OSError, http.client.HTTPException):
                    falharam += 1
        saida.append(t)
    return saida, falharam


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


# ------------------------------------------------------------- o radar

#: Por quantos dias um tema novo fica no radar.
DIAS_NO_RADAR = 60

#: As palavras que fazem um tema "poder interessar" a quem representa
#: servidor público. PALAVRA INTEIRA, sem acento: `conservadores` não é
#: `servidores`. A chave é como a palavra aparece; o valor, como é mostrada.
PALAVRAS_DO_RADAR = {
    "servidor": "servidor", "servidores": "servidor",
    "servidora": "servidor", "servidoras": "servidor",
    "aposentadoria": "aposentadoria", "aposentadorias": "aposentadoria",
    "aposentado": "aposentadoria", "aposentados": "aposentadoria",
    "inativo": "inativos", "inativos": "inativos",
    "pensionista": "pensionista", "pensionistas": "pensionista",
    "gratificacao": "gratificação", "gratificacoes": "gratificação",
    "vencimentos": "vencimentos", "proventos": "proventos",
    "remuneracao": "remuneração", "paridade": "paridade",
    "estatutario": "estatutário", "estatutarios": "estatutário",
    "magisterio": "magistério", "professor": "magistério",
    "professores": "magistério",
    "militar": "militares", "militares": "militares",
    "policial": "policiais", "policiais": "policiais",
    "quinquenio": "quinquênio", "quinquenios": "quinquênio",
    "anuenio": "anuênio", "anuenios": "anuênio",
}


def _palavras(texto: str) -> list[str]:
    sem_acento = "".join(
        c for c in unicodedata.normalize("NFD", texto.casefold())
        if unicodedata.category(c) != "Mn")
    return re.findall(r"[a-z]+", sem_acento)


def radar(lidos: list[TemaLido], *, fora_do_catalogo_de: set[tuple[str, str]],
          hoje: str, dias: int = DIAS_NO_RADAR,
          vistos: dict | None = None) -> list[dict]:
    """Temas que o catálogo NÃO acompanha, com fato recente, cuja questão ou
    cujos assuntos falam de servidor público.

    É SUGESTÃO PARA UMA PESSOA OLHAR, e não afirmação: casar por palavra
    erra para os dois lados. Por isso cada achado diz QUE PALAVRAS o
    trouxeram, e nada aqui conta gente nem diz a quem o tema serve.
    """
    agora = dt.date.fromisoformat(hoje[:10])
    achados: list[dict] = []
    for t in lidos:
        if (t.tribunal, t.numero) in fora_do_catalogo_de:
            continue
        if t.situacao == "cancelado":
            continue
        da_leitura = False
        visto = (vistos or {}).get((t.tribunal, t.numero))
        if t.situacao in _DECIDIDO and t.julgado_em:
            evento, data = "julgado", t.julgado_em
        elif t.situacao in _DECIDIDO and visto and visto[0] == "julgado":
            # O TRIBUNAL JULGOU E NÃO DEU A DATA. Vale o dia em que a nossa
            # leitura viu — e o achado diz que é isso. SÓ NESTE CASO: onde o
            # tribunal dá a data, ela manda.
            evento, data = visto
            da_leitura = True
        elif not t.afetado_em and visto:
            evento, data = "afetado", visto[1]
            da_leitura = True
        else:
            evento, data = "afetado", t.afetado_em
        try:
            passou = agora - dt.date.fromisoformat(data)
        except ValueError:
            continue
        if not dt.timedelta(0) <= passou <= dt.timedelta(days=dias):
            continue
        casou: list[str] = []
        for palavra in _palavras(t.questao + " " + t.assuntos):
            rotulo = PALAVRAS_DO_RADAR.get(palavra)
            if rotulo and rotulo not in casou:
                casou.append(rotulo)
        if not casou:
            continue
        achados.append({
            "tribunal": t.tribunal, "numero": t.numero, "evento": evento,
            "data": data, "situacao": t.situacao_no_tribunal,
            "questao": t.questao, "casou": casou,
            **({"data_da_leitura": True} if da_leitura else {}),
        })
    return sorted(achados, key=lambda a: (a["data"], a["numero"]), reverse=True)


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


#: O TRIBUNAL DE MENTIRA DA DEMONSTRAÇÃO. É o nome que o catálogo fictício
#: usa (`implantacao/demo/categorias/`), e ele diz o que é. A demonstração
#: precisa mostrar "o tribunal julgou ontem", e o nome de um tribunal de
#: verdade não pode ir em dado inventado. Um sindicato real nunca chega
#: aqui: catálogo fictício só carrega em modo ensaio.
DE_EXEMPLO = "Tribunal de Exemplo (FICTÍCIO)"

# ------------------------------------- o Banco Nacional de Precedentes (CNJ)
#
# DECISÃO DE 03/12/2026. O STJ e o STF publicam os temas deles; a TNU e os
# TRFs, não em arquivo que programa leia. Quem reúne todos é o Banco
# Nacional de Precedentes do CNJ (Pangea) — "ferramenta pública", nas
# palavras do próprio CNJ, que responde sem login. Lemos dele o que falta:
# os temas da TNU e os IRDR e IAC dos seis TRFs.
#
# COMO SE LÊ: dois pedidos por dia, com pausa entre eles, por um programa
# que diz quem é. Nada de fingir navegador, nada de passar por barreira.
#
# O QUE O CNJ NÃO DÁ, E NÃO SE INVENTA: a data do julgamento. O banco traz
# só a "última atualização" do registro, que muda em lote. Por isso estes
# temas chegam SEM data, e a novidade deles é contada do dia em que a nossa
# leitura viu a mudança.

ENDERECO_DO_BNP = "https://pangeabnp.pdpj.jus.br/api/v1/precedentes"
FONTE_DO_BNP = "Banco Nacional de Precedentes (CNJ), pangeabnp.pdpj.jus.br"
#: Quantos registros por pedido. Cabe tudo de cada grupo num pedido só.
PAGINA_DO_BNP = 500

#: (órgão, espécie) no CNJ -> como o tribunal é chamado aqui. A ESPÉCIE
#: ENTRA NO NOME porque a numeração é de cada uma: o IRDR 5 e o IAC 5 do
#: mesmo TRF são temas diferentes. Lista fechada — o que não está aqui é
#: ignorado, não misturado.
FONTES_DO_BNP: dict[tuple[str, str], str] = {
    ("TNU", "PUIL"): "TNU",
    **{(f"TRF0{n}", especie): f"TRF{n} ({especie})"
       for n in range(1, 7) for especie in ("IRDR", "IAC")},
}
#: Os pedidos do dia: (órgãos, espécies).
GRUPOS_DO_BNP = (
    (("TNU",), ("PUIL",)),
    (tuple(f"TRF0{n}" for n in range(1, 7)), ("IRDR", "IAC")),
)

#: O que o CNJ escreve -> as palavras da casa. O QUE NÃO ESTÁ AQUI É
#: "outra" (suscitado, sobrestado, revisado…), com a palavra dele guardada.
_SITUACOES_DO_BNP = {
    "admitido": "afetado",
    "em julgamento": "em_julgamento",
    "mérito julgado": "julgado",
    "acórdão publicado": "julgado",
    "acórdão publicado (mérito)": "julgado",
    "acórdão publicado (resp pendente)": "julgado",
    "acórdão publicado (aresp pendente)": "julgado",
    "acórdão publicado (re pendente)": "julgado",
    "transitado em julgado": "transitado",
    # Incidente que não foi admitido não é tema: sai da frente, como o
    # cancelado.
    "não admitido": "cancelado",
    "cancelado": "cancelado",
}

#: Os tribunais de que há fonte que um programa possa ler.
COM_FONTE = frozenset({"STJ", "STF", DE_EXEMPLO, *FONTES_DO_BNP.values()})

#: O nome do tribunal vira nome de arquivo, e nome por extenso não serve
#: para isso.
_CHAVE_DO_ARQUIVO = {
    DE_EXEMPLO: "EXEMPLO",
    **{nome: re.sub(r"[^A-Z0-9]", "", nome)
       for nome in FONTES_DO_BNP.values()},
}


def corpo_do_pedido_ao_bnp(orgaos, especies, pagina: int = 1) -> bytes:
    """O filtro que a própria página pública do CNJ manda, sem palavra de
    busca: tudo daqueles órgãos e espécies."""
    return json.dumps({"filtro": {
        "buscaGeral": "", "todasPalavras": "", "quaisquerPalavras": "",
        "semPalavras": "", "trechoExato": "", "atualizacaoDesde": "",
        "atualizacaoAte": "", "cancelados": False, "ordenacao": "Text",
        "orgaos": list(orgaos), "tipos": list(especies), "nr": "",
        "pagina": pagina, "tamanhoPagina": PAGINA_DO_BNP,
    }}).encode("utf-8")


_MARCA = re.compile(r"<[^>]{0,200}>")


def _sem_marcacao(texto) -> str:
    """O texto do CNJ vem com `<br>` e entidades. Aqui vira texto puro: a
    quebra continua quebra, e o resto da marcação sai."""
    import html

    bruto = re.sub(r"(?i)<br\s*/?>", "\n", str(texto or ""))
    limpo = html.unescape(_MARCA.sub("", bruto))
    return "\n".join(l.strip() for l in limpo.split("\n")).strip()


def ler_bnp(respostas: list[bytes]) -> dict[str, list[TemaLido]]:
    """As respostas do Banco Nacional de Precedentes -> temas, por tribunal.

    RECUSA A LEITURA INTEIRA se uma resposta não tiver a forma esperada, se
    vier vazia, incompleta (menos registros do que o total que ela mesma
    declara) ou com tema repetido. Ler o que deu faria um tema julgado
    parecer inexistente, sem erro nenhum na tela.
    """
    saida: dict[str, list[TemaLido]] = {}
    vistos: set[tuple[str, str]] = set()
    for corpo in respostas:
        try:
            dados = json.loads(corpo.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise FonteIlegivel("o CNJ não respondeu com dados") from None
        registros = dados.get("resultados") if isinstance(dados, dict) else None
        if not isinstance(registros, list) or not registros:
            raise FonteIlegivel("a resposta do CNJ veio sem precedentes")
        if dados.get("total") != len(registros):
            raise FonteIlegivel(
                f"o CNJ declara {dados.get('total')} precedentes e a "
                f"resposta trouxe {len(registros)}: leitura incompleta")
        for r in registros:
            if not isinstance(r, dict):
                raise FonteIlegivel("registro do CNJ fora da forma")
            faltam = [c for c in ("orgao", "tipo", "nr", "situacao", "questao")
                      if c not in r]
            if faltam:
                raise FonteIlegivel(
                    f"registro do CNJ sem {', '.join(faltam)}")
            tribunal = FONTES_DO_BNP.get((str(r["orgao"]), str(r["tipo"])))
            if tribunal is None:
                continue
            numero = str(r["nr"]).strip()
            if not re.fullmatch(r"[0-9]{1,5}", numero):
                raise FonteIlegivel(
                    f"{tribunal}: número de tema ilegível ({numero[:20]!r})")
            if (tribunal, numero) in vistos:
                raise FonteIlegivel(f"{tribunal}: o tema {numero} veio "
                                    f"repetido")
            vistos.add((tribunal, numero))
            palavra = " ".join(str(r["situacao"] or "").split())
            saida.setdefault(tribunal, []).append(TemaLido(
                tribunal=tribunal, numero=numero,
                situacao=_SITUACOES_DO_BNP.get(palavra.casefold(), "outra"),
                situacao_no_tribunal=palavra,
                # SEM DATAS: ver o cabeçalho deste bloco.
                afetado_em="", julgado_em="", publicado_em="",
                questao=_sem_marcacao(r["questao"]),
                tese=_sem_marcacao(r.get("tese")),
            ))
    if not saida:
        raise FonteIlegivel("a resposta do CNJ não trouxe nenhum dos "
                            "tribunais que lemos")
    return saida


def tem_fonte(tribunal: str) -> bool:
    return tribunal in COM_FONTE


def _arquivo(raiz: pathlib.Path, tribunal: str) -> pathlib.Path:
    chave = _CHAVE_DO_ARQUIVO.get(tribunal, tribunal)
    # Só maiúsculas: nada que venha de fora compõe caminho.
    if not isinstance(chave, str) or not _TRIBUNAL.match(chave):
        raise ValueError("tribunal fora da forma")
    return pathlib.Path(raiz) / PASTA / f"{chave}.json"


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


def registrar_mudancas(raiz: pathlib.Path, tribunal: str,
                       mudancas_: list[Mudanca], *, visto_em: str) -> None:
    """Anota o dia em que cada mudança foi VISTA pela nossa leitura.

    O tribunal às vezes muda a situação de um tema e só preenche a data
    depois. Sem este registro, o julgamento desta semana pareceria um tema
    afetado há um ano. Guarda só tribunal, número, evento e dia — fato
    público.
    """
    if not mudancas_:
        return
    destino = _arquivo(raiz, tribunal).with_suffix(".vistos.json")
    ja = _ler_vistos(destino)
    for m in mudancas_:
        if m.evento not in ("julgado", "afetado"):
            continue
        chave = f"{m.tribunal}|{m.numero}|{m.evento}"
        # A PRIMEIRA data fica: ver o mesmo fato de novo não o rejuvenesce.
        ja.setdefault(chave, visto_em[:10])
    destino.parent.mkdir(parents=True, exist_ok=True)
    parcial = destino.with_suffix(".parcial")
    parcial.write_text(json.dumps(ja, ensure_ascii=False), encoding="utf-8")
    os.replace(parcial, destino)


def _ler_vistos(arquivo: pathlib.Path) -> dict[str, str]:
    try:
        bruto = json.loads(arquivo.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return bruto if isinstance(bruto, dict) else {}


def vistos(raiz: pathlib.Path, tribunal: str) -> dict:
    """(tribunal, número) -> (evento, dia em que foi visto). Quando há
    afetação e julgamento do mesmo tema, vale o julgamento."""
    saida: dict[tuple[str, str], tuple[str, str]] = {}
    arquivo = _arquivo(raiz, tribunal).with_suffix(".vistos.json")
    for chave, dia in _ler_vistos(arquivo).items():
        partes = chave.split("|")
        if len(partes) != 3:
            continue
        trib, numero, evento = partes
        atual = saida.get((trib, numero))
        if atual is None or evento == "julgado":
            saida[(trib, numero)] = (evento, dia)
    return saida


def carregar(raiz: pathlib.Path, tribunal: str) -> Leitura | None:
    origem = _arquivo(raiz, tribunal)
    if not origem.is_file():
        return None
    bruto = json.loads(origem.read_text(encoding="utf-8"))
    return Leitura(tribunal=bruto["tribunal"], lido_em=bruto["lido_em"],
                   fonte=bruto["fonte"],
                   temas=[TemaLido(**{k: v for k, v in t.items() if k in _CAMPOS})
                          for t in bruto["temas"]])
