#!/usr/bin/env python3
"""
A leitura dos tribunais — o que o STJ publica sobre os temas repetitivos.

A fonte é o conjunto "Precedentes qualificados" do Portal de Dados Abertos do
STJ: um CSV oficial, com licença aberta, atualizado pelo próprio tribunal.
Não é raspagem de página: é o arquivo que ele publica para ser lido por
programa.

O QUE ESTES TESTES FIXAM:

1. O arquivo é lido como vem: `;`, BOM, datas `AAAA-MM-DD`, aspas e quebra
   de linha dentro da tese.
2. A situação do tribunal vira uma de poucas palavras nossas — e a que não
   conhecemos vira "outra", NUNCA um palpite.
3. "*Aguardando a publicação do acórdão" não é tese.
4. Arquivo que mudou de formato é RECUSADO inteiro: ler metade em silêncio
   faria um tema julgado parecer parado.
5. De uma leitura para a outra, o que mudou vira uma lista de eventos — e a
   primeira leitura não inventa novidade de vinte anos atrás.
6. O catálogo é confrontado com o tribunal, e a divergência é MOSTRADA: quem
   decide o que fazer com ela é gente.
"""
from __future__ import annotations

import pathlib
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from servidor import tribunais  # noqa: E402

falhas: list[str] = []
TESTES: list = []

CABECALHO = ("sequencialPrecedente;tipoPrecedente;numeroPrecedente;"
             "dataPrimeiraAfetacao;dataJulgamento;dataPublicacaoAcordao;"
             "situacao;informacoesComplementares;questaoSubmetidaAJulgamento;"
             "teseFirmada;anotacoesNUGEPNAC;delimitacaoJulgado;"
             "entendimentoAnterior;referenciaLegislativa;referenciaSumular;"
             "sumulaOriginada;audienciaPublica;dataAudienciaPublica;"
             "orgaoJulgador;Assuntos;numeroRepercussaoGeralSTF;"
             "descricaoRepercussaoGeral")


def linha(numero, situacao, afetado="", julgado="", publicado="",
          questao="Questão de exemplo", tese="", tipo="Tema"):
    campos = [f"9{numero}", tipo, str(numero), afetado, julgado, publicado,
              situacao, "", questao, tese] + [""] * 8 + ["S1", "", "", ""]
    return ";".join('"' + c.replace('"', '""') + '"' for c in campos)


def arquivo(*linhas: str) -> bytes:
    return ("﻿" + CABECALHO + "\r\n" + "\r\n".join(linhas) + "\r\n"
            ).encode("utf-8")


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)


def teste(f):
    TESTES.append(f)
    return f


@teste
def le_o_arquivo_como_ele_vem():
    lidos = tribunais.ler_stj(arquivo(
        linha(1169, "Trânsito em Julgado", "2022-10-18", "2026-05-07",
              "2026-06-01", tese='(i) na execução "individual";\r\n(ii) segunda parte'),
        linha(1302, "Em Julgamento", "2024-12-18"),
        linha(55, "Vinculada a Tema", tipo="Controvérsia"),
    ))
    checa([t.numero for t in lidos] == ["1169", "1302"],
          f"só os temas repetitivos entram: {[t.numero for t in lidos]}")
    a = lidos[0]
    checa(a.tribunal == "STJ" and a.situacao == "transitado"
          and a.situacao_no_tribunal == "Trânsito em Julgado", f"situação: {a}")
    checa((a.afetado_em, a.julgado_em, a.publicado_em)
          == ("2022-10-18", "2026-05-07", "2026-06-01"), f"datas: {a}")
    checa('"individual"' in a.tese and "(ii) segunda parte" in a.tese,
          f"aspas e quebra de linha na tese: {a.tese!r}")
    checa(lidos[1].situacao == "em_julgamento" and lidos[1].julgado_em == "",
          f"em julgamento: {lidos[1]}")


@teste
def o_formato_real_virgula_e_linha_repetida_que_concorda():
    """O arquivo de 27/11/2026 vem separado por VÍRGULA e traz 29 temas em
    duas linhas idênticas no que importa. Repetição que concorda é uma só;
    repetição que discorda é recusada — escolher seria sortear."""
    corpo = arquivo(
        linha(18, "Trânsito em Julgado", "2009-02-19", "2009-04-22", tese="A majoração, do auxílio"),
        linha(18, "Trânsito em Julgado", "2009-02-19", "2009-04-22", tese="A majoração, do auxílio"),
        linha(48, "Afetado", "2026-01-01"),
    ).replace(b";", b",")
    lidos = tribunais.ler_stj(corpo)
    checa([t.numero for t in lidos] == ["18", "48"], f"lidos: {[t.numero for t in lidos]}")
    checa(lidos[0].tese == "A majoração, do auxílio", "vírgula dentro da tese fica")


@teste
def a_situacao_que_nao_conhecemos_nao_vira_palpite():
    casos = {
        "Afetado": "afetado", "Em Julgamento": "em_julgamento",
        "Mérito Julgado": "julgado", "Acórdão Publicado": "julgado",
        "Acórdão Publicado - RE Pendente": "julgado",
        "Trânsito em Julgado": "transitado",
        "Cancelado": "cancelado", "Cancelada": "cancelado",
        "Revisado": "outra", "Sobrestado": "outra",
        "Situação Que Não Existia Ontem": "outra", "": "outra",
    }
    lidos = tribunais.ler_stj(arquivo(
        *[linha(100 + i, s) for i, s in enumerate(casos)]))
    for t, (bruta, esperada) in zip(lidos, casos.items()):
        checa(t.situacao == esperada, f"{bruta!r} virou {t.situacao!r}")
        checa(t.situacao_no_tribunal == bruta, "a palavra do tribunal é guardada")


@teste
def aguardando_publicacao_nao_e_tese():
    lidos = tribunais.ler_stj(arquivo(
        linha(1423, "Mérito Julgado", "2026-04-07", "2026-11-25",
              tese="*Aguardando a publicação do acórdão do julgamento de mérito."),
        linha(1400, "Acórdão Publicado", tese="I. É inadmissível…"),
    ))
    checa(lidos[0].tese == "", f"aviso virou tese: {lidos[0].tese!r}")
    checa(lidos[1].tese.startswith("I. É inadmissível"), "tese de verdade fica")


@teste
def arquivo_que_mudou_de_formato_e_recusado():
    ruins = {
        "sem a coluna da situação": arquivo(linha(1, "Afetado")).replace(
            b";situacao;", b";estado;"),
        "vazio": b"",
        "página de erro": b"<html><body>403 Forbidden</body></html>",
        "só cabeçalho": arquivo(),
        "nenhum tema repetitivo": arquivo(linha(1, "Afetado", tipo="Controvérsia")),
        "data torta": arquivo(linha(1, "Afetado", afetado="18/10/2022")),
        "número que não é número": arquivo(linha("12a", "Afetado")),
        "tema repetido que discorda": arquivo(linha(7, "Afetado"), linha(7, "Cancelado")),
    }
    for porque, corpo in ruins.items():
        try:
            tribunais.ler_stj(corpo)
            checa(False, f"aceitou arquivo ruim: {porque}")
        except tribunais.FonteIlegivel:
            pass


@teste
def o_que_mudou_de_uma_leitura_para_a_outra():
    antes = tribunais.ler_stj(arquivo(
        linha(1, "Afetado", "2026-01-10"),
        linha(2, "Em Julgamento", "2025-05-05"),
        linha(3, "Acórdão Publicado", "2025-01-01", "2026-03-11", "2026-03-17", tese="T3"),
        linha(4, "Afetado", "2026-02-02"),
        linha(5, "Trânsito em Julgado", "2020-01-01", "2021-01-01", tese="T5"),
    ))
    depois = tribunais.ler_stj(arquivo(
        linha(1, "Mérito Julgado", "2026-01-10", "2026-11-25",
              tese="*Aguardando a publicação do acórdão."),
        linha(2, "Acórdão Publicado", "2025-05-05", "2026-11-20", "2026-11-27", tese="T2"),
        linha(3, "Trânsito em Julgado", "2025-01-01", "2026-03-11", "2026-03-17", tese="T3"),
        linha(4, "Cancelado", "2026-02-02"),
        linha(5, "Trânsito em Julgado", "2020-01-01", "2021-01-01", tese="T5"),
        linha(6, "Afetado", "2026-11-26"),
    ))
    m = {(x.numero, x.evento) for x in tribunais.mudancas(antes, depois)}
    checa(m == {("1", "julgado"), ("2", "julgado"), ("2", "tese"),
                ("3", "transitado"), ("4", "cancelado"), ("6", "afetado")},
          f"eventos: {sorted(m)}")
    um = next(x for x in tribunais.mudancas(antes, depois)
              if (x.numero, x.evento) == ("2", "julgado"))
    checa(um.data == "2026-11-20" and um.tribunal == "STJ", f"data do evento: {um}")
    checa(tribunais.mudancas(depois, depois) == [], "sem mudança, sem evento")


@teste
def a_primeira_leitura_nao_inventa_novidade():
    lidos = tribunais.ler_stj(arquivo(
        linha(1, "Trânsito em Julgado", "2008-10-10", "2009-10-14", tese="antiga")))
    checa(tribunais.mudancas(None, lidos) == [],
          "sem leitura anterior não há o que comparar — e um tema de 2009 "
          "não é novidade de hoje")


@teste
def o_catalogo_e_confrontado_com_o_tribunal():
    lidos = tribunais.ler_stj(arquivo(
        linha(1169, "Trânsito em Julgado", "2022-10-18", "2026-05-07", tese="T"),
        linha(1302, "Em Julgamento", "2024-12-18"),
        linha(1410, "Trânsito em Julgado", "2026-02-24", "2026-05-07", tese="T"),
    ))
    catalogo = [
        {"tribunal": "STJ", "tema": "1169", "situacao": "julgado", "julgado_em": "2026-05-07"},
        {"tribunal": "STJ", "tema": "1302", "situacao": "afetado", "afetado_em": "2024-12-18"},
        {"tribunal": "STJ", "tema": "1410", "situacao": "a_conferir"},
        {"tribunal": "STJ", "tema": "9999", "situacao": "julgado"},
        {"tribunal": "STF", "tema": "1119", "situacao": "julgado"},
    ]
    achados = {a.tema: a for a in tribunais.confrontar(catalogo, lidos)}
    checa("1169" not in achados, "o que bate não é achado (trânsito é julgado)")
    checa(achados["1302"].tipo == "situacao"
          and "Em Julgamento" in achados["1302"].frase, f"1302: {achados.get('1302')}")
    checa(achados["1410"].tipo == "situacao"
          and "2026-05-07" in achados["1410"].frase, f"1410: {achados.get('1410')}")
    checa(achados["9999"].tipo == "nao_existe", "tema do catálogo que o STJ não tem")
    checa("1119" not in achados, "tema de outro tribunal não é confrontado com o STJ")


@teste
def a_leitura_fica_guardada_e_diz_de_quando_e():
    lidos = tribunais.ler_stj(arquivo(linha(1, "Afetado", "2026-01-10")))
    with tempfile.TemporaryDirectory() as d:
        raiz = pathlib.Path(d)
        checa(tribunais.carregar(raiz, "STJ") is None, "sem leitura, None")
        tribunais.guardar(raiz, "STJ", lidos, lido_em="2026-11-28T06:00:00+00:00",
                          fonte="https://exemplo.invalid/temas.csv")
        g = tribunais.carregar(raiz, "STJ")
        checa(g is not None and g.temas == lidos and g.lido_em.startswith("2026-11-28")
              and g.fonte.endswith("temas.csv"), f"guardado: {g}")
        for ruim in ("../x", "stj", "S T J", ""):
            try:
                tribunais.guardar(raiz, ruim, lidos, lido_em="x", fonte="y")
                checa(False, f"aceitou tribunal {ruim!r} como nome de arquivo")
            except ValueError:
                pass


@teste
def o_endereco_do_arquivo_sai_da_pagina_do_conjunto():
    """O STJ troca o endereço do arquivo de tempos em tempos, e a página do
    conjunto lista o atual. Só serve endereço do PRÓPRIO portal, em https,
    terminando em `/download/temas.csv` — um link para outro lugar, plantado
    na página, não é baixado."""
    base = "https://dadosabertos.web.stj.jus.br/dataset/abc/resource"
    html = f"""
      <a href="{base}/111/download/temas.csv">Temas</a>
      <a href="{base}/222/download/dicionario-temas.csv">dic</a>
      <a href="{base}/333/download/temas.csv">Temas (antigo)</a>
      <a href="{base}/111/download/temas.csv">de novo</a>
      <a href="http://dadosabertos.web.stj.jus.br/dataset/x/resource/9/download/temas.csv">sem cifra</a>
      <a href="https://outro.exemplo.invalid/dataset/x/resource/9/download/temas.csv">de fora</a>
      <a href="https://dadosabertos.web.stj.jus.br.exemplo.invalid/x/download/temas.csv">parece</a>
    """
    checa(tribunais.enderecos_dos_temas_do_stj(html)
          == [f"{base}/111/download/temas.csv", f"{base}/333/download/temas.csv"],
          f"endereços: {tribunais.enderecos_dos_temas_do_stj(html)}")
    checa(tribunais.enderecos_dos_temas_do_stj("<html>nada</html>") == [], "nada")


@teste
def entre_dois_arquivos_vale_o_mais_recente():
    """A página lista o arquivo atual e o da quinzena anterior, sem dizer
    qual é qual de um jeito que dê para confiar. O mais recente é o que
    traz o fato mais novo."""
    velho = tribunais.ler_stj(arquivo(linha(1, "Afetado", "2026-01-10")))
    novo = tribunais.ler_stj(arquivo(
        linha(1, "Mérito Julgado", "2026-01-10", "2026-11-25"),
        linha(2, "Afetado", "2026-11-26")))
    checa(tribunais.mais_recente([velho, novo]) is novo, "ordem 1")
    checa(tribunais.mais_recente([novo, velho]) is novo, "ordem 2")
    checa(tribunais.mais_recente([velho]) is velho, "um só")


def _sindicato_do_fisco():
    from servidor.entidades import Entidade
    return Entidade(apelido="sind-fisco", nome="Sindicato do Fisco", ativa=True,
                    criada_em="2026-01-01",
                    categorias=("auditor-fiscal-receita-federal",))


def _tema(numero, situacao, palavra, afetado="", julgado="", tese=""):
    return tribunais.TemaLido("STJ", numero, situacao, palavra, afetado,
                              julgado, "", "Questão", tese)


@teste
def o_que_o_tribunal_diz_chega_a_tela_sem_mudar_o_catalogo():
    """O catálogo real diz que o Tema 1.302 do STJ está "afetado". Se a
    leitura do tribunal disser que foi julgado ontem, a tela mostra as duas
    coisas — e a novidade nasce, dizendo que o alcance ainda não foi
    calculado. O número de quem "poderia" NÃO é inventado."""
    from servidor import vigia

    ent = _sindicato_do_fisco()
    with tempfile.TemporaryDirectory() as d:
        raiz = pathlib.Path(d)
        ent.pasta(raiz).mkdir(parents=True)
        antes = vigia.da_entidade(ent, raiz, hoje="2026-11-28")
        t = next(x for x in antes["teses"] if x["rotulo"].endswith("Tema 1.302"))
        checa(t.get("no_tribunal") is None, "sem leitura, nada do tribunal")
        checa(not any(n["id"] == t["id"] for n in antes["novidades"]),
              "sem leitura, sem novidade")

        tribunais.guardar(raiz, "STJ", [
            _tema("1302", "julgado", "Mérito Julgado", "2024-12-18", "2026-11-27"),
            _tema("1169", "transitado", "Trânsito em Julgado", "2022-10-18",
                  "2026-05-07", "T"),
        ], lido_em="2026-11-28T06:00:00+00:00", fonte="https://exemplo.invalid/temas.csv")
        depois = vigia.da_entidade(ent, raiz, hoje="2026-11-28")
        t = next(x for x in depois["teses"] if x["rotulo"].endswith("Tema 1.302"))
        nt = t["no_tribunal"]
        checa(nt["diverge"] and nt["situacao"] == "Mérito Julgado"
              and nt["julgado_em"] == "2026-11-27"
              and nt["lido_em"].startswith("2026-11-28"), f"no_tribunal: {nt}")
        checa(t["situacao"] == "afetado", "o catálogo NÃO foi alterado")
        nov = [n for n in depois["novidades"] if n["id"] == t["id"]]
        checa(len(nov) == 1 and nov[0]["evento"] == "julgado"
              and nov[0]["data"] == "2026-11-27" and nov[0].get("do_tribunal") is True,
              f"novidade: {nov}")
        frase = nov[0]["frase"] if nov else ""
        checa("julgou o Tema 1.302 em 27/11/2026" in frase
              and "catálogo" in frase and "poderia" not in frase,
              f"a frase não promete o que não foi calculado: {frase!r}")
        # O que BATE aparece como lido, sem alarme e sem novidade.
        ok = next(x for x in depois["teses"] if x["rotulo"].endswith("Tema 1.169"))
        checa(ok["no_tribunal"]["diverge"] is False, f"1169: {ok['no_tribunal']}")
        # Tema do STF não ganha selo do STJ.
        stf = next(x for x in depois["teses"] if x["tribunal"] == "STF")
        checa(stf.get("no_tribunal") is None, "STF não foi lido")
        # Julgamento antigo não é novidade, mesmo divergindo.
        tribunais.guardar(raiz, "STJ", [
            _tema("1302", "julgado", "Mérito Julgado", "2024-12-18", "2026-08-01")],
            lido_em="2026-11-28T06:00:00+00:00", fonte="x")
        velho = vigia.da_entidade(ent, raiz, hoje="2026-11-28")
        checa(not any(n.get("do_tribunal") for n in velho["novidades"]),
              "julgamento de agosto não é novidade de novembro")


@teste
def uma_leitura_por_dia_basta():
    """O agendador chama a ferramenta uma vez por sindicato. A leitura é uma
    só para todos: com uma recente guardada, não se bate de novo na porta do
    tribunal."""
    with tempfile.TemporaryDirectory() as d:
        raiz = pathlib.Path(d)
        checa(tribunais.precisa_ler(raiz, "STJ", agora="2026-11-28T06:00:00+00:00"),
              "sem leitura, precisa")
        tribunais.guardar(raiz, "STJ", [_tema("1", "afetado", "Afetado")],
                          lido_em="2026-11-28T06:00:00+00:00", fonte="x")
        checa(not tribunais.precisa_ler(raiz, "STJ", agora="2026-11-28T09:00:00+00:00"),
              "três horas depois, não precisa")
        checa(tribunais.precisa_ler(raiz, "STJ", agora="2026-11-29T06:30:00+00:00"),
              "no dia seguinte, precisa")


def main() -> int:
    print("=" * 70)
    print("TRIBUNAIS — a leitura do que o STJ publica sobre os temas")
    print("=" * 70)
    for t in TESTES:
        try:
            t()
        except Exception as exc:  # noqa: BLE001
            falhas.append(f"{t.__name__}: levantou {type(exc).__name__}: {exc}")
    print("-" * 70)
    if falhas:
        print(f"{len(falhas)} falha(s):")
        for f in falhas:
            print(f"  - {f}")
        return 1
    print(f"{len(TESTES)} grupos de teste passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
