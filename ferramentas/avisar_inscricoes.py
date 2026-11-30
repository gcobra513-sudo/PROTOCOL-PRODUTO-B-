#!/usr/bin/env python3
"""
Os avisos por e-mail da inscrição com data limite.

Liberada a inscrição, quem ela alcança é avisado por e-mail; perto do prazo,
quem se inscreveu e ainda deve documento é lembrado; e o escritório recebe a
contagem de quem entrou desde o último aviso (`servidor/convocacao.py`). O
agendador roda isto todo dia, e o servidor o dispara quando o sindicato
libera uma inscrição.

    python3 ferramentas/avisar_inscricoes.py --entidade demo-sindicato

QUEM É ALCANÇADO sai da MESMA avaliação do painel — a base inteira, pelo
motor. O e-mail é o que o SINDICATO tem (o rol), nunca um digitado.

O CONVITE É ENVIO EM MASSA, e anda no passo que o serviço de e-mail aceita
(`--por-segundo`; o agendador passa o da configuração do servidor). Quando o tempo desta rodada acaba
(`--minutos`), ela para e sai com 4: quem já recebeu está anotado, e a
próxima continua de onde esta parou.

A saída desta ferramenta é só de contagens — nunca nome, CPF nem e-mail.

CÓDIGOS DE SAÍDA, que é o que o agendador lê:

    0  não havia o que avisar, ou saiu tudo
    1  algum aviso NÃO saiu. A falha aparece em /saude
    2  não deu para começar (a entidade não existe)
    4  andou, o tempo acabou e AINDA HÁ a quem convidar
"""
from __future__ import annotations

import argparse
import os
import pathlib
import sys
import time

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from nucleo import motor, pendencia  # noqa: E402
from servidor import (banco, chamadas, convocacao, entidades,  # noqa: E402
                      ingestao, remetente, retrato_da_base, rol, validacao)

#: O mesmo número de `servidor/agenda.AINDA_HA`.
AINDA_HA = 4


def quadro_da_base(raiz: pathlib.Path, banco_url: str, ent) -> dict:
    """{(trilha, referência): {cpf: deve_documento}} — quem cada tese ou
    ação alcança (quem o motor não põe FORA), pela avaliação do painel."""
    quadro: dict[tuple[str, str], dict[str, bool]] = {}
    pessoas = retrato_da_base.avaliar(
        raiz, None, ent, *retrato_da_base.base_e_lidos(raiz, banco_url, ent))
    for a in pessoas:
        for o in a.oportunidades:
            if o.veredicto == motor.NAO_PODE:
                continue
            # DEVE DOCUMENTO quem nem mandou o cadastro, e quem tem algo
            # que depende DELE para a resposta sair.
            deve = (not a.cadastrou) or any(
                f.quem == pendencia.VOCE for f in o.falta)
            quadro.setdefault((o.trilha, o.referencia), {})[
                validacao.so_digitos(a.cpf)] = deve
    return quadro


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--entidade", required=True)
    p.add_argument("--raiz", default="dados")
    p.add_argument("--banco",
                   default=os.environ.get("PROTOCOL_DATABASE_URL", ""))
    p.add_argument("--portal", default="",
                   help="o endereço do portal, para o e-mail dizer onde entrar")
    p.add_argument("--por-segundo", type=int, default=2,
                   help="quantos e-mails de convite por segundo")
    p.add_argument("--minutos", type=float, default=45.0,
                   help="quanto tempo esta rodada pode levar convidando")
    args = p.parse_args()

    raiz = pathlib.Path(args.raiz)
    banco_url = args.banco.strip()
    try:
        ent = entidades.Cadastro(raiz).resolver(args.entidade)
    except LookupError:
        print(f"entidade {args.entidade!r} não existe em {raiz}",
              file=sys.stderr)
        return 2
    pasta = ent.pasta(raiz)
    hoje = chamadas._hoje()
    liberadas = [c for c in chamadas.todas(pasta) if c.situacao == "aberta"]
    if not liberadas:
        # O CASO DE TODO DIA, em quase todo sindicato: sai sem ler a base.
        print("nenhuma inscrição liberada: nada a avisar")
        return 0
    # A BASE INTEIRA só é lida e avaliada se há inscrição ABERTA — o resumo
    # ao escritório, que vale também depois do prazo, não precisa dela.
    quadro = (quadro_da_base(raiz, banco_url, ent)
              if any(c.aberta_em(hoje) for c in liberadas) else {})
    try:
        email_de = rol.carregar(pasta).email_de
    except (rol.RolAusente, ValueError):
        email_de = lambda _cpf: None  # noqa: E731

    # QUEM PEDIU PARA SAIR tem um marcador guardado ANTES de os dados dele
    # serem apagados. Um apagamento que morresse no meio deixaria a pessoa
    # na base: aqui ela já não conta. (Sem o segredo — em ensaio — não há
    # como reconhecer o marcador, e vale só a base.)
    marcador_de = (ingestao.marcador_pelo_ambiente()
                   if os.environ.get("PROTOCOL_SEGREDO", "").strip() else None)

    def ainda_na_base(cpfs) -> set[str]:
        if banco_url:
            vivos = {validacao.so_digitos(r["linha"].get("cpf") or "")
                     for r in banco.base(banco_url, ent.apelido,
                                         cpfs=list(cpfs))}
            if marcador_de is not None and vivos:
                apagados = banco.tombstones(banco_url, ent.apelido)
                vivos = {c for c in vivos if marcador_de(c) not in apagados}
            return vivos
        try:
            do_rol = {validacao.so_digitos(k)
                      for k in rol.carregar(pasta).por_cpf}
        except (rol.RolAusente, ValueError):
            do_rol = set()
        return do_rol & set(cpfs)

    # O PASSO só vale para correio de verdade: em ensaio o "envio" é uma
    # linha num arquivo.
    por_segundo = max(args.por_segundo, 1)
    de_verdade = bool(os.environ.get("PROTOCOL_SMTP_HOST", "").strip())
    limite = time.monotonic() + max(args.minutos, 0.0) * 60
    onde = (f"{args.portal}?entidade={ent.apelido}" if args.portal
            else "o portal do sindicato")

    r = convocacao.avisar(
        pasta, sindicato=ent.nome, onde=onde,
        correio=remetente.pelo_ambiente(raiz), quadro=quadro,
        email_de=email_de, ainda_na_base=ainda_na_base, hoje=hoje,
        acabou=lambda: time.monotonic() >= limite,
        pausa=(1.0 / por_segundo) if de_verdade else 0.0)

    print(f"{ent.apelido}: {r['convites']} convite(s), {r['lembretes']} "
          f"lembrete(s) de prazo a inscritos, {r['ultimas']} a quem não se "
          f"inscreveu, {r['escritorios']} resumo(s) a escritório; "
          f"{r['sem_email']} alcançado(s) sem e-mail no sindicato")
    if r["falharam"]:
        print(f"{r['falharam']} aviso(s) de inscrição NÃO saíram em "
              f"{ent.apelido}; {r['restam']} ficaram na fila",
              file=sys.stderr)
        return 1
    if r["restam"]:
        print(f"o tempo da rodada acabou: {r['restam']} aviso(s) ficam "
              f"para a próxima")
        return AINDA_HA
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
