"""
TESE CONFERIDA — pelo advogado do escritório, pelo portal.

O catálogo (`config/categorias/*.toml`) diz o que a máquina acompanha e com
que critérios. "Conferida" é a marca que separa o que o ADVOGADO vê — quem
poderia, SE a tese valesse — do que o FILIADO lê: "você pode". Até
01/12/2026 a marca morava no arquivo do catálogo e só mudava por quem opera
o servidor. Decidido nesse dia: quem confere é o advogado do escritório
parceiro, na tela dele.

AS REGRAS:

1. **Confere quem responde por ela.** Uma AÇÃO coletiva, só o escritório
   que cuida dela neste sindicato. Um TEMA de tribunal, qualquer escritório
   parceiro deste sindicato. Gestor e filiado não conferem.
2. **Vale para o texto lido.** A linha guarda a impressão digital da
   entrada (tese, critérios, período, fonte…). Mudou a entrada, a
   conferência cai sozinha — ninguém conferiu o texto novo.
3. **Sem de onde afirmar não se confere.** A mesma autópsia do
   carregamento: sem fonte, sem a tese transcrita, ação sem período.
4. **É de cada sindicato.** O arquivo fica na pasta dele; conferir aqui não
   confere no vizinho.
5. **Quem conferiu desfaz, e o sindicato também** — quem fala com o filiado
   é ele. Escritório que sai do cadastro leva a conferência junto.
6. **O catálogo do repositório não muda.** O que já vier conferido de lá
   continua conferido; isto só acrescenta.

O ARQUIVO (`teses_conferidas.jsonl`) é uma linha por ato, sem CPF de
ninguém: quem fez cada ato fica no registro de leituras do servidor.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import pathlib

from nucleo import entendimentos

from . import deposito, escritorios

ARQUIVO = "teses_conferidas.jsonl"
#: Conferências e desfeitas por escritório por dia, neste sindicato.
ATOS_POR_DIA = 30
TRAVA = ".teses_conferidas.trava"


class Recusada(ValueError):
    """O pedido não pode ser atendido, e a mensagem diz por quê."""


def _agora() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _item(catalogo, ident: str):
    for item in (*catalogo.entendimentos, *catalogo.acoes):
        if item.id == ident:
            return item
    return None


def marca(item) -> str:
    """A impressão digital do que foi lido. `homologado` fica de fora: é a
    resposta, não a pergunta."""
    campos = dataclasses.asdict(item)
    campos.pop("homologado", None)
    return hashlib.sha256(json.dumps(
        campos, ensure_ascii=False, sort_keys=True,
        default=str).encode("utf-8")).hexdigest()


def impedimentos(catalogo, ident: str) -> list[str]:
    """Por que esta entrada NÃO pode ser conferida hoje. Vazio: pode."""
    item = _item(catalogo, ident)
    if item is None:
        return ["isto não está entre as teses e ações deste sindicato"]
    return entendimentos.impedimentos_de(item)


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


def _ultimas(pasta: pathlib.Path) -> dict[str, dict]:
    """id -> o último ato sobre ele."""
    return {str(r.get("id") or ""): r for r in _linhas(pasta)}


def vigentes(pasta: pathlib.Path, catalogo) -> dict[str, dict]:
    """`{id: {escritorio, quando}}` do que está conferido HOJE: o último ato
    é a conferência, o texto é o mesmo e o escritório continua parceiro."""
    parceiros = {e.id for e in escritorios.cadastrados(pasta)}
    saida = {}
    for ident, r in _ultimas(pasta).items():
        item = _item(catalogo, ident)
        if (r.get("ato") == "conferida" and item is not None
                and r.get("marca") == marca(item)
                and r.get("escritorio") in parceiros):
            saida[ident] = {"escritorio": r["escritorio"],
                            "quando": str(r.get("quando") or "")}
    return saida


def pode_conferir(pasta: pathlib.Path, catalogo, ident: str,
                  escritorio: str) -> str:
    """"" se ESTE escritório pode conferir esta entrada; senão, o motivo."""
    item = _item(catalogo, ident)
    if item is None:
        return "isto não está entre as teses e ações deste sindicato"
    if escritorios.por_id(pasta, escritorio) is None:
        return "este escritório não está no cadastro do sindicato"
    if isinstance(item, entendimentos.AcaoColetiva):
        dono = escritorios.responsavel_por(pasta, ident)
        if dono is None or dono.id != escritorio:
            return ("quem confere uma ação é o escritório que cuida dela "
                    "neste sindicato")
    falta = entendimentos.impedimentos_de(item)
    if falta:
        # NAS PALAVRAS DE QUEM LÊ. A autópsia fala a língua do arquivo
        # ("STJ-T1302: homologado sem a tese transcrita"); o advogado
        # precisa saber o que falta, não o nome do campo.
        if getattr(item, "pendente", False) and not item.tese.strip():
            # "Ainda não temos", e não "o tribunal não fixou": pode estar
            # julgado e a tese só chegar na próxima leitura do dia.
            return ("ainda não temos a tese deste tema lida do tribunal; "
                    "sem ela não há o que conferir")
        return "ainda não dá para conferir: " + "; ".join(
            f.split(": ", 1)[-1].replace("homologado", "falta").replace(
                "homologada", "falta") for f in falta)
    return ""


def conferir(pasta: pathlib.Path, catalogo, ident: str, *,
             escritorio: str) -> dict:
    motivo = pode_conferir(pasta, catalogo, ident, escritorio)
    if motivo:
        raise Recusada(motivo)
    registro = {"ato": "conferida", "id": ident,
                "marca": marca(_item(catalogo, ident)),
                "escritorio": escritorio, "quando": _agora()}
    with deposito.travada(pasta, TRAVA):
        # JÁ ESTÁ CONFERIDA, com este texto: nada a gravar, nada a avisar.
        # E um teto por dia: cada linha refaz a conta da base inteira.
        ultima = _ultimas(pasta).get(ident)
        if ultima and ultima.get("ato") == "conferida" \
                and ultima.get("marca") == registro["marca"] \
                and ultima.get("escritorio") == escritorio:
            return {**ultima, "ja_estava": True}
        hoje = registro["quando"][:10]
        if sum(1 for r in _linhas(pasta)
               if r.get("escritorio") == escritorio
               and str(r.get("quando") or "")[:10] == hoje) >= ATOS_POR_DIA:
            raise Recusada("este escritório já conferiu e desfez vezes "
                           "demais hoje neste sindicato; tente amanhã")
        deposito.anexar_com_fsync(
            pasta / ARQUIVO,
            json.dumps(registro, ensure_ascii=False, sort_keys=True) + "\n")
    return registro


def desfazer(pasta: pathlib.Path, ident: str, *,
             escritorio: str | None) -> bool:
    """Desfaz a conferência. `escritorio=None` é o SINDICATO desfazendo.
    Devolve se havia o que desfazer."""
    with deposito.travada(pasta, TRAVA):
        ultima = _ultimas(pasta).get(ident)
        if not ultima or ultima.get("ato") != "conferida":
            return False
        if escritorio is not None and ultima.get("escritorio") != escritorio:
            raise Recusada("quem desfaz a conferência é o escritório que "
                           "conferiu, ou o sindicato")
        deposito.anexar_com_fsync(
            pasta / ARQUIVO,
            json.dumps({"ato": "desfeita", "id": ident,
                        "escritorio": escritorio or "",
                        "quando": _agora()},
                       ensure_ascii=False, sort_keys=True) + "\n")
    return True


def aplicar(catalogo, pasta: pathlib.Path):
    """O catálogo como ESTE sindicato o tem: com o que os escritórios dele
    conferiram. O original não muda."""
    conferidas_ = vigentes(pasta, catalogo)
    if not conferidas_:
        return catalogo
    return catalogo.com_conferidas(tuple(conferidas_))


def base_do_sindicato(ent, raiz: pathlib.Path, ambiente: dict | None = None):
    """O que se ACOMPANHA para este sindicato: o catálogo que ele contratou
    mais os temas que os escritórios dele incluíram pelo portal
    (`temas_incluidos.py`) — ainda sem as conferências."""
    from . import temas_incluidos

    return temas_incluidos.aplicar(
        entendimentos.do_ambiente(tuple(ent.categorias), ambiente),
        ent.pasta(raiz), raiz)


def estrito(base, pasta: pathlib.Path, raiz: pathlib.Path):
    """O catálogo PARA FALAR COM GENTE: tela do filiado, painel nome por
    nome, avisos, veredicto guardado.

    TEMA INCLUÍDO PELO PORTAL E AINDA NÃO CONFERIDO FICA DE FORA, inteiro.
    Enquanto ninguém o conferiu ele é simulação para o escritório e para o
    sindicato (`para_simular`); deixá-lo aqui punha na tela do filiado uma
    oportunidade, a resposta de uma condição e o texto que o advogado
    escreveu — antes de qualquer conferência (revisão de 02/12/2026).
    """
    from . import temas_incluidos

    feitas = vigentes(pasta, base)
    do_portal = set(temas_incluidos.incluidos(pasta, raiz))
    falam = dataclasses.replace(base, entendimentos=tuple(
        e for e in base.entendimentos
        if e.id not in do_portal or e.id in feitas))
    return falam.com_conferidas(tuple(feitas)) if feitas else falam


def do_sindicato(ent, raiz: pathlib.Path, ambiente: dict | None = None):
    """O catálogo como este sindicato o tem, para falar com gente
    (`estrito`). É POR AQUI que painel, tela do filiado, avisos e
    reavaliação carregam: se cada um carregasse por conta própria, um diria
    "pode" e o outro não."""
    return estrito(base_do_sindicato(ent, raiz, ambiente),
                   ent.pasta(raiz), raiz)


def para_simular(ent, raiz: pathlib.Path, ambiente: dict | None = None):
    """Tudo o que se acompanha, conferido ou não — para a lista de teses do
    ESCRITÓRIO e do SINDICATO, que mostra quem cada uma alcançaria."""
    return aplicar(base_do_sindicato(ent, raiz, ambiente), ent.pasta(raiz))
