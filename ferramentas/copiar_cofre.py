#!/usr/bin/env python3
"""
A cópia de segurança dos documentos: leva para o SEGUNDO depósito o que ele
ainda não tem deste sindicato.

    python3 ferramentas/copiar_cofre.py --raiz /dados --entidade sindicato-x

Roda todo dia, pelo agendador. NUNCA APAGA NA CÓPIA (`cofre.espelhar`): se o
depósito principal perder arquivo, a cópia é o que sobra. Quem sai da cópia
é quem pediu para ser apagado, pelo apagamento.

DIZ SÓ QUANTOS. Os caminhos dos arquivos levam o CPF, e esta saída vai para
o log.

SAI COM 0 se copiou (ou se não havia o que copiar), 1 se a cópia falhou.
Sem cópia configurada sai com 0 e DIZ que não há cópia — o servidor já
avisa disso ao subir, e falhar aqui todo dia só ensinaria a ignorar o
alarme.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from servidor import cofre, entidades  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--entidade", required=True)
    p.add_argument("--raiz", default="dados")
    args = p.parse_args(argv)
    raiz = pathlib.Path(args.raiz)
    try:
        ent = entidades.Cadastro(raiz).resolver(args.entidade)
    except LookupError:
        print(f"entidade {args.entidade!r} não existe em {raiz}",
              file=sys.stderr)
        return 2
    try:
        destino = cofre.copia(raiz)
        origem = cofre.padrao(raiz)
    except cofre.AjusteRecusado as e:
        print(f"A CÓPIA NÃO RODOU: {e}", file=sys.stderr)
        return 1
    if destino is None:
        print("sem cópia de segurança configurada (PROTOCOL_COPIA_ENDERECO e as outras quatro): "
              "nada foi copiado")
        return 0
    if not isinstance(origem, cofre.NoS3):
        print("os documentos deste servidor estão no disco, que tem a "
              "própria cópia (a fotografia do volume): nada a copiar")
        return 0
    try:
        feito = cofre.espelhar(origem, destino, ent, pasta=ent.pasta(raiz))
    except Exception as e:  # noqa: BLE001
        # Só o TIPO: a mensagem de um erro de depósito traz o caminho.
        print(f"A CÓPIA DE {ent.apelido} FALHOU: {type(e).__name__}",
              file=sys.stderr)
        return 1
    print(f"cópia de {ent.apelido}: {feito['copiados']} arquivo(s) "
          f"copiado(s), {feito['ja_estavam']} já estavam")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
