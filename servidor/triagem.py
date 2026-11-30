"""
A TRIAGEM DO RADAR, pelo escritório.

O radar (`tribunais.radar`) mostra temas novos que o catálogo NÃO acompanha,
para um advogado dizer se interessam. Aqui fica o que ele disse:

    interessa        chega a quem cuida do catálogo. Incluir um tema é
                     decisão de gente, conferida por advogado — a marca não
                     inclui nada sozinha
    nao_interessa    o tema sai da frente DESTE escritório

A triagem é de cada escritório, em cada sindicato que o contratou: o que um
descarta o outro continua vendo. O arquivo não guarda nada de filiado — só
tribunal, número, a marca e o marcador de quem marcou.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib

from . import deposito

ARQUIVO = "radar_triado.jsonl"
MARCAS = ("interessa", "nao_interessa", "")   # "" desfaz


def marcar(pasta: pathlib.Path, escritorio: str, tribunal: str, numero: str,
           marca: str, *, quem: str) -> bool:
    """Grava a marca. `False` se já era essa (nada muda, nada se avisa)."""
    if marca not in MARCAS:
        raise ValueError(marca)
    if de(pasta, escritorio).get((tribunal, numero), "") == marca:
        return False
    deposito.anexar_com_fsync(pasta / ARQUIVO, json.dumps({
        "tribunal": tribunal, "numero": numero, "marca": marca,
        "escritorio": escritorio, "quem": quem,
        "quando": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    }, ensure_ascii=False, sort_keys=True) + "\n")
    return True


def de(pasta: pathlib.Path, escritorio: str) -> dict[tuple[str, str], str]:
    """(tribunal, número) -> a marca vigente DESTE escritório."""
    caminho = pasta / ARQUIVO
    if not caminho.is_file():
        return {}
    saida: dict[tuple[str, str], str] = {}
    for bruta in caminho.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(bruta)
        except json.JSONDecodeError:
            continue
        if not isinstance(r, dict) or r.get("escritorio") != escritorio:
            continue
        chave = (str(r.get("tribunal") or ""), str(r.get("numero") or ""))
        if r.get("marca") in ("interessa", "nao_interessa"):
            saida[chave] = r["marca"]
        else:
            saida.pop(chave, None)
    return saida


def ja_interessou(pasta: pathlib.Path, escritorio: str, tribunal: str,
                  numero: str) -> bool:
    """Este escritório já marcou este tema como de interesse ALGUMA vez?
    É o que decide se quem cuida do catálogo já foi avisado."""
    caminho = pasta / ARQUIVO
    if not caminho.is_file():
        return False
    for bruta in caminho.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(bruta)
        except json.JSONDecodeError:
            continue
        if (isinstance(r, dict) and r.get("escritorio") == escritorio
                and r.get("tribunal") == tribunal
                and r.get("numero") == numero
                and r.get("marca") == "interessa"):
            return True
    return False
