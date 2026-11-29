"""
O E-MAIL SAI POR FORA DO PEDIDO.

Auditoria de 29/11/2026: quem pedia código para um CPF do cadastro esperava
o servidor de e-mail responder (décimos de segundo, às vezes segundos); quem
pedia para um CPF de fora recebia a resposta na hora. As duas respostas eram
IGUAIS no conteúdo, e o relógio contava a diferença — filiação sindical, que
é dado sensível, lida por tempo de resposta.

Aqui o pedido só põe a mensagem na fila e responde. Quem entrega é outra
linha. A fila tem tamanho: se o servidor de e-mail parar, ela enche e as
mensagens seguintes são recusadas (e isso vai para o log) — melhor que
guardar na memória, sem limite, códigos que já venceram.
"""
from __future__ import annotations

import logging
import queue
import threading

log = logging.getLogger("protocol.despacho")


class Despacho:
    def __init__(self, trabalhadores: int = 2, tamanho: int = 200) -> None:
        self._fila: queue.Queue = queue.Queue(maxsize=tamanho)
        for i in range(trabalhadores):
            threading.Thread(target=self._trabalhar, daemon=True,
                             name=f"despacho-{i}").start()

    def mandar(self, entregar) -> bool:  # noqa: ANN001
        """Põe na fila e volta NA HORA. `False` se a fila está cheia."""
        try:
            self._fila.put_nowait(entregar)
        except queue.Full:
            log.error("fila de e-mail cheia: mensagem não enviada")
            return False
        return True

    def esperar(self) -> None:
        """Até a fila esvaziar. Para teste e para o desligamento."""
        self._fila.join()

    def _trabalhar(self) -> None:
        while True:
            entregar = self._fila.get()
            try:
                entregar()
            except Exception as falha:  # noqa: BLE001
                # Só o TIPO: o texto de uma recusa de SMTP traz o endereço.
                log.error("e-mail não entregue: %s", type(falha).__name__)
            finally:
                self._fila.task_done()
