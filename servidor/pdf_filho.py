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


#: Ações que um PDF dispara sozinho ou a um clique, e que não cabem num
#: documento que um terceiro manda para outra pessoa abrir.
_ACOES = ("/JavaScript", "/Launch", "/ImportData", "/SubmitForm", "/Rendition")
#: Ações que LEVAM PARA FORA do arquivo: site, outro arquivo, arquivo
#: embutido. Num modelo que um terceiro manda para outra pessoa abrir, são
#: o caminho de uma página falsa. Ditas à parte ("link"), porque o motivo
#: que a pessoa lê é outro.
_PARA_FORA = ("/URI", "/GoToR", "/GoToE")


class _ParaFora(Exception):
    pass


def _campos_ativos(campos, fundo: int = 0) -> bool:
    """Algum campo do formulário (ou filho dele) tem ação própria? O script
    de um campo mora no CAMPO, não no desenho dele na página."""
    if fundo > 12:
        return True
    for campo in campos or ():
        campo = campo.get_object()
        if "/AA" in campo:
            return True
        acao = campo.get("/A")
        if acao is not None and _acao_ativa(acao):
            return True
        if _campos_ativos(campo.get("/Kids"), fundo + 1):
            return True
    return False


def _acao_ativa(acao, fundo: int = 0) -> bool:
    """Esta ação (ou uma encadeada em `/Next`) é das que executam algo?"""
    try:
        acao = acao.get_object()
        if fundo > 8 or not hasattr(acao, "get"):
            return False
        if str(acao.get("/S")) in _ACOES or "/JS" in acao:
            return True
        if str(acao.get("/S")) in _PARA_FORA:
            raise _ParaFora
        proxima = acao.get("/Next")
        if isinstance(proxima, list):
            return any(_acao_ativa(p, fundo + 1) for p in proxima)
        return proxima is not None and _acao_ativa(proxima, fundo + 1)
    except _ParaFora:
        raise
    except Exception:  # noqa: BLE001
        # NÃO DEU PARA LER A AÇÃO: na dúvida, é ativa. Quem pergunta por
        # isto vai entregar o arquivo a outra pessoa.
        return True


def _conteudo_ativo(leitor, total: int) -> str:
    """Diz, numa palavra, o que este PDF tem que executa ou esconde coisa:
    "script", "abrir" (ação ao abrir), "embutido" (arquivo dentro) — ou "".

    Olha o que o leitor de PDF de fato dispara: o catálogo (ao abrir, ações
    adicionais, a árvore de nomes) e as anotações e ações de cada página.
    Procurar a palavra nos bytes não serviria: o conteúdo pode estar em
    fluxo comprimido.
    """
    # SÓ SE AFIRMA DO QUE SE OLHOU INTEIRO: com mais páginas do que as que
    # são percorridas, a resposta é "não sei".
    if total > PAGINAS:
        return "ilegivel"
    try:
        raiz = leitor.trailer["/Root"].get_object()
        if "/AF" in raiz:
            return "embutido"
        nomes = raiz.get("/Names")
        nomes = nomes.get_object() if nomes is not None else {}
        if "/JavaScript" in nomes:
            return "script"
        if "/EmbeddedFiles" in nomes:
            return "embutido"
        if "/AA" in raiz:
            return "abrir"
        abrir_ = raiz.get("/OpenAction")
        if abrir_ is not None:
            alvo = abrir_.get_object()
            # Ir a uma página ao abrir (uma lista de destino) é inofensivo.
            if not isinstance(alvo, list):
                return "script" if _acao_ativa(alvo) else ""
        formulario = raiz.get("/AcroForm")
        if formulario is not None:
            formulario = formulario.get_object()
            # /XFA é formulário com programa dentro; /CO é a ordem de
            # CÁLCULO, que só existe para rodar script de campo.
            if "/XFA" in formulario or "/CO" in formulario:
                return "script"
            if _campos_ativos(formulario.get("/Fields")):
                return "script"
        for i in range(min(total, PAGINAS)):
            pagina = leitor.pages[i]
            if "/AA" in pagina:
                return "abrir"
            for anot in pagina.get("/Annots") or ():
                anot = anot.get_object()
                if str(anot.get("/Subtype")) in ("/FileAttachment", "/RichMedia",
                                                 "/Screen", "/Movie", "/Sound"):
                    return "embutido"
                if "/AA" in anot:
                    return "script"
                acao = anot.get("/A")
                if acao is not None and _acao_ativa(acao):
                    return "script"
    except MemoryError:
        raise
    except _ParaFora:
        return "link"
    except Exception:  # noqa: BLE001
        return "ilegivel"
    return ""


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
    ativo = _conteudo_ativo(leitor, total)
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
        return {"abre": True, "paginas": total, "texto": None, "ativo": ativo}
    return {"abre": True, "paginas": total, "ativo": ativo,
            "texto": "\n".join(pedacos)[:CARACTERES]}


if __name__ == "__main__":
    resposta = abrir(sys.stdin.buffer.read())
    sys.stdout.write(json.dumps(resposta))
