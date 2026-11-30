#!/usr/bin/env python3
"""
Confere, POR FORA, que o servidor de produção está fechado como deve.

    python3 ferramentas/conferir_producao.py https://protocol-producao.fly.dev

É o que se roda depois de cada publicação e antes de o primeiro sindicato
entrar. Não precisa de senha nem de sessão: tudo o que ele faz, qualquer
pessoa na internet pode fazer — e é exatamente por isso que tem de dar
certo. Não envia dado de ninguém; os CPFs que usa são o de teste.

O QUE CONFERE:

1. a saúde: fora do modo ensaio, com e-mail e banco funcionando;
2. o transporte: http vira https, e os cabeçalhos de proteção vêm;
3. o que não deve existir: documentação da API, entidade de demonstração;
4. TODA rota que exige sessão recusa quem não tem — sem sessão, e com uma
   sessão inventada. A lista de rotas sai do próprio código (`criar_app`),
   para rota nova não ficar de fora;
5. (com `--entidade`) pedir código para CPF que não é da base responde
   igual, e falsificar o endereço de origem não fura o limite de pedidos.

SAI COM 0 se tudo passou, 1 se algo falhou, 2 se algo NÃO PÔDE ser
conferido. "Não conferido" não é "passou": a dúvida não vira aprovação.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import urllib.error
import urllib.request

RAIZ = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

AGENTE = "protocol-conferencia-de-producao/0.1"
#: O que qualquer um pode chamar sem sessão — e por quê.
PUBLICAS = {
    "/saude": "a conferência de saúde",
    "/api/entidade/{apelido}": "o nome do sindicato, para a tela de entrada",
    "/api/acesso/codigo": "pedir o código",
    "/api/acesso/conferir": "conferir o código",
    "/api/acesso/sair": "encerrar a sessão",
    "/api/conta/criar": "pedir a conta",
    "/api/conta/confirmar": "confirmar a conta",
    "/api/conta/entrar": "entrar com senha",
    "/api/conta/esqueci": "pedir a troca de senha",
    "/api/conta/trocar-senha": "trocar a senha com o código",
}
FECHADO = (401, 403, 404)
CPF_DE_TESTE = "11144477735"


#: Um envio de arquivo de mentira, para as rotas que recebem formulário:
#: com o corpo em JSON elas respondem "formulário inválido" (422) antes de
#: olhar a sessão, e isso não diria se estão fechadas.
_BORDA = "conferencia-de-producao"
FORMULARIO = (
    f"--{_BORDA}\r\nContent-Disposition: form-data; name=\"token\"\r\n\r\n"
    f"{'a' * 43}\r\n"
    f"--{_BORDA}\r\nContent-Disposition: form-data; name=\"linha\"\r\n\r\n"
    "{}\r\n"
    + "".join(
        f"--{_BORDA}\r\nContent-Disposition: form-data; name=\"{campo}\"; "
        f"filename=\"x.pdf\"\r\nContent-Type: application/pdf\r\n\r\n"
        f"%PDF-1.4 conferencia\r\n" for campo in ("arquivo", "arquivos"))
    + f"--{_BORDA}--\r\n").encode()


class _SemSeguir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # noqa: ANN002, ANN003
        return None


def pela_rede(base: str):
    """Um `pedir(metodo, caminho, cabecalhos, corpo)` que fala HTTP de
    verdade. Devolve (status, cabeçalhos em minúsculas, corpo em texto)."""
    abridor = urllib.request.build_opener(_SemSeguir)

    def pedir(metodo: str, caminho: str, cabecalhos: dict | None = None,
              corpo: dict | None = None, formulario: bool = False):
        dados = json.dumps(corpo).encode() if corpo is not None else None
        tipo = "application/json"
        if formulario:
            dados, tipo = FORMULARIO, f"multipart/form-data; boundary={_BORDA}"
        pedido = urllib.request.Request(
            base + caminho, data=dados, method=metodo,
            headers={"User-Agent": AGENTE,
                     **({"Content-Type": tipo} if dados else {}),
                     **(cabecalhos or {})})
        try:
            with abridor.open(pedido, timeout=30) as r:
                return r.status, {k.lower(): v for k, v in r.headers.items()}, \
                    r.read(200_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, {k.lower(): v for k, v in e.headers.items()}, \
                e.read(200_000).decode("utf-8", "replace")
    return pedir


def rotas_do_codigo() -> list[tuple[str, str]]:
    """(método, caminho) de toda rota do servidor, lidas do código."""
    import tempfile

    from servidor.app import criar_app
    from servidor.config import carregar

    cfg = carregar({"PROTOCOL_MODO_ENSAIO": "1", "PROTOCOL_AGENDAR": "0",
                    "PROTOCOL_RAIZ": tempfile.mkdtemp(prefix="rotas-")})
    saida = []
    for rota in criar_app(cfg).routes:
        for metodo in sorted(getattr(rota, "methods", None) or ()):
            if metodo in ("GET", "POST", "PUT", "DELETE", "PATCH") \
                    and rota.path.startswith("/api/"):
                saida.append((metodo, rota.path))
    return saida


def conferir(pedir, *, entidade: str = "", http=None, rotas=None) -> list:
    """Roda as conferências. Devolve [(situação, o que, detalhe)], com
    situação em PASSOU, FALHOU, NAO_CONFERIDO."""
    saida: list[tuple[str, str, str]] = []

    def anota(ok, o_que: str, detalhe: str = "") -> None:
        saida.append(("PASSOU" if ok is True else "NAO_CONFERIDO"
                      if ok is None else "FALHOU", o_que, detalhe))

    # 1. a saúde
    status, cab, corpo = pedir("GET", "/saude")
    try:
        saude = json.loads(corpo)
    except ValueError:
        saude = {}
    anota(status == 200 and isinstance(saude, dict) and bool(saude),
          "a conferência de saúde responde", f"status {status}")
    anota(saude.get("modo_ensaio") is False, "fora do modo ensaio",
          f"modo_ensaio={saude.get('modo_ensaio')}")
    anota(saude.get("envio") == "ok", "o envio de e-mail funciona",
          f"envio={saude.get('envio')}")
    anota(saude.get("ok") is True, "o servidor se declara em ordem",
          "ok=false: falta e-mail, banco, ou há tarefa atrasada"
          if saude.get("ok") is not True else "")

    # 2. o transporte e os cabeçalhos
    for nome, esperado in (
            ("strict-transport-security", "max-age="),
            ("content-security-policy", "default-src 'self'"),
            ("x-content-type-options", "nosniff"),
            ("x-frame-options", "DENY"),
            ("cache-control", "no-store")):
        anota(esperado in cab.get(nome, ""), f"cabeçalho {nome}",
              cab.get(nome, "ausente")[:60])
    if http is not None:
        status, cab_http, _ = http("GET", "/saude")
        anota(status in (301, 302, 307, 308)
              and cab_http.get("location", "").startswith("https://"),
              "http é levado para https", f"status {status}")
    else:
        anota(None, "http é levado para https", "sem endereço http")

    # 3. o que não deve existir
    for caminho in ("/docs", "/redoc", "/openapi.json"):
        status, _, _ = pedir("GET", caminho)
        anota(status == 404, f"{caminho} não existe", f"status {status}")
    status, _, _ = pedir("GET", "/api/entidade/demo-sindicato")
    anota(status in (403, 404), "entidade de demonstração não é atendida",
          f"status {status}")

    # 4. toda rota que exige sessão recusa quem não tem
    falsos = {"Authorization": "Bearer " + "a" * 43}
    abertas = []
    todas = rotas if rotas is not None else rotas_do_codigo()
    alvo = entidade or "sindicato-que-nao-existe"
    for metodo, caminho in todas:
        if caminho in PUBLICAS:
            continue
        concreto = re.sub(r"\{apelido\}", alvo, caminho)
        concreto = re.sub(r"\{[^}]+\}", "x", concreto)
        for cabecalhos in ({}, falsos):
            status, _, _ = pedir(metodo, concreto, cabecalhos,
                                 {} if metodo != "GET" else None)
            if status == 422 and metodo == "POST":
                # Pede formulário: manda um, com arquivo de mentira.
                status, _, _ = pedir(metodo, concreto, cabecalhos,
                                     formulario=True)
            if status not in FECHADO:
                abertas.append(f"{metodo} {caminho} -> {status}")
    fechadas = sum(1 for _, c in todas if c not in PUBLICAS)
    anota(not abertas and fechadas >= 20,
          f"{fechadas} rotas que exigem sessão recusam quem não tem",
          "; ".join(abertas)[:400])

    # 5. com um sindicato de verdade no ar
    if not entidade:
        anota(None, "pedir código não revela quem é da base",
              "rode de novo com --entidade")
        anota(None, "falsificar a origem não fura o limite de pedidos",
              "rode de novo com --entidade")
        return saida
    respostas = set()
    for cpf in (CPF_DE_TESTE, "52998224725"):
        status, _, corpo = pedir("POST", "/api/acesso/codigo",
                                 corpo={"entidade": entidade, "cpf": cpf})
        respostas.add((status, corpo))
    anota(len(respostas) == 1 and next(iter(respostas))[0] == 202
          and "codigo_do_ensaio" not in next(iter(respostas))[1],
          "pedir código não revela quem é da base, nem devolve o código",
          f"{len(respostas)} resposta(s) diferente(s)")
    # Muitos pedidos, cada um DIZENDO vir de um endereço diferente. Se o
    # servidor acreditasse no que o pedido diz, o limite nunca chegaria.
    barrou = False
    for i in range(400):
        status, _, _ = pedir(
            "POST", "/api/acesso/codigo",
            {"Fly-Client-IP": f"198.51.100.{i % 250}",
             "X-Forwarded-For": f"203.0.113.{i % 250}"},
            {"entidade": entidade, "cpf": CPF_DE_TESTE})
        if status == 429:
            barrou = True
            break
    anota(barrou, "falsificar a origem não fura o limite de pedidos",
          "400 pedidos com origem falsificada e nenhum foi barrado"
          if not barrou else f"barrado no pedido {i + 1}")
    return saida


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("endereco", help="ex.: https://protocol-producao.fly.dev")
    p.add_argument("--entidade", default="",
                   help="apelido de um sindicato no ar, para as conferências "
                        "que precisam de um")
    args = p.parse_args(argv)
    base = args.endereco.rstrip("/")
    if not base.startswith("https://"):
        print("o endereço tem de começar com https://", file=sys.stderr)
        return 2
    rede = pela_rede(base)
    em_http = pela_rede("http://" + base[len("https://"):])
    resultado = conferir(rede, entidade=args.entidade, http=em_http)
    marca = {"PASSOU": "ok    ", "FALHOU": "FALHOU", "NAO_CONFERIDO": "?     "}
    for situacao, o_que, detalhe in resultado:
        print(f"  {marca[situacao]} {o_que}"
              + (f" — {detalhe}" if detalhe and situacao != "PASSOU" else ""))
    falhas = sum(1 for s, *_ in resultado if s == "FALHOU")
    duvidas = sum(1 for s, *_ in resultado if s == "NAO_CONFERIDO")
    print("-" * 62)
    print(f"{len(resultado) - falhas - duvidas} passaram, {falhas} falharam, "
          f"{duvidas} não conferidas")
    return 1 if falhas else 2 if duvidas else 0


if __name__ == "__main__":
    raise SystemExit(main())
