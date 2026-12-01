"""
Abrir um PDF que veio de fora — num processo à parte, com prazo e teto.

O PDF era aberto DENTRO do servidor. Um arquivo de poucos KB, montado de
propósito (um fluxo enorme compartilhado por muitas páginas), ocupava o
processo por minutos ou estourava a memória da máquina — e o processo é um
só: enquanto ele lia, ninguém entrava, ninguém enviava, e a própria
conferência de saúde ficava sem resposta. Qualquer conta conseguia enviar um
arquivo desses, inclusive a não verificada (auditoria de 29/11/2026).

AGORA QUEM ABRE É OUTRO PROCESSO (`pdf_filho.py`), que nasce com:

- PRAZO: passou de `PRAZO_EM_SEGUNDOS`, é morto;
- TETO DE MEMÓRIA: passou de `TETO_DE_MEMORIA`, o sistema o derruba;
- NADA DO SERVIDOR: nem sessão, nem banco, nem segredo — ambiente vazio.

O QUE ESTOURA QUALQUER LIMITE É "NÃO ABRE". Não é "abre, e alguém lê
depois": um arquivo que derruba o leitor não vai para a fila de uma pessoa
abrir no próprio computador. A dúvida não vira permissão.

O resultado fica guardado pela impressão digital do arquivo: o mesmo PDF é
examinado ("abre? tem texto?") e depois lido ("o que diz?"), e abrir duas
vezes custaria dois processos.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass

PRAZO_EM_SEGUNDOS = 20
#: Medido em 29/11/2026: uma sentença de 300 páginas de texto abre com 256
#: MB. 320 dá folga sem deixar um arquivo sozinho comer a máquina.
TETO_DE_MEMORIA = 320 * 1024 * 1024
#: Quantos PDFs se abrem AO MESMO TEMPO. A máquina de produção tem 1 GB:
#: dois filhos no teto, mais o servidor, cabem; dez não caberiam — e dez
#: arquivos ruins enviados juntos derrubariam a máquina do mesmo jeito que
#: um derrubava antes. O terceiro espera a vez.
AO_MESMO_TEMPO = 2
_GUARDADOS = 48


@dataclass(frozen=True)
class Aberto:
    #: Um leitor consegue abrir e há página.
    abre: bool
    paginas: int = 0
    #: `None` quando o arquivo abre e o texto não sai (uma pessoa lê).
    texto: str | None = ""
    #: A biblioteca de PDF não está instalada neste servidor.
    sem_pypdf: bool = False
    #: O que o arquivo tem que EXECUTA ou esconde coisa ("script", "abrir",
    #: "embutido", "ilegivel"), ou "". Só importa a quem vai ENTREGAR o
    #: arquivo a outra pessoa (o modelo de procuração): o documento que o
    #: filiado manda de si mesmo é lido por máquina e por gente do sindicato.
    ativo: str = ""


_NAO_ABRE = Aberto(abre=False)
_cache: OrderedDict[str, Aberto] = OrderedDict()
_trava = threading.Lock()
_vagas = threading.BoundedSemaphore(AO_MESMO_TEMPO)


def _limites() -> None:  # roda no processo filho, antes de ele começar
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (TETO_DE_MEMORIA, TETO_DE_MEMORIA))
    # Segundos de PROCESSADOR, além do prazo de relógio: um laço que não
    # dorme é morto pelo sistema mesmo se quem espera tiver morrido.
    resource.setrlimit(resource.RLIMIT_CPU,
                       (PRAZO_EM_SEGUNDOS, PRAZO_EM_SEGUNDOS + 2))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def abrir(corpo: bytes) -> Aberto:
    """Abre o PDF no processo à parte. Nunca levanta: o que der errado —
    prazo, memória, resposta estragada — é `abre=False`."""
    marca = hashlib.sha256(corpo).hexdigest()
    with _trava:
        if marca in _cache:
            _cache.move_to_end(marca)
            return _cache[marca]
    with _vagas:
        resultado = _abrir(corpo)
    with _trava:
        _cache[marca] = resultado
        while len(_cache) > _GUARDADOS:
            _cache.popitem(last=False)
    return resultado


def _abrir(corpo: bytes) -> Aberto:
    try:
        filho = subprocess.run(  # noqa: S603 — argumentos fixos, sem shell
            [sys.executable, "-I", _FILHO],
            input=corpo, capture_output=True, timeout=PRAZO_EM_SEGUNDOS,
            preexec_fn=_limites, env={}, cwd=_RAIZ)
    except (subprocess.TimeoutExpired, OSError):
        return _NAO_ABRE
    if filho.returncode != 0:
        return _NAO_ABRE
    try:
        r = json.loads(filho.stdout.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return _NAO_ABRE
    if not isinstance(r, dict):
        return _NAO_ABRE
    if r.get("sem_pypdf"):
        return Aberto(abre=True, sem_pypdf=True)
    if r.get("abre") is not True:
        return _NAO_ABRE
    texto = r.get("texto")
    ativo = r.get("ativo")
    return Aberto(abre=True, paginas=int(r.get("paginas") or 0),
                  texto=texto if isinstance(texto, str) else None,
                  # Resposta sem o campo (ou torta) é "não sei": ativo.
                  ativo=ativo if isinstance(ativo, str) else "ilegivel")


import pathlib  # noqa: E402

_RAIZ = str(pathlib.Path(__file__).resolve().parent.parent)
#: Pelo CAMINHO do arquivo, e com `-I`: o filho não põe a pasta corrente nem
#: variável de ambiente no caminho de busca de módulos.
_FILHO = str(pathlib.Path(__file__).resolve().parent / "pdf_filho.py")
