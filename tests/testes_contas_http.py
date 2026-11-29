#!/usr/bin/env python3
"""
As contas, pelo HTTP: criar, entrar, esqueci a senha — e a TRAVA.

A base (`servidor/contas.py`) sabe guardar senha e dizer se a conta é
verificada. Aqui está o que isso significa para quem usa: o que uma conta
ainda não verificada consegue fazer, e o que não consegue.

O QUE ESTES TESTES FIXAM:

1. Quem está na base do sindicato cria a própria conta, com o e-mail dele —
   inclusive quem o sindicato NÃO tem e-mail. Quem não está na base recebe a
   mesma resposta e nenhuma conta.
2. Se o e-mail informado é o que o sindicato tem, a conta já nasce
   verificada. Se não é, não.
3. A CONTA NÃO VERIFICADA NÃO VÊ NADA QUE O SINDICATO SABE: cadastro,
   ações, processos, atendimento — tudo recusado, com um código que a tela
   entende. Ela ENVIA documentos, e só se a pessoa ainda não tem cadastro:
   não troca os documentos de quem já enviou.
4. Sessão de conta NUNCA é gestor nem escritório, mesmo com o CPF de um.
5. VARREDURA: nenhuma rota do servidor responde 200 a uma conta não
   verificada, fora as poucas listadas aqui. Rota nova nasce trancada.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "tests"))

URL = os.environ.get("PROTOCOL_DATABASE_URL", "").strip()
if not URL:
    print("PULADO: defina PROTOCOL_DATABASE_URL (a base vem do banco)")
    raise SystemExit(0)

import testes_espelho as te  # noqa: E402

falhas: list[str] = []
TESTES: list = []
BOA = "cavalo-azul-2026"
COM_EMAIL, SEM_EMAIL, DE_FORA = (te._cpf_sintetico(n) for n in (7101, 7102, 7103))
GESTOR = te.B


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)


def teste(f):
    TESTES.append(f)
    return f


_n = [0]


def sindicato():
    """Um sindicato com três pessoas na base: uma com e-mail, uma sem, e o
    gestor (que também é filiado). `DE_FORA` não está na base."""
    _n[0] += 1
    entidade = f"demo-contas-{_n[0]}"
    cliente, ent, raiz = te._servidor(entidade)
    te._confirmar_planilha(cliente, entidade, te._planilha([
        (COM_EMAIL, "COM EMAIL (CADASTRO DE EXEMPLO)", "com@exemplo.invalid"),
        (SEM_EMAIL, "SEM EMAIL (CADASTRO DE EXEMPLO)", ""),
        (GESTOR, "GESTOR FILIADO (CADASTRO DE EXEMPLO)", "gestor@exemplo.org"),
    ]))
    return cliente, entidade, raiz


def criar(cliente, entidade, cpf, email, senha=BOA):
    r = cliente.post("/api/conta/criar", json={
        "entidade": entidade, "cpf": cpf, "email": email, "senha": senha})
    if r.status_code != 202 or "codigo_do_ensaio" not in r.json():
        return r, None
    c = cliente.post("/api/conta/confirmar", json={
        "entidade": entidade, "cpf": cpf,
        "codigo": r.json()["codigo_do_ensaio"]})
    return r, c


def H(token):
    return {"Authorization": f"Bearer {token}"}


@teste
def quem_esta_na_base_cria_a_propria_conta():
    cliente, entidade, _ = sindicato()
    r, c = criar(cliente, entidade, SEM_EMAIL, "meu@exemplo.invalid")
    checa(r.status_code == 202 and c is not None and c.status_code == 200,
          f"criar: {r.status_code} {r.text[:120]} / {c and c.text[:120]}")
    corpo = c.json()
    checa(corpo.get("token") and corpo.get("verificada") is False,
          f"entra, NÃO verificada: {corpo}")
    e = cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": SEM_EMAIL, "senha": BOA})
    checa(e.status_code == 200 and e.json().get("token")
          and e.json().get("verificada") is False, f"entrar: {e.status_code} {e.text[:120]}")
    # Senha errada e conta que não existe: a MESMA resposta.
    x = cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": SEM_EMAIL, "senha": "senha-errada-1"})
    y = cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": COM_EMAIL, "senha": "senha-errada-1"})
    checa(x.status_code == y.status_code == 401 and x.json() == y.json(),
          f"recusas diferentes: {x.status_code} {x.text} / {y.status_code} {y.text}")
    # Senha fraca diz POR QUÊ (não revela nada sobre ninguém).
    f = cliente.post("/api/conta/criar", json={
        "entidade": entidade, "cpf": COM_EMAIL, "email": "x@exemplo.invalid",
        "senha": "curta"})
    checa(f.status_code == 400 and "caracteres" in f.text, f"senha fraca: {f.status_code} {f.text[:120]}")


@teste
def quem_nao_esta_na_base_nao_ganha_conta_e_a_resposta_e_a_mesma():
    cliente, entidade, _ = sindicato()
    dentro = cliente.post("/api/conta/criar", json={
        "entidade": entidade, "cpf": SEM_EMAIL, "email": "a@exemplo.invalid", "senha": BOA})
    fora = cliente.post("/api/conta/criar", json={
        "entidade": entidade, "cpf": DE_FORA, "email": "b@exemplo.invalid", "senha": BOA})
    sem = lambda r: {k: v for k, v in r.json().items()  # noqa: E731
                     if k not in ("codigo_do_ensaio", "ensaio")}
    checa(dentro.status_code == fora.status_code == 202 and sem(dentro) == sem(fora),
          f"a resposta entrega quem é filiado: {dentro.text[:150]} / {fora.text[:150]}")
    checa("codigo_do_ensaio" not in fora.json(), "quem não é da base recebeu código")
    e = cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": DE_FORA, "senha": BOA})
    checa(e.status_code == 401, f"quem não é da base entrou: {e.status_code}")


@teste
def o_email_do_sindicato_ja_verifica():
    cliente, entidade, _ = sindicato()
    _, c = criar(cliente, entidade, COM_EMAIL, " COM@exemplo.invalid ")
    checa(c is not None and c.json().get("verificada") is True,
          f"e-mail igual ao do sindicato devia verificar: {c and c.text[:150]}")
    r = cliente.get("/api/meu-cadastro", headers=H(c.json()["token"]))
    checa(r.status_code == 200, f"verificada vê o próprio cadastro: {r.status_code}")
    # Outro sindicato, outra pessoa, e-mail DIFERENTE do que o sindicato tem.
    cliente, entidade, _ = sindicato()
    _, c = criar(cliente, entidade, COM_EMAIL, "outro@exemplo.invalid")
    checa(c is not None and c.json().get("verificada") is False,
          "e-mail diferente do do sindicato NÃO verifica")


@teste
def a_conta_nao_verificada_nao_ve_o_que_o_sindicato_sabe():
    cliente, entidade, _ = sindicato()
    _, c = criar(cliente, entidade, COM_EMAIL, "terceiro@exemplo.invalid")
    token = c.json()["token"]
    for metodo, rota, corpo in [
        ("get", "/api/meu-cadastro", None),
        ("get", "/api/minhas-acoes", None),
        ("get", "/api/meus-processos", None),
        ("post", "/api/atendimento", {"pergunta": "Em quais processos eu estou?"}),
    ]:
        r = getattr(cliente, metodo)(rota, headers=H(token),
                                     **({"json": corpo} if corpo else {}))
        checa(r.status_code == 403
              and (r.json().get("detail") or {}).get("codigo") == "conta_nao_verificada",
              f"{rota} para conta não verificada: {r.status_code} {r.text[:160]}")
        checa("COM EMAIL" not in r.text and "com@exemplo" not in r.text,
              f"{rota} vazou dado do sindicato na recusa")
    e = cliente.get("/api/conta/estado", headers=H(token))
    checa(e.status_code == 200 and e.json() == {"conta": True, "verificada": False},
          f"estado: {e.status_code} {e.text}")
    p = cliente.get("/api/acesso/papeis", headers=H(token))
    checa(p.status_code == 200 and p.json().get("filiado") is True
          and not p.json().get("gestor") and not p.json().get("escritorio"),
          f"papéis: {p.status_code} {p.text}")


@teste
def envia_documento_mas_nao_troca_o_de_quem_ja_enviou():
    cliente, entidade, _ = sindicato()
    _, c = criar(cliente, entidade, SEM_EMAIL, "meu@exemplo.invalid")
    token = c.json()["token"]
    def enviar(t, cpf):
        return cliente.post("/api/cadastro", data={
            "token": t, "linha": json.dumps(te.linha(cpf))},
            files=[("arquivos", ("contribuicao-1.pdf", te._pdf(te.CONTRIB),
                                 "application/pdf"))])
    r = enviar(token, SEM_EMAIL)
    checa(r.status_code == 200 and r.json().get("protocolo"),
          f"primeiro envio de conta não verificada: {r.status_code} {r.text[:160]}")
    # Quem JÁ TEM cadastro (aqui, feito pelo caminho do código do sindicato)
    # não tem os documentos trocados por uma conta que só sabe o CPF.
    r = cliente.post("/api/cadastro", data={
        "token": te._token(cliente, COM_EMAIL, entidade),
        "linha": json.dumps(te.linha(COM_EMAIL))},
        files=[("arquivos", ("contribuicao-1.pdf", te._pdf(te.CONTRIB),
                             "application/pdf"))])
    checa(r.status_code == 200, f"cadastro pelo código: {r.status_code} {r.text[:120]}")
    _, c2 = criar(cliente, entidade, COM_EMAIL, "intruso@exemplo.invalid")
    r = enviar(c2.json()["token"], COM_EMAIL)
    checa(r.status_code == 403
          and (r.json().get("detail") or {}).get("codigo") == "conta_nao_verificada",
          f"conta não verificada trocou documentos de quem já tinha: {r.status_code} {r.text[:160]}")


@teste
def sessao_de_conta_nunca_e_gestor():
    cliente, entidade, _ = sindicato()
    # O gestor também é filiado, cria a conta dele — e ela é VERIFICADA
    # (aqui, como se o documento tivesse conferido). É o pior caso: a conta
    # é legítima, é dele, e mesmo assim não abre o painel.
    _, c = criar(cliente, entidade, GESTOR, "pessoal-do-gestor@exemplo.invalid")
    token = c.json()["token"]
    cliente.app.state.contas.verificar(entidade, GESTOR, como="documento")
    checa(cliente.get("/api/conta/estado", headers=H(token)).json()
          == {"conta": True, "verificada": True}, "conta do gestor, verificada")
    for rota in (f"/api/entidade/{entidade}/panorama", f"/api/entidade/{entidade}/pessoas",
                 f"/api/entidade/{entidade}/teses", "/api/escritorio/casos"):
        r = cliente.get(rota, headers=H(token))
        checa(r.status_code == 403, f"sessão de CONTA abriu {rota}: {r.status_code}")
    p = cliente.get("/api/acesso/papeis", headers=H(token)).json()
    checa(p.get("filiado") is True and not p.get("gestor"), f"papéis: {p}")
    # Pelo código no e-mail que o sindicato cadastrou, ele continua gestor.
    pelo_codigo = te._token(cliente, GESTOR, entidade)
    r = cliente.get(f"/api/entidade/{entidade}/panorama", headers=H(pelo_codigo))
    checa(r.status_code == 200, f"gestor pelo código: {r.status_code}")


@teste
def sessao_de_conta_nunca_e_escritorio():
    """O advogado do escritório também pode ser filiado. A conta dele, com
    senha, é de filiado — a fila do escritório abre só pelo código que vai
    para o e-mail que o sindicato cadastrou para o escritório."""
    cliente, entidade, raiz = sindicato()
    (raiz / entidade / "escritorios.json").write_text(json.dumps({
        "escritorios": [{"id": "esc-a", "nome": "Escritório de Exemplo (fictício)",
                         "contato": "atendimento@exemplo.invalid",
                         "acoes": ["GIFA-2006"],
                         "pessoas": [{"cpf": COM_EMAIL,
                                      "email": "com@exemplo.invalid"}]}]}),
        encoding="utf-8")
    pelo_codigo = te._token(cliente, COM_EMAIL, entidade)
    checa(cliente.get("/api/escritorio/casos", headers=H(pelo_codigo)).status_code == 200,
          "pelo código, a pessoa do escritório abre a fila (senão o teste não prova nada)")
    _, c = criar(cliente, entidade, COM_EMAIL, "pessoal@exemplo.invalid")
    token = c.json()["token"]
    cliente.app.state.contas.verificar(entidade, COM_EMAIL, como="documento")
    for rota in ("/api/escritorio/casos", f"/api/entidade/{entidade}/escritorio/casos"):
        r = cliente.get(rota, headers=H(token))
        checa(r.status_code == 403, f"sessão de CONTA abriu {rota}: {r.status_code}")
    p = cliente.get("/api/acesso/papeis", headers=H(token)).json()
    checa(not p.get("escritorio"), f"papéis: {p}")


@teste
def esqueci_a_senha_e_a_tranca():
    cliente, entidade, _ = sindicato()
    criar(cliente, entidade, SEM_EMAIL, "meu@exemplo.invalid")
    a = cliente.post("/api/conta/esqueci", json={"entidade": entidade, "cpf": SEM_EMAIL})
    b = cliente.post("/api/conta/esqueci", json={"entidade": entidade, "cpf": COM_EMAIL})
    sem = lambda r: {k: v for k, v in r.json().items()  # noqa: E731
                     if k not in ("codigo_do_ensaio", "ensaio")}
    checa(a.status_code == b.status_code == 202 and sem(a) == sem(b)
          and "codigo_do_ensaio" in a.json() and "codigo_do_ensaio" not in b.json(),
          f"esqueci: {a.text[:150]} / {b.text[:150]}")
    t = cliente.post("/api/conta/trocar-senha", json={
        "entidade": entidade, "cpf": SEM_EMAIL,
        "codigo": a.json()["codigo_do_ensaio"], "senha": "outra frase longa"})
    checa(t.status_code == 200, f"trocar: {t.status_code} {t.text[:120]}")
    entra = lambda s: cliente.post("/api/conta/entrar", json={  # noqa: E731
        "entidade": entidade, "cpf": SEM_EMAIL, "senha": s}).status_code
    checa(entra(BOA) == 401 and entra("outra frase longa") == 200, "senha nova vale, velha não")
    from servidor import contas
    vistos = [entra("errada-de-proposito") for _ in range(contas.TENTATIVAS_DE_SENHA + 1)]
    checa(vistos[-1] == 429 and entra("outra frase longa") == 429,
          f"a tranca: {vistos}")


@teste
def varredura_nenhuma_rota_responde_a_conta_nao_verificada():
    """ROTA NOVA NASCE TRANCADA. Para cada rota do servidor, uma conta não
    verificada pede — e só as listadas aqui podem dizer 200."""
    cliente, entidade, _ = sindicato()
    _, c = criar(cliente, entidade, COM_EMAIL, "terceiro@exemplo.invalid")
    token = c.json()["token"]
    LIVRES = {
        ("GET", "/saude"), ("GET", "/api/entidade/{apelido}"),
        ("POST", "/api/acesso/codigo"), ("POST", "/api/acesso/sair"),
        ("GET", "/api/acesso/papeis"), ("POST", "/api/acesso/conferir"),
        ("GET", "/api/conta/estado"), ("POST", "/api/conta/criar"),
        ("POST", "/api/conta/confirmar"), ("POST", "/api/conta/entrar"),
        ("POST", "/api/conta/esqueci"), ("POST", "/api/conta/trocar-senha"),
    }
    vistas = 0
    for rota in cliente.app.routes:
        caminho = getattr(rota, "path", "")
        if not caminho.startswith(("/api/", "/saude")):
            continue
        for metodo in sorted(getattr(rota, "methods", set()) - {"HEAD", "OPTIONS"}):
            if (metodo, caminho) in LIVRES:
                continue
            vistas += 1
            url = (caminho.replace("{apelido}", entidade)
                   .replace("{tese_id}", "x").replace("{doc_id}", "x"))
            r = cliente.request(metodo, url, headers=H(token),
                                **({"json": {}} if metodo != "GET" else {}))
            checa(r.status_code >= 400,
                  f"{metodo} {caminho} respondeu {r.status_code} a uma conta "
                  f"NÃO verificada: {r.text[:100]}")
    checa(vistas >= 30, f"a varredura olhou só {vistas} rotas — o servidor mudou de forma?")


def main() -> int:
    print("=" * 70)
    print("CONTAS, PELO HTTP — criar, entrar, e a trava da não verificada")
    print("=" * 70)
    for t in TESTES:
        try:
            t()
        except Exception as exc:  # noqa: BLE001
            import traceback
            falhas.append(f"{t.__name__}: levantou {type(exc).__name__}: {exc} "
                          f"@ {traceback.extract_tb(exc.__traceback__)[-1].lineno}")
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
