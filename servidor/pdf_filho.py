"""
O processo que ABRE o PDF. Roda sozinho, com prazo e teto de memória postos
por quem o chamou (`pdf_isolado.py`), lê o arquivo da entrada padrão e
responde em JSON na saída.

É de propósito que este arquivo não importa nada do servidor: o que vem de
fora é aberto num processo que não tem a sessão de ninguém, nem o banco, nem
o segredo.
"""
from __future__ import annotations

import io
import json
import logging
import sys

#: Um processo de verdade tem dezenas ou centenas de páginas. Acima disto,
#: o que se lê são as primeiras — o resto não muda se o arquivo abre.
PAGINAS = 600
#: Texto bastante para qualquer sentença; o que passa é cortado.
CARACTERES = 4_000_000


def abrir(corpo: bytes) -> dict:
    try:
        from pypdf import PdfReader
    except ImportError:
        return {"sem_pypdf": True}
    # O pypdf escreve "EOF marker not found" ao receber lixo; aqui a saída
    # é o canal da resposta, e ruído nela é resposta estragada.
    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
    try:
        leitor = PdfReader(io.BytesIO(corpo))
        if leitor.is_encrypted:
            return {"abre": False}
        total = len(leitor.pages)
    except Exception:  # noqa: BLE001
        return {"abre": False}
    if not total:
        return {"abre": False}
    pedacos: list[str] = []
    tamanho = 0
    try:
        for i in range(min(total, PAGINAS)):
            texto = leitor.pages[i].extract_text() or ""
            pedacos.append(texto)
            tamanho += len(texto)
            if tamanho > CARACTERES:
                break
    except MemoryError:
        # Bateu no teto de memória: não é "abre, sem texto" (que mandaria o
        # arquivo adiante como digitalização) — é arquivo que não se aceita.
        raise
    except Exception:  # noqa: BLE001
        # Abre, tem página, e o texto não sai: é o caso de uma pessoa ler.
        return {"abre": True, "paginas": total, "texto": None}
    return {"abre": True, "paginas": total,
            "texto": "\n".join(pedacos)[:CARACTERES]}


if __name__ == "__main__":
    resposta = abrir(sys.stdin.buffer.read())
    sys.stdout.write(json.dumps(resposta))
