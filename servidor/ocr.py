"""
A LEITURA DO DOCUMENTO DIGITALIZADO — para SUGERIR, nunca para afirmar.

Scanner e foto são o caso comum de quem tem papel. O PDF abre, mas a página
é uma imagem: `pdf_isolado` não acha texto nenhum, e o documento vai para a
leitura de uma pessoa do sindicato, que digita o que está escrito.

Aqui a máquina lê a imagem (Tesseract, no próprio servidor — o documento não
sai daqui, nem vai para modelo de linguagem) e devolve o texto. Dele,
`sugerir` tira os campos que a tela de leitura pede, cada um COM O TRECHO de
onde saiu.

É SUGESTÃO. Texto lido de imagem erra letra e número, e uma data lida
errada não tem dígito verificador que a denuncie. Então nada do que sai
daqui vira fato sozinho: a pessoa que confere vê o campo preenchido, o
trecho e o documento, e é ela quem confirma. O ganho é não digitar — a
conferência continua sendo de gente.

ISOLADO como a abertura do PDF (`pdf_isolado.py`): outro processo, sem
ambiente, com prazo e teto de memória, numa pasta que some no fim. Quem
manda o arquivo é de fora.
"""
from __future__ import annotations

import hashlib
import resource
import shutil
import subprocess
import tempfile
import threading
from collections import OrderedDict
from dataclasses import dataclass

from nucleo import leitura

#: Quanto a leitura inteira de um documento pode levar.
PRAZO_EM_SEGUNDOS = 90
#: Lê-se o começo: o que a tela pede (processo, dispositivo, data, período)
#: está nas primeiras páginas, e cada página custa segundos de processador.
PAGINAS = 8
TETO_DE_MEMORIA = 900 * 1024 * 1024
_RESOLUCAO = "200"

#: Uma leitura por vez: é conta pesada numa máquina pequena.
_vez = threading.Lock()
_cache: "OrderedDict[str, Lido]" = OrderedDict()
_trava = threading.Lock()
_GUARDADOS = 24


@dataclass(frozen=True)
class Lido:
    #: `None` quando não deu para ler (ferramenta ausente, prazo, arquivo
    #: que não abre). Vazio quando leu e não havia texto.
    texto: str | None
    paginas: int = 0


def disponivel() -> bool:
    """As duas ferramentas estão instaladas, com o português?"""
    if not (shutil.which("pdftoppm") and shutil.which("tesseract")):
        return False
    try:
        linguas = subprocess.run(  # noqa: S603, S607
            ["tesseract", "--list-langs"], capture_output=True, text=True,
            timeout=10).stdout.split()
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "por" in linguas


def _limites() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (TETO_DE_MEMORIA,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (PRAZO_EM_SEGUNDOS,) * 2)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (200 * 1024 * 1024,) * 2)


def _rodar(comando: list[str], pasta: str, prazo: float):
    return subprocess.run(  # noqa: S603 — argumentos fixos, sem shell
        comando, capture_output=True, timeout=max(prazo, 1), cwd=pasta,
        preexec_fn=_limites,
        # SEM AMBIENTE de quem chama: nem segredo, nem banco. Só o caminho
        # das ferramentas, e uma linha de execução (a máquina tem uma).
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "OMP_THREAD_LIMIT": "1",
             "HOME": pasta, "LC_ALL": "C.UTF-8"})


def ler(corpo: bytes) -> Lido:
    """O texto das primeiras páginas de um PDF digitalizado. Nunca levanta."""
    marca = hashlib.sha256(corpo).hexdigest()
    with _trava:
        if marca in _cache:
            _cache.move_to_end(marca)
            return _cache[marca]
    with _vez:
        resultado = _ler(corpo)
    with _trava:
        _cache[marca] = resultado
        while len(_cache) > _GUARDADOS:
            _cache.popitem(last=False)
    return resultado


def _ler(corpo: bytes) -> Lido:
    import time

    if corpo[:5] != b"%PDF-" or not disponivel():
        return Lido(None)
    fim = time.monotonic() + PRAZO_EM_SEGUNDOS
    with tempfile.TemporaryDirectory(prefix="leitura-") as pasta:
        try:
            with open(f"{pasta}/entrada.pdf", "wb") as f:
                f.write(corpo)
            feito = _rodar(["pdftoppm", "-r", _RESOLUCAO, "-gray", "-png",
                            "-f", "1", "-l", str(PAGINAS),
                            "entrada.pdf", "pagina"],
                           pasta, fim - time.monotonic())
            if feito.returncode != 0:
                return Lido(None)
            import pathlib

            imagens = sorted(pathlib.Path(pasta).glob("pagina*.png"))
            pedacos: list[str] = []
            for imagem in imagens:
                pagina = _rodar(["tesseract", imagem.name, "stdout",
                                 "-l", "por", "--psm", "3"],
                                pasta, fim - time.monotonic())
                if pagina.returncode != 0:
                    return Lido(None)
                pedacos.append(pagina.stdout.decode("utf-8", "replace"))
            return Lido("\n".join(pedacos).strip(), len(imagens))
        except (OSError, subprocess.TimeoutExpired):
            return Lido(None)


#: O que a tela de leitura pede, por tipo de documento — e de que achado
#: (`nucleo.leitura`) sai cada campo.
_CAMPOS = {
    "sentenca": {"dispositivo": "dispositivo",
                 "numero_processo": "numero_processo"},
    "certidao_transito": {"transito_em_julgado": "transito_em_julgado"},
    "contribuicao": {"periodo": "periodo"},
}


def sugerir(tipo: str, texto: str | None) -> dict:
    """`{campo: {"valor", "trecho"}}` para a tela de leitura.

    UM CAMPO SÓ É SUGERIDO SE O TEXTO DIZ UMA COISA SÓ. Dois valores
    diferentes para o mesmo campo não viram sugestão: o campo entra em
    `_divergentes`, e quem confere decide olhando o documento. Divergência
    não se resolve sozinha — nem para sugerir.
    """
    campos = _CAMPOS.get(tipo)
    if not campos or not texto:
        return {}
    achados = leitura.ler(texto)
    saida: dict = {}
    divergentes: list[str] = []
    for campo, tipo_do_achado in campos.items():
        dele = [a for a in achados if a.tipo == tipo_do_achado]
        valores = {a.valor for a in dele}
        if len(valores) == 1:
            primeiro = dele[0]
            if campo == "periodo":
                inicio, _, final = primeiro.valor.partition("/")
                saida["periodo_inicio"] = {"valor": inicio,
                                           "trecho": primeiro.trecho}
                saida["periodo_fim"] = {"valor": final,
                                        "trecho": primeiro.trecho}
            else:
                saida[campo] = {"valor": primeiro.valor,
                                "trecho": primeiro.trecho}
        elif len(valores) > 1:
            divergentes.append(campo)
    if divergentes:
        saida["_divergentes"] = sorted(divergentes)
    return saida
