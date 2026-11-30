#!/usr/bin/env python3
"""
A demonstração sobe com UM comando, e só com cadastro fictício.

`ferramentas/demo.py` existe para alguém ver o produto funcionando no
próprio computador. Antes dela a demonstração era um roteiro solto numa pasta
temporária, que só rodava na máquina de quem o escreveu.

O QUE ESTES TESTES FIXAM, rodando o comando de verdade:

1. Sobe, serve o portal, e os acessos que ele IMPRIME entram.
2. Toda pessoa da base é declaradamente fictícia — nome rotulado e e-mail
   num domínio que não existe. Demonstração é o lugar onde um nome plausível
   passaria por pessoa real.
3. Num banco que JÁ TEM tabela, recusa e não toca: o `--banco` é de quem
   chamou, e apagar o banco errado não tem volta.
4. Encerrado, não deixa o servidor para trás.

SEM `PROTOCOL_DATABASE_URL`, ou sem `npx`, esta suíte é PULADA em voz alta.
"""
from __future__ import annotations

import csv
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
URL = os.environ.get("PROTOCOL_DATABASE_URL", "").strip()
BANCO = "protocol_demo_teste"

falhas: list[str] = []


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)
        print(f"  FALHA  {msg}")


def _url_de(banco: str) -> str:
    """A mesma conexão dos testes, em outro banco do mesmo servidor."""
    return re.sub(r"/[^/?]*(\?|$)", f"/{banco}\\1", URL, count=1)


def _banco_vazio() -> str:
    import psycopg

    with psycopg.connect(_url_de("postgres"), autocommit=True) as con:
        con.execute(f"DROP DATABASE IF EXISTS {BANCO}")
        con.execute(f"CREATE DATABASE {BANCO}")
    return _url_de(BANCO)


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _pedir(url: str, corpo: dict | None = None, token: str = ""):
    dados = json.dumps(corpo).encode() if corpo is not None else None
    cab = {"Content-Type": "application/json"} if dados else {}
    if token:
        cab["Authorization"] = f"Bearer {token}"
    try:
        with urllib.request.urlopen(
                urllib.request.Request(url, data=dados, headers=cab),
                timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _no_ar(porta: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", porta)) == 0


def teste_a_demo_sobe_fictícia_e_desce_limpa():
    banco = _banco_vazio()
    porta = _porta_livre()
    pasta = Path(tempfile.mkdtemp(prefix="demo-teste-"))
    proc = subprocess.Popen(
        [sys.executable, "ferramentas/demo.py", "--banco", banco,
         "--porta", str(porta), "--pasta", str(pasta)],
        cwd=RAIZ, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        env={k: v for k, v in os.environ.items()
             if k != "PROTOCOL_DATABASE_URL"},
    )
    saida = ""
    try:
        limite = time.time() + 240
        for linha in proc.stdout:  # type: ignore[union-attr]
            saida += linha
            if "Ctrl+C" in linha or time.time() > limite:
                break
        checa("NO AR" in saida, f"a demo não subiu:\n{saida[-1500:]}")
        if "NO AR" not in saida:
            return
        base = f"http://127.0.0.1:{porta}"
        checa(f"127.0.0.1:{porta}" in saida,
              "não disse em que endereço abrir")

        s, corpo = _pedir(base + "/")
        checa(s == 200 and b"<!doctype html" in corpo.lower(),
              f"o portal não abre: {s}")

        # OS ACESSOS IMPRESSOS ENTRAM. Acesso que está no texto e não abre é
        # a pior demonstração possível.
        cpfs = re.findall(r"\d{3}\.\d{3}\.\d{3}-\d{2}", saida)
        checa(len(cpfs) >= 5, f"esperava 5 acessos impressos, vi {cpfs}")
        m = re.search(r"entidade=([a-z0-9-]+)", saida)
        apelido = m.group(1) if m else "demo-sindicato"
        tokens = []
        for cpf in cpfs[:5]:
            s, corpo = _pedir(base + "/api/acesso/codigo",
                              {"entidade": apelido, "cpf": cpf})
            codigo = json.loads(corpo).get("codigo_do_ensaio", "")
            s, corpo = _pedir(base + "/api/acesso/conferir",
                              {"entidade": apelido, "cpf": cpf,
                               "codigo": codigo})
            checa(s == 200 and "token" in json.loads(corpo),
                  f"o acesso impresso {cpf} não entra: {s}")
            tokens.append(json.loads(corpo).get("token", ""))

        # A DEMONSTRAÇÃO MOSTRA OS TRÊS RESULTADOS — quem pode, quem depende
        # de alguma coisa, quem não pode —, e mostra com uma ação que se
        # declara FICTÍCIA. Antes ela usava o catálogo de verdade, onde nada
        # está homologado, e o painel dizia "ninguém pode" para a base
        # inteira: correto, e inútil para mostrar o produto.
        vistos = [_pedir(base + f"/api/entidade/{apelido}/panorama", token=t)
                  for t in tokens]
        painel = [json.loads(c) for s, c in vistos if s == 200]
        checa(len(painel) == 1, "esperava um gestor entre os acessos")
        # NA FILA DE LEITURA HÁ UM DOCUMENTO DIGITALIZADO COM TEXTO: é nele
        # que a sugestão da máquina aparece para quem está vendo a
        # demonstração. (Sem o leitor de imagem instalado, só se confere que
        # a pergunta responde.)
        sys.path.insert(0, str(RAIZ))
        from servidor import ocr
        do_gestor = next(t for t, (s, _) in zip(tokens, vistos) if s == 200)
        s, corpo = _pedir(base + f"/api/entidade/{apelido}/conferencia", token=do_gestor)
        fila = json.loads(corpo).get("pendentes", []) if s == 200 else []
        sugestoes = []
        for d in fila:
            s2, c2 = _pedir(base + f"/api/entidade/{apelido}/conferencia/{d['id']}/sugestao",
                            token=do_gestor)
            if s2 == 200:
                sugestoes.append(json.loads(c2).get("campos") or {})
        if ocr.disponivel():
            checa(any("numero_processo" in x and "dispositivo" in x for x in sugestoes),
                  f"nenhum documento da fila da demonstração tem sugestão da máquina: {sugestoes}")
        else:
            print("  PULADO: sem leitor de imagem, a sugestão da demonstração não foi conferida")
        if painel:
            p = painel[0]
            checa(0 < p["aptos"] < p["pessoas"],
                  f"a demonstração devia ter quem pode e quem não: "
                  f"{p['aptos']} de {p['pessoas']}")
            checa(p["por_acao"] and all(
                "FICTÍCIA" in a["rotulo"] for a in p["por_acao"]),
                f"ação sem a marca de fictícia: {p['por_acao']}")
            checa(all("fictícia" in c.lower() for c in p["categorias"]),
                  f"categoria de verdade na demonstração: {p['categorias']}")
            texto = json.dumps(p, ensure_ascii=False)
            checa("GIFA" not in texto and "Receita Federal" not in texto,
                  "a demonstração ainda cita ação ou carreira de verdade")

        # E MOSTRA UMA CONTA, feita pelo motor: a verba fictícia do catálogo
        # sobre a ficha financeira que o gestor da demonstração enviou. O
        # segundo acesso impresso é o filiado que pode — 58 meses de 10%
        # sobre 5.000,00.
        s, corpo = _pedir(base + "/api/minhas-acoes", token=tokens[1])
        valores = [o.get("valor") or {} for o in
                   json.loads(corpo).get("oportunidades", [])
                   if o.get("trilha") == "executar"] if s == 200 else []
        checa(len(valores) == 1 and valores[0].get("apurado") == "29000.00",
              f"a conta da demonstração não saiu: {s} {valores}")
        checa("PRELIMINAR" in (valores[0].get("aviso", "") if valores else ""),
              "o valor saiu sem dizer que é apuração preliminar")

        # E A PONTE COM O ESCRITÓRIO: o gestor já encaminhou, o escritório
        # fictício já trabalhou em alguns, e os três veem a mesma coisa.
        enc = json.loads(corpo).get("encaminhamentos", []) if s == 200 else []
        checa(len(enc) == 1 and "FICTÍCIO" in enc[0]["escritorio"].upper()
              and enc[0]["situacao"] == "COMPLETO",
              f"o filiado de exemplo não vê com quem o caso está: {enc}")
        s, corpo = _pedir(base + f"/api/entidade/{apelido}/escritorio/casos",
                          token=tokens[4])
        casos = json.loads(corpo).get("casos", []) if s == 200 else []
        situacoes = sorted({c["situacao"] for c in casos})
        checa(situacoes == ["COMPLETO", "ENCAMINHADO", "PENDENTE", "RECEBIDO"],
              f"a fila do escritório devia ter as quatro situações: {s} "
              f"{situacoes}")
        checa(all("FICTÍCI" in c["nome"] for c in casos),
              "caso com nome que não se declara fictício")

        # A NOVIDADE NOS TRIBUNAIS: um tema fictício "julgado ontem", com
        # quantas pessoas alcança — para o escritório e para a diretoria.
        s, corpo = _pedir(base + f"/api/entidade/{apelido}/teses",
                          token=tokens[4])
        t = json.loads(corpo) if s == 200 else {}
        frases = [n["frase"] for n in t.get("novidades", [])]
        checa(len(frases) == 2 and "julgou o Tema 9.001" in frases[0]
              and "FICTÍCIO" in frases[0]
              and "julgou o Tema 9.002" in frases[1]
              and "catálogo ainda não registra" in frases[1]
              and "FICTÍCIO" in frases[1],
              f"a demonstração devia ter um tema julgado no catálogo e um "
              f"que SÓ o tribunal (de mentira) julgou: {s} {frases}")
        # O TRIBUNAL ANDOU E O CATÁLOGO NÃO: a cena que a leitura automática
        # existe para mostrar. E o radar, com tema fora do catálogo.
        andou = {x["id"]: x for x in t.get("teses", [])}.get(
            "EXEMPLO-TEMA-AFETADO", {})
        checa(andou.get("situacao") == "afetado"
              and (andou.get("no_tribunal") or {}).get("diverge") is True
              and (andou.get("no_tribunal") or {}).get("situacao") == "Mérito Julgado",
              f"o tema afetado devia aparecer como julgado no tribunal: {andou}")
        radar = t.get("radar", [])
        checa([r["numero"] for r in radar] == ["9003", "9004"]
              and all("FICTÍCIO" in r["questao"] and "FICTÍCIO" in r["tribunal"]
                      for r in radar),
              f"o radar da demonstração: {radar}")
        julgado = {x["id"]: x for x in t.get("teses", [])}.get(
            "EXEMPLO-TEMA-JULGADO", {})
        checa(julgado.get("poderiam", 0) > 0 and julgado.get("conferida") is False,
              f"o tema julgado devia alcançar alguém, e não estar conferido: "
              f"{julgado}")

        # A VISÃO ÚNICA: com o MESMO login, os casos dos dois sindicatos de
        # demonstração que cadastraram este escritório.
        s, corpo = _pedir(base + "/api/escritorio/casos", token=tokens[4])
        unica = json.loads(corpo) if s == 200 else {}
        checa(len(unica.get("sindicatos", [])) == 2
              and all(x["casos"] > 0 for x in unica["sindicatos"]),
              f"a visão única devia ter dois sindicatos com casos: {s} "
              f"{unica.get('sindicatos')}")
        checa(len(unica.get("casos", [])) == sum(
                  x["casos"] for x in unica.get("sindicatos", []))
              and all("FICTÍCI" in c["nome"] for c in unica.get("casos", [])),
              "os casos da visão única não batem, ou há nome não fictício")
        s, corpo = _pedir(base + f"/api/entidade/{apelido}/escritorios",
                          token=tokens[0])
        visao = json.loads(corpo) if s == 200 else {}
        checa([e["casos"] for e in visao.get("escritorios", [])]
              == [len(casos), 0],
              f"o sindicato não vê o que cada escritório tem: {s} {visao}")
        # TRÊS CASOS PARADOS, para a demonstração ter o que mostrar do
        # alerta e do lembrete: encaminhados há dez dias, e o escritório
        # ainda não confirmou. O sindicato vê a contagem; o escritório vê
        # os três, com o lembrete no histórico.
        checa([e["parados"] for e in visao.get("escritorios", [])] == [3, 0],
              f"a demonstração devia nascer com três casos parados: "
              f"{[(e['nome'], e['parados']) for e in visao.get('escritorios', [])]}")
        velhos = [c for c in casos if c["encaminhado_em"][:10]
                  < time.strftime("%Y-%m-%d", time.gmtime(time.time() - 8 * 86400))]
        checa(len(velhos) == 3
              and all(c["situacao"] == "ENCAMINHADO" for c in velhos)
              and all(any("lembrado por e-mail" in h["o_que"]
                          for h in c["historico"]) for c in velhos),
              f"os casos parados não têm a data antiga ou o lembrete no "
              f"histórico: {[(c['encaminhado_em'], [h['o_que'] for h in c['historico']]) for c in velhos]}")
        checa([a["a_encaminhar"] for a in visao.get("acoes", [])] == [2],
              f"a demonstração devia ter dois filiados ainda por encaminhar, "
              f"para o botão da triagem aparecer: {visao.get('acoes')}")

        # E OS MESMOS ACESSOS ESTÃO NA TELA: quem abre o link não vê o
        # terminal de quem subiu a demonstração.
        s, corpo = _pedir(base + f"/api/entidade/{apelido}")
        na_tela = [x["cpf"] for x in
                   json.loads(corpo).get("acessos_da_demonstracao", [])]
        checa(sorted(na_tela)
              == sorted(re.sub(r"\D", "", c) for c in cpfs[:5]),
              f"os acessos da tela não são os impressos: {na_tela}")

        # SÓ CADASTRO DECLARADAMENTE FICTÍCIO.
        rol = list(csv.DictReader(
            open(pasta / "dados" / apelido / "filiados.csv",
                 encoding="utf-8")))
        checa(len(rol) >= 30, f"a base da demo tem só {len(rol)} pessoas")
        for linha in rol:
            checa(linha["email"] == ""
                  or linha["email"].endswith("@exemplo.invalid"),
                  f"e-mail que pode existir: {linha['email']!r}")
        # O nome não fica no rol do portão: fica no banco.
        import psycopg

        with psycopg.connect(banco) as con:
            nomes = [n for (n,) in con.execute("SELECT nome FROM pessoa")]
        checa(len(nomes) >= 30, f"só {len(nomes)} pessoas no banco da demo")
        for nome in nomes:
            # NOME DE GENTE, E DECLARADAMENTE DE MENTIRA: o sobrenome é
            # "DE EXEMPLO" e a marca vem escrita. "FILIADO DE EXEMPLO 05"
            # era seguro e frio; um nome plausível sem a marca passaria por
            # pessoa real numa página pública.
            checa(re.search(r"^[A-ZÀ-Ú]+ DE EXEMPLO \(FICTÍCI[OA]\)$", nome)
                  is not None,
                  f"nome fora do formato fictício: {nome!r}")
            checa(not nome.startswith("FILIADO"),
                  f"nome que não é nome: {nome!r}")
        checa(len(set(nomes)) == len(nomes), "há nome repetido na base")

        # BANCO QUE JÁ TEM TABELA: recusa, e não toca. (Agora ele tem.)
        r = subprocess.run(
            [sys.executable, "ferramentas/demo.py", "--banco", banco,
             "--porta", str(_porta_livre())],
            cwd=RAIZ, capture_output=True, text=True, timeout=120)
        checa(r.returncode != 0 and "vazio" in (r.stdout + r.stderr),
              f"aceitou um banco que não está vazio: {r.returncode} "
              f"{(r.stdout + r.stderr)[-300:]}")
        s, _ = _pedir(base + "/saude")
        checa(s == 200, "a segunda chamada derrubou ou estragou a primeira")
    finally:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            checa(False, "a demo não encerrou com Ctrl+C")
        time.sleep(0.5)
        checa(not _no_ar(porta),
              "a demo encerrou e o servidor continuou no ar")
        shutil.rmtree(pasta, ignore_errors=True)


def main() -> int:
    print("=" * 70)
    print("DEMO — um comando, só cadastro fictício")
    print("=" * 70)
    if not URL:
        print("\nPULADO: sem PROTOCOL_DATABASE_URL.")
        return 0
    if not shutil.which("npx"):
        print("\nPULADO: sem npx (instale o Node.js).")
        return 0
    try:
        teste_a_demo_sobe_fictícia_e_desce_limpa()
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        falhas.append(f"levantou {type(exc).__name__}: {exc}")
    print("-" * 70)
    if falhas:
        print(f"{len(falhas)} falha(s)")
        return 1
    print("1 grupos de teste passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
