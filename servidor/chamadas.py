"""
A INSCRIÇÃO COM DATA LIMITE.

Quando o tribunal muda o entendimento e um escritório parceiro vai entrar
com a ação, o SINDICATO abre a inscrição: para qual tese (ou ação), com qual
escritório, até que dia. O filiado alcançado vê o convite na tela dele e
decide se entra. Quem se inscreve é encaminhado àquele escritório — que
passa a ver os documentos e o contato dele, e ele é avisado disso antes de
clicar.

AS REGRAS:

1. **O escritório propõe, o sindicato libera** (decidido em 30/11/2026).
   Quem sabe que vai entrar com a ação, e até quando, é o escritório. Mas
   quem fala com o filiado é o sindicato: a proposta não aparece para
   ninguém, nem inscreve ninguém, enquanto o gestor não a libera. (O gestor
   também pode abrir uma direto — é propor e liberar de uma vez.) O que
   acontece dentro do escritório depois (montar a peça, propor a ação) não
   é assunto daqui: isto termina em "inscrito, com a documentação".

2. **O prazo vale até o dia, inclusive, e não se encurta.** Prorrogar é
   para a frente. Quem leu "até dia 20" não pode descobrir no dia 15 que
   acabou no dia 14 — para acabar antes, o sindicato ENCERRA, e isso é um
   ato com nome.

3. **Inscrever é do filiado, e sair também.** Ninguém é inscrito por
   planilha nem por terceiro: é a decisão dele de mostrar os documentos a
   um escritório.

4. **Uma inscrição aberta por tese.** Duas, com escritórios ou prazos
   diferentes, fariam a mesma pessoa receber dois convites para a mesma
   coisa.

5. **Só fica guardado quem é da base**, como no rol e nos encaminhamentos —
   e o apagamento a pedido tira a pessoa daqui (`remover_pessoa`).

O ARQUIVO (`inscricoes.jsonl`) é uma linha por ato. Não guarda texto livre.

OS AVISOS POR E-MAIL (`servidor/convocacao.py`) também anotam aqui — quem
já foi convidado, quem já foi lembrado, até onde o escritório já foi
avisado —, para que ninguém receba duas vezes e para que o apagamento a
pedido, que já limpa este arquivo, leve isso junto.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import secrets
from dataclasses import dataclass

from . import deposito, escritorios, validacao

ARQUIVO = "inscricoes.jsonl"
#: Prazo máximo de uma inscrição, em dias. Inscrição "até 2029" é erro de
#: digitação, não decisão.
PRAZO_MAXIMO_EM_DIAS = 365
TRILHAS = ("ajuizar", "executar")
#: Quantas vezes por dia um escritório propõe a MESMA tese num sindicato.
#: Propor e desistir em laço mandava e-mail a todos os gestores a cada
#: volta, sem teto (auditoria de 01/12/2026). Duas cobrem o engano de data.
PROPOSTAS_POR_DIA = 2


class Recusada(ValueError):
    """O pedido não pode ser atendido, e a mensagem diz por quê."""


@dataclass(frozen=True)
class Chamada:
    id: str
    referencia: str
    trilha: str
    rotulo: str
    escritorio: str
    ate: str            # AAAA-MM-DD, o último dia em que se inscreve
    aberta_desde: str
    encerrada: bool = False
    #: "proposta" (o escritório pediu, o sindicato ainda não liberou),
    #: "aberta" ou "recusada".
    situacao: str = "aberta"

    def aberta_em(self, hoje: str) -> bool:
        return (self.situacao == "aberta" and not self.encerrada
                and hoje <= self.ate)


def _hoje() -> str:
    # O DIA DE BRASÍLIA: "até dia 20" é até a meia-noite daqui, não a de
    # Londres — três horas de diferença fechariam a inscrição às 21h.
    return (dt.datetime.now(dt.UTC) - dt.timedelta(hours=3)).date().isoformat()


def _agora() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _linhas(pasta: pathlib.Path) -> list[dict]:
    caminho = pasta / ARQUIVO
    if not caminho.is_file():
        return []
    saida = []
    for bruta in caminho.read_text(encoding="utf-8").splitlines():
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


def _estado(pasta: pathlib.Path):
    """({id: Chamada}, {id: {cpf, ...}}), na ordem em que foram abertas."""
    abertas: dict[str, Chamada] = {}
    inscritos_: dict[str, set[str]] = {}
    for r in _linhas(pasta):
        ato, ident = r.get("ato"), str(r.get("id") or "")
        if ato in ("aberta", "proposta"):
            abertas[ident] = Chamada(
                situacao="aberta" if ato == "aberta" else "proposta",
                id=ident, referencia=str(r.get("referencia") or ""),
                trilha=str(r.get("trilha") or ""),
                rotulo=str(r.get("rotulo") or ""),
                escritorio=str(r.get("escritorio") or ""),
                ate=str(r.get("ate") or ""),
                aberta_desde=str(r.get("quando") or ""))
            inscritos_.setdefault(ident, set())
        elif ident not in abertas:
            continue
        elif ato == "prorrogada":
            atual = abertas[ident]
            abertas[ident] = Chamada(**{**atual.__dict__,
                                        "ate": str(r.get("ate") or atual.ate)})
        elif ato in ("liberada", "recusada"):
            if abertas[ident].situacao == "proposta":
                abertas[ident] = Chamada(**{
                    **abertas[ident].__dict__,
                    "situacao": "aberta" if ato == "liberada" else "recusada"})
        elif ato == "encerrada":
            abertas[ident] = Chamada(**{**abertas[ident].__dict__,
                                        "encerrada": True})
        elif ato == "inscrita":
            inscritos_[ident].add(str(r.get("cpf") or ""))
        elif ato == "saiu":
            inscritos_[ident].discard(str(r.get("cpf") or ""))
    return abertas, inscritos_


def _dia(valor: str) -> dt.date:
    try:
        return dt.date.fromisoformat((valor or "").strip())
    except ValueError:
        raise Recusada("diga a data limite como dia, mês e ano") from None


def todas(pasta: pathlib.Path) -> tuple[Chamada, ...]:
    return tuple(_estado(pasta)[0].values())


def por_id(pasta: pathlib.Path, ident: str) -> Chamada | None:
    return _estado(pasta)[0].get(ident)


def inscritos(pasta: pathlib.Path, ident: str) -> set[str]:
    return set(_estado(pasta)[1].get(ident, set()))


def de_cpf(pasta: pathlib.Path, cpf: str) -> set[str]:
    """As inscrições (ids) em que esta pessoa está."""
    digitos = validacao.so_digitos(cpf)
    return {i for i, quem in _estado(pasta)[1].items() if digitos in quem}


def do_escritorio(pasta: pathlib.Path, escritorio: str) -> tuple[Chamada, ...]:
    """As propostas e inscrições DESTE escritório — e de mais nenhum."""
    return tuple(c for c in _estado(pasta)[0].values()
                 if c.escritorio == escritorio)


def abrir(pasta: pathlib.Path, *, referencia: str, trilha: str, rotulo: str,
          escritorio: str, ate: str, quem: str,
          hoje: str | None = None) -> Chamada:
    """O SINDICATO abre direto: já nasce aberta."""
    return _criar(pasta, "aberta", referencia=referencia, trilha=trilha,
                  rotulo=rotulo, escritorio=escritorio, ate=ate, quem=quem,
                  hoje=hoje)


def propor(pasta: pathlib.Path, *, referencia: str, trilha: str, rotulo: str,
           escritorio: str, ate: str, quem: str,
           hoje: str | None = None) -> Chamada:
    """O ESCRITÓRIO propõe: fica esperando o sindicato liberar."""
    return _criar(pasta, "proposta", referencia=referencia, trilha=trilha,
                  rotulo=rotulo, escritorio=escritorio, ate=ate, quem=quem,
                  hoje=hoje)


def liberar(pasta: pathlib.Path, ident: str, *, quem: str,
            hoje: str | None = None) -> Chamada:
    """O sindicato libera a proposta: ela vira inscrição aberta."""
    hoje = hoje or _hoje()
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        proposta = _a_que_existe(pasta, ident)
        if proposta.situacao != "proposta":
            raise Recusada("esta proposta já foi decidida")
        if proposta.ate < hoje:
            raise Recusada(
                "a data limite desta proposta já passou. Peça ao escritório "
                "uma nova, com outra data.")
        if escritorios.por_id(pasta, proposta.escritorio) is None:
            raise Recusada("este escritório não está mais entre os parceiros")
        for c in _estado(pasta)[0].values():
            if c.referencia == proposta.referencia and c.aberta_em(hoje):
                raise Recusada(
                    "já há uma inscrição aberta para isto. Encerre aquela "
                    "antes de liberar esta.")
        _anexar(pasta, {"ato": "liberada", "id": ident, "quando": _agora(),
                        "quem": quem})
    return _a_que_existe(pasta, ident)


def nao_liberar(pasta: pathlib.Path, ident: str) -> Chamada:
    """O sindicato não libera — ou o escritório desiste da proposta."""
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        if _a_que_existe(pasta, ident).situacao != "proposta":
            raise Recusada("esta proposta já foi decidida")
        _anexar(pasta, {"ato": "recusada", "id": ident, "quando": _agora()})
    return _a_que_existe(pasta, ident)


def _criar(pasta: pathlib.Path, ato: str, *, referencia: str, trilha: str,
           rotulo: str, escritorio: str, ate: str, quem: str,
           hoje: str | None = None) -> Chamada:
    hoje = hoje or _hoje()
    referencia, rotulo = (referencia or "").strip(), (rotulo or "").strip()
    if not referencia or not rotulo:
        raise Recusada("diga para qual tese ou ação é a inscrição")
    if trilha not in TRILHAS:
        raise Recusada("a inscrição é para ajuizar ou para executar")
    limite = _dia(ate)
    if limite.isoformat() < hoje:
        raise Recusada("a data limite já passou")
    if (limite - dt.date.fromisoformat(hoje)).days > PRAZO_MAXIMO_EM_DIAS:
        raise Recusada("a data limite está a mais de um ano — confira o ano")
    if escritorios.por_id(pasta, escritorio) is None:
        raise Recusada("este escritório não está entre os parceiros do "
                       "sindicato")
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        # A PROPOSTA DESISTIDA CONTINUA CONTANDO para o teto do dia.
        if (ato == "proposta" and propostas_no_dia(
                pasta, escritorio, referencia, hoje) >= PROPOSTAS_POR_DIA):
            raise Recusada(
                "seu escritório já propôs esta inscrição hoje mais de uma "
                "vez. Tente amanhã, ou fale com o sindicato.")
        for c in _estado(pasta)[0].values():
            if c.referencia != referencia:
                continue
            if c.aberta_em(hoje):
                raise Recusada(
                    "já há uma inscrição aberta para isto. Prorrogue ou "
                    "encerre aquela antes de abrir outra.")
            if (ato == "proposta" and c.situacao == "proposta"
                    and c.escritorio == escritorio and c.ate >= hoje):
                raise Recusada(
                    "você já propôs esta inscrição, e o sindicato ainda não "
                    "decidiu.")
        nova = Chamada(id=secrets.token_hex(8), referencia=referencia,
                       trilha=trilha, rotulo=rotulo[:200],
                       escritorio=escritorio, ate=limite.isoformat(),
                       aberta_desde=_agora(),
                       situacao="aberta" if ato == "aberta" else "proposta")
        _anexar(pasta, {"ato": ato, "id": nova.id,
                        "referencia": nova.referencia, "trilha": nova.trilha,
                        "rotulo": nova.rotulo, "escritorio": nova.escritorio,
                        "ate": nova.ate, "quando": nova.aberta_desde,
                        "dia": hoje, "quem": quem})
    return nova


def propostas_no_dia(pasta: pathlib.Path, escritorio: str, referencia: str,
                     dia: str) -> int:
    """Quantas propostas este escritório fez para esta tese neste dia —
    liberadas, recusadas ou desistidas, todas contam."""
    return sum(1 for r in _linhas(pasta)
               if r.get("ato") == "proposta"
               and r.get("escritorio") == escritorio
               and r.get("referencia") == referencia
               and str(r.get("dia") or str(r.get("quando") or "")[:10]) == dia)


def _a_que_existe(pasta: pathlib.Path, ident: str) -> Chamada:
    achada = _estado(pasta)[0].get(ident)
    if achada is None:
        raise Recusada("esta inscrição não existe")
    return achada


def prorrogar(pasta: pathlib.Path, ident: str, ate: str, *,
              hoje: str | None = None) -> Chamada:
    limite = _dia(ate).isoformat()
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        atual = _a_que_existe(pasta, ident)
        if atual.situacao != "aberta":
            raise Recusada("só se prorroga uma inscrição aberta")
        if atual.encerrada:
            raise Recusada("esta inscrição já foi encerrada")
        if limite <= atual.ate:
            raise Recusada(
                "o prazo só anda para a frente. Para acabar antes, encerre "
                "a inscrição.")
        if (dt.date.fromisoformat(limite)
                - dt.date.fromisoformat(hoje or _hoje())).days \
                > PRAZO_MAXIMO_EM_DIAS:
            raise Recusada("a data limite está a mais de um ano — confira o "
                           "ano")
        _anexar(pasta, {"ato": "prorrogada", "id": ident, "ate": limite,
                        "quando": _agora()})
    return _a_que_existe(pasta, ident)


def encerrar(pasta: pathlib.Path, ident: str) -> Chamada:
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        if not _a_que_existe(pasta, ident).encerrada:
            _anexar(pasta, {"ato": "encerrada", "id": ident,
                            "quando": _agora()})
    return _a_que_existe(pasta, ident)


def inscrever(pasta: pathlib.Path, ident: str, cpf: str, *, base_de,
              hoje: str | None = None) -> bool:
    """A pessoa entra na inscrição. `False` se já estava.

    `base_de()` é chamada DENTRO da trava do apagamento: quem pediu para
    sair entre a tela e o clique não volta ao arquivo."""
    digitos = validacao.so_digitos(cpf)
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        chamada = _a_que_existe(pasta, ident)
        if not chamada.aberta_em(hoje or _hoje()):
            raise Recusada("as inscrições para isto já encerraram")
        if digitos not in {validacao.so_digitos(c) for c in base_de()}:
            raise Recusada("esta inscrição é para quem está na base do "
                           "sindicato")
        if digitos in _estado(pasta)[1].get(ident, set()):
            return False
        _anexar(pasta, {"ato": "inscrita", "id": ident, "cpf": digitos,
                        "quando": _agora()})
    return True


def sair(pasta: pathlib.Path, ident: str, cpf: str) -> bool:
    digitos = validacao.so_digitos(cpf)
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        _a_que_existe(pasta, ident)
        if digitos not in _estado(pasta)[1].get(ident, set()):
            return False
        _anexar(pasta, {"ato": "saiu", "id": ident, "cpf": digitos,
                        "quando": _agora()})
    return True


def remover_pessoa(pasta: pathlib.Path, cpf: str) -> int:
    """Tira TODAS as linhas desta pessoa. Para o apagamento a pedido. A
    linha que não der para interpretar fica byte a byte."""
    caminho = pasta / ARQUIVO
    digitos = validacao.so_digitos(cpf)
    if not caminho.is_file() or not digitos:
        return 0
    ficam: list[str] = []
    saem = 0
    for bruta in caminho.read_text(encoding="utf-8").splitlines():
        try:
            dela = str(json.loads(bruta).get("cpf")) == digitos
        except (json.JSONDecodeError, AttributeError):
            dela = False
        if dela:
            saem += 1
        else:
            ficam.append(bruta)
    if not saem:
        return 0
    tmp = caminho.with_suffix(caminho.suffix + ".parcial")
    fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY,
                 deposito.MODO_ARQUIVO)
    try:
        os.write(fd, "".join(l + "\n" for l in ficam).encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    tmp.replace(caminho)
    return saem


# ------------------------------------------------ o que os avisos anotam
#
# NO MESMO ARQUIVO, de propósito: `remover_pessoa` e a varredura do
# apagamento já passam por ele. Um segundo arquivo com CPF seria um segundo
# lugar para esquecer de limpar.

#: `convite`: a inscrição abriu. `lembrete`: inscrito que ainda deve
#: documento. `ultima`: convidado que não se inscreveu, perto do prazo.
ATOS_DE_AVISO = ("convite", "lembrete", "ultima")


def anotar_avisos(pasta: pathlib.Path, ato: str, ident: str, cpfs, *,
                  ainda_na_base, ate: str = "", dia: str = "") -> int:
    """Anota que estas pessoas receberam o aviso. Devolve quantas anotou.

    `ainda_na_base(cpfs)` é chamada DENTRO da trava do apagamento, como em
    `inscrever`: quem pediu para sair entre a conta de quem é alcançado e o
    envio não volta ao arquivo."""
    if ato not in ATOS_DE_AVISO:
        raise ValueError(ato)
    digitos = [validacao.so_digitos(c) for c in cpfs]
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        vivos = {validacao.so_digitos(c) for c in ainda_na_base(digitos)}
        quando = _agora()
        feitos = 0
        for d in digitos:
            if d and d in vivos:
                _anexar(pasta, {"ato": ato, "id": ident, "cpf": d,
                                "quando": quando,
                                **({"ate": ate} if ate else {}),
                                **({"dia": dia} if dia else {})})
                feitos += 1
    return feitos


def convidados(pasta: pathlib.Path, ident: str) -> set[str]:
    return {str(r.get("cpf") or "") for r in _linhas(pasta)
            if r.get("ato") == "convite" and r.get("id") == ident}


def convidados_antes_de(pasta: pathlib.Path, ident: str, dia: str) -> set[str]:
    """Quem recebeu o convite num dia ANTERIOR a `dia`. É a quem cabe um
    lembrete: convite e lembrete no mesmo dia seriam dois e-mails seguidos."""
    return {str(r.get("cpf") or "") for r in _linhas(pasta)
            if r.get("ato") == "convite" and r.get("id") == ident
            and str(r.get("dia") or str(r.get("quando") or "")[:10]) < dia}


def lembrados(pasta: pathlib.Path, ident: str, ate: str,
              ato: str = "lembrete") -> set[str]:
    """Quem já foi lembrado DESTE prazo. Prorrogada, o prazo é outro."""
    return {str(r.get("cpf") or "") for r in _linhas(pasta)
            if r.get("ato") == ato and r.get("id") == ident
            and r.get("ate") == ate}


def anotar_rodada(pasta: pathlib.Path, ident: str, *, sem_email: int) -> None:
    """Quantos alcançados o sindicato não tem como avisar por e-mail. É o
    número que o gestor precisa ver: são os que só sabem pelo portal."""
    # COM A TRAVA: o apagamento reescreve este arquivo inteiro, e uma linha
    # anexada no meio da reescrita se perderia.
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        _anexar(pasta, {"ato": "rodada", "id": ident,
                        "sem_email": int(sem_email), "quando": _agora()})


def envio(pasta: pathlib.Path, ident: str) -> dict:
    """Para a tela do sindicato: quantos convites saíram, e quantos
    alcançados não têm e-mail (`None` enquanto nenhuma rodada contou)."""
    saiu, sem = 0, None
    for r in _linhas(pasta):
        if r.get("id") != ident:
            continue
        if r.get("ato") == "convite":
            saiu += 1
        elif r.get("ato") == "rodada":
            sem = int(r.get("sem_email") or 0)
    return {"convidados": saiu, "sem_email": sem}


def novos_para_o_escritorio(pasta: pathlib.Path, ident: str) -> int:
    """Quantos dos inscritos de HOJE entraram depois do último resumo
    mandado ao escritório."""
    ultimo, entrou = "", {}
    for r in _linhas(pasta):
        if r.get("id") != ident:
            continue
        ato, quando = r.get("ato"), str(r.get("quando") or "")
        if ato == "resumo":
            ultimo = quando
        elif ato == "inscrita":
            entrou[str(r.get("cpf") or "")] = (quando, ultimo)
        elif ato == "saiu":
            entrou.pop(str(r.get("cpf") or ""), None)
    # "Depois do último resumo" é pela ORDEM NO ARQUIVO, não pelo relógio:
    # duas linhas no mesmo segundo teriam a mesma hora.
    return sum(1 for _quando, resumo_de_entao in entrou.values()
               if resumo_de_entao == ultimo)


def anotar_resumo(pasta: pathlib.Path, ident: str) -> None:
    # O instante com fração: `novos_para_o_escritorio` distingue um resumo
    # do outro por ele, e dois no mesmo segundo se confundiriam.
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        _anexar(pasta, {"ato": "resumo", "id": ident,
                        "quando": dt.datetime.now(dt.UTC).isoformat()})


# --------------------------------------------- quem não quer os avisos
#
# A ESCOLHA É DA PESSOA, feita na sessão dela, e vale para os três avisos
# ao filiado. Fica aqui, com o CPF, pelo mesmo motivo dos convites: é o
# arquivo que o apagamento a pedido já limpa.

def preferir(pasta: pathlib.Path, cpf: str, *, receber: bool,
             base_de) -> bool:
    """Guarda se a pessoa quer os avisos de inscrição. `False` se já era
    isso. Só para quem é da base, conferido dentro da trava do apagamento."""
    digitos = validacao.so_digitos(cpf)
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        if digitos not in {validacao.so_digitos(c) for c in base_de()}:
            raise Recusada("esta escolha é de quem está na base do sindicato")
        if (digitos not in nao_querem(pasta)) == receber:
            return False
        _anexar(pasta, {"ato": "avisar" if receber else "nao_avisar",
                        "id": "", "cpf": digitos, "quando": _agora()})
    return True


def nao_querem(pasta: pathlib.Path) -> set[str]:
    """Os CPFs de quem disse que não quer receber os avisos."""
    fora: set[str] = set()
    for r in _linhas(pasta):
        if r.get("ato") == "nao_avisar":
            fora.add(str(r.get("cpf") or ""))
        elif r.get("ato") == "avisar":
            fora.discard(str(r.get("cpf") or ""))
    return fora
