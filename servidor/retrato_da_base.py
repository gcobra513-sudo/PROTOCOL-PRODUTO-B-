"""
O CÁLCULO do retrato da base — o que as telas do sindicato tiram da base
inteira —, e ONDE ele roda.

`calcular` é uma função só, sem servidor em volta: busca a base, avalia
todo mundo UMA vez e devolve o resultado pequeno (contagens, as linhas da
lista já em texto, quem pode ser encaminhado por ação, as teses). Quem
guarda o resultado, e por quanto tempo, é `retrato.py`.

EM OUTRO PROCESSO, QUANDO A BASE É GRANDE (30/11/2026). Medido com 40 mil
pessoas: são doze segundos de conta pura e perto de 900 MB de pico. Dentro
do servidor, essa memória não volta para o sistema depois (o Python a
segura), e numa máquina de um núcleo a conta disputa a vez com quem só quer
enviar um cadastro. Num processo à parte, a memória é devolvida inteira
quando ele termina, e se o sistema tiver de matar alguém por falta de
memória, mata a conta — não o servidor que está atendendo as pessoas.

Base pequena continua dentro do servidor: subir outro processo custa meio
segundo, mais do que a conta inteira de um sindicato pequeno.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import pathlib
import pickle
import subprocess
import sys

from nucleo import cadastro as conta
from nucleo import entendimentos, motor, panorama, participacao

from . import banco, conferidas, deposito, fichas, substituidos, vigia

log = logging.getLogger("protocol.retrato")

#: Quantos nomes de exemplo por grupo de mudança de veredicto.
NOMES_POR_MUDANCA = 10
#: A partir de quantas afirmações no banco o cálculo vai para outro
#: processo. Uma pessoa tem por volta de vinte: isto são umas 2.500 pessoas.
OUTRO_PROCESSO_A_PARTIR_DE = 50_000
#: Quanto o cálculo em outro processo pode levar.
PRAZO_EM_SEGUNDOS = 600


class NaoCalculou(RuntimeError):
    """O cálculo em outro processo não terminou. A mensagem não leva dado."""


def cpf_mascarado(cpf: str) -> str:
    """`***.444.777-**`: dá para o gestor distinguir dois homônimos, e
    não é o CPF. O inteiro só sai na exportação, que é pedida de
    propósito e registrada."""
    d = conta.so_digitos(cpf)
    return f"***.{d[3:6]}.{d[6:9]}-**" if len(d) == 11 else ""


def a_encaminhar(base: list, acao: str) -> list[str]:
    """Quem a triagem manda ao escritório, por uma ação: quem JÁ SE
    CADASTROU no portal e não está fora dela.

    Quem nunca entrou não tem documento nem demanda para o escritório
    receber — encaminhar a base inteira seria despejar nele uma lista de
    nomes. E "não está fora" em vez de "participa": enquanto o período
    ou o rol da ação não estão conferidos, a participação é dúvida, e
    dúvida é exatamente o que o escritório existe para resolver.
    """
    return [p.cpf for p in base if p.cadastrou and any(
        x.acao == acao and x.estado != participacao.NAO_PARTICIPA
        for x in p.participacoes)]


def linha_da_pessoa(a) -> dict:
    return {
        "nome": a.nome,
        "cpf": cpf_mascarado(a.cpf),
        "cadastrou": a.cadastrou,
        "pode": a.pode,
        "depende_de": list(a.depende_de),
        "acoes": [{"id": p.acao, "estado": p.estado}
                  for p in a.participacoes],
        "oportunidades": [
            {
                "trilha": o.trilha,
                "referencia": o.referencia,
                "rotulo": o.rotulo,
                "veredicto": o.veredicto,
                "falta": [{"quem": f.quem, "o_que": f.o_que}
                          for f in o.falta],
            }
            for o in a.oportunidades
        ],
    }


def base_e_lidos(raiz: pathlib.Path, banco_url: str, ent):
    """(a base inteira, os documentos já lidos). Do banco quando há banco,
    do diário quando não há."""
    if not banco_url:
        return deposito.ler_diario(ent.pasta(raiz)), None
    return (banco.base(banco_url, ent.apelido),
            banco.fatos_lidos_da_entidade(banco_url, ent.apelido))


def avaliar(raiz: pathlib.Path, ambiente: dict, ent, registros, lidos) -> list:
    catalogo = conferidas.do_sindicato(ent, raiz, ambiente)
    return panorama.por_pessoa(
        registros, catalogo, lidos,
        substituidos.por_cpf(ent.pasta(raiz)),
        fichas.por_cpf(ent.pasta(raiz)))


def o_que_mudou(banco_url: str, ent, catalogo, base) -> dict:
    """O que mudou de veredicto no catálogo de AGORA, agrupado e com nome.

    SEM BANCO, DIZ QUE NÃO SABE. Devolver `total: 0` afirmaria que nada
    mudou — e é exatamente esse o relatório tranquilizador que faz
    ninguém perceber. A dúvida não vira resposta.

    O NOME VEM DA BASE QUE JÁ ESTÁ EM MÃOS, não de uma consulta nova:
    quem monta o panorama já leu a base inteira. E nome, não CPF:
    "3 pessoas mudaram de FALTA para PODE" não é acionável, porque o
    gestor liga para gente — e o CPF em claro numa resposta de API é um
    segundo lugar com dado pessoal.
    """
    vazio = {"catalogo": catalogo.assinatura, "total": 0,
             "sem_banco": not banco_url, "grupos": []}
    if not banco_url or not catalogo.assinatura:
        return vazio
    try:
        mudou = banco.mudancas(banco_url, ent.apelido,
                               assinatura=catalogo.assinatura)
    except Exception:  # noqa: BLE001
        log.exception("não deu para apurar as mudanças ent=%s", ent.apelido)
        # Falha de apuração também não vira zero: `sem_banco` é a forma
        # de dizer "não dá para saber", e é o que a tela mostra.
        return {**vazio, "sem_banco": True}

    nomes = {}
    for envio in base:
        linha = envio.get("linha") or {}
        digitos = conta.so_digitos(linha.get("cpf") or "")
        if digitos:
            nomes[digitos] = str(linha.get("nome_completo") or "")

    grupos: dict[tuple[str, str, str, str], list[str]] = {}
    for m in mudou:
        chave = (m["referencia"], m["trilha"], m["de"], m["para"])
        grupos.setdefault(chave, []).append(
            nomes.get(m["cpf"]) or "(sem nome na base)")
    return {
        "catalogo": catalogo.assinatura,
        "total": len(mudou),
        "sem_banco": False,
        "grupos": [
            {"referencia": referencia, "trilha": trilha, "de": de,
             "para": para, "pessoas": len(quem),
             "exemplos": sorted(quem)[:NOMES_POR_MUDANCA]}
            for (referencia, trilha, de, para), quem in sorted(grupos.items())
        ],
    }


def calcular(raiz: pathlib.Path, banco_url: str, ambiente: dict, ent) -> dict:
    """TUDO O QUE AS TELAS DO SINDICATO TIRAM DA BASE INTEIRA, de UMA busca
    e UMA avaliação."""
    catalogo = conferidas.do_sindicato(ent, raiz, ambiente)
    registros, lidos = base_e_lidos(raiz, banco_url, ent)
    # A ORDEM É PELA MEMÓRIA. Medido: a base inteira ocupa perto de 400 MB
    # e as pessoas avaliadas outros 330. Primeiro o que só precisa da base
    # (teses, mudanças); depois avalia-se; e a base é SOLTA antes de as
    # linhas virarem texto — os dois juntos com o texto passavam de 1 GB.
    saida = {
        "teses": vigia.da_entidade(ent, raiz, banco_url=banco_url,
                                   ambiente=ambiente,
                                   base=(registros, lidos)),
        "mudancas": o_que_mudou(banco_url, ent, catalogo, registros),
        # A HORA DO NÚMERO é a de quando a base foi LIDA.
        "calculado_em": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    }
    # O TAMANHO DE CADA CARREIRA, para o radar: quem olha um tema novo vê
    # de quanta gente se está falando neste sindicato.
    saida["carreiras"] = panorama.carreiras(registros, catalogo)
    pessoas = avaliar(raiz, ambiente, ent, registros, lidos)
    leu = lidos is not None
    del registros, lidos
    saida["panorama"] = panorama.resumir(pessoas, catalogo, leu_documentos=leu)
    saida["a_encaminhar"] = {acao.id: a_encaminhar(pessoas, acao.id)
                             for acao in catalogo.acoes}
    saida["nomes"] = {a.cpf: a.nome for a in pessoas}
    # QUANTOS cada tese ou ação alcança (quem não está FORA dela): é o
    # "podem se inscrever" da inscrição com prazo. Contagem, sem nomes.
    alcance: dict[str, int] = {}
    for a in pessoas:
        for o in a.oportunidades:
            if o.veredicto != motor.NAO_PODE:
                alcance[o.referencia] = alcance.get(o.referencia, 0) + 1
    saida["alcance"] = alcance
    # JÁ EM TEXTO, e pessoa por pessoa: 40 mil dicionários guardados pesam
    # dez vezes o texto que viram, e montar a lista inteira antes de
    # converter dobrava o pico.
    saida["pessoas_json"] = "[" + ",".join(
        json.dumps(linha_da_pessoa(a), ensure_ascii=False,
                   separators=(",", ":"))
        for a in pessoas) + "]"
    return saida


def e_grande(carimbo_do_banco: str) -> bool:
    """A base passa do tamanho em que a conta vai para outro processo? Lê
    do carimbo, que já foi pedido: o primeiro número é a contagem de
    afirmações."""
    try:
        return int(carimbo_do_banco.split(":", 1)[0]) >= OUTRO_PROCESSO_A_PARTIR_DE
    except ValueError:
        return False


def calcular_em_outro_processo(raiz: pathlib.Path, banco_url: str,
                               ambiente: dict, ent) -> dict:
    """O mesmo `calcular`, num processo que nasce e morre para isto.

    O QUE ELE PRECISA SABER VAI PELA ENTRADA, não pela linha de comando nem
    pelo ambiente: o endereço do banco tem senha, e a linha de comando de
    um processo qualquer um na máquina lê. O que volta é o resultado,
    empacotado — vindo do NOSSO código, rodando o mesmo arquivo.
    """
    pedido = json.dumps({"raiz": str(raiz), "banco_url": banco_url,
                         "ambiente": dict(ambiente),
                         "apelido": ent.apelido}).encode("utf-8")
    try:
        filho = subprocess.run(  # noqa: S603 — argumentos fixos, sem shell
            [sys.executable, "-m", "servidor.retrato_da_base"],
            input=pedido, capture_output=True, timeout=PRAZO_EM_SEGUNDOS,
            cwd=str(pathlib.Path(__file__).resolve().parent.parent),
            env={"PATH": "/usr/local/bin:/usr/bin:/bin",
                 "PYTHONHASHSEED": "0", "LC_ALL": "C.UTF-8"})
    except subprocess.TimeoutExpired:
        raise NaoCalculou("o cálculo da base passou do prazo") from None
    if filho.returncode != 0:
        # Só o código: a saída de erro pode trazer nome de gente.
        log.error("o cálculo da base em outro processo saiu com %s ent=%s",
                  filho.returncode, ent.apelido)
        raise NaoCalculou("o cálculo da base não terminou")
    return pickle.loads(filho.stdout)  # noqa: S301 — saída do nosso processo


def _principal() -> int:
    from . import entidades

    pedido = json.loads(sys.stdin.buffer.read())
    raiz = pathlib.Path(pedido["raiz"])
    ent = entidades.Cadastro(raiz).resolver(pedido["apelido"])
    resultado = calcular(raiz, pedido["banco_url"], pedido["ambiente"], ent)
    sys.stdout.buffer.write(pickle.dumps(resultado, pickle.HIGHEST_PROTOCOL))
    return 0


if __name__ == "__main__":
    raise SystemExit(_principal())
