"""
O QUE A MÁQUINA LÊ DE UM DOCUMENTO DE IDENTIDADE — para ajudar quem confere.

NÃO DECIDE NADA. Um PDF com o CPF certo escrito nele qualquer um faz; o que
verifica uma pessoa é o "confere" de alguém do sindicato que abriu o
documento. A leitura só adianta o trabalho: diz se achou no texto o CPF da
conta e o nome que o sindicato tem, ou se há ali o CPF de OUTRA pessoa.

Foto e scanner não têm texto: aí a resposta é "não li", e nunca "não
confere" — a dúvida não vira recusa, do mesmo jeito que não vira permissão.
"""
from __future__ import annotations

import re
import unicodedata

from . import validacao

CONFERE = "confere"
NAO_LIDO = "nao_lido"        # não há texto que a máquina leia
NAO_ACHADO = "nao_achado"    # há texto, e o que se procura não está nele
OUTRO = "outro"              # só para o CPF: o documento traz o de outra pessoa

_CPF = re.compile(r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}\s?[-/]?\s?\d{2}(?!\d)")
#: Partículas que um documento abrevia ou omite: não entram na comparação.
_PARTICULAS = {"da", "de", "do", "das", "dos", "e"}


def _plano(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in sem_acento if not unicodedata.combining(c)).casefold()


def ler(texto: str | None, cpf: str, nome: str) -> dict:
    """`{"cpf": ..., "nome": ...}` — o que o texto do documento diz sobre o
    CPF da conta e o nome que o sindicato tem para ele."""
    if not texto or not texto.strip():
        return {"cpf": NAO_LIDO, "nome": NAO_LIDO}
    dele = validacao.so_digitos(cpf)
    lidos = {validacao.so_digitos(m.group()) for m in _CPF.finditer(texto)}
    lidos = {c for c in lidos if validacao.cpf_valido(c)}
    do_cpf = CONFERE if dele in lidos else OUTRO if lidos else NAO_ACHADO

    palavras = [p for p in re.findall(r"[a-z]+", _plano(nome))
                if p not in _PARTICULAS and len(p) > 1]
    no_texto = set(re.findall(r"[a-z]+", _plano(texto)))
    if not palavras:
        do_nome = NAO_LIDO      # o sindicato não tem o nome: nada a comparar
    else:
        do_nome = CONFERE if all(p in no_texto for p in palavras) else NAO_ACHADO
    return {"cpf": do_cpf, "nome": do_nome}
