"""
O RETRATO DA BASE: o que custa caro calcular, guardado enquanto nada mudou.

Medido em 29/11/2026 com 40 mil filiados: cada tela do gestor (panorama,
nome por nome, escritórios, teses) buscava a base inteira no banco e
avaliava as 40 mil pessoas de novo — 6 a 7 segundos POR TELA, e o painel
abre quatro de uma vez.

A REGRA: o que está guardado é servido se o CARIMBO da base é o mesmo de
quando foi calculado. O carimbo é perguntado a cada pedido (uma consulta de
contagem, milissegundos) e resume tudo de que o cálculo depende.

A EXCEÇÃO, DECIDIDA EM 30/11/2026 e só para quem a pede (`atraso`): quando
o cálculo é LENTO — sindicato grande —, o carimbo mudou e o guardado tem
poucos minutos, serve-se o guardado e refaz-se POR TRÁS. Durante uma
campanha a base muda o tempo todo, e sem isto toda abertura do painel
esperava mais de dez segundos. Quem recebe mostra A HORA do número: número
de cinco minutos atrás dito como tal é informação; dito como "agora" seria
erro. Cálculo rápido (sindicato pequeno) nunca cai aqui: sai exato, na hora.

Quem vai DECIDIR com o número (encaminhar, exportar) não passa `atraso`.

UM DE CADA VEZ: se quatro telas pedem o mesmo cálculo juntas, uma calcula
e as outras esperam o resultado dela.

Mora na memória do processo, e só guarda os últimos sindicatos pedidos: o
servidor de produção tem pouca.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict

log = logging.getLogger("protocol.retrato")

#: Cálculo que levou menos que isto não é servido com atraso: refazê-lo na
#: hora custa menos do que explicar a alguém por que o número é de antes.
LENTO_A_PARTIR_DE = 2.0


def dar_a_vez_mais_vezes() -> None:
    """Encurta a fatia de tempo que uma linha de execução segura antes de
    dar a vez às outras (de 5 ms para 0,5 ms).

    MEDIDO em 30/11/2026: enquanto o retrato de 40 mil pessoas era refeito
    (doze segundos de conta pura), cada pedido que fala com o banco ou com
    o disco esperava uma fatia inteira a CADA operação — um envio de
    filiado, que faz dezenas, levou 7 s em vez de 0,3 s. Com a fatia curta
    quem só quer gravar um cadastro passa na frente da conta longa. O custo
    é a conta longa demorar um pouco mais, e é o lado certo de errar.
    """
    import sys

    sys.setswitchinterval(0.0005)


def _linha_de_fundo(tarefa) -> None:
    threading.Thread(target=tarefa, daemon=True, name="retrato").start()


class Retratos:
    def __init__(self, sindicatos: int = 3, *, agora=time.monotonic,
                 em_fundo=_linha_de_fundo) -> None:
        self._sindicatos = sindicatos
        self._agora = agora
        self._em_fundo = em_fundo
        self._trava = threading.Lock()
        #: entidade -> {nome: (carimbo, valor, calculado_em, custou)}
        self._guardados: OrderedDict[str, dict] = OrderedDict()
        self._calculando: dict[tuple[str, str], threading.Lock] = {}
        #: (entidade, nome) com um cálculo de trás em andamento.
        self._refazendo: set[tuple[str, str]] = set()
        #: Sobe a cada `esquecer`. Um cálculo que começou ANTES de alguém
        #: mandar esquecer leu a base de antes, e o resultado dele não entra.
        self._geracao: dict[str, int] = {}

    def de(self, entidade: str, nome: str, carimbo: str, calcular, *,
           atraso: float = 0.0):
        """O valor de `nome` para a entidade.

        `atraso` > 0 aceita o guardado de até tantos segundos atrás quando o
        cálculo é lento, e manda refazer por trás. Sem ele, o valor é sempre
        o do carimbo pedido.
        """
        chave = (entidade, nome)
        with self._trava:
            achado = self._guardados.get(entidade, {}).get(nome)
            if achado is not None and achado[0] == carimbo:
                self._guardados.move_to_end(entidade)
                return achado[1]
            if (achado is not None and atraso > 0
                    and achado[3] >= LENTO_A_PARTIR_DE
                    and self._agora() - achado[2] < atraso):
                if chave not in self._refazendo:
                    self._refazendo.add(chave)
                    self._em_fundo(
                        lambda: self._refazer(entidade, nome, carimbo, calcular))
                return achado[1]
            vez = self._calculando.setdefault(chave, threading.Lock())
        with vez:
            with self._trava:
                achado = self._guardados.get(entidade, {}).get(nome)
                if achado is not None and achado[0] == carimbo:
                    return achado[1]
            return self._calcular_e_guardar(entidade, nome, carimbo, calcular)

    def _calcular_e_guardar(self, entidade, nome, carimbo, calcular):
        with self._trava:
            geracao = self._geracao.get(entidade, 0)
        comeco = self._agora()
        valor = calcular()
        fim = self._agora()
        with self._trava:
            if self._geracao.get(entidade, 0) != geracao:
                return valor            # serve a quem pediu; não se guarda
            self._guardados.setdefault(entidade, {})[nome] = (
                carimbo, valor, fim, fim - comeco)
            self._guardados.move_to_end(entidade)
            while len(self._guardados) > self._sindicatos:
                self._guardados.popitem(last=False)
        return valor

    def _refazer(self, entidade, nome, carimbo, calcular) -> None:
        try:
            with self._trava:
                vez = self._calculando.setdefault((entidade, nome),
                                                  threading.Lock())
            with vez:
                self._calcular_e_guardar(entidade, nome, carimbo, calcular)
        except Exception as falha:  # noqa: BLE001
            # O guardado continua valendo até vencer; o próximo pedido tenta
            # de novo. Só o tipo: a mensagem pode trazer dado de pessoa.
            log.error("não deu para refazer o retrato de %s: %s",
                      entidade, type(falha).__name__)
        finally:
            with self._trava:
                self._refazendo.discard((entidade, nome))

    def esquecer(self, entidade: str) -> None:
        """O que estava guardado deste sindicato não serve mais — nem com
        atraso. É o que chama quem ACABOU DE MUDAR a base pelo painel: o
        gestor que enviou a planilha tem de ver o número novo, não o de
        antes com a hora ao lado."""
        with self._trava:
            self._guardados.pop(entidade, None)
            self._geracao[entidade] = self._geracao.get(entidade, 0) + 1
            if len(self._geracao) > 500:
                self._geracao.pop(next(iter(self._geracao)))
