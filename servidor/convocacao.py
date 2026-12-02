"""
OS AVISOS POR E-MAIL DA INSCRIÇÃO COM DATA LIMITE.

A inscrição existe para alcançar todo mundo até o prazo, e convite que só
aparece para quem entra no portal por acaso não alcança (decidido em
30/11/2026). São três avisos:

1. **O CONVITE.** Liberada a inscrição, quem ela alcança é avisado, uma vez.
2. **O LEMBRETE.** Perto do prazo, quem se inscreveu e ainda deve documento.
   E quem foi CONVIDADO e não se inscreveu recebe um único lembrete de que o
   prazo está acabando: o convite sai uma vez, e quem não abriu aquele
   e-mail perderia o prazo sem saber.
3. **O RESUMO AO ESCRITÓRIO.** Quantos se inscreveram desde o último aviso —
   um por dia com a contagem, não um por pessoa: um e-mail a cada inscrito
   é o ruído que faz o escritório parar de abrir os e-mails do portal.

AS REGRAS:

- **Quem fala com o filiado é o sindicato**, no e-mail que O SINDICATO tem
  (`email_de`). Nunca num endereço digitado por alguém: bastaria cadastrar o
  CPF de outra pessoa para receber o que é dela.
- **E-mail é cartão-postal.** Diz que há o que ver e manda entrar no portal:
  não leva nome, CPF nem o veredicto de ninguém. E NÃO PROMETE: quem é
  alcançado pode estar em FALTA, e a dúvida não vira permissão só porque há
  um prazo correndo — "pode ser o seu caso", nunca "você se enquadra".
- **Quem disse que não quer não recebe** (`chamadas.nao_querem`): nenhum
  dos avisos ao filiado. E o convite diz onde se desliga.
- **Ninguém recebe duas vezes.** O que saiu fica anotado no arquivo das
  inscrições (`chamadas.anotar_avisos`), que o apagamento a pedido limpa.
- **O envio em massa tem freio.** São até dezenas de milhares de e-mails:
  ele anda no passo que o serviço de e-mail aceita (`pausa`), para quando o
  tempo da rodada acaba (`acabou`) e continua de onde parou; e, se o correio
  cai, não insiste endereço por endereço — para e conta como falha.

Este módulo não lê a base nem avalia ninguém: recebe o `quadro` pronto, de
quem já fez isso (`ferramentas/avisar_inscricoes.py`).
"""
from __future__ import annotations

import datetime as dt
import pathlib
import time

from . import chamadas, escritorios

#: A quantos dias do prazo sai o lembrete. Uma semana útil: dá tempo de
#: pedir um documento ao RH; mais cedo, vira o segundo convite.
DIAS_DO_LEMBRETE = 5
#: De quantos em quantos envios o que saiu é anotado. Anotar um a um
#: consultaria a base 40 mil vezes; anotar tudo no fim faria uma queda no
#: meio repetir o convite a todo mundo. Em lotes, a queda repete no máximo um.
#: DEZ, e não cinquenta (revisão de 02/12/2026): a base é conferida de novo
#: antes de cada lote, e a dois e-mails por segundo um lote de cinquenta
#: deixava 25 segundos em que quem pedisse para sair ainda recebia o
#: convite. Com dez são cinco — a janela não some, encolhe.
LOTE = 10
#: Tantas falhas SEGUIDAS e o envio para: é o correio que caiu, não o
#: endereço que é ruim.
FALHAS_SEGUIDAS = 10


def _data(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}"


def mensagem_de_convite(*, sindicato: str, rotulo: str, escritorio: str,
                        ate: str, onde: str) -> tuple[str, str]:
    return (
        f"{sindicato}: inscrição aberta até {_data(ate)}",
        f"O {sindicato} abriu inscrição para: {rotulo}.\n\n"
        f"Quem cuida dos inscritos é o {escritorio}, parceiro do sindicato. "
        f"A inscrição vai até {_data(ate)}.\n\n"
        f"Pelo cadastro do sindicato, este pode ser o seu caso. Entre em "
        f"{onde} para ver o que vale para você e decidir se quer "
        f"participar. Ninguém é inscrito sem escolher, e quem se inscreve "
        f"pode sair.\n\n"
        f"Quem se inscreve envia os documentos pelo portal até a mesma "
        f"data.\n\n"
        f"Você recebe este aviso porque é filiado ao {sindicato}. Para não "
        f"receber avisos de inscrição, entre no portal e desligue em "
        f"\"Minhas ações\". Não responda a esta mensagem.\n",
    )


def mensagem_de_lembrete(*, sindicato: str, rotulo: str, ate: str,
                         dias: int, onde: str) -> tuple[str, str]:
    quanto = ("termina hoje" if dias == 0 else "termina amanhã" if dias == 1
              else f"termina em {dias} dias")
    return (
        f"{sindicato}: o prazo dos seus documentos {quanto}",
        f"Você se inscreveu, pelo {sindicato}, em: {rotulo}. A inscrição "
        f"{quanto}, em {_data(ate)}, e ainda falta documento seu.\n\n"
        f"Entre em {onde}: a sua área diz o que falta, e é por lá que se "
        f"envia. Não responda a este e-mail com o documento: ele só é "
        f"recebido pelo portal.\n",
    )


def mensagem_de_ultima_chamada(*, sindicato: str, rotulo: str,
                               escritorio: str, ate: str, dias: int,
                               onde: str) -> tuple[str, str]:
    quanto = ("termina hoje" if dias == 0 else "termina amanhã" if dias == 1
              else f"termina em {dias} dias")
    return (
        f"{sindicato}: a inscrição {quanto}",
        f"A inscrição do {sindicato} para: {rotulo}, com o {escritorio}, "
        f"{quanto}, em {_data(ate)}.\n\n"
        f"Pelo cadastro do sindicato, este pode ser o seu caso, e você "
        f"ainda não se inscreveu. Entre em {onde} para ver o que vale para "
        f"você e decidir.\n\n"
        f"Se não quiser participar, não precisa fazer nada: este é o único "
        f"lembrete deste prazo. Para não receber avisos de inscrição, "
        f"desligue em \"Minhas ações\", no portal. Não responda a esta "
        f"mensagem.\n",
    )


def mensagem_de_resumo(*, sindicato: str, rotulo: str, novos: int,
                       total: int, ate: str) -> tuple[str, str]:
    quantos = "1 novo inscrito" if novos == 1 else f"{novos} novos inscritos"
    ao_todo = "1 inscrito" if total == 1 else f"{total} inscritos"
    return (
        f"{sindicato}: {quantos} para o seu escritório",
        f"Desde o último aviso, {quantos} em: {rotulo}, pelo {sindicato}. "
        f"Ao todo, {ao_todo}. A inscrição vai até {_data(ate)}.\n\n"
        f"Entre no portal do sindicato para ver quem são e abrir os "
        f"documentos. Este aviso não traz o nome nem os dados de ninguém.\n",
    )


class _NoPasso:
    """O correio, no passo que o serviço de e-mail aceita.

    O PASSO É O INTERVALO ENTRE O COMEÇO DE UM ENVIO E O DO SEGUINTE. Somar
    a pausa ao tempo do próprio envio fazia "2 por segundo" virar bem menos
    com um servidor de verdade — e 40 mil convites deixavam de caber nas
    voltas do dia (`agenda.VOLTAS_DA_CONVOCACAO`)."""

    def __init__(self, dentro, pausa: float, relogio, dormir) -> None:
        self._dentro, self._pausa = dentro, pausa
        self._relogio, self._dormir = relogio, dormir
        self._ultimo: float | None = None

    def enviar_mensagem(self, destino: str, assunto: str, corpo: str) -> None:
        if self._ultimo is not None:
            falta = self._ultimo + self._pausa - self._relogio()
            if falta > 0:
                self._dormir(falta)
        self._ultimo = self._relogio()
        self._dentro.enviar_mensagem(destino, assunto, corpo)


def avisar(pasta: pathlib.Path, *, sindicato: str, onde: str, correio,
           quadro: dict, email_de, ainda_na_base, hoje: str | None = None,
           acabou=lambda: False, pausa: float = 0.0, lote: int = LOTE,
           relogio=time.monotonic, dormir=time.sleep) -> dict:
    """Manda o que há por mandar, e devolve a conta. Não levanta por e-mail
    que falhou: `falharam` e `restam` dizem a quem chama o que ficou.

    `quadro` é `{(trilha, referência): {cpf: deve_documento}}` — quem cada
    tese ou ação alcança (quem o motor não põe FORA dela), e se ainda
    depende da pessoa mandar alguma coisa.
    """
    hoje = hoje or chamadas._hoje()
    if pausa:
        correio = _NoPasso(correio, pausa, relogio, dormir)
    conta = {"convites": 0, "sem_email": 0, "lembretes": 0, "ultimas": 0,
             "escritorios": 0, "falharam": 0, "restam": 0}
    todas = chamadas.todas(pasta)
    # O PEQUENO PRIMEIRO. O convite em massa pode levar a rodada inteira, e
    # o resumo ao escritório e o lembrete de prazo não podem esperar por ele.
    for c in todas:
        if c.situacao == "aberta":
            _resumir(pasta, c, sindicato, correio, conta)
    abertas = [c for c in todas if c.aberta_em(hoje)]
    seguidas = [0]
    for c in abertas:
        _lembrar(pasta, c, sindicato, onde, correio, quadro, email_de,
                 ainda_na_base, hoje, conta, acabou, lote, seguidas)
    for c in abertas:
        _convidar(pasta, c, sindicato, onde, correio, quadro, email_de,
                  ainda_na_base, conta, acabou, lote, seguidas, hoje)
    # POR ÚLTIMO, o lembrete a quem não se inscreveu: também é em massa, e
    # um convite que ainda não saiu vale mais que um lembrete.
    for c in abertas:
        _chamar_de_novo(pasta, c, sindicato, onde, correio, quadro, email_de,
                        ainda_na_base, conta, acabou, lote, seguidas, hoje)
    return conta


def _resumir(pasta, c, sindicato, correio, conta) -> None:
    novos = chamadas.novos_para_o_escritorio(pasta, c.id)
    dono = escritorios.por_id(pasta, c.escritorio)
    if not novos or dono is None:
        return
    assunto, corpo = mensagem_de_resumo(
        sindicato=sindicato, rotulo=c.rotulo, novos=novos,
        total=len(chamadas.inscritos(pasta, c.id)), ate=c.ate)
    saiu = False
    for destino in sorted(set(dono.pessoas.values())):
        try:
            correio.enviar_mensagem(destino, assunto, corpo)
            saiu = True
        except Exception:  # noqa: BLE001 — a conta volta para quem chama
            pass
    if saiu:
        chamadas.anotar_resumo(pasta, c.id)
        conta["escritorios"] += 1
    else:
        # NÃO ANOTA: o resumo que não saiu sai na rodada seguinte.
        conta["falharam"] += 1


def _em_lotes(fila, assunto, corpo, *, correio, email_de, ainda_na_base,
              anotar, conta, chave, acabou, lote, seguidas) -> tuple[bool, int]:
    """Manda a mesma mensagem a uma fila de pessoas, com os freios do envio
    em massa. Devolve (chegou ao fim da fila?, quantos não têm e-mail).

    A BASE É CONFERIDA DE NOVO ANTES DE CADA LOTE. A fila é montada no começo
    da rodada e o envio leva horas: quem pediu para sair nesse meio tempo
    não pode receber e-mail só porque já estava na lista. E o que saiu é
    anotado lote a lote — uma queda no meio repete, no máximo, um lote.
    """
    sem_email = 0
    for inicio in range(0, len(fila), max(lote, 1)):
        pedaco = fila[inicio:inicio + max(lote, 1)]
        vivos = {str(c) for c in ainda_na_base(pedaco)}
        foram: list[str] = []
        parou = False
        for n, cpf in enumerate(pedaco):
            if acabou() or seguidas[0] >= FALHAS_SEGUIDAS:
                conta["restam"] += len(fila) - inicio - n
                parou = True
                break
            if cpf not in vivos:
                continue
            destino = email_de(cpf)
            if not destino:
                sem_email += 1
                continue
            try:
                correio.enviar_mensagem(destino, assunto, corpo)
            except Exception:  # noqa: BLE001
                # FICA PARA A PRÓXIMA RODADA: sem anotação, ela tenta de novo.
                conta["falharam"] += 1
                seguidas[0] += 1
                continue
            seguidas[0] = 0
            foram.append(cpf)
        if foram:
            conta[chave] += anotar(foram)
        if parou:
            return False, sem_email
    return True, sem_email


def _lembrar(pasta, c, sindicato, onde, correio, quadro, email_de,
             ainda_na_base, hoje, conta, acabou, lote, seguidas) -> None:
    dias = (dt.date.fromisoformat(c.ate) - dt.date.fromisoformat(hoje)).days
    if not 0 <= dias <= DIAS_DO_LEMBRETE:
        return
    deve = quadro.get((c.trilha, c.referencia), {})
    fila = sorted(cpf for cpf in (chamadas.inscritos(pasta, c.id)
                                  - chamadas.lembrados(pasta, c.id, c.ate)
                                  - chamadas.nao_querem(pasta))
                  if deve.get(cpf) is True)
    assunto, corpo = mensagem_de_lembrete(
        sindicato=sindicato, rotulo=c.rotulo, ate=c.ate, dias=dias, onde=onde)
    _em_lotes(fila, assunto, corpo, correio=correio, email_de=email_de,
              ainda_na_base=ainda_na_base, conta=conta, chave="lembretes",
              acabou=acabou, lote=lote, seguidas=seguidas,
              anotar=lambda foram: chamadas.anotar_avisos(
                  pasta, "lembrete", c.id, foram,
                  ainda_na_base=ainda_na_base, ate=c.ate))


def _chamar_de_novo(pasta, c, sindicato, onde, correio, quadro, email_de,
                    ainda_na_base, conta, acabou, lote, seguidas,
                    hoje) -> None:
    dias = (dt.date.fromisoformat(c.ate) - dt.date.fromisoformat(hoje)).days
    if not 0 <= dias <= DIAS_DO_LEMBRETE:
        return
    dono = escritorios.por_id(pasta, c.escritorio)
    # SÓ QUEM JÁ FOI CONVIDADO, em dia anterior, continua alcançado e não
    # entrou. Quem a tese deixou de alcançar não é chamado de novo.
    fila = sorted((chamadas.convidados_antes_de(pasta, c.id, hoje)
                   & set(quadro.get((c.trilha, c.referencia), {})))
                  - chamadas.inscritos(pasta, c.id)
                  - chamadas.lembrados(pasta, c.id, c.ate, "ultima")
                  - chamadas.nao_querem(pasta))
    assunto, corpo = mensagem_de_ultima_chamada(
        sindicato=sindicato, rotulo=c.rotulo, ate=c.ate, dias=dias, onde=onde,
        escritorio=dono.nome if dono else "um escritório parceiro")
    _em_lotes(fila, assunto, corpo, correio=correio, email_de=email_de,
              ainda_na_base=ainda_na_base, conta=conta, chave="ultimas",
              acabou=acabou, lote=lote, seguidas=seguidas,
              anotar=lambda foram: chamadas.anotar_avisos(
                  pasta, "ultima", c.id, foram,
                  ainda_na_base=ainda_na_base, ate=c.ate))


def _convidar(pasta, c, sindicato, onde, correio, quadro, email_de,
              ainda_na_base, conta, acabou, lote, seguidas, hoje) -> None:
    dono = escritorios.por_id(pasta, c.escritorio)
    alcancados = set(quadro.get((c.trilha, c.referencia), {}))
    # QUEM JÁ SE INSCREVEU não precisa de convite; quem já recebeu, também.
    fila = sorted(alcancados - chamadas.convidados(pasta, c.id)
                  - chamadas.inscritos(pasta, c.id)
                  - chamadas.nao_querem(pasta))
    assunto, corpo = mensagem_de_convite(
        sindicato=sindicato, rotulo=c.rotulo, ate=c.ate, onde=onde,
        escritorio=dono.nome if dono else "um escritório parceiro")
    terminou, sem_email = _em_lotes(
        fila, assunto, corpo, correio=correio, email_de=email_de,
        ainda_na_base=ainda_na_base, conta=conta, chave="convites",
        acabou=acabou, lote=lote, seguidas=seguidas,
        anotar=lambda foram: chamadas.anotar_avisos(
            pasta, "convite", c.id, foram, ainda_na_base=ainda_na_base,
            dia=hoje))
    # SÓ A RODADA QUE CHEGOU AO FIM sabe quantos não têm e-mail.
    if terminou and (fila or chamadas.envio(pasta, c.id)["sem_email"] is None):
        chamadas.anotar_rodada(pasta, c.id, sem_email=sem_email)
    conta["sem_email"] += sem_email
