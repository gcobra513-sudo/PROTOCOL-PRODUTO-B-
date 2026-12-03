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
import re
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
        # A TESE COMO O TRIBUNAL PUBLICOU vai junto, ao lado da do catálogo.
        checa(ok["no_tribunal"]["tese"] == "T" and nt["tese"] == "",
              f"a tese do tribunal não chegou à tela: {ok['no_tribunal']}")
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


@teste
def a_fonte_de_exemplo_e_declaradamente_ficticia():
    """A demonstração precisa mostrar um julgamento lido do tribunal, e não
    pode pôr o nome de um tribunal de verdade em dado inventado. Existe UM
    tribunal de mentira, com o nome que o catálogo fictício usa."""
    checa("FICTÍCIO" in tribunais.DE_EXEMPLO, "o nome diz que é fictício")
    checa(tribunais.tem_fonte(tribunais.DE_EXEMPLO) and tribunais.tem_fonte("STJ")
          and tribunais.tem_fonte("STF")           # desde 29/11/2026
          and not tribunais.tem_fonte("TST")
          and not tribunais.tem_fonte("Tribunal Qualquer"), "quem tem fonte")
    lido = tribunais.TemaLido(tribunais.DE_EXEMPLO, "9002", "julgado",
                              "Mérito Julgado", "2026-11-16", "2026-11-27",
                              "", "Q", "")
    with tempfile.TemporaryDirectory() as d:
        raiz = pathlib.Path(d)
        tribunais.guardar(raiz, tribunais.DE_EXEMPLO, [lido],
                          lido_em="2026-11-28T06:00:00+00:00", fonte="FICTÍCIA")
        checa([f.name for f in (raiz / "tribunais").iterdir()] == ["EXEMPLO.json"],
              "o arquivo tem nome curto e fixo, não o nome por extenso")
        checa(tribunais.carregar(raiz, tribunais.DE_EXEMPLO).temas == [lido], "volta")
        checa(tribunais.carregar(raiz, "STJ") is None, "não se confunde com o STJ")


@teste
def o_julgamento_do_tribunal_substitui_a_noticia_velha_do_mesmo_tema():
    """O catálogo dizia "afetado há 12 dias" e isso era novidade. O tribunal
    julgou ontem: a notícia do tema passa a ser o julgamento — uma só, e não
    as duas lado a lado."""
    from servidor import vigia

    ent = _sindicato_do_fisco()
    with tempfile.TemporaryDirectory() as d:
        raiz = pathlib.Path(d)
        ent.pasta(raiz).mkdir(parents=True)
        # No catálogo real o 1.302 foi afetado em 18/12/2024.
        antes = vigia.da_entidade(ent, raiz, hoje="2024-12-25")
        do_tema = [n for n in antes["novidades"] if n["rotulo"].endswith("Tema 1.302")]
        checa([n["evento"] for n in do_tema] == ["afetado"], f"antes: {do_tema}")
        tribunais.guardar(raiz, "STJ", [
            _tema("1302", "julgado", "Mérito Julgado", "2024-12-18", "2024-12-24")],
            lido_em="2024-12-25T06:00:00+00:00", fonte="x")
        depois = vigia.da_entidade(ent, raiz, hoje="2024-12-25")
        do_tema = [n for n in depois["novidades"] if n["rotulo"].endswith("Tema 1.302")]
        checa([(n["evento"], n.get("do_tribunal")) for n in do_tema] == [("julgado", True)],
              f"depois: {do_tema}")


@teste
def o_radar_mostra_tema_novo_que_pode_interessar():
    """Tema que NÃO está no catálogo, com fato recente, cuja questão fala de
    servidor. É sugestão para uma pessoa olhar — por isso diz QUE PALAVRA o
    trouxe, e não afirma que serve a ninguém."""
    def t(numero, situacao, palavra, afetado, julgado, questao, assuntos=""):
        return tribunais.TemaLido("STJ", numero, situacao, palavra, afetado,
                                  julgado, "", questao, "", assuntos)

    lidos = [
        t("2001", "afetado", "Afetado", "2026-11-20", "",
          "Definir se a gratificação de desempenho se estende aos SERVIDORES inativos."),
        t("2002", "julgado", "Mérito Julgado", "2025-01-10", "2026-11-25",
          "Termo inicial da prescrição.", "10219- Servidor Público Civil, 10288- Aposentadoria"),
        t("2003", "afetado", "Afetado", "2026-11-22", "",
          "Tráfico de entorpecentes: quantidade e natureza da droga."),
        t("2004", "afetado", "Afetado", "2026-01-05", "",
          "Reajuste de servidores públicos federais."),
        t("2005", "cancelado", "Cancelado", "2026-11-21", "",
          "Aposentadoria de servidor."),
        t("1302", "julgado", "Mérito Julgado", "2024-12-18", "2026-11-27",
          "Execução individual de sentença coletiva por servidor."),
        t("2006", "afetado", "Afetado", "2026-11-23", "",
          "Disparidade de armas no processo penal."),
    ]
    achados = tribunais.radar(lidos, fora_do_catalogo_de={("STJ", "1302")},
                              hoje="2026-11-28")
    checa([a["numero"] for a in achados] == ["2002", "2001"],
          f"só o novo, recente e que casa, do mais recente para o mais antigo: "
          f"{[a['numero'] for a in achados]}")
    um = achados[0]
    checa(um["evento"] == "julgado" and um["data"] == "2026-11-25"
          and um["tribunal"] == "STJ" and um["situacao"] == "Mérito Julgado",
          f"o fato: {um}")
    checa("servidor" in um["casou"] and "aposentadoria" in um["casou"],
          f"diz o que o trouxe (aqui, pelos assuntos): {um['casou']}")
    checa("2006" not in [a["numero"] for a in achados],
          "palavra é palavra INTEIRA: `disparidade` não é `paridade`")


@teste
def julgamento_sem_data_entra_no_radar_pelo_dia_em_que_foi_visto():
    """O STJ marca "Mérito Julgado" e às vezes só preenche a data dias
    depois (em 27/11/2026 eram 4 temas assim). Pela data do tribunal esse
    tema parece afetado há um ano e ficaria FORA do radar justo na semana em
    que foi julgado. Vale o dia em que a nossa leitura viu a mudança."""
    antes = [tribunais.TemaLido("STJ", "1322", "afetado", "Afetado", "2025-03-01",
                                "", "", "Remoção de professores do magistério.", "")]
    depois = [tribunais.TemaLido("STJ", "1322", "julgado", "Mérito Julgado",
                                 "2025-03-01", "", "", "Remoção de professores do magistério.", "")]
    with tempfile.TemporaryDirectory() as d:
        raiz = pathlib.Path(d)
        checa(tribunais.vistos(raiz, "STJ") == {}, "sem registro, nada visto")
        tribunais.registrar_mudancas(raiz, "STJ", tribunais.mudancas(antes, depois),
                                     visto_em="2026-11-27")
        v = tribunais.vistos(raiz, "STJ")
        checa(v == {("STJ", "1322"): ("julgado", "2026-11-27")}, f"vistos: {v}")
        sem = tribunais.radar(depois, fora_do_catalogo_de=set(), hoje="2026-11-28")
        com = tribunais.radar(depois, fora_do_catalogo_de=set(), hoje="2026-11-28",
                              vistos=v)
        checa(sem == [], "pela data do tribunal, não entraria")
        checa([(a["numero"], a["evento"], a["data"], a.get("data_da_leitura"))
               for a in com] == [("1322", "julgado", "2026-11-27", True)],
              f"com o registro, entra — e diz que a data é a da leitura: {com}")
        # A DATA DO TRIBUNAL, QUANDO EXISTE, MANDA. Um tema afetado há três
        # dias, que a leitura só viu hoje, é "afetado há três dias" — a data
        # da leitura só entra onde o tribunal não deu nenhuma. (Na primeira
        # versão ela passava por cima, e a tela dizia "afetado hoje".)
        novo = [tribunais.TemaLido("STJ", "2001", "afetado", "Afetado", "2026-11-25",
                                   "", "", "Gratificação de servidores.", "")]
        tribunais.registrar_mudancas(raiz, "STJ", tribunais.mudancas([], novo),
                                     visto_em="2026-11-28")
        r = tribunais.radar(novo, fora_do_catalogo_de=set(), hoje="2026-11-28",
                            vistos=tribunais.vistos(raiz, "STJ"))
        checa([(a["data"], a.get("data_da_leitura")) for a in r] == [("2026-11-25", None)],
              f"a data do tribunal manda: {r}")
        # Registrar de novo o mesmo fato não o rejuvenesce.
        tribunais.registrar_mudancas(raiz, "STJ", tribunais.mudancas(antes, depois),
                                     visto_em="2026-12-20")
        checa(tribunais.vistos(raiz, "STJ")[("STJ", "1322")][1] == "2026-11-27",
              "o mesmo evento visto de novo guarda a PRIMEIRA data")


@teste
def o_radar_chega_junto_com_as_teses_e_a_leitura_antiga_ainda_abre():
    from servidor import vigia
    import json as _json

    ent = _sindicato_do_fisco()
    with tempfile.TemporaryDirectory() as d:
        raiz = pathlib.Path(d)
        ent.pasta(raiz).mkdir(parents=True)
        checa(vigia.da_entidade(ent, raiz, hoje="2026-11-28")["radar"] == [],
              "sem leitura, radar vazio")
        tribunais.guardar(raiz, "STJ", [
            tribunais.TemaLido("STJ", "2001", "afetado", "Afetado", "2026-11-20",
                               "", "", "Gratificação de servidores inativos.", "", ""),
            _tema("1302", "julgado", "Mérito Julgado", "2024-12-18", "2026-11-27"),
        ], lido_em="2026-11-28T06:00:00+00:00", fonte="https://exemplo.invalid/t.csv")
        radar = vigia.da_entidade(ent, raiz, hoje="2026-11-28")["radar"]
        checa([r["numero"] for r in radar] == ["2001"],
              f"o tema do catálogo (1302) não é radar: {radar}")
        # Uma leitura guardada ANTES de existir o campo `assuntos` ainda abre.
        arq = raiz / "tribunais" / "STJ.json"
        bruto = _json.loads(arq.read_text(encoding="utf-8"))
        for tema in bruto["temas"]:
            tema.pop("assuntos", None)
        arq.write_text(_json.dumps(bruto), encoding="utf-8")
        checa(len(tribunais.carregar(raiz, "STJ").temas) == 2, "leitura antiga abre")


@teste
def os_assuntos_do_arquivo_sao_lidos():
    corpo = arquivo(linha(1, "Afetado", "2026-01-10")).replace(
        b'"S1";"";"";""', b'"S1";"10219- Servidor P\xc3\xbablico Civil";"";""')
    checa(tribunais.ler_stj(corpo)[0].assuntos == "10219- Servidor Público Civil",
          f"assuntos: {tribunais.ler_stj(corpo)[0].assuntos!r}")


# ---------------------------------------------------------------------
# O STF. A fonte é a página "todos os temas" do portal dele, uma tabela só
# com os mil e quinhentos temas de repercussão geral. A amostra em
# `tests/dados/` é um recorte REAL dessa página, de 29/11/2026: seis linhas,
# com o cabeçalho como veio.
# ---------------------------------------------------------------------

def _amostra_do_stf() -> bytes:
    return (pathlib.Path(__file__).parent / "dados"
            / "stf_todostemas_amostra.html").read_bytes()


@teste
def le_a_pagina_do_stf_como_ela_vem():
    temas = {t.numero: t for t in tribunais.ler_stf(_amostra_do_stf(), minimo=1)}
    checa(sorted(temas, key=int) == ["1", "2", "681", "1503", "1504"]
          or len(temas) == 5, f"temas lidos: {sorted(temas, key=int)}")
    um = temas["1"]
    checa(um.tribunal == "STF" and um.situacao == "transitado"
          and um.situacao_no_tribunal == "Trânsito em Julgado"
          and um.afetado_em == "2013-03-21" and um.julgado_em == "2013-03-21",
          f"o tema 1: {um}")
    checa(um.questao.startswith("Base de cálculo do PIS e da COFINS sobre a importação")
          and "Recurso extraordinário em que se discute" in um.questao
          and "DIREITO TRIBUTÁRIO" in um.assuntos and "<" not in um.assuntos,
          f"título, descrição e assuntos: {um.questao[:80]!r} / {um.assuntos[:60]!r}")
    # A página dá a DATA da tese, e não o texto: não se inventa um.
    checa(um.tese == "", f"tese que a página não traz: {um.tese!r}")
    checa(temas["2"].afetado_em == "2007-12-12" and temas["2"].julgado_em == "2008-06-12",
          f"o tema 2: {temas['2']}")
    # SEM REPERCUSSÃO GERAL não é "decidido": o STF disse que NÃO julga. Uma
    # tela que mostrasse "julgado no STF" ali mandaria gente ajuizar no vazio.
    sem = temas["681"]
    checa(sem.situacao == "outra" and "Não há repercussão geral" in sem.situacao_no_tribunal
          and sem.julgado_em == "", f"o tema sem repercussão geral: {sem}")
    novo = temas["1504"]
    checa(novo.situacao == "em_julgamento" and novo.julgado_em == "" and novo.afetado_em == "",
          f"o tema em julgamento: {novo}")


@teste
def a_pagina_do_stf_que_mudou_de_forma_e_recusada():
    boa = _amostra_do_stf().decode("utf-8")
    for estragada, por_que in (
        ("<html><body>manutenção</body></html>", "sem a tabela"),
        (boa.replace("Situação Atual", "Status"), "o cabeçalho mudou"),
        (boa.replace("21/03/2013", "2013-21-03"), "a data mudou de formato"),
        (re.sub(r">\s*0001\s*<", ">sem número<", boa, count=1),
         "linha sem número de tema"),
    ):
        try:
            tribunais.ler_stf(estragada.encode(), minimo=1)
            checa(False, f"leu a página estragada ({por_que})")
        except tribunais.FonteIlegivel:
            pass
    # E A PÁGINA PELA METADE: mil e quinhentos temas viram cinco, e o resto
    # apareceria como "sumiu do tribunal".
    try:
        tribunais.ler_stf(_amostra_do_stf())
        checa(False, "aceitou uma página com cinco temas como se fosse a inteira")
    except tribunais.FonteIlegivel:
        pass
    # Situação que não conhecemos: "outra", com a palavra do tribunal.
    nova = tribunais.ler_stf(boa.replace("<strong>Em julgamento</strong>",
                                         "<strong>Sobrestado por decisão</strong>").encode(), minimo=1)
    t = [x for x in nova if x.numero == "1504"][0]
    checa(t.situacao == "outra" and t.situacao_no_tribunal == "Sobrestado por decisão",
          f"situação desconhecida virou palpite: {t}")
    checa(tribunais.tem_fonte("STF"), "o STF não consta entre os tribunais com fonte")


def a_tese_do_stf_vem_da_pagina_do_tema():
    """30/11/2026. A tabela "todos os temas" traz a data da tese, não o
    texto: ele fica numa página por tema. Só os temas que o catálogo
    acompanha são buscados — e o texto é guardado como o tribunal escreveu."""
    amostra = (RAIZ / "tests" / "dados" / "stf_tese_1119_amostra.html").read_bytes()
    tese = tribunais.ler_tese_do_stf(amostra, "1119")
    checa(tese.startswith("É desnecessária a autorização expressa dos associados")
          and tese.endswith("entidade associativa de caráter civil.") and "<" not in tese,
          f"a tese não veio como o tribunal escreveu: {tese!r}")
    # A PÁGINA DE OUTRO TEMA não vira a tese deste.
    for torta, por_que in ((amostra, "outro tema"),
                           (amostra.replace(b">Tese</th>", b">Ementa</th>"), "colunas mudaram"),
                           (b"<html>fora do ar</html>", "sem tabela")):
        try:
            tribunais.ler_tese_do_stf(torta, "1119" if por_que != "outro tema" else "1120")
            checa(False, f"aceitou a página de tese com {por_que}")
        except tribunais.FonteIlegivel:
            pass
    # TEMA SEM TESE AINDA: vazio, não erro.
    sem = re.sub(rb"(<td align=\"justify\"[^>]*>).*?</td>", rb"\1 </td>", amostra, flags=re.S)
    checa(tribunais.ler_tese_do_stf(sem, "1119") == "", "tema sem tese devia vir vazio")

    # QUAIS BUSCAR: os do catálogo, julgados, cuja tese ainda não temos —
    # e a que já temos é aproveitada sem bater de novo na porta do tribunal.
    def tema(numero, situacao="julgado", julgado="2021-05-01", tese=""):
        return tribunais.TemaLido(
            tribunal="STF", numero=numero, situacao=situacao, situacao_no_tribunal="x",
            afetado_em="", julgado_em=julgado, publicado_em="", questao="q", tese=tese)

    lidos = [tema("1119"), tema("5"), tema("7", situacao="afetado", julgado=""), tema("9")]
    antes = [tema("9", tese="a tese do nove"), tema("1119")]
    pedidos = []

    def baixar(numero):
        pedidos.append(numero)
        return amostra

    novos, falharam = tribunais.completar_teses_do_stf(
        lidos, acompanhados={"1119", "7", "9"}, anteriores=antes, baixar=baixar)
    por = {t.numero: t for t in novos}
    checa(pedidos == ["1119"], f"buscou o que não devia, ou não buscou: {pedidos}")
    checa(por["1119"].tese.startswith("É desnecessária") and por["9"].tese == "a tese do nove"
          and por["5"].tese == "" and por["7"].tese == "" and falharam == 0,
          f"as teses depois de completar: { {k: v.tese[:20] for k, v in por.items()} }")
    # NOVO JULGAMENTO (a data mudou): a tese guardada não serve mais.
    pedidos.clear()
    tribunais.completar_teses_do_stf(
        [tema("9", julgado="2026-01-01")], acompanhados={"9"}, anteriores=antes, baixar=baixar)
    checa(pedidos == ["9"], "aproveitou a tese de um julgamento anterior")
    # A PÁGINA DA TESE FORA DO AR não derruba a leitura: fica sem, e conta.
    def cai(numero):
        raise OSError("fora do ar")
    novos, falharam = tribunais.completar_teses_do_stf(
        [tema("1119")], acompanhados={"1119"}, anteriores=None, baixar=cai)
    checa(novos[0].tese == "" and falharam == 1, f"a falha da tese: {novos[0].tese!r} {falharam}")
    # RESPOSTA CORTADA NO MEIO não é OSError, e também não derruba a leitura.
    import http.client
    def cortada(numero):
        raise http.client.IncompleteRead(b"")
    novos, falharam = tribunais.completar_teses_do_stf(
        [tema("1119")], acompanhados={"1119"}, anteriores=None, baixar=cortada)
    checa(novos[0].tese == "" and falharam == 1, "resposta cortada derrubou a leitura")


TESTES.append(a_tese_do_stf_vem_da_pagina_do_tema)


def a_leitura_do_banco_nacional_de_precedentes():
    """DECISÃO DE 03/12/2026: a máquina lê também o Banco Nacional de
    Precedentes do CNJ (Pangea) — a TNU e os IRDR e IAC dos seis TRFs, que
    nem o STJ nem o STF publicam. É a ferramenta pública do CNJ, lida uma
    vez por dia, por um programa que diz quem é.

    AS MESMAS RECUSAS DAS OUTRAS LEITURAS: formato torto recusa a leitura
    inteira; situação que não conhecemos vira "outra", com a palavra do
    tribunal guardada; e o que o CNJ NÃO dá — a data do julgamento — não é
    inventado a partir da "última atualização" do banco."""
    import json

    bruto = (RAIZ / "tests" / "dados" / "bnp_amostra.json").read_bytes()
    lidos = tribunais.ler_bnp([bruto])
    checa(set(lidos) == {"TNU", "TRF1 (IRDR)", "TRF1 (IAC)", "TRF2 (IRDR)", "TRF2 (IAC)",
                         "TRF3 (IRDR)", "TRF3 (IAC)", "TRF4 (IAC)", "TRF6 (IAC)"},
          f"os tribunais lidos: {sorted(lidos)}")
    todos = {(t.tribunal, t.numero): t for temas in lidos.values() for t in temas}
    situ = lambda trib, n: todos[(trib, n)].situacao  # noqa: E731
    checa((situ("TRF4 (IAC)", "1"), situ("TRF1 (IRDR)", "5"), situ("TRF1 (IAC)", "1"),
           situ("TRF3 (IAC)", "1"), situ("TRF2 (IRDR)", "2"), situ("TRF1 (IRDR)", "72"),
           situ("TNU", "30"))
          == ("transitado", "em_julgamento", "afetado", "cancelado", "julgado", "julgado", "afetado"),
          "as situações do CNJ não viraram as palavras da casa")
    for trib, n in (("TRF6 (IAC)", "5"), ("TRF3 (IRDR)", "3"), ("TRF2 (IAC)", "1")):
        t = todos[(trib, n)]
        checa(t.situacao == "outra" and t.situacao_no_tribunal,
              f"{trib} {n}: situação desconhecida virou {t.situacao!r}")
    um = todos[("TNU", "1")]
    checa(um.questao and um.tese and "<" not in um.tese and "&" not in um.tese.replace("&", "", 0)[:0]
          and um.julgado_em == "" and um.afetado_em == "",
          f"TNU 1: tese com marcação, ou data inventada: {um}")
    checa(all(t.julgado_em == "" and t.afetado_em == "" and t.publicado_em == ""
              for t in todos.values()),
          "A LEITURA INVENTOU DATA: o CNJ só dá a última atualização do banco")
    # A MARCAÇÃO SAI DO TEXTO.
    d = json.loads(bruto)
    d["resultados"][0]["tese"] = "linha um<br>linha dois <mark>grifo</mark> &amp; fim<script>x</script>"
    t = next(iter(tribunais.ler_bnp([json.dumps(d).encode()])["TRF4 (IAC)"]))
    checa(t.tese == "linha um\nlinha dois grifo & fimx", f"a marcação não saiu: {t.tese!r}")

    def torto(mexer):
        d = json.loads(bruto)
        mexer(d)
        try:
            tribunais.ler_bnp([json.dumps(d).encode()])
        except tribunais.FonteIlegivel:
            return True
        return False

    checa(torto(lambda d: d["resultados"][0].pop("situacao")), "aceitou registro sem situação")
    checa(torto(lambda d: d["resultados"][0].update(nr="12a")), "aceitou número que não é número")
    checa(torto(lambda d: d.update(total=d["total"] + 5)), "aceitou leitura incompleta (total maior que o lido)")
    checa(torto(lambda d: d.update(resultados=[])), "aceitou leitura vazia")
    checa(torto(lambda d: d["resultados"].append(dict(d["resultados"][0]))), "aceitou tema repetido")
    checa(torto(lambda d: d.pop("resultados")), "aceitou resposta sem resultados")
    try:
        tribunais.ler_bnp([b"<html>manutencao</html>"])
        checa(False, "aceitou página no lugar dos dados")
    except tribunais.FonteIlegivel:
        pass
    # ÓRGÃO OU ESPÉCIE QUE NÃO PEDIMOS é ignorado, não misturado.
    d = json.loads(bruto)
    d["resultados"].append({**d["resultados"][0], "orgao": "TJSP", "id": "tjsp-irdr-1"})
    d["total"] += 1
    checa(set(tribunais.ler_bnp([json.dumps(d).encode()])) == set(lidos), "misturou tribunal que não lemos")

    # GUARDA E CARREGA com os nomes novos, e todos têm fonte.
    import tempfile
    raiz = Path(tempfile.mkdtemp(prefix="bnp-"))
    for trib, temas in lidos.items():
        checa(tribunais.tem_fonte(trib), f"{trib} não consta como tribunal com fonte")
        tribunais.guardar(raiz, trib, temas, lido_em="2026-12-03T06:00:00+00:00", fonte=tribunais.FONTE_DO_BNP)
        checa(tribunais.carregar(raiz, trib).temas == temas, f"{trib}: não voltou igual")
    nomes = sorted(p.name for p in (raiz / tribunais.PASTA).iterdir())
    checa(len(nomes) == len(lidos) and all(n.replace(".json", "").isalnum() for n in nomes),
          f"os arquivos das leituras: {nomes}")
    print("  ok     o Banco Nacional de Precedentes é lido, sem inventar data")


TESTES.append(a_leitura_do_banco_nacional_de_precedentes)


def o_que_o_cnj_tem_para_julgar_entra_no_radar_pela_data_da_leitura():
    """Os temas do CNJ não têm data. O radar os mostra pelo dia em que a
    NOSSA leitura os viu — e diz isso —, e só os que falam de servidor."""
    import tempfile

    raiz = Path(tempfile.mkdtemp(prefix="bnp-radar-"))
    t = lambda n, situ, questao: tribunais.TemaLido(  # noqa: E731
        "TNU", n, situ, "x", "", "", "", questao, "")
    temas = [t("401", "afetado", "Definir a remuneração do servidor público federal."),
             t("402", "em_julgamento", "Saber se o servidor aposentado tem direito à paridade."),
             t("403", "afetado", "Contrato de telefonia e dano moral."),
             t("404", "transitado", "Gratificação de servidor, julgada há anos.")]
    tribunais.guardar(raiz, "TNU", temas, lido_em="2026-12-03T06:00:00+00:00",
                      fonte=tribunais.FONTE_DO_BNP)
    checa(tribunais.radar(temas, fora_do_catalogo_de=set(), hoje="2026-12-03",
                          vistos=tribunais.vistos(raiz, "TNU")) == [],
          "sem data e sem ter sido visto, o tema entrou no radar")
    tribunais.registrar_mudancas(raiz, "TNU", [
        tribunais.Mudanca(x.tribunal, x.numero, "afetado", "", x)
        for x in temas if x.situacao in ("afetado", "em_julgamento")],
        visto_em="2026-12-03T06:00:00+00:00")
    achados = tribunais.radar(temas, fora_do_catalogo_de=set(), hoje="2026-12-05",
                              vistos=tribunais.vistos(raiz, "TNU"))
    checa(sorted(a["numero"] for a in achados) == ["401", "402"]
          and all(a["data"] == "2026-12-03" and a.get("data_da_leitura") for a in achados),
          f"o radar do que está para ser julgado: {achados}")
    print("  ok     tema sem data entra no radar pelo dia em que foi visto")


TESTES.append(o_que_o_cnj_tem_para_julgar_entra_no_radar_pela_data_da_leitura)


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
