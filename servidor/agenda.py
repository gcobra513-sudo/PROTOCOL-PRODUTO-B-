"""
O trabalho de fundo, e o silêncio que ele pode criar.

Os dois trabalhos — coletar a movimentação e avisar quem pediu — existiam,
funcionavam, e ninguém os chamava. Comando que alguém precisa lembrar de
rodar é comando que não roda: o aviso ficava pronto, correto e mudo.

**MAS O RISCO DE VERDADE NÃO É ESQUECER DE AGENDAR.** É o agendador morrer
calado. O produto continua prometendo aviso na tela de cadastro, a pessoa
continua marcando o opt-in, e ninguém recebe nada — até o primeiro telefonema
perguntando por uma sentença de três meses atrás. Um trabalho que nunca rodou
e um que roda bem todo dia NÃO PODEM APARECER IGUAIS em lugar nenhum.

Por isso aqui não há só um laço com `sleep`:

    GRAVA CADA EXECUÇÃO  quando, como foi, e o detalhe de quando foi mal
    ARRENDA O TRABALHO   duas instâncias do servidor não rodam a mesma coisa
                         duas vezes — e o arrendamento EXPIRA, para que um
                         processo morto no meio não trave tudo para sempre
    DECLARA O ATRASO     `estado()` diz quem está sem rodar bem, e há quanto

A trava é de BANCO e não de memória, porque duas instâncias não compartilham
memória — e é com duas que o problema aparece.

A ORDEM É COLETAR, DEPOIS AVISAR. Avisar antes de coletar avisaria sobre o
que chegou ontem, sempre um dia atrasado. E os dois são separados de
propósito: se o DataJud cair, a coleta falha e quem já tinha novidade
guardada continua sendo avisado.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import subprocess
import threading
import time

from .banco import sessao

log = logging.getLogger("protocol.agenda")

# O LOG SAI DA MÁQUINA. Em produção ele vai para o serviço de log da
# hospedagem, que guarda e indexa fora do nosso banco e fora da nossa regra
# de apagamento. Então o que identifica alguém é trocado por uma marca ANTES
# de virar linha de log — aqui, no único lugar por onde a saída de toda
# ferramenta diária passa, e não em cada `print` de cada ferramenta (que é
# onde a próxima ferramenta esqueceria). Quem ficou sem aviso, o operador vê
# rodando a ferramenta à mão, na máquina.
_PROCESSO = re.compile(r"(?<!\d)\d{7}-?\d{2}\.?\d{4}\.?\d\.?\d{2}\.?\d{4}(?!\d)")
_CPF = re.compile(r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)")
_EMAIL = re.compile(r"[^\s@'\"<>()]+@[^\s@'\"<>()]+")


def sem_pessoa(texto: str) -> str:
    """O texto, sem número de processo, CPF nem e-mail."""
    texto = _PROCESSO.sub("[processo]", texto)
    texto = _CPF.sub("[CPF]", texto)
    return _EMAIL.sub("[e-mail]", texto)

#: Na ordem em que rodam.
#:
#: `reavaliar` é a ÚLTIMA de propósito: nada hoje depende dela, e pô-la
#: entre `coletar` e `avisar` sugeriria uma dependência que não existe — as
#: duas são sobre movimentação de processo, ela é sobre o veredicto do
#: motor. No dia em que uma movimentação coletada alimentar o veredicto, ou
#: em que o veredicto alimentar um aviso, esta ordem tem de ser revista.
#:
#: `pedidos` é o lembrete a QUEM OPERA de que a planilha de um sindicato
#: deixou pedido esperando (troca de e-mail, entrada com e-mail repetido).
#: Não depende das outras três nem elas dele; fica por último para que uma
#: falha de correio nossa nunca atrase o que é do filiado.
#:
#: `parados` é o lembrete aos ESCRITÓRIOS dos casos que o sindicato
#: encaminhou e eles ainda não confirmaram (`ferramentas/lembrar_parados`).
#: Também não depende das outras; fica no fim pela mesma razão de `pedidos`.
#:
#: `teses` é o aviso da manhã: o que os tribunais julgaram, e quantas pessoas
#: da base alcança (`ferramentas/avisar_teses.py`). Depois de `reavaliar`,
#: porque fala do mesmo catálogo; no fim, porque é e-mail.
# `tribunais` ANTES de `teses`: o aviso da manhã precisa da leitura do dia.
#
# `inscricoes` POR ÚLTIMO: é a única que pode ser envio em massa, e nada do
# que é de todo dia espera por ela (`convocar`).
TAREFAS = ("coletar", "avisar", "reavaliar", "pedidos", "parados",
           "tribunais", "teses",
           "copia", "inscricoes")

#: A partir de quanto tempo sem uma execução BOA o trabalho conta como
#: atrasado. Os trabalhos são diários: menos que 24h daria alarme falso a
#: cada variação de horário; mais que três dias deixaria um fim de semana
#: inteiro de silêncio passar por normal.
TOLERANCIA_HORAS = 36

#: Por quanto tempo uma instância segura o trabalho. Maior que a execução
#: mais longa que se espera — a coleta leva de 22 a 43 s por processo,
#: medidos —, e curto o bastante para que uma instância morta não bloqueie a
#: rodada do dia seguinte.
ARRENDAMENTO_SEGUNDOS = 3600


def assumir(url: str, entidade: str, tarefa: str,
            segundos: int = ARRENDAMENTO_SEGUNDOS) -> bool:
    """Tenta ficar com o trabalho. `False` quer dizer "outra instância está".

    O `WHERE` do `DO UPDATE` é a trava inteira: ele só deixa assumir quando
    não há arrendamento ou quando o que havia já venceu. Duas instâncias
    chegando juntas disputam a MESMA linha, e o banco serializa — que é
    exatamente o que memória nenhuma faria.
    """
    with sessao(url, entidade) as cur:
        cur.execute(
            "INSERT INTO execucao (entidade, tarefa, arrendado_ate) "
            "VALUES (%s, %s, now() + make_interval(secs => %s)) "
            "ON CONFLICT (entidade, tarefa) DO UPDATE SET "
            "  arrendado_ate = now() + make_interval(secs => %s) "
            "WHERE execucao.arrendado_ate IS NULL "
            "   OR execucao.arrendado_ate < now()",
            (entidade, tarefa, segundos, segundos),
        )
        return cur.rowcount > 0


def registrar(url: str, entidade: str, tarefa: str, ok: bool,
              detalhe: str = "") -> None:
    """O resultado da execução, e ele é o produto desta tabela.

    `ultima_boa` só anda quando `ok`. Contar a tentativa como sucesso faria o
    painel dizer "rodou hoje" enquanto ninguém é avisado há semanas — que é
    precisamente o engano que este módulo existe para impedir.
    """
    with sessao(url, entidade) as cur:
        cur.execute(
            "INSERT INTO execucao (entidade, tarefa, ultima_em, ultima_ok, "
            "ultimo_detalhe, ultima_boa, arrendado_ate) "
            "VALUES (%s,%s, now(), %s, %s, CASE WHEN %s THEN now() END, NULL) "
            "ON CONFLICT (entidade, tarefa) DO UPDATE SET "
            "  ultima_em = now(), ultima_ok = EXCLUDED.ultima_ok, "
            "  ultimo_detalhe = EXCLUDED.ultimo_detalhe, "
            "  ultima_boa = CASE WHEN EXCLUDED.ultima_ok "
            "                    THEN now() ELSE execucao.ultima_boa END, "
            "  arrendado_ate = NULL",
            (entidade, tarefa, ok, detalhe[:500], ok),
        )


def renovar(url: str, entidade: str, tarefa: str,
            segundos: int = ARRENDAMENTO_SEGUNDOS) -> None:
    """Quem JÁ ESTÁ com o trabalho estica o arrendamento. Para o trabalho
    que anda em voltas e passa de uma hora: sem renovar, a rodada seguinte
    o assumiria por cima, e a pessoa receberia dois e-mails."""
    with sessao(url, entidade) as cur:
        cur.execute(
            "UPDATE execucao SET arrendado_ate = "
            "now() + make_interval(secs => %s) WHERE tarefa = %s",
            (segundos, tarefa))


def ultima_boa(url: str, entidade: str, tarefa: str):
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT ultima_boa FROM execucao WHERE tarefa = %s", (tarefa,)
        )
        linha = cur.fetchone()
        return linha[0] if linha else None


def estado(url: str, entidade: str) -> list[dict]:
    """O estado de TODAS as tarefas, inclusive as que nunca rodaram.

    Tarefa que nunca rodou aparece, e aparece como ATRASADA. O estado mais
    perigoso é o que parece vazio: uma lista sem a tarefa faria quem lê
    concluir que não há nada a fazer.
    """
    # O ATRASO É MEDIDO PELO RELÓGIO DO BANCO, como o arrendamento. Era pelo
    # da instância: com o relógio da máquina torto, o campo `atrasado` de
    # `/saude` — a manchete deste módulo — mentia.
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT tarefa, ultima_boa, ultima_em, ultima_ok, "
            "       now() - ultima_boa > make_interval(hours => %s) "
            "FROM execucao", (TOLERANCIA_HORAS,)
        )
        por_tarefa = {t: (b, e, k, a) for t, b, e, k, a in cur.fetchall()}

    saida = []
    for tarefa in TAREFAS:
        boa, em, ok, passou = por_tarefa.get(tarefa, (None, None, None, None))
        # Nunca rodou bem (`boa` nulo, e a conta do banco dá nulo): atrasada.
        atrasado = boa is None or bool(passou)
        # `ultimo_detalhe` NÃO SAI DAQUI, e a coluna continua existindo.
        # Esta função alimenta `/saude`, que não exige sessão, e o detalhe
        # era o stdout cru do subprocesso: o de `avisar_movimentacao.py`
        # termina listando CPF e e-mail de quem ficou sem aviso, e o do
        # caminho de tempo esgotado carregava a linha de comando inteira,
        # com a URL do banco e a senha. Auditoria independente leu os dois
        # por um GET sem cabeçalho nenhum. "Estado" é se a tarefa rodou e
        # quando; o conteúdo da execução é outra coisa, e tem outro dono.
        saida.append({
            "tarefa": tarefa,
            "ultima_boa": boa.isoformat() if boa else None,
            "ultima_em": em.isoformat() if em else None,
            "ultima_falhou": ok is False,
            "atrasado": atrasado,
        })
    return saida


def detalhe(url: str, entidade: str, tarefa: str) -> str:
    """O detalhe da última execução — CANAL DE OPERADOR, não de monitor.

    Existe separado de `estado` de propósito. `estado` alimenta `/saude`,
    que não exige sessão; este detalhe pode conter o que a execução disse,
    e quem o lê tem de ser alguém com direito a ler. Chamar daqui é a
    decisão explícita de que o chamador é esse alguém.
    """
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT ultimo_detalhe FROM execucao WHERE tarefa = %s", (tarefa,)
        )
        linha = cur.fetchone()
    return (linha[0] if linha else "") or ""


def rodar_uma_vez(url: str, entidade: str, tarefas: dict) -> None:
    """Roda as tarefas desta entidade, uma vez, na ordem.

    **UMA EXCEÇÃO NÃO PODE MATAR O LAÇO.** Se matasse, o produto continuaria
    prometendo aviso na tela de cadastro e ninguém receberia nada — calado, e
    por tempo indeterminado. Cada tarefa é isolada, e a falha vira linha no
    registro em vez de fim do agendador.
    """
    for tarefa in TAREFAS:
        funcao = tarefas.get(tarefa)
        if funcao is None:
            continue
        if not assumir(url, entidade, tarefa):
            log.info("tarefa %s de %s já está com outra instância",
                     tarefa, entidade)
            continue
        try:
            saiu = funcao(entidade) or ""
        except Exception as e:  # noqa: BLE001
            log.exception("tarefa %s de %s falhou", tarefa, entidade)
            # SÓ O TIPO DA EXCEÇÃO, nunca a mensagem. A mensagem de uma
            # exceção arbitrária carrega o que ela quiser: a de
            # `TimeoutExpired` carrega a linha de comando inteira, e assim
            # a URL do banco COM SENHA chegou a esta coluna e saiu por uma
            # rota sem sessão. O texto completo está no log, uma linha
            # acima, que é onde o operador olha.
            registrar(url, entidade, tarefa, ok=False,
                      detalhe=f"falhou: {type(e).__name__}")
            continue
        registrar(url, entidade, tarefa, ok=True, detalhe=str(saiu)[:200])


# =====================================================================
# O LAÇO, E COMO ELE SOBE COM O SERVIDOR
# =====================================================================

#: De quanto em quanto tempo o laço acorda. Ele não "roda a cada 6 horas":
#: ele ACORDA a cada 6 horas e só trabalha se já passou o intervalo — assim
#: reiniciar o servidor não dispara uma rodada extra, e perder uma janela
#: não espera um dia inteiro para se recuperar.
ACORDAR_SEGUNDOS = 6 * 3600
#: Quanto tempo tem de ter passado desde a última execução BOA.
INTERVALO_HORAS = 20


def _vencida(url: str, entidade: str, tarefa: str) -> bool:
    """Já passou o intervalo desde a última execução boa? Pelo relógio do
    BANCO — o mesmo que escreveu `ultima_boa`."""
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT now() - ultima_boa >= make_interval(hours => %s) "
            "FROM execucao WHERE tarefa = %s", (INTERVALO_HORAS, tarefa))
        linha = cur.fetchone()
    # Sem linha, ou sem execução boa (a conta dá nulo): vencida.
    return linha is None or linha[0] is None or bool(linha[0])


def _rodar_programa(cfg, programa: str, extra: list[str],
                    entidade: str) -> int:
    """Roda UMA ferramenta para uma entidade e devolve o código de saída.
    O que ela disse vai para o log, sem o que identifica alguém."""
    import os as _os
    import sys as _sys
    from pathlib import Path as _Path

    raiz_do_repo = _Path(__file__).resolve().parent.parent
    comando = [
        _sys.executable, str(raiz_do_repo / "ferramentas" / programa),
        "--entidade", entidade, "--raiz", str(cfg.raiz),
    ] + extra
    # A CREDENCIAL VAI PELO AMBIENTE, NÃO PELA LINHA DE COMANDO.
    # Em `argv` ela aparecia em `/proc/<pid>/cmdline` e, pior, no
    # `str()` de `TimeoutExpired`, que carrega a lista inteira de
    # argumentos — e esse texto era gravado e servido sem sessão.
    # As ferramentas já leem PROTOCOL_DATABASE_URL por padrão;
    # passar explícito mantém o comportamento mesmo quando a
    # `Config` foi montada em código, e não só lida do ambiente.
    ambiente = dict(_os.environ)
    if cfg.banco_url:
        ambiente["PROTOCOL_DATABASE_URL"] = cfg.banco_url
    # O MODO ENSAIO TAMBÉM VAI, pelo mesmo motivo: é ele que deixa a
    # ferramenta escrever o aviso em arquivo quando não há servidor
    # de e-mail. Fora do ensaio ela se recusa — e a recusa vira
    # falha registrada, que aparece em `/saude`.
    if cfg.modo_ensaio:
        ambiente["PROTOCOL_MODO_ENSAIO"] = "1"
    r = subprocess.run(comando, capture_output=True, text=True,
                       timeout=ARRENDAMENTO_SEGUNDOS - 60,
                       env=ambiente)
    # O STDOUT DESTAS FERRAMENTAS É RELATÓRIO PARA HUMANO, e por
    # desenho contém CPF e e-mail de quem ficou sem aviso, e
    # números de processo. Ele nunca vai para o `detalhe`, que é
    # coluna lida por quem monitora, e só vai para o LOG depois de
    # `sem_pessoa`. O agendador precisa do código de saída.
    if r.stdout and r.stdout.strip():
        log.info("%s em %s: %s", programa, entidade,
                 sem_pessoa(r.stdout.strip()))
    if r.stderr and r.stderr.strip():
        log.warning("%s em %s (stderr): %s", programa, entidade,
                    sem_pessoa(r.stderr.strip()))
    return r.returncode


# =====================================================================
# O CONVITE EM MASSA
# =====================================================================
#
# O convite de uma inscrição pode ser dezenas de milhares de e-mails, no
# passo que o serviço de e-mail aceita: horas, não segundos. Três coisas
# decorrem disso:
#
#   NÃO CABE NUMA RODADA   a ferramenta para quando o tempo dela acaba e sai
#                          com `AINDA_HA`; quem recebeu está anotado, e a
#                          volta seguinte continua de onde a anterior parou
#   NÃO SEGURA O LAÇO      o laço do agendador passa por todos os sindicatos
#                          em fila; horas de convite de um atrasariam a
#                          coleta e o aviso de todos os outros. Por isso as
#                          voltas seguintes rodam EM FUNDO (`convocar`)
#   NÃO RODA DUAS VEZES    o arrendamento é o mesmo do agendador, renovado a
#                          cada volta

#: Código de saída de `ferramentas/avisar_inscricoes.py`: andou, o tempo da
#: rodada acabou, e ainda há a quem convidar.
AINDA_HA = 4
#: Quantas voltas seguidas o fundo dá. Com 45 minutos por volta são 9 horas;
#: o que sobrar fica para a rodada do dia seguinte, que recomeça a conta.
VOLTAS_DA_CONVOCACAO = 12

_em_fundo: dict[str, threading.Thread] = {}
_trava_do_fundo = threading.Lock()


def _volta_das_inscricoes(cfg):
    extra = ["--portal", cfg.portal] if getattr(cfg, "portal", "") else []
    extra += ["--por-segundo", str(cfg.emails_por_segundo)]
    return lambda entidade: _rodar_programa(
        cfg, "avisar_inscricoes.py", extra, entidade)


def tarefa_das_inscricoes(cfg, *, uma_volta=None):
    """A tarefa DO DIA: uma volta, dentro do laço. Se ainda há fila, o
    resto vai para o fundo e o laço segue para o próximo sindicato."""
    def executar(entidade: str) -> str:
        codigo = (uma_volta or _volta_das_inscricoes(cfg))(entidade)
        if codigo == AINDA_HA:
            convocar(cfg, entidade)
            return "avisar_inscricoes.py: ainda há fila; continua em fundo"
        if codigo != 0:
            raise RuntimeError(f"avisar_inscricoes.py saiu com {codigo}")
        return "avisar_inscricoes.py saiu com 0"
    return executar


def convocar(cfg, entidade: str, *, uma_volta=None,
             voltas: int = VOLTAS_DA_CONVOCACAO, espera: float = 5.0):
    """Roda os avisos da inscrição desta entidade EM FUNDO, até esvaziar.

    É o que o servidor chama quando o sindicato libera uma inscrição — o
    convite não espera a rodada do dia — e o que a tarefa do dia chama
    quando sobra fila. Devolve a thread, ou `None` se já há uma rodando
    para esta entidade neste processo.
    """
    volta = uma_volta or _volta_das_inscricoes(cfg)
    url = cfg.banco_url if cfg.tem_banco else ""

    def roda() -> None:
        if url:
            # QUEM CHAMOU PODE AINDA ESTAR COM O ARRENDAMENTO (a tarefa do
            # dia o solta logo depois de devolver): espera um pouco. Se
            # continuar ocupado, é outra instância trabalhando — e a rodada
            # do dia pega o que sobrar.
            for _ in range(3):
                if assumir(url, entidade, "inscricoes"):
                    break
                time.sleep(espera)
            else:
                log.info("avisos de inscrição de %s já estão com outra "
                         "instância", entidade)
                return
        ok, detalhe = False, "não rodou"
        try:
            for _ in range(max(voltas, 1)):
                codigo = volta(entidade)
                if codigo != AINDA_HA:
                    break
                if url:
                    renovar(url, entidade, "inscricoes")
            ok = codigo in (0, AINDA_HA)
            detalhe = f"avisar_inscricoes.py saiu com {codigo}"
        except Exception as e:  # noqa: BLE001
            log.exception("avisos de inscrição de %s falharam", entidade)
            # Só o TIPO, como em `rodar_uma_vez`.
            detalhe = f"falhou: {type(e).__name__}"
        if url:
            try:
                registrar(url, entidade, "inscricoes", ok=ok, detalhe=detalhe)
            except Exception:  # noqa: BLE001
                log.exception("não deu para registrar os avisos de %s",
                              entidade)

    with _trava_do_fundo:
        atual = _em_fundo.get(entidade)
        if atual is not None and atual.is_alive():
            return None
        fio = threading.Thread(target=roda, daemon=True,
                               name=f"protocol-inscricoes-{entidade}")
        _em_fundo[entidade] = fio
        fio.start()
    return fio


def tarefas_padrao(cfg):
    """As duas tarefas, ligadas às ferramentas que já existem.

    Chamam os mesmos programas que alguém rodaria à mão: o agendador não é um
    segundo caminho para a mesma coisa. Dois caminhos divergem, e o que roda
    sozinho é o que ninguém olha.
    """
    def _rodar(programa: str, extra: list[str]):
        def executar(entidade: str) -> str:
            codigo = _rodar_programa(cfg, programa, extra, entidade)
            if codigo not in (0, 1):
                raise RuntimeError(f"{programa} saiu com {codigo}")
            # Código 1 é "rodou, mas algo ficou de fora" — e isso É uma falha
            # para o registro: alguém tem de olhar, e é o registro que avisa.
            # O QUE ficou de fora está no log, não aqui.
            if codigo == 1:
                raise RuntimeError(f"{programa} saiu com 1")
            return f"{programa} saiu com 0"
        return executar

    return {
        "coletar": _rodar("coletar_movimentacao.py", []),
        "avisar": _rodar("avisar_movimentacao.py",
                         ["--portal", cfg.portal] if cfg.portal else []),
        # A REAVALIAÇÃO É O PONTO DO VEREDICTO GUARDADO. Uma reavaliação que
        # só roda quando alguém se lembra é uma reavaliação que não
        # acontece, e o produto depende de ela acontecer no dia em que o
        # tribunal julgar — justamente o dia em que ninguém está olhando o
        # catálogo.
        "reavaliar": _rodar("reavaliar_oportunidades.py", []),
        # O LEMBRETE DE PEDIDO QUE ESPERA. O e-mail da hora pode se perder;
        # este repete todo dia enquanto houver pedido, e SAI COM 1 quando
        # não há a quem avisar — pedido esperando sem ninguém saber vira
        # falha registrada, e aparece em `/saude`.
        "pedidos": _rodar(
            "avisar_pedidos.py",
            ["--para", cfg.email_de_quem_opera]
            if cfg.email_de_quem_opera else []),
        # O LEMBRETE DE CASO PARADO. O aviso da hora pode se perder; este
        # repete, uma vez por semana por caso, enquanto o escritório não
        # confirmar. Sai com 1 se o lembrete de algum escritório não saiu.
        "parados": _rodar("lembrar_parados.py", []),
        # A LEITURA DOS TRIBUNAIS: o arquivo oficial do STJ, uma vez por dia
        # para todos os sindicatos (a ferramenta não repete o download).
        "tribunais": _rodar("ler_tribunais.py", []),
        # O AVISO DA MANHÃ: novidade nos tribunais, uma vez por novidade.
        "teses": _rodar("avisar_teses.py", []),
        # A CÓPIA DE SEGURANÇA DOS DOCUMENTOS, para o segundo depósito. A
        # cópia diária do banco não inclui os PDFs.
        "copia": _rodar("copiar_cofre.py", []),
        # OS AVISOS DA INSCRIÇÃO COM PRAZO: o convite a quem é alcançado, o
        # lembrete perto do prazo e o resumo ao escritório.
        "inscricoes": tarefa_das_inscricoes(cfg),
    }


def uma_rodada(cfg, tarefas) -> None:
    """Uma passada por todas as entidades do cadastro.

    FORA DO LAÇO de propósito, para poder ser exercitada por teste. Era um
    fecho dentro de `subir`, e foi exatamente onde o defeito morou sem ser
    visto: nenhum teste conseguia chegar aqui.

    APLICA AS MESMAS TRAVAS DO HTTP. Elas moravam em `app._entidade`, que só
    é chamada por rota, e este caminho resolvia entidade por
    `Cadastro.todas()`. O mesmo servidor recusava um sindicato por HTTP e
    aqui lia os dados nominais dele e mandava o e-mail.
    """
    from . import entidades as mod_entidades

    cadastro = mod_entidades.Cadastro(cfg.raiz)
    for ent in cadastro.todas():
        if not ent.ativa:
            continue
        recusa = mod_entidades.atendivel(ent, cfg)
        if recusa is not None:
            log.error("agendador recusou %s: %s", ent.apelido, recusa.motivo)
            # REGISTRA, NÃO PULA CALADO. Entidade que desaparece do painel
            # é o silêncio que este módulo existe para impedir: quem olhar
            # tem de ver que há um sindicato no arquivo que este servidor
            # não pode atender. Registrada como falha, ela aparece como
            # atrasada — que é a verdade.
            if cfg.tem_banco:
                for nome in TAREFAS:
                    try:
                        registrar(cfg.banco_url, ent.apelido, nome, ok=False,
                                  detalhe=f"recusada: {recusa.motivo}")
                    except Exception:  # noqa: BLE001
                        log.exception("não deu para registrar a recusa de %s",
                                      ent.apelido)
            continue
        # O MANIFESTO NÃO DORME ATRASADO. Na base grande ele deixa de ser
        # refeito a cada envio (`deposito._manifesto_depois_do_envio`); aqui
        # ele é posto em dia. Sem marca de atraso, não custa nada.
        try:
            from . import deposito

            deposito.manifesto_em_dia(ent, cfg.raiz)
        except Exception:  # noqa: BLE001
            log.exception("não deu para pôr o manifesto de %s em dia",
                          ent.apelido)
        pendentes = {
            nome: f for nome, f in tarefas.items()
            if _vencida(cfg.banco_url, ent.apelido, nome)
        }
        if pendentes:
            rodar_uma_vez(cfg.banco_url, ent.apelido, pendentes)


def subir(cfg):
    """O laço que roda junto com o servidor: devolve `(comecar, parar)`.

    QUEM LIGA E DESLIGA É O CICLO DE VIDA DO APP (`criar_app`). Era
    `@app.on_event`, que o FastAPI descontinuou e que não tinha teste: no dia
    em que sumisse, o agendador deixaria de subir calado.

    EM THREAD, nunca no laço de eventos: a coleta leva de 22 a 43 s por
    processo, medidos, e isso dentro do laço travaria o portal inteiro
    enquanto durasse.

    `daemon=True` para que a thread não segure o desligamento: um servidor
    que não encerra porque um trabalho de fundo está dormindo é um servidor
    que alguém mata à força, e aí o arrendamento fica preso até expirar.
    """
    import threading

    parar = threading.Event()

    def laco() -> None:
        # Espera um pouco antes da primeira rodada: subir servidor e
        # começar a falar com tribunal no mesmo segundo faz o primeiro
        # pedido de um filiado esperar por nada.
        parar.wait(30)
        tarefas = tarefas_padrao(cfg)
        while not parar.is_set():
            try:
                uma_rodada(cfg, tarefas)
            except Exception:  # noqa: BLE001
                # O LAÇO NÃO MORRE. Se morresse, o produto continuaria
                # prometendo aviso e ninguém receberia nada — calado.
                log.exception("rodada do agendador falhou inteira")
            parar.wait(ACORDAR_SEGUNDOS)

    thread = threading.Thread(target=laco, name="protocol-agenda", daemon=True)

    def comecar() -> None:
        thread.start()
        log.info("agendador no ar: acorda a cada %ds", ACORDAR_SEGUNDOS)

    return comecar, parar.set
