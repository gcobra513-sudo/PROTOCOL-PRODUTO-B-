#!/usr/bin/env python3
"""
A leitura diária dos tribunais: o que mudou nos temas desde ontem.

Baixa o arquivo de temas repetitivos que o STJ publica no seu Portal de
Dados Abertos, compara com a leitura anterior e diz o que mudou. Depois
confronta o catálogo com o tribunal e mostra onde eles não dizem a mesma
coisa.

    python3 ferramentas/ler_tribunais.py --raiz dados

NÃO MUDA O CATÁLOGO E NÃO AVISA NINGUÉM. Lê, guarda a leitura em
`<raiz>/tribunais/STJ.json` e mostra. Quem decide o que fazer com uma
divergência é gente.

COMO ESTA FERRAMENTA SE COMPORTA NA CASA DOS OUTROS:

- se apresenta como o que é (um programa, com nome), sem fingir ser
  navegador;
- só busca os caminhos que o `robots.txt` do portal libera (a página do
  conjunto e o download), e nunca a `/api/`, que ele pede para não varrer;
- espera 10 segundos entre um pedido e outro, que é o que o portal pede;
- uma vez por dia basta: o STJ atualiza o arquivo, não a cada minuto.

CÓDIGOS DE SAÍDA:

    0  leu e guardou (com ou sem mudança)
    1  não conseguiu ler — a leitura anterior continua valendo, intacta
"""
from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import sys
import time
import urllib.error
import urllib.request

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from servidor import tribunais  # noqa: E402

QUEM_SOMOS = ("protocol-acompanhamento-de-precedentes/0.1 "
              "(leitura diaria de dados publicos)")
PAUSA = 10          # o `Crawl-Delay` do robots.txt do portal
TETO = 30 * 1024 * 1024   # o arquivo tem ~2,6 MB; 30 é folga, não convite


class _SoNoPortal(urllib.request.HTTPRedirectHandler):
    """Redirecionamento só para o PRÓPRIO portal do STJ, em https. O endereço
    inicial é conferido contra uma forma fechada; sem isto, um
    redirecionamento levaria este servidor a baixar de qualquer lugar."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://dadosabertos.web.stj.jus.br/"):
            raise urllib.error.URLError(
                "o portal do STJ redirecionou para fora dele; não segui")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_ABRIDOR = urllib.request.build_opener(_SoNoPortal)


def baixar(endereco: str) -> bytes:
    pedido = urllib.request.Request(endereco, headers={"User-Agent": QUEM_SOMOS})
    with _ABRIDOR.open(pedido, timeout=90) as resposta:
        corpo = resposta.read(TETO + 1)
    if len(corpo) > TETO:
        raise tribunais.FonteIlegivel(
            f"o arquivo passa de {TETO // (1024 * 1024)} MB — não é o que "
            "esperávamos baixar")
    return corpo


def ler_do_stj() -> tuple[list[tribunais.TemaLido], str]:
    pagina = baixar(tribunais.PAGINA_DO_STJ).decode("utf-8", "replace")
    enderecos = tribunais.enderecos_dos_temas_do_stj(pagina)
    if not enderecos:
        raise tribunais.FonteIlegivel(
            "a página do conjunto de dados do STJ não lista nenhum temas.csv")
    leituras = []
    for endereco in enderecos[:3]:
        time.sleep(PAUSA)
        leituras.append((tribunais.ler_stj(baixar(endereco)), endereco))
    escolhida = tribunais.mais_recente([t for t, _ in leituras])
    return escolhida, next(e for t, e in leituras if t is escolhida)


def ler_do_stf() -> tuple[list[tribunais.TemaLido], str]:
    """Os temas de repercussão geral: UMA página, um pedido."""
    return (tribunais.ler_stf(baixar(tribunais.PAGINA_DO_STF)),
            tribunais.PAGINA_DO_STF)


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    """O Banco Nacional de Precedentes responde no próprio endereço. Se
    mandar para outro lugar, não seguimos: é assim que um programa acaba
    lendo o que não era para ler."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.URLError(
            "o CNJ redirecionou o pedido; não segui")


_ABRIDOR_DO_BNP = urllib.request.build_opener(_SemRedirecionar)


def pedir_ao_bnp(corpo: bytes) -> bytes:
    """UM pedido ao Banco Nacional de Precedentes, dizendo quem somos."""
    pedido = urllib.request.Request(
        tribunais.ENDERECO_DO_BNP, data=corpo, method="POST",
        headers={"User-Agent": QUEM_SOMOS, "Content-Type": "application/json",
                 "Accept": "application/json"})
    with _ABRIDOR_DO_BNP.open(pedido, timeout=90) as resposta:
        lido = resposta.read(TETO + 1)
    if len(lido) > TETO:
        raise tribunais.FonteIlegivel("a resposta do CNJ passa do tamanho "
                                      "esperado")
    return lido


#: O que a leitura do CNJ trouxe NESTA execução — ou a falha dela. Os
#: tribunais do banco são lidos juntos, em dois pedidos; cada um deles
#: pergunta aqui, e só o primeiro bate na porta.
_do_bnp: dict = {}


def ler_do_bnp(tribunal: str):
    def ler() -> tuple[list[tribunais.TemaLido], str]:
        if "falha" not in _do_bnp and "temas" not in _do_bnp:
            try:
                respostas = []
                for orgaos, especies in tribunais.GRUPOS_DO_BNP:
                    if respostas:
                        time.sleep(PAUSA)
                    respostas.append(pedir_ao_bnp(
                        tribunais.corpo_do_pedido_ao_bnp(orgaos, especies)))
                _do_bnp["temas"] = tribunais.ler_bnp(respostas)
            except (tribunais.FonteIlegivel, urllib.error.URLError,
                    OSError) as e:
                _do_bnp["falha"] = e
        if "falha" in _do_bnp:
            raise tribunais.FonteIlegivel(str(_do_bnp["falha"]))
        # Tribunal sem tema nenhum no banco hoje é leitura vazia, e é
        # resposta: o TRF5 tem um IAC e nenhum IRDR.
        return _do_bnp["temas"].get(tribunal, []), tribunais.FONTE_DO_BNP
    return ler


#: Cada tribunal e quem o lê. Um não espera o outro: o STF fora do ar não
#: impede a leitura do STJ, e vice-versa.
LEITORES = (
    ("STJ", "temas repetitivos", ler_do_stj),
    ("STF", "temas de repercussão geral", ler_do_stf),
    *((nome, "temas do Banco Nacional de Precedentes", ler_do_bnp(nome))
      for nome in sorted(set(tribunais.FONTES_DO_BNP.values()))),
)


def temas_do_catalogo(pasta: pathlib.Path) -> list[dict]:
    """O que os catálogos declaram, lido direto do TOML — sem homologação,
    sem regra: aqui só interessa tribunal, número e o que ele diz do tema."""
    import tomllib

    vistos: dict[tuple[str, str], dict] = {}
    for arquivo in sorted(pasta.glob("*.toml")):
        bruto = tomllib.loads(arquivo.read_text(encoding="utf-8"))
        for chave in ("temas", "entendimentos"):
            for t in bruto.get(chave, []) or []:
                if t.get("tribunal") and t.get("tema"):
                    vistos.setdefault((str(t["tribunal"]), str(t["tema"])), t)
    return list(vistos.values())


ROTULOS = {"afetado": "foi afetado", "julgado": "foi julgado",
           "tese": "teve a tese publicada", "transitado": "transitou em julgado",
           "cancelado": "foi cancelado"}


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--raiz", required=True, help="a pasta de dados do servidor")
    # O agendador chama toda ferramenta com `--entidade`. A leitura é uma só
    # para todos os sindicatos, então o valor não é usado — mas é aceito.
    p.add_argument("--entidade", default="", help="ignorado (compatibilidade)")
    p.add_argument("--de-novo", action="store_true",
                   help="lê mesmo que já haja leitura recente guardada")
    p.add_argument("--catalogos", default=str(RAIZ / "config" / "categorias"))
    args = p.parse_args()
    raiz = pathlib.Path(args.raiz)

    agora = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    falhou = False
    lidos: list[tribunais.TemaLido] = []
    for tribunal, o_que, ler in LEITORES:
        anterior = tribunais.carregar(raiz, tribunal)
        if not args.de_novo and not tribunais.precisa_ler(raiz, tribunal,
                                                          agora=agora):
            # UMA LEITURA POR DIA. Com cem sindicatos, o agendador chama
            # isto cem vezes; só a primeira bate na porta do tribunal.
            print(f"{tribunal}: já lido em {anterior.lido_em}; nada a fazer agora.")
            lidos += anterior.temas
            continue
        try:
            temas, fonte = ler()
        except (tribunais.FonteIlegivel, urllib.error.URLError, OSError) as e:
            print(f"NÃO LI O {tribunal}: {e}", file=sys.stderr)
            if anterior:
                print(f"A leitura de {anterior.lido_em} continua valendo.",
                      file=sys.stderr)
                lidos += anterior.temas
            falhou = True
            continue

        if tribunal == "STF":
            # O TEXTO DA TESE fica numa página por tema: busca-se só a dos
            # temas que os catálogos acompanham, com a pausa que o portal
            # pede entre um pedido e outro.
            acompanhados = {
                str(x["tema"]) for x in
                temas_do_catalogo(pathlib.Path(args.catalogos))
                if str(x["tribunal"]) == "STF"}
            # E OS QUE OS ESCRITÓRIOS INCLUÍRAM PELO PORTAL: tema incluído é
            # tema acompanhado, e sem a tese ele nunca poderia ser conferido.
            from servidor import temas_incluidos

            acompanhados |= temas_incluidos.acompanhados_em_todos(
                pathlib.Path(args.raiz), "STF")

            def tese_de(numero: str) -> bytes:
                time.sleep(PAUSA)
                return baixar(tribunais.PAGINA_DA_TESE_DO_STF.format(
                    numero=int(numero)))

            temas, sem_tese = tribunais.completar_teses_do_stf(
                temas, acompanhados=acompanhados,
                anteriores=anterior.temas if anterior else None,
                baixar=tese_de)
            if sem_tese:
                print(f"NÃO LI A TESE de {sem_tese} tema(s) do STF; a lista "
                      f"dos temas foi lida.", file=sys.stderr)
                falhou = True

        mudou = tribunais.mudancas(anterior.temas if anterior else None, temas)
        if anterior is None and tribunal in tribunais.FONTES_DO_BNP.values():
            # A PRIMEIRA LEITURA DO CNJ: os temas dele não têm data, e sem
            # leitura anterior não há mudança a contar. O que está PARA SER
            # JULGADO hoje entra no radar como visto nesta leitura — é o
            # que a tela diz: "visto na leitura".
            mudou = [tribunais.Mudanca(t.tribunal, t.numero, "afetado", "", t)
                     for t in temas
                     if t.situacao in ("afetado", "em_julgamento")]
        tribunais.guardar(raiz, tribunal, temas, lido_em=agora, fonte=fonte)
        # O DIA EM QUE VIMOS cada mudança: o tribunal às vezes julga e só
        # preenche a data depois, e o radar precisa saber que foi nesta
        # semana.
        tribunais.registrar_mudancas(raiz, tribunal, mudou, visto_em=agora)
        lidos += temas

        print(f"{tribunal}: {len(temas)} {o_que} lidos de {fonte}")
        if anterior is None:
            print("Primeira leitura: guardada. As mudanças aparecem a partir da próxima.")
        elif not mudou:
            print(f"Nada mudou desde a leitura de {anterior.lido_em}.")
        else:
            print(f"{len(mudou)} mudança(s) desde {anterior.lido_em}:")
            for m in mudou:
                quando = f" em {m.data}" if m.data else ""
                print(f"  - Tema {m.numero} {ROTULOS.get(m.evento, m.evento)}{quando}"
                      f" — situação no {tribunal}: {m.tema.situacao_no_tribunal}")
        # A pausa é entre PEDIDOS: os tribunais do CNJ vêm todos de uma
        # leitura só, e esperar entre eles seriam minutos parado.
        if tribunal not in tribunais.FONTES_DO_BNP.values():
            time.sleep(PAUSA)

    if not lidos:
        return 1
    achados = tribunais.confrontar(temas_do_catalogo(pathlib.Path(args.catalogos)),
                                   lidos)
    if achados:
        print(f"\nO CATÁLOGO E OS TRIBUNAIS NÃO DIZEM A MESMA COISA em {len(achados)} tema(s):")
        for a in achados:
            print(f"  - {a.tribunal}, Tema {a.tema}: {a.frase}")
        print("Nada foi alterado no catálogo: quem confere e muda é gente.")
    else:
        print("\nO catálogo e os tribunais dizem a mesma coisa nos temas acompanhados.")
    return 1 if falhou else 0


if __name__ == "__main__":
    raise SystemExit(main())
