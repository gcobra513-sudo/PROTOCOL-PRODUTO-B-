"""
O RETRATO DA BASE: o que custa caro calcular, guardado enquanto nada mudou.

Medido em 29/11/2026 com 40 mil filiados: cada tela do gestor (panorama,
nome por nome, escritórios, teses) buscava a base inteira no banco e
avaliava as 40 mil pessoas de novo — 6 a 7 segundos POR TELA, e o painel
abre quatro de uma vez.

A REGRA É UMA SÓ: o que está guardado só é servido se o CARIMBO da base é
o mesmo de quando foi calculado. O carimbo é perguntado a cada pedido (uma
consulta de contagem, milissegundos) e resume tudo de que o cálculo
depende. Mudou qualquer coisa, calcula de novo — não há "vale por um
minuto": número velho na tela de quem decide é pior que tela lenta.

E UM DE CADA VEZ: se quatro telas pedem o mesmo cálculo juntas, uma calcula
e as outras esperam o resultado dela, em vez de quatro cálculos iguais
disputando o mesmo processador.

Mora na memória do processo, e só guarda os últimos sindicatos pedidos: o
servidor de produção tem 1 GB.
"""
from __future__ import annotations

import threading
from collections import OrderedDict


class Retratos:
    def __init__(self, sindicatos: int = 3) -> None:
        self._sindicatos = sindicatos
        self._trava = threading.Lock()
        #: entidade -> {nome: (carimbo, valor)}
        self._guardados: OrderedDict[str, dict] = OrderedDict()
        self._calculando: dict[tuple[str, str], threading.Lock] = {}

    def de(self, entidade: str, nome: str, carimbo: str, calcular):
        """O valor de `nome` para a entidade — o guardado, se o carimbo é o
        mesmo; senão, `calcular()`, guardado para os próximos."""
        with self._trava:
            achado = self._guardados.get(entidade, {}).get(nome)
            if achado is not None and achado[0] == carimbo:
                self._guardados.move_to_end(entidade)
                return achado[1]
            vez = self._calculando.setdefault((entidade, nome),
                                              threading.Lock())
        with vez:
            with self._trava:
                achado = self._guardados.get(entidade, {}).get(nome)
                if achado is not None and achado[0] == carimbo:
                    return achado[1]
            valor = calcular()
            with self._trava:
                self._guardados.setdefault(entidade, {})[nome] = (carimbo, valor)
                self._guardados.move_to_end(entidade)
                while len(self._guardados) > self._sindicatos:
                    self._guardados.popitem(last=False)
            return valor

    def esquecer(self, entidade: str) -> None:
        with self._trava:
            self._guardados.pop(entidade, None)
