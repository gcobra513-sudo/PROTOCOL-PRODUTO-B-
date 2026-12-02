"""
O MODELO DE PROCURAÇÃO.

Para o escritório representar o filiado ele precisa da procuração assinada.
A procuração assinada já é um dos documentos que o filiado envia
(`procuracao.pdf`); o que este módulo guarda é o que vem ANTES: o MODELO que
o filiado baixa para assinar. Decidido em 01/12/2026.

AS REGRAS:

1. **O modelo é do escritório.** O texto, os poderes e os nomes dos
   advogados são dele. Este produto não redige procuração nem preenche nome
   de advogado: guarda o PDF que o escritório mandou, byte a byte.
2. **O escritório envia, o sindicato libera** — a mesma regra das inscrições
   (`chamadas.py`). Quem fala com o filiado é o sindicato: enquanto o gestor
   não libera, nenhum filiado vê o arquivo.
3. **A liberação é DAQUELE arquivo.** Quem libera diz a impressão digital
   (sha256) do que abriu. Se o escritório trocou o arquivo depois, a
   liberação não vale — é a lição da conferência de identidade (auditoria
   de 01/12/2026): decidir sobre o que não se viu é o defeito.
4. **Modelo novo não derruba o liberado.** O que o sindicato aprovou
   continua valendo até ele liberar o novo, ou até alguém RETIRAR.
5. **Por ação, ou geral.** O modelo é de uma ação que é do escritório neste
   sindicato; o de ação vazia é o geral, e serve às ações dele que não têm
   modelo próprio.
6. **Não é dado de filiado.** Aqui não entra CPF de ninguém, e por isso o
   apagamento a pedido não tem o que tirar daqui. Quem fez cada ato fica no
   registro de leituras do servidor, não neste arquivo.

7. **A assinatura é por fora, e a do gov.br serve** (confirmado pelo dono
   do produto em 01/12/2026). O filiado assina à mão ou pelo assinador do
   gov.br e envia o PDF assinado como `procuracao.pdf`. O produto não
   assina nem confere assinatura: quem confere é o escritório.

O ARQUIVO (`procuracoes.jsonl`) é uma linha por ato. Os PDFs ficam em
`modelos_de_procuracao/<sha256>.pdf`: o nome É a conferência — o que se lê
do disco tem de dar a mesma impressão digital, senão não é servido.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import pathlib
import re
from dataclasses import dataclass

from . import deposito, escritorios, validacao

ARQUIVO = "procuracoes.jsonl"
PASTA = "modelos_de_procuracao"
TRAVA = ".procuracoes.trava"
#: Uma procuração tem uma ou duas páginas. Cinco megas cobrem a digitalizada.
TETO_EM_BYTES = 5 * 1024 * 1024
#: Páginas. Passou disto não é modelo de procuração — e arquivo comprido é
#: onde se esconde o que a conferência não olha.
PAGINAS_NO_MAXIMO = 20
#: Envios por escritório por dia, somando as ações. Cada envio é um arquivo
#: para o gestor abrir; mais que isto não é correção de modelo.
ENVIOS_POR_DIA = 6

_SHA = re.compile(r"^[0-9a-f]{64}$")
_ACAO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class Recusada(ValueError):
    """O pedido não pode ser atendido, e a mensagem diz por quê."""


@dataclass(frozen=True)
class Modelo:
    escritorio: str
    acao: str           # "" é o geral
    sha: str
    quando: str
    situacao: str       # "proposta" ou "liberada"


@dataclass(frozen=True)
class Linha:
    """O que há para um escritório numa ação: o que espera e o que vale."""
    escritorio: str
    acao: str
    proposta: Modelo | None
    vigente: Modelo | None


def _agora() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _hoje() -> str:
    # O dia de Brasília, como nas inscrições.
    return (dt.datetime.now(dt.UTC) - dt.timedelta(hours=3)).date().isoformat()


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


def _anexar(pasta: pathlib.Path, registro: dict) -> None:
    deposito.anexar_com_fsync(
        pasta / ARQUIVO,
        json.dumps(registro, ensure_ascii=False, sort_keys=True) + "\n")


def _estado(pasta: pathlib.Path) -> dict[tuple[str, str], Linha]:
    estado: dict[tuple[str, str], Linha] = {}
    for r in _linhas(pasta):
        chave = (str(r.get("escritorio") or ""), str(r.get("acao") or ""))
        ato, sha = r.get("ato"), str(r.get("sha") or "")
        antes = estado.get(chave) or Linha(chave[0], chave[1], None, None)
        if ato == "enviado" and _SHA.fullmatch(sha):
            estado[chave] = Linha(*chave, Modelo(
                *chave, sha, str(r.get("quando") or ""), "proposta"),
                antes.vigente)
        elif ato == "liberado" and antes.proposta and antes.proposta.sha == sha:
            estado[chave] = Linha(*chave, None, Modelo(
                *chave, sha, str(r.get("quando") or ""), "liberada"))
        elif ato == "nao_liberado" and antes.proposta \
                and antes.proposta.sha == sha:
            estado[chave] = Linha(*chave, None, antes.vigente)
        elif ato == "retirado":
            estado[chave] = Linha(*chave, None, None)
    return estado


def _em_uso(estado) -> set[str]:
    return {m.sha for linha in estado.values()
            for m in (linha.proposta, linha.vigente) if m}


def _varrer(pasta: pathlib.Path) -> None:
    """Tira do disco o PDF que não é proposta nem vigente de ninguém: modelo
    substituído sem nunca valer não fica guardado."""
    usados = _em_uso(_estado(pasta))
    for arquivo in (pasta / PASTA).glob("*.pdf"):
        if arquivo.stem not in usados:
            arquivo.unlink(missing_ok=True)


def _do_escritorio(pasta: pathlib.Path, escritorio: str, acao: str):
    dono = escritorios.por_id(pasta, escritorio)
    if dono is None:
        raise Recusada("este escritório não está no cadastro do sindicato")
    if acao and (not _ACAO.fullmatch(acao) or acao not in dono.acoes):
        raise Recusada("esta ação não é deste escritório neste sindicato")
    return dono


def enviar(pasta: pathlib.Path, *, escritorio: str, acao: str,
           corpo: bytes) -> Modelo:
    """O escritório manda (ou troca) o modelo. Fica como PROPOSTA.

    Aqui se confere o que não depende de abrir o arquivo: de quem é, para
    qual ação, tamanho e cabeçalho. Abrir o PDF (e recusar conteúdo ativo)
    é de quem chama, porque abrir arquivo de fora é em processo à parte.
    """
    _do_escritorio(pasta, escritorio, acao)
    if not corpo or not validacao.parece_pdf(corpo):
        raise Recusada("envie o modelo em PDF")
    if len(corpo) > TETO_EM_BYTES:
        raise Recusada("o arquivo passa do tamanho de um modelo de procuração")
    sha = hashlib.sha256(corpo).hexdigest()
    with deposito.travada(pasta, TRAVA):
        hoje = _hoje()
        feitos = sum(1 for r in _linhas(pasta)
                     if r.get("ato") == "enviado"
                     and r.get("escritorio") == escritorio
                     and r.get("dia") == hoje)
        if feitos >= ENVIOS_POR_DIA:
            raise Recusada("este escritório já enviou modelos demais hoje; "
                           "tente amanhã")
        destino = pasta / PASTA / f"{sha}.pdf"
        destino.parent.mkdir(parents=True, exist_ok=True)
        parcial = destino.with_suffix(".parcial")
        fd = os.open(parcial, os.O_CREAT | os.O_WRONLY | os.O_TRUNC,
                     deposito.MODO_ARQUIVO)
        with os.fdopen(fd, "wb") as f:
            f.write(corpo)
            f.flush()
            os.fsync(f.fileno())
        os.replace(parcial, destino)
        quando = _agora()
        _anexar(pasta, {"ato": "enviado", "escritorio": escritorio,
                        "acao": acao, "sha": sha, "quando": quando,
                        "dia": hoje})
        _varrer(pasta)
    return Modelo(escritorio, acao, sha, quando, "proposta")


def enviados_no_dia(pasta: pathlib.Path, escritorio: str, dia: str) -> int:
    return sum(1 for r in _linhas(pasta)
               if r.get("ato") == "enviado"
               and r.get("escritorio") == escritorio and r.get("dia") == dia)


def _decidir(pasta: pathlib.Path, escritorio: str, acao: str, sha: str,
             ato: str) -> Modelo:
    with deposito.travada(pasta, TRAVA):
        linha = _estado(pasta).get((escritorio, acao))
        if linha is None or linha.proposta is None:
            raise Recusada("não há modelo esperando liberação aqui")
        if linha.proposta.sha != sha:
            raise Recusada("o escritório trocou o arquivo depois que você o "
                           "abriu. Abra o modelo de novo antes de decidir.")
        quando = _agora()
        _anexar(pasta, {"ato": ato, "escritorio": escritorio, "acao": acao,
                        "sha": sha, "quando": quando})
        _varrer(pasta)
    return Modelo(escritorio, acao, sha, quando,
                  "liberada" if ato == "liberado" else "nao_liberada")


def liberar(pasta: pathlib.Path, escritorio: str, acao: str,
            sha: str) -> Modelo:
    """O sindicato libera O ARQUIVO QUE VIU. Só quem ainda é escritório do
    cadastro, para ação que ainda é dele."""
    _do_escritorio(pasta, escritorio, acao)
    return _decidir(pasta, escritorio, acao, sha, "liberado")


def nao_liberar(pasta: pathlib.Path, escritorio: str, acao: str,
                sha: str) -> Modelo:
    return _decidir(pasta, escritorio, acao, sha, "nao_liberado")


def retirar(pasta: pathlib.Path, escritorio: str, acao: str) -> bool:
    """Tira o que espera e o que vale. Do escritório (o modelo é dele) ou do
    sindicato (quem fala com o filiado). Devolve se havia o que tirar."""
    with deposito.travada(pasta, TRAVA):
        linha = _estado(pasta).get((escritorio, acao))
        if linha is None or (linha.proposta is None and linha.vigente is None):
            return False
        _anexar(pasta, {"ato": "retirado", "escritorio": escritorio,
                        "acao": acao, "quando": _agora()})
        _varrer(pasta)
    return True


def pendentes(pasta: pathlib.Path) -> tuple[Modelo, ...]:
    """O que espera o gestor — só de escritório que ainda está no cadastro."""
    vivos = {e.id for e in escritorios.cadastrados(pasta)}
    return tuple(l.proposta for l in _estado(pasta).values()
                 if l.proposta and l.escritorio in vivos)


def linhas(pasta: pathlib.Path, escritorio: str | None = None
           ) -> tuple[Linha, ...]:
    """Tudo o que há (de um escritório, ou de todos os do cadastro)."""
    vivos = {e.id for e in escritorios.cadastrados(pasta)}
    return tuple(l for l in _estado(pasta).values()
                 if l.escritorio in vivos
                 and (escritorio is None or l.escritorio == escritorio)
                 and (l.proposta or l.vigente))


def vigente(pasta: pathlib.Path, escritorio: str, acao: str) -> Modelo | None:
    """O modelo LIBERADO que serve a esta ação deste escritório: o da ação,
    senão o geral. `None` se o escritório saiu do cadastro."""
    if escritorios.por_id(pasta, escritorio) is None:
        return None
    estado = _estado(pasta)
    for chave in ((escritorio, acao), (escritorio, "")):
        linha = estado.get(chave)
        if linha and linha.vigente:
            return linha.vigente
    return None


def de(pasta: pathlib.Path, escritorio: str, acao: str,
       sha: str) -> Modelo | None:
    """O modelo com ESTA impressão digital, se é a proposta ou o vigente
    desta linha — para quem vai abrir dizer qual arquivo quer."""
    linha = _estado(pasta).get((escritorio, acao))
    for m in ((linha.proposta, linha.vigente) if linha else ()):
        if m and m.sha == sha:
            return m
    return None


def ler(pasta: pathlib.Path, modelo: Modelo) -> bytes:
    """Os bytes do modelo — CONFERIDOS contra a impressão digital. Arquivo
    que mudou no disco não é o que foi liberado, e não sai."""
    if not _SHA.fullmatch(modelo.sha):
        raise Recusada("modelo inválido")
    try:
        corpo = (pasta / PASTA / f"{modelo.sha}.pdf").read_bytes()
    except OSError:
        raise Recusada("o arquivo do modelo não está mais guardado") from None
    if hashlib.sha256(corpo).hexdigest() != modelo.sha:
        raise Recusada("o arquivo guardado não é o que foi enviado")
    return corpo
