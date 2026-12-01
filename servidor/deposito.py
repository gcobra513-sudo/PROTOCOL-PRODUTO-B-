"""
A gravação da entrega. É a parte do servidor que não pode errar.

O FORMATO É O MESMO QUE `ferramentas/conferir_entrega.py` JÁ ABRE:

    dados/<entidade>/
      recebidos.jsonl              diário append-only — a verdade
      entrega/
        manifesto.csv              derivado do diário, uma linha por CPF
        52601815906/               pasta com os 11 dígitos do CPF
          procuracao.pdf …
      historico/52601815906/<ts>/  o que um reenvio substituiu

DUAS DECISÕES QUE VALEM A EXPLICAÇÃO:

**O manifesto é derivado, não acumulado.** O diário recebe uma linha por envio
e nunca é reescrito; o manifesto é refeito a partir dele, com o último envio de
cada CPF. Assim um reenvio corrige o cadastro sem deixar duas linhas do mesmo
filiado na planilha que o GESTOR DO SINDICATO abre — e sem perder o que foi
enviado antes, que fica no diário e no histórico. É o mesmo desenho do diário de
protocolo que já existe no projeto, pelo mesmo motivo.

**A ordem é diário → arquivos → manifesto, e isso é de propósito.** Uma queda
no meio tem que deixar um estado que grita, não um que engana:

- cair depois do diário e antes dos arquivos deixa linha sem pasta, e o
  verificador reprova dizendo qual arquivo falta. Alto e claro;
- cair antes de refazer o manifesto se resolve sozinho no envio seguinte, e
  `reconstruir_manifesto()` resolve na hora;
- a ordem inversa — arquivos primeiro — deixaria pasta sem linha no manifesto.
  O verificador percorre o manifesto, então essa pasta ficaria **invisível**:
  documentos de uma pessoa no disco e ninguém sabendo que ela se cadastrou.

Entre um erro que aparece e um que não aparece, a gente escolhe o que aparece.
"""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import fcntl
import hashlib
import io
import json
import os
import re
import time
import threading
import pathlib
import secrets
from dataclasses import dataclass, field

from nucleo import cadastro as conta

from . import cofre as cofres
from . import validacao
from .entidades import Entidade

DIARIO = "recebidos.jsonl"
MANIFESTO = "manifesto.csv"
TRAVA = ".trava"
PARCIAL = ".parcial"
HISTORICO = "historico"

MODO_PASTA = 0o700
MODO_ARQUIVO = 0o600


@dataclass(frozen=True)
class Recibo:
    protocolo: str
    recebido_em: str
    cpf: str
    entidade: str
    arquivos: dict[str, str]
    substituiu: str
    #: O registro EXATO que foi anexado ao diário, para quem precisa
    #: projetar só este envio em vez de reler o diário inteiro.
    #:
    #: Existe porque a rota de cadastro chamava `banco.reconstruir` com
    #: `ler_diario(...)` — todos os registros — e `reconstruir` é a função
    #: de RECUPERAÇÃO. O custo de atender um envio passava a crescer com o
    #: acervo: medido, 279 comandos SQL com 12 registros no diário.
    #:
    #: Com padrão vazio para não quebrar quem constrói `Recibo` à mão, mas
    #: `depositar` sempre o preenche.
    registro: dict = field(default_factory=dict)

    def para_json(self) -> dict:
        # `registro` NÃO entra: é o que nós gravamos, não o que a pessoa
        # pediu de volta, e devolvê-lo faria a resposta repetir a linha
        # inteira do cadastro sem motivo.
        return {
            "protocolo": self.protocolo,
            "recebido_em": self.recebido_em,
            "entidade": self.entidade,
            "arquivos": self.arquivos,
            "substituiu": self.substituiu,
            # A pessoa precisa SABER que parte do que mandou vai ser lida
            # por gente, e por isso demora mais: aceitar calado a deixaria
            # esperando uma resposta sem saber por que ela não vem.
            "aguardando_leitura": list(
                self.registro.get("aguardando_leitura") or []
            ),
        }


def novo_protocolo(agora: dt.datetime | None = None) -> str:
    agora = agora or dt.datetime.now(dt.UTC)
    return f"PRT-{agora:%Y%m%d}-{secrets.token_hex(4).upper()}"


#: A PLANILHA DO SINDICATO E O APAGAMENTO A PEDIDO NÃO RODAM AO MESMO TEMPO.
#:
#: A planilha confere quem pediu para sair e DEPOIS grava; o apagamento
#: marca o tombstone e DEPOIS remove. Intercalados, a pessoa era apagada —
#: com a varredura dizendo que não sobrou nada — e voltava logo em seguida,
#: escrita pela planilha que a tinha conferido um instante antes. Medido em
#: 10/11/2026: acervo, duas tabelas do banco e o rol.
#:
#: É OUTRA trava, e não a do depósito, de propósito: o apagamento chama o
#: depósito por dentro (para redigir o diário), e `flock` não é reentrante —
#: a mesma trava, tomada duas vezes no mesmo processo, espera por si mesma
#: para sempre.
TRAVA_DO_APAGAMENTO = ".apagamento.trava"


@contextlib.contextmanager
def travada(pasta: pathlib.Path, nome: str):
    """Segura a trava `nome` da entidade enquanto o bloco roda."""
    pasta.mkdir(parents=True, exist_ok=True)
    fd = os.open(pasta / nome, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _travada(pasta: pathlib.Path):
    """Uma gravação por entidade de cada vez.

    Sem isto, dois envios simultâneos reescrevem o manifesto ao mesmo tempo e
    um dos dois desaparece da planilha — com os arquivos no disco, o que é o
    pior dos dois mundos.
    """
    return travada(pasta, TRAVA)


def anexar_com_fsync(caminho: pathlib.Path, linha: str) -> None:
    """Escreve e força o disco. Diário que não sobrevive à queda não é diário."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(caminho, os.O_CREAT | os.O_APPEND | os.O_WRONLY, MODO_ARQUIVO)
    try:
        os.write(fd, linha.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)


def ler_diario(pasta_entidade: pathlib.Path) -> list[dict]:
    caminho = pasta_entidade / DIARIO
    if not caminho.is_file():
        return []
    registros = []
    for numero, linha in enumerate(
        # POR "\n", e não `splitlines()`: este quebra também em U+2028 e
        # companhia, que o JSON grava crus dentro de um campo — e um
        # registro inteiro virava dois pedaços ilegíveis.
        caminho.read_text("utf-8").split("\n"), start=1
    ):
        linha = linha.strip()
        if not linha:
            continue
        try:
            registros.append(json.loads(linha))
        except json.JSONDecodeError:
            # Uma linha truncada por queda no meio da escrita não invalida as
            # outras. Avisamos pelo retorno em vez de derrubar a leitura.
            registros.append({"_ilegivel": numero})
    return registros


#: O que faz uma planilha tratar a célula como FÓRMULA em vez de texto.
#: Excel, LibreOffice e Google Sheets concordam nos quatro primeiros; a
#: tabulação e o retorno de carro entram porque alguns importadores comem o
#: espaço em branco inicial e caem no caractere seguinte.
_GATILHOS_DE_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def _sem_formula(valor: str) -> str:
    """Neutraliza uma célula que uma planilha interpretaria como fórmula.

    `manifesto.csv` é escrito PARA SER ABERTO POR GENTE — é por isso que
    este módulo escolhe `\\r\\n`, "porque esta planilha é aberta por gente,
    no Excel em português". E quem abre é o gestor do sindicato, que confia
    no arquivo porque fomos nós que o geramos.

    Sem isto, um filiado que digitasse `=HYPERLINK(...)` no nome tinha
    aquilo executado na máquina de quem abrisse o arquivo. A fronteira
    atravessada é filiado -> gestor, por um canal em que o gestor não tem
    como desconfiar.

    NÃO APAGA NADA. O apóstrofo vai na frente e o texto da pessoa continua
    inteiro, visível e legível — inclusive para quem ler o CSV por
    programa, que só precisa saber desta regra. Apagar seria esconder do
    sindicato o que a pessoa escreveu, e o que a pessoa escreveu é
    justamente o que ele precisa ver.
    """
    if valor.startswith(_GATILHOS_DE_FORMULA):
        return "'" + valor
    return valor


def _csv_do_diario(registros: list[dict]) -> str:
    """O manifesto: último envio de cada CPF, na ordem das colunas do contrato."""
    por_cpf: dict[str, dict[str, str]] = {}
    for reg in registros:
        linha = reg.get("linha")
        if not isinstance(linha, dict):
            continue
        # `cpf` e não `id_externo`: o contrato do Produto B identifica a
        # pessoa pelo próprio CPF, já normalizado em dígitos. `id_externo`
        # era do manifesto do Produto A.
        cpf = validacao.so_digitos(linha.get("cpf") or "")
        if cpf:
            por_cpf[cpf] = linha
    buffer = io.StringIO(newline="")
    # \r\n porque esta planilha é aberta por gente, no Excel em português.
    escritor = csv.DictWriter(
        buffer,
        fieldnames=list(conta.CAMPOS),
        extrasaction="ignore",
        lineterminator="\r\n",
    )
    escritor.writeheader()
    for cpf in sorted(por_cpf):
        escritor.writerow({
            c: _sem_formula(str(por_cpf[cpf].get(c, "")))
            for c in conta.CAMPOS
        })
    return buffer.getvalue()


def reconstruir_manifesto(
    entidade: Entidade, raiz: pathlib.Path
) -> pathlib.Path:
    """Refaz `manifesto.csv` a partir do diário. Idempotente, e é o reparo."""
    pasta = entidade.pasta(raiz)
    entrega = entidade.entrega(raiz)
    entrega.mkdir(parents=True, exist_ok=True)
    os.chmod(entrega, MODO_PASTA)
    destino = entrega / MANIFESTO
    tmp = entrega / (MANIFESTO + ".parcial")
    tmp.write_text(_csv_do_diario(ler_diario(pasta)), encoding="utf-8")
    os.chmod(tmp, MODO_ARQUIVO)
    tmp.replace(destino)
    return destino


def cpf_na_linha_crua(bruta: str, digitos: str) -> bool:
    """Este CPF aparece nesta linha que não se conseguiu ler? Com ou sem a
    pontuação: a linha é um pedaço de JSON, e o CPF pode estar dos dois
    jeitos."""
    return bool(digitos) and digitos in re.sub(r"[.\-\s]", "", bruta)


def redigir_no_diario(
    entidade: Entidade, raiz: pathlib.Path, cpf: str
) -> int:
    """Apaga o CONTEÚDO dos envios desta pessoa, mantendo o registro.

    O QUE SOBRA: `protocolo`, `recebido_em`, `entidade` e `apagado_em`. O
    que sai: `linha` e `arquivos` — o nome, o CPF, o e-mail e as somas dos
    documentos.

    POR QUE NÃO REMOVER A LINHA. O diário é a AUTORIDADE deste produto, e
    remover a linha perderia duas coisas: a evidência de que houve um envio
    ali, e o protocolo que a pessoa tem nas mãos. Ela volta perguntando
    "o que aconteceu com o meu PRT-...?" e tem de haver resposta.

    E a redação BASTA porque `banco.reconstruir` já pula registro sem
    `linha` (`if not isinstance(linha, dict): continue`). Sem isso, o
    apagamento teria de mexer na projeção também.

    "Append-only" passa a significar **não se edita o conteúdo**, não "não
    se apaga nunca" — e o tombstone é a prova de que foi deliberado.

    Reescreve o arquivo inteiro com troca atômica, dentro da trava, como
    `reconstruir_manifesto` faz. Refaz o manifesto no fim, porque ele é
    derivado do diário.
    """
    digitos = validacao.so_digitos(cpf)
    if len(digitos) != 11:
        raise ValueError("redigir_no_diario exige CPF de 11 dígitos")

    pasta = entidade.pasta(raiz)
    caminho = pasta / DIARIO
    if not caminho.is_file():
        return 0

    agora = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    redigidos = 0
    with _travada(pasta):
        # LÊ AS LINHAS CRUAS, NÃO `ler_diario`.
        #
        # `ler_diario` é lossy de propósito: linha truncada por queda no
        # meio da escrita vira `{"_ilegivel": n}`, para que uma linha ruim
        # não derrube a leitura. Mas reescrever o arquivo a partir disso
        # APAGA os bytes crus — e eles são a única prova de que aquele envio
        # existiu, e o único jeito de honrar o protocolo que a pessoa tem na
        # mão. Apagar A destruía, em silêncio e para sempre, o fragmento do
        # envio de B.
        saida: list[str] = []
        for bruta in caminho.read_text(encoding="utf-8").split("\n"):
            if not bruta.strip():
                continue
            try:
                registro = json.loads(bruta)
            except json.JSONDecodeError:
                # A LINHA ILEGÍVEL DE TERCEIRO FICA, byte a byte. A DA
                # PRÓPRIA PESSOA, NÃO: guardá-la é guardar o CPF, o nome e
                # o e-mail de quem pediu para sair (auditoria de
                # 01/12/2026). Fica a marca de que houve uma linha ali.
                if cpf_na_linha_crua(bruta, digitos):
                    saida.append(json.dumps({"ilegivel_apagada_em": agora}))
                    redigidos += 1
                else:
                    saida.append(bruta)
                continue
            linha = registro.get("linha")
            if (isinstance(linha, dict)
                    and validacao.so_digitos(linha.get("cpf") or "")
                    == digitos):
                registro = {
                    "protocolo": registro.get("protocolo", ""),
                    "recebido_em": registro.get("recebido_em", ""),
                    "entidade": registro.get("entidade", entidade.apelido),
                    "apagado_em": agora,
                }
                redigidos += 1
            saida.append(
                json.dumps(registro, ensure_ascii=False, sort_keys=True)
            )

        # FORÇA O DISCO antes da troca. Este é o único lugar do produto que
        # reescreve o diário inteiro, e o módulo abre dizendo que "diário
        # que não sobrevive à queda não é diário" — mas a primeira versão
        # copiou o padrão de `reconstruir_manifesto`, que não tem fsync
        # porque o manifesto é derivado. O diário é a autoridade: uma queda
        # depois do `replace`, com o tombstone já commitado, levaria o
        # diário de todos.
        tmp = pasta / (DIARIO + ".parcial")
        fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, MODO_ARQUIVO)
        try:
            os.write(fd, ("\n".join(saida) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        tmp.replace(caminho)

    # O manifesto é derivado: refazer é o reparo, e é idempotente.
    reconstruir_manifesto(entidade, raiz)
    return redigidos


def depositar(
    entidade: Entidade,
    raiz: pathlib.Path,
    linha: dict[str, str],
    arquivos: dict[str, bytes],
    aguardando_leitura: tuple[str, ...] = (),
    guarda=None,
) -> Recibo:
    """Grava um cadastro. A linha e os arquivos já passaram por `validacao`.

    `aguardando_leitura` são os nomes dos arquivos que abrem mas não têm
    texto que a máquina leia — scanner, foto. VAI PARA O DIÁRIO, e não só
    para o banco: o diário é a autoridade e o banco é projeção, então uma
    marca que só existisse no banco sumiria na primeira recuperação. A chave
    é gravada SEMPRE, mesmo vazia: lista vazia quer dizer "conferimos, e a
    máquina lê todos"; chave ausente quer dizer registro anterior a esta
    regra, de quando documento sem texto nem entrava.
    """
    cpf = validacao.so_digitos(linha["cpf"])
    if len(cpf) != 11:
        # Não é conferência duplicada por acidente: é o CPF que nomeia a pasta.
        # Se ele chegasse vazio aqui, a pasta seria `entrega/`, e o cadastro de
        # uma pessoa viraria o diretório de todos.
        raise ValueError("depositar exige CPF de 11 dígitos")

    pasta = entidade.pasta(raiz)
    # ONDE OS BYTES VÃO MORAR é do cofre (disco ou depósito na nuvem). O
    # diário e o manifesto ficam aqui de qualquer jeito: são eles que dizem
    # quem enviou o quê.
    guarda = guarda or cofres.padrao(raiz)
    protocolo = novo_protocolo()
    agora = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")

    somas = {
        nome: hashlib.sha256(corpo).hexdigest()
        for nome, corpo in sorted(arquivos.items())
    }

    with _travada(pasta):
        # 1. o diário primeiro. Ver o cabeçalho do módulo para o porquê.
        registro = {
            "protocolo": protocolo,
            "recebido_em": agora,
            "entidade": entidade.apelido,
            "linha": linha,
            "arquivos": somas,
            "aguardando_leitura": sorted(
                n for n in aguardando_leitura if n in somas
            ),
        }
        anexar_com_fsync(
            pasta / DIARIO,
            json.dumps(registro, ensure_ascii=False, sort_keys=True) + "\n",
        )

        # 2. os arquivos. O reenvio manda o anterior para o histórico —
        # ninguém perde documento por ter corrigido o próprio cadastro.
        # (`nome` só pode ser um dos nomes do contrato: `validacao` recusa
        # qualquer outro antes de chegar aqui, e o cofre confere de novo.)
        substituiu = guarda.trocar(entidade, cpf, protocolo, arquivos)

        # 3. o manifesto, refeito do diário — na hora enquanto a base é
        # pequena, de tempos em tempos quando é grande.
        _manifesto_depois_do_envio(entidade, raiz)

    return Recibo(
        protocolo=protocolo,
        recebido_em=agora,
        cpf=cpf,
        entidade=entidade.apelido,
        arquivos=somas,
        substituiu=substituiu,
        registro=registro,
    )


# O ÍNDICE DO DIÁRIO. Medido em 29/11/2026, com 40 mil cadastros: cada envio
# relia o diário inteiro para saber se a pessoa já tinha cadastro (0,3 s) e
# o relia de novo para refazer o manifesto (0,5 s). O diário só CRESCE — a
# única coisa que o reescreve é a redação do apagamento, que troca o arquivo
# — então o que se sabe dele vale até onde já foi lido, e só o trecho novo
# precisa ser lido.
#
# Guarda CPF -> protocolo do último envio, e mais nada: 40 mil linhas
# inteiras na memória de um servidor de 1 GB não se justificam por isto.

class _Indice:
    def __init__(self) -> None:
        self.arquivo = (-1, -1)         # (dispositivo, inode) do diário lido
        self.ate = 0                    # até que byte já foi lido
        self.ultimo: dict[str, str] = {}
        #: CPF -> onde estão, no arquivo, as linhas dos envios dele.
        self.onde: dict[str, list[tuple[int, int]]] = {}
        self.registros = 0


_indices: dict[str, _Indice] = {}
_trava_dos_indices = threading.Lock()


def _indice(pasta_entidade: pathlib.Path) -> _Indice:
    caminho = pasta_entidade / DIARIO
    with _trava_dos_indices:
        ind = _indices.setdefault(str(caminho), _Indice())
        try:
            estado = os.stat(caminho)
        except FileNotFoundError:
            _indices[str(caminho)] = ind = _Indice()
            return ind
        # ARQUIVO TROCADO (redação) OU MENOR do que o já lido: o que se
        # sabia não vale. Recomeça do zero — nunca "ajusta".
        if (estado.st_dev, estado.st_ino) != ind.arquivo or estado.st_size < ind.ate:
            ind = _indices[str(caminho)] = _Indice()
            ind.arquivo = (estado.st_dev, estado.st_ino)
        if estado.st_size == ind.ate:
            return ind
        with open(caminho, "rb") as f:
            f.seek(ind.ate)
            novo = f.read()
        # SÓ LINHA INTEIRA. Uma escrita em andamento deixa o fim sem `\n`;
        # ela é lida na próxima vez, completa.
        fim = novo.rfind(b"\n") + 1
        posicao = ind.ate
        for inteira in novo[:fim].splitlines(keepends=True):
            comeco, posicao = posicao, posicao + len(inteira)
            bruta = inteira.strip()
            if not bruta:
                continue
            ind.registros += 1
            try:
                reg = json.loads(bruta.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue                # linha truncada: `ler_diario` a acusa
            linha = reg.get("linha") if isinstance(reg, dict) else None
            if isinstance(linha, dict):
                digitos = validacao.so_digitos(linha.get("cpf") or "")
                if digitos:
                    ind.ultimo[digitos] = str(reg.get("protocolo", ""))
                    ind.onde.setdefault(digitos, []).append(
                        (comeco, len(inteira)))
        ind.ate += fim
        return ind


def ja_cadastrado(
    entidade: Entidade, raiz: pathlib.Path, cpf: str
) -> str:
    """O protocolo do último envio deste CPF, ou "" se não houver."""
    return _indice(entidade.pasta(raiz)).ultimo.get(
        validacao.so_digitos(cpf), "")


def linhas_de(pasta_entidade: pathlib.Path, cpf: str) -> list[dict]:
    """As linhas de cadastro que ESTA pessoa enviou, da mais antiga à mais
    nova — lendo do diário só os trechos dela, pelo índice."""
    digitos = validacao.so_digitos(cpf)
    ind = _indice(pasta_entidade)
    trechos = list(ind.onde.get(digitos, ()))
    if not trechos:
        return []
    achadas: list[dict] = []
    try:
        with open(pasta_entidade / DIARIO, "rb") as f:
            # O ARQUIVO QUE SE ABRIU É O QUE O ÍNDICE LEU? Uma redação entre
            # o índice e esta leitura troca o arquivo, e os trechos
            # apontariam para o meio da linha de outra pessoa.
            estado = os.fstat(f.fileno())
            if (estado.st_dev, estado.st_ino) != ind.arquivo:
                return linhas_de(pasta_entidade, cpf)
            for comeco, tamanho in trechos:
                f.seek(comeco)
                reg = json.loads(f.read(tamanho).decode("utf-8"))
                linha = reg.get("linha")
                # CONFERE DE NOVO: só sai linha cujo CPF é o pedido.
                if (isinstance(linha, dict) and validacao.so_digitos(
                        linha.get("cpf") or "") == digitos):
                    achadas.append(linha)
    except (OSError, ValueError):
        # Na dúvida, o caminho lento e certo.
        return [r["linha"] for r in ler_diario(pasta_entidade)
                if isinstance(r.get("linha"), dict) and validacao.so_digitos(
                    r["linha"].get("cpf") or "") == digitos]
    return achadas


#: Até este tanto de envios, o manifesto é refeito A CADA envio, como sempre
#: foi. Acima, refazê-lo custa mais que o próprio envio, e ele passa a ser
#: refeito no máximo uma vez a cada `MANIFESTO_A_CADA` segundos. O manifesto
#: é uma planilha de conferência para quem abre a pasta — a autoridade é o
#: diário, e nenhuma tela do portal lê o manifesto.
MANIFESTO_NA_HORA_ATE = 2000
MANIFESTO_A_CADA = 300.0
#: Enquanto existe, o manifesto está ATRASADO em relação ao diário.
MANIFESTO_ATRASADO = "manifesto.atrasado"
_manifesto_refeito_em: dict[str, float] = {}


def _manifesto_depois_do_envio(entidade: Entidade, raiz: pathlib.Path) -> None:
    pasta = entidade.pasta(raiz)
    agora = time.monotonic()
    ultima = _manifesto_refeito_em.get(str(pasta))
    if (_indice(pasta).registros <= MANIFESTO_NA_HORA_ATE
            or (ultima is not None and agora - ultima >= MANIFESTO_A_CADA)):
        manifesto_em_dia(entidade, raiz, de_qualquer_jeito=True)
        return
    if ultima is None:
        # A primeira vez neste processo conta o tempo a partir de agora.
        _manifesto_refeito_em[str(pasta)] = agora
    marca = entidade.entrega(raiz) / MANIFESTO_ATRASADO
    marca.parent.mkdir(parents=True, exist_ok=True)
    marca.touch()


def manifesto_em_dia(entidade: Entidade, raiz: pathlib.Path, *,
                     de_qualquer_jeito: bool = False) -> None:
    """Refaz o manifesto se ele ficou para trás. É o que chama quem vai
    ABRIR o manifesto (e a rodada diária, para ele não dormir atrasado)."""
    marca = entidade.entrega(raiz) / MANIFESTO_ATRASADO
    if not de_qualquer_jeito and not marca.exists():
        return
    reconstruir_manifesto(entidade, raiz)
    marca.unlink(missing_ok=True)
    _manifesto_refeito_em[str(entidade.pasta(raiz))] = time.monotonic()
