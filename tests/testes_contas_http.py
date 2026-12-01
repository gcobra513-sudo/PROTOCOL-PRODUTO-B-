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


def _enviar(cliente, token, cpf, corpo=None):
    return cliente.post("/api/cadastro", data={
        "token": token, "linha": json.dumps(te.linha(cpf))},
        files=[("arquivos", ("contribuicao-1.pdf", corpo or te._pdf(te.CONTRIB),
                             "application/pdf"))])


def _guardado(raiz, entidade, cpf):
    """(protocolo do cadastro que VALE, nomes na pasta, nomes à espera)."""
    from servidor import cofre, deposito
    from servidor import entidades as mod

    ent = mod.Cadastro(raiz).resolver(entidade)
    guarda = cofre.padrao(raiz)
    return (deposito.ja_cadastrado(ent, raiz, cpf), guarda.nomes(ent, cpf),
            sorted(guarda.a_espera(ent, cpf)))


@teste
def o_envio_da_conta_nao_verificada_espera_e_nao_vira_cadastro_de_ninguem():
    """AUDITORIA DE 29/11/2026. Bastava saber o CPF de alguém da base para
    criar uma conta e mandar o PRIMEIRO cadastro em nome dela — com os
    documentos que se quisesse. O sindicato o via como dela."""
    cliente, entidade, raiz = sindicato()
    _, c = criar(cliente, entidade, SEM_EMAIL, "meu@exemplo.invalid")
    token = c.json()["token"]
    r = _enviar(cliente, token, SEM_EMAIL)
    checa(r.status_code == 200 and r.json().get("a_espera") is True
          and not r.json().get("protocolo"),
          f"envio de conta não verificada: {r.status_code} {r.text[:200]}")
    checa(_guardado(raiz, entidade, SEM_EMAIL) == ("", [], ["contribuicao-1.pdf"]),
          f"entrou no cadastro da pessoa: {_guardado(raiz, entidade, SEM_EMAIL)}")
    # Ela vê o que ELA enviou — e só isso.
    entrou = cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": SEM_EMAIL, "senha": BOA}).json()["token"]
    estado = cliente.get("/api/conta/estado", headers=H(entrou)).json()
    checa(estado.get("verificada") is False
          and (estado.get("enviado") or {}).get("arquivos") == ["contribuicao-1.pdf"]
          and (estado.get("enviado") or {}).get("quando"),
          f"a pessoa não vê o que enviou: {estado}")
    # Mandar de novo troca o que esperava.
    r = _enviar(cliente, entrou, SEM_EMAIL)
    checa(r.status_code == 200 and r.json().get("a_espera") is True,
          f"segundo envio: {r.status_code} {r.text[:160]}")

    # QUEM JÁ TEM CADASTRO não tem nada trocado por quem só sabe o CPF.
    r = _enviar(cliente, te._token(cliente, COM_EMAIL, entidade), COM_EMAIL)
    checa(r.status_code == 200 and r.json().get("protocolo"),
          f"cadastro pelo código: {r.status_code} {r.text[:120]}")
    antes = _guardado(raiz, entidade, COM_EMAIL)
    _, c2 = criar(cliente, entidade, COM_EMAIL, "intruso@exemplo.invalid")
    r = _enviar(cliente, c2.json()["token"], COM_EMAIL, te._pdf(["OUTRA COISA"]))
    checa(r.status_code == 200 and r.json().get("a_espera") is True,
          f"envio do intruso: {r.status_code} {r.text[:160]}")
    depois = _guardado(raiz, entidade, COM_EMAIL)
    checa(depois[:2] == antes[:2] and depois[2] == ["contribuicao-1.pdf"],
          f"o envio do intruso mexeu no cadastro: {antes} -> {depois}")

    # A DONA cria a conta dela (e-mail do sindicato: nasce verificada). O
    # que o intruso deixou esperando some — e NÃO vira cadastro dela.
    _, c3 = criar(cliente, entidade, COM_EMAIL, "com@exemplo.invalid")
    checa(c3.json().get("verificada") is True, f"a dona: {c3.text[:120]}")
    checa(_guardado(raiz, entidade, COM_EMAIL) == (antes[0], antes[1], []),
          f"o envio do intruso sobreviveu: {_guardado(raiz, entidade, COM_EMAIL)}")


@teste
def o_que_esperava_entra_quando_a_mesma_pessoa_e_verificada():
    cliente, entidade, raiz = sindicato()
    _, c = criar(cliente, entidade, SEM_EMAIL, "meu@exemplo.invalid")
    _enviar(cliente, c.json()["token"], SEM_EMAIL)
    checa(_guardado(raiz, entidade, SEM_EMAIL)[0] == "", "ainda não é cadastro")
    # O sindicato passa a ter o e-mail dela; ela refaz a conta com ele.
    te._confirmar_planilha(cliente, entidade, te._planilha([
        (COM_EMAIL, "COM EMAIL (CADASTRO DE EXEMPLO)", "com@exemplo.invalid"),
        (SEM_EMAIL, "SEM EMAIL (CADASTRO DE EXEMPLO)", "meu@exemplo.invalid"),
        (GESTOR, "GESTOR FILIADO (CADASTRO DE EXEMPLO)", "gestor@exemplo.org"),
    ]))
    _, c2 = criar(cliente, entidade, SEM_EMAIL, "meu@exemplo.invalid")
    checa(c2 is not None and c2.json().get("verificada") is True,
          f"não nasceu verificada: {c2 and c2.text[:160]}")
    protocolo, nomes, espera = _guardado(raiz, entidade, SEM_EMAIL)
    checa(bool(protocolo) and nomes == ["contribuicao-1.pdf"] and espera == [],
          f"o que esperava não entrou: {(protocolo, nomes, espera)}")
    estado = cliente.get("/api/conta/estado",
                         headers=H(c2.json()["token"])).json()
    checa(not estado.get("enviado"), f"ainda diz que espera: {estado}")


def _gestor(cliente, entidade):
    return H(te._token(cliente, GESTOR, entidade))


def _mandar_identidade(cliente, token, corpo):
    return cliente.post("/api/conta/identidade", headers=H(token),
                        files=[("arquivo", ("rg.pdf", corpo, "application/pdf"))])


@teste
def a_verificacao_por_documento_de_ponta_a_ponta():
    """A pessoa manda o documento; a máquina lê e aponta; o GESTOR confere.
    Conferido, a conta vira verificada na hora, o que ela tinha enviado
    entra no cadastro, e o documento de identidade é apagado."""
    cliente, entidade, raiz = sindicato()
    _, c = criar(cliente, entidade, SEM_EMAIL, "meu@exemplo.invalid")
    token = c.json()["token"]
    _enviar(cliente, token, SEM_EMAIL)
    token = cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": SEM_EMAIL, "senha": BOA}).json()["token"]

    checa(_mandar_identidade(cliente, token, b"isto nao e pdf").status_code == 422,
          "aceitou o que não é PDF")
    doc = te._pdf(["CARTEIRA DE IDENTIDADE", "SEM EMAIL (CADASTRO DE EXEMPLO)",
                   f"CPF {SEM_EMAIL[:3]}.{SEM_EMAIL[3:6]}.{SEM_EMAIL[6:9]}-{SEM_EMAIL[9:]}"])
    r = _mandar_identidade(cliente, token, doc)
    checa(r.status_code == 200 and r.json() == {"situacao": "esperando"},
          f"envio do documento: {r.status_code} {r.text[:200]}")
    estado = cliente.get("/api/conta/estado", headers=H(token)).json()
    checa(estado.get("verificada") is False
          and (estado.get("identidade") or {}).get("situacao") == "esperando",
          f"a pessoa não vê que está em conferência: {estado}")

    # Só o GESTOR vê a fila — nem a própria pessoa, nem gestor de outro lugar.
    checa(cliente.get(f"/api/entidade/{entidade}/identidades",
                      headers=H(token)).status_code in (401, 403),
          "a conta não verificada abriu a fila do gestor")
    g = _gestor(cliente, entidade)
    fila = cliente.get(f"/api/entidade/{entidade}/identidades", headers=g)
    checa(fila.status_code == 200 and len(fila.json()["esperando"]) == 1,
          f"a fila: {fila.status_code} {fila.text[:200]}")
    item = fila.json()["esperando"][0]
    checa(item["nome"] == "SEM EMAIL (CADASTRO DE EXEMPLO)"
          and item["leitura"] == {"cpf": "confere", "nome": "confere"}
          and SEM_EMAIL not in json.dumps(item) and item["id"],
          f"o item da fila: {item}")
    ver = cliente.post(f"/api/entidade/{entidade}/identidades/ver",
                       headers=g, json={"id": item["id"], "pedido": item["pedido"]})
    checa(ver.status_code == 200 and ver.content == doc
          and ver.headers["content-type"] == "application/pdf",
          f"o gestor não abriu o documento: {ver.status_code}")
    checa(cliente.post(f"/api/entidade/{entidade}/identidades/decidir", headers=g,
                       json={"id": item["id"], "decisao": "talvez", "pedido": item["pedido"]}).status_code == 422,
          "decisão fora da lista")
    r = cliente.post(f"/api/entidade/{entidade}/identidades/decidir", headers=g,
                     json={"id": item["id"], "decisao": "confere", "pedido": item["pedido"]})
    checa(r.status_code == 200 and r.json().get("verificada") is True,
          f"confere: {r.status_code} {r.text[:200]}")

    # NA HORA, com a mesma sessão; o que esperava entrou; o RG foi apagado.
    estado = cliente.get("/api/conta/estado", headers=H(token)).json()
    checa(estado.get("verificada") is True and not estado.get("identidade"),
          f"depois do confere: {estado}")
    protocolo, nomes, espera = _guardado(raiz, entidade, SEM_EMAIL)
    checa(bool(protocolo) and nomes == ["contribuicao-1.pdf"] and espera == [],
          f"o que esperava não entrou: {(protocolo, nomes, espera)}")
    from servidor import cofre
    from servidor import entidades as mod
    ent = mod.Cadastro(raiz).resolver(entidade)
    checa(cofre.padrao(raiz).identidade(ent, SEM_EMAIL) is None,
          "o documento de identidade continuou guardado depois de conferido")
    checa(cliente.get(f"/api/entidade/{entidade}/identidades",
                      headers=g).json()["esperando"] == [], "a fila não esvaziou")
    checa(_mandar_identidade(cliente, token, doc).status_code == 409,
          "conta já verificada mandou documento de novo")


@teste
def o_gestor_recusa_o_documento_e_a_pessoa_fica_sabendo_por_que():
    cliente, entidade, raiz = sindicato()
    _, c = criar(cliente, entidade, SEM_EMAIL, "meu@exemplo.invalid")
    token = c.json()["token"]
    _mandar_identidade(cliente, token, te._pdf(["QUALQUER COISA"]))
    g = _gestor(cliente, entidade)
    item = cliente.get(f"/api/entidade/{entidade}/identidades",
                       headers=g).json()["esperando"][0]
    checa(item["leitura"] == {"cpf": "nao_achado", "nome": "nao_achado"},
          f"leitura: {item['leitura']}")
    cliente.post(f"/api/entidade/{entidade}/identidades/ver", headers=g,
                 json={"id": item["id"], "pedido": item["pedido"]})
    checa(cliente.post(f"/api/entidade/{entidade}/identidades/decidir", headers=g,
                       json={"id": item["id"], "decisao": "nao_confere", "pedido": item["pedido"],
                             "motivo": "texto livre sobre a pessoa"}).status_code == 422,
          "motivo fora da lista fechada")
    r = cliente.post(f"/api/entidade/{entidade}/identidades/decidir", headers=g,
                     json={"id": item["id"], "decisao": "nao_confere", "pedido": item["pedido"],
                           "motivo": "ilegivel"})
    checa(r.status_code == 200 and r.json().get("verificada") is False,
          f"recusa: {r.status_code} {r.text[:200]}")
    estado = cliente.get("/api/conta/estado", headers=H(token)).json()
    checa(estado.get("verificada") is False
          and estado.get("identidade") == {"situacao": "recusada", "motivo": "ilegivel"},
          f"a pessoa não ficou sabendo: {estado}")
    from servidor import cofre
    from servidor import entidades as mod
    ent = mod.Cadastro(raiz).resolver(entidade)
    checa(cofre.padrao(raiz).identidade(ent, SEM_EMAIL) is None,
          "o documento recusado continuou guardado")
    # E pode mandar outro.
    checa(_mandar_identidade(cliente, token, te._pdf(["OUTRO"])).status_code == 200,
          "não pôde mandar de novo")
    # O INTRUSO manda o documento; a DONA assume o CPF; o clique antigo do
    # gestor não verifica ninguém.
    _, ci = criar(cliente, entidade, COM_EMAIL, "intruso@exemplo.invalid")
    _mandar_identidade(cliente, ci.json()["token"], te._pdf(["X"]))
    id_dele = [i for i in cliente.get(f"/api/entidade/{entidade}/identidades",
               headers=g).json()["esperando"]
               if i["nome"].startswith("COM EMAIL")][0]["id"]
    pedido_dele = [i for i in cliente.get(f"/api/entidade/{entidade}/identidades",
                   headers=g).json()["esperando"] if i["nome"].startswith("COM EMAIL")][0]["pedido"]
    cliente.post(f"/api/entidade/{entidade}/identidades/ver", headers=g,
                 json={"id": id_dele, "pedido": pedido_dele})
    te._confirmar_planilha(cliente, entidade, te._planilha([
        (COM_EMAIL, "COM EMAIL (CADASTRO DE EXEMPLO)", ""),
        (SEM_EMAIL, "SEM EMAIL (CADASTRO DE EXEMPLO)", ""),
        (GESTOR, "GESTOR FILIADO (CADASTRO DE EXEMPLO)", "gestor@exemplo.org"),
    ]))
    _, cd = criar(cliente, entidade, COM_EMAIL, "dona@exemplo.invalid")
    r = cliente.post(f"/api/entidade/{entidade}/identidades/decidir",
                     headers=_gestor(cliente, entidade),
                     json={"id": id_dele, "decisao": "confere", "pedido": pedido_dele})
    estado = cliente.get("/api/conta/estado", headers=H(cd.json()["token"])).json()
    checa(r.status_code == 404 and estado.get("verificada") is False,
          f"o documento do intruso verificou a dona: {r.status_code} {estado}")


@teste
def o_relogio_nao_conta_quem_e_filiado():
    """AUDITORIA DE 29/11/2026, item 9. Com servidor de e-mail de verdade, o
    pedido de código para um CPF do cadastro esperava o e-mail sair; para um
    CPF de fora, respondia na hora. Mesma resposta, tempos diferentes."""
    import time

    from servidor import remetente

    lento = []

    def enviar_devagar(self, *a, **k):
        time.sleep(1.5)
        lento.append(1)

    antigos = (remetente.PorSmtp.enviar, remetente.PorSmtp.conferir)
    remetente.PorSmtp.enviar = enviar_devagar
    remetente.PorSmtp.conferir = lambda self: None
    try:
        _n[0] += 1
        entidade = f"demo-contas-{_n[0]}"
        cliente, ent, raiz = te._servidor(entidade, ambiente={
            "PROTOCOL_SMTP_HOST": "smtp.exemplo.invalid",
            "PROTOCOL_SMTP_REMETENTE": "portal@exemplo.invalid"})
        te._confirmar_planilha(cliente, entidade, te._planilha([
            (COM_EMAIL, "COM EMAIL (CADASTRO DE EXEMPLO)", "com@exemplo.invalid")]))

        cliente.app.state.despacho.esperar()
        antes = len(lento)          # os códigos do gestor, ao subir a planilha

        def demora(caminho, corpo):
            t0 = time.monotonic()
            r = cliente.post(caminho, json={"entidade": entidade, **corpo})
            return r.status_code, time.monotonic() - t0

        for caminho, corpo in (
                ("/api/acesso/codigo", {"cpf": COM_EMAIL}),
                ("/api/conta/criar", {"cpf": COM_EMAIL, "senha": BOA,
                                      "email": "outro@exemplo.invalid"})):
            status, levou = demora(caminho, corpo)
            checa(status == 202 and levou < 1.0,
                  f"{caminho} esperou o e-mail sair: {status} em {levou:.2f}s")
        cliente.app.state.despacho.esperar()
        checa(len(lento) - antes == 2, f"os e-mails não saíram: {len(lento) - antes}")
    finally:
        remetente.PorSmtp.enviar, remetente.PorSmtp.conferir = antigos


@teste
def o_gestor_e_avisado_de_que_ha_gente_esperando_e_nao_a_cada_documento():
    """A fila de identidades só anda se o gestor souber dela. Ele recebe um
    e-mail quando alguém entra na fila — UM por dia, sem nome nem CPF: quem
    cria contas em série não transforma isso num jeito de encher a caixa
    dele."""
    from servidor import remetente

    cliente, entidade, _ = sindicato()
    idos = []
    original = remetente.ParaArquivo.enviar_mensagem
    remetente.ParaArquivo.enviar_mensagem = (
        lambda self, destino, assunto, corpo: idos.append((destino, assunto, corpo)))
    try:
        _, c1 = criar(cliente, entidade, SEM_EMAIL, "meu@exemplo.invalid")
        _mandar_identidade(cliente, c1.json()["token"], te._pdf(["RG"]))
        checa([d for d, _a, _c in idos] == ["gestor@exemplo.org"],
              f"o gestor não foi avisado: {[d for d, _a, _c in idos]}")
        texto = " ".join(idos[0][1:])
        checa(SEM_EMAIL not in texto and "SEM EMAIL" not in texto
              and "meu@exemplo.invalid" not in texto and "1 pessoa" in texto,
              f"o aviso leva dado da pessoa, ou não diz quantas: {texto[:200]}")
        _mandar_identidade(cliente, c1.json()["token"], te._pdf(["RG de novo"]))
        _, c2 = criar(cliente, entidade, COM_EMAIL, "intruso@exemplo.invalid")
        _mandar_identidade(cliente, c2.json()["token"], te._pdf(["OUTRO"]))
        checa(len(idos) == 1, f"um aviso por dia, e saíram {len(idos)}")
    finally:
        remetente.ParaArquivo.enviar_mensagem = original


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


# ---------------------------------------------------------------------
# AUDITORIA DE 29/11/2026 — o que os revisores independentes acharam.
# ---------------------------------------------------------------------

@teste
def a_sessao_do_intruso_morre_quando_a_dona_cria_a_conta_dela():
    """O MAIS GRAVE. Quem só sabia o CPF criava uma conta com o próprio
    e-mail e guardava a sessão. Quando a dona criava a conta DELA — e era
    verificada — a sessão do intruso passava a valer como verificada, e ele
    lia o cadastro, as ações e os processos dela."""
    cliente, entidade, _ = sindicato()
    _, c = criar(cliente, entidade, COM_EMAIL, "intruso@exemplo.invalid",
                 senha="senha-do-intruso")
    do_intruso = c.json()["token"]
    _, c = criar(cliente, entidade, COM_EMAIL, "com@exemplo.invalid")
    checa(c.json().get("verificada") is True, "a dona, com o e-mail do sindicato, é verificada")
    for rota in ("/api/meu-cadastro", "/api/minhas-acoes", "/api/meus-processos",
                 "/api/conta/estado", "/api/acesso/papeis"):
        r = cliente.get(rota, headers=H(do_intruso))
        checa(r.status_code == 401,
              f"a sessão do intruso ainda abre {rota}: {r.status_code} {r.text[:80]}")
    r = cliente.post("/api/cadastro", data={
        "token": do_intruso, "linha": json.dumps(te.linha(COM_EMAIL))},
        files=[("arquivos", ("contribuicao-1.pdf", te._pdf(te.CONTRIB), "application/pdf"))])
    checa(r.status_code == 401, f"a sessão do intruso ainda ENVIA: {r.status_code}")
    checa(cliente.get("/api/meu-cadastro", headers=H(c.json()["token"])).status_code == 200,
          "a sessão da dona vale")
    # E a senha do intruso não entra mais em lugar nenhum.
    e = cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": COM_EMAIL, "senha": "senha-do-intruso"})
    checa(e.status_code == 401, f"a senha do intruso ainda entra: {e.status_code}")


@teste
def trocar_a_senha_derruba_quem_estava_dentro():
    cliente, entidade, _ = sindicato()
    _, c = criar(cliente, entidade, COM_EMAIL, "com@exemplo.invalid")
    antiga = c.json()["token"]
    a = cliente.post("/api/conta/esqueci", json={"entidade": entidade, "cpf": COM_EMAIL})
    cliente.post("/api/conta/trocar-senha", json={
        "entidade": entidade, "cpf": COM_EMAIL,
        "codigo": a.json()["codigo_do_ensaio"], "senha": "outra frase longa"})
    checa(cliente.get("/api/meu-cadastro", headers=H(antiga)).status_code == 401,
          "a sessão aberta com a senha velha continua valendo")


@teste
def quem_pediu_para_sair_nao_entra_mais_com_a_senha():
    """O apagamento a pedido não apagava a conta: a pessoa (ou quem tivesse
    a senha) entrava de novo e se recadastrava."""
    cliente, entidade, raiz = sindicato()
    _, c = criar(cliente, entidade, COM_EMAIL, "com@exemplo.invalid")
    checa(c.json().get("verificada") is True, "conta verificada")
    gestor = te._token(cliente, GESTOR, entidade)
    r = te._apagar(cliente, entidade, {
        "cpf": COM_EMAIL, "motivo": "pedido do titular", "pedido_por": "g"},
        gestor)
    checa(r.status_code == 200, f"apagar: {r.status_code} {r.text[:200]}")
    checa(r.json().get("vestigios") == [], f"vestígios: {r.json().get('vestigios')}")
    e = cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": COM_EMAIL, "senha": BOA})
    checa(e.status_code == 401, f"quem foi apagado entrou com a senha: {e.status_code}")
    bruto = b"".join(p.read_bytes() for p in raiz.iterdir() if p.is_file())
    checa(b"com@exemplo.invalid" not in bruto.replace(b"filiados", b""),
          "o e-mail de quem foi apagado ficou num arquivo da raiz")
    # MESMO QUE UMA CONTA SOBRASSE (um arquivo restaurado de cópia antiga,
    # por exemplo), a senha certa não abre a porta de quem pediu para sair.
    restos = cliente.app.state.contas
    restos.confirmar(entidade, COM_EMAIL, restos.pedir(
        entidade, COM_EMAIL, "com@exemplo.invalid", BOA, origem="copia-antiga"))
    e = cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": COM_EMAIL, "senha": BOA})
    checa(e.status_code == 401,
          f"conta restaurada de quem foi apagado entrou: {e.status_code}")
    restos.esquecer(entidade, COM_EMAIL)
    # E NÃO SE RECRIA: nem conta nova, nem código.
    n = cliente.post("/api/conta/criar", json={
        "entidade": entidade, "cpf": COM_EMAIL, "email": "volta@exemplo.invalid", "senha": BOA})
    checa(n.status_code == 202 and "codigo_do_ensaio" not in n.json(),
          f"quem foi apagado recebeu código para conta nova: {n.text[:120]}")


@teste
def o_gestor_nao_vira_escritorio_pondo_o_cpf_do_advogado_na_planilha():
    """ATRAVESSAVA SINDICATOS. O código de acesso procura o e-mail primeiro
    na lista de FILIADOS. O gestor punha o CPF do advogado na planilha, com
    um e-mail dele próprio; o código ia para a caixa do gestor; e a sessão
    era tratada como a do escritório — inclusive nos OUTROS sindicatos que
    contrataram o mesmo escritório."""
    cliente, entidade, raiz = sindicato()
    advogado = te._cpf_sintetico(7190)
    (raiz / entidade / "escritorios.json").write_text(json.dumps({
        "escritorios": [{"id": "esc-a", "nome": "Escritório de Exemplo (fictício)",
                         "contato": "atendimento@exemplo.invalid", "acoes": ["GIFA-2006"],
                         "pessoas": [{"cpf": advogado, "email": "adv@escritorio.invalid"}]}]}),
        encoding="utf-8")
    # O caminho legítimo: o código vai para o e-mail que o sindicato
    # cadastrou para o ESCRITÓRIO, e a fila abre.
    legitimo = te._token(cliente, advogado, entidade)
    checa(cliente.get("/api/escritorio/casos", headers=H(legitimo)).status_code == 200,
          "o advogado, pelo e-mail do escritório, abre a fila")
    # O gestor põe o CPF do advogado na planilha, com um e-mail que controla.
    previa = te._enviar_planilha(cliente, entidade, te._planilha([
        (COM_EMAIL, "COM EMAIL (CADASTRO DE EXEMPLO)", "com@exemplo.invalid"),
        (SEM_EMAIL, "SEM EMAIL (CADASTRO DE EXEMPLO)", ""),
        (GESTOR, "GESTOR FILIADO (CADASTRO DE EXEMPLO)", "gestor@exemplo.org"),
        (advogado, "ADVOGADO (CADASTRO DE EXEMPLO)", "caixa-do-gestor@exemplo.invalid"),
    ])).json()
    te._enviar_planilha(cliente, entidade, te._planilha([
        (COM_EMAIL, "COM EMAIL (CADASTRO DE EXEMPLO)", "com@exemplo.invalid"),
        (SEM_EMAIL, "SEM EMAIL (CADASTRO DE EXEMPLO)", ""),
        (GESTOR, "GESTOR FILIADO (CADASTRO DE EXEMPLO)", "gestor@exemplo.org"),
        (advogado, "ADVOGADO (CADASTRO DE EXEMPLO)", "caixa-do-gestor@exemplo.invalid"),
    ]), confirmar=previa.get("sha256", ""))
    destino = te._destino_do_codigo(cliente, raiz, entidade, advogado)
    checa(destino == "adv@escritorio.invalid",
          f"a planilha desviou o código do advogado para: {destino}")
    depois = te._token(cliente, advogado, entidade)
    # Seja para onde o código tiver ido, a sessão só é do escritório se o
    # código foi para o e-mail DO ESCRITÓRIO.
    r = cliente.get("/api/escritorio/casos", headers=H(depois))
    checa(r.status_code == 200 if destino == "adv@escritorio.invalid" else r.status_code == 403,
          f"sessão aberta com código enviado a {destino} virou escritório: {r.status_code}")


@teste
def sessao_so_e_de_escritorio_se_o_codigo_foi_para_o_email_do_escritorio():
    """A mesma falha, pela raiz: a sessão não sabia PARA ONDE o código foi.
    O CPF constar no cadastro do escritório não basta — a sessão prova o
    controle de UMA caixa de e-mail, e tem de ser a do escritório."""
    cliente, entidade, raiz = sindicato()
    advogado = te._cpf_sintetico(7191)
    (raiz / entidade / "escritorios.json").write_text(json.dumps({
        "escritorios": [{"id": "esc-a", "nome": "Escritório de Exemplo (fictício)",
                         "contato": "atendimento@exemplo.invalid", "acoes": ["GIFA-2006"],
                         "pessoas": [{"cpf": advogado, "email": "adv@escritorio.invalid"}]}]}),
        encoding="utf-8")
    portao = cliente.app.state.portao
    # Um código para o CPF do advogado que foi para OUTRA caixa.
    codigo = portao.emitir(entidade, advogado, "teste")
    portao.anotar_destino(entidade, advogado, codigo, "outra-caixa@exemplo.invalid")
    token = portao.conferir(entidade, advogado, codigo)
    for rota in ("/api/escritorio/casos", f"/api/entidade/{entidade}/escritorio/casos"):
        r = cliente.get(rota, headers=H(token))
        checa(r.status_code == 403, f"código enviado a outra caixa abriu {rota}: {r.status_code}")
    checa(not cliente.get("/api/acesso/papeis", headers=H(token)).json().get("escritorio"),
          "papéis diz escritório")
    # E um código sem destino anotado (sessão antiga, ferramenta) também não.
    codigo = portao.emitir(entidade, advogado, "teste")
    token = portao.conferir(entidade, advogado, codigo)
    checa(cliente.get("/api/escritorio/casos", headers=H(token)).status_code == 403,
          "sessão sem destino anotado abriu a fila do escritório")


@teste
def a_saude_nao_bate_no_banco_a_cada_pedido():
    """AUDITORIA DE 29/11/2026. `/saude` é anônima e abria uma conexão com o
    banco POR SINDICATO a cada pedido: algumas dezenas por segundo esgotavam
    as conexões, e ninguém mais entrava."""
    from servidor import agenda

    cliente, _entidade, _ = sindicato()
    chamadas = []
    original = agenda.estado
    agenda.estado = lambda *a, **k: (chamadas.append(1), [])[1]
    try:
        for _ in range(6):
            checa(cliente.get("/saude").status_code == 200, "saúde responde")
    finally:
        agenda.estado = original
    checa(len(chamadas) <= 1,
          f"seis pedidos de saúde em seguida foram {len(chamadas)} vezes ao agendador")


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


def _lembranca_de(cliente):
    return next((c.value for c in cliente.cookies.jar if c.name == "protocol_lembrar"), None)


def _por_lembranca(cliente, valor):
    """Como o navegador: UM cookie com este nome, o que o servidor pôs."""
    cliente.cookies.clear()
    cliente.cookies.set("protocol_lembrar", valor)


@teste
def continuar_conectado_neste_aparelho():
    """30/11/2026. O filiado que entra pelo celular digitava CPF e senha a
    cada visita. Com "continuar conectado" — que ELE marca, e só existe para
    a conta com senha — o aparelho guarda uma lembrança e a próxima visita
    entra sozinha.

    A LEMBRANÇA NÃO É A SESSÃO: fica num cookie que a página não lê, vale
    para UMA retomada (cada uso a troca), e morre com tudo o que mata a
    conta — sair, trocar a senha, pedir para sair do sindicato."""
    from fastapi.testclient import TestClient

    cliente, entidade, _ = sindicato()
    criar(cliente, entidade, COM_EMAIL, "com@exemplo.invalid")
    entrar = {"entidade": entidade, "cpf": COM_EMAIL, "senha": BOA}
    COOKIE = "protocol_lembrar"
    DONO = COM_EMAIL

    # SEM MARCAR, nada fica no aparelho — e não há o que retomar.
    cliente.cookies.clear()
    r = cliente.post("/api/conta/entrar", json=entrar)
    checa(r.status_code == 200 and COOKIE not in r.headers.get("set-cookie", ""),
          f"entrou sem marcar e ganhou lembrança: {r.headers.get('set-cookie')}")
    checa(cliente.post("/api/conta/retomar", json={"cpf": DONO}).status_code == 401, "retomou sem lembrança")

    # MARCANDO: o cookie é HttpOnly, SameSite=Strict, e não é o token.
    r = cliente.post("/api/conta/entrar", json={**entrar, "lembrar": True})
    posto = r.headers.get("set-cookie", "")
    checa(r.status_code == 200 and COOKIE in posto and "httponly" in posto.lower()
          and "samesite=strict" in posto.lower() and "max-age=" in posto.lower(),
          f"o cookie da lembrança: {posto}")
    primeira = _lembranca_de(cliente)
    checa(primeira and primeira != r.json()["token"] and "lembr" not in r.text,
          "a lembrança veio no corpo, ou é o próprio token da sessão")

    # RETOMAR: uma sessão nova, da MESMA conta, e a lembrança é TROCADA.
    v = cliente.post("/api/conta/retomar", json={"cpf": DONO})
    checa(v.status_code == 200 and v.json().get("token") and v.json()["token"] != r.json()["token"]
          and v.json().get("entidade") == entidade and v.json().get("verificada") is True
          # O CPF NÃO VOLTA: quem o diz é o aparelho, e o servidor confere.
          and "cpf" not in v.json(),
          f"retomar: {v.status_code} {v.text[:200]}")
    checa(cliente.get("/api/conta/estado", headers=H(v.json()["token"])).status_code == 200,
          "a sessão retomada não vale")
    segunda = _lembranca_de(cliente)
    checa(segunda and segunda != primeira, "a lembrança não foi trocada no uso")
    # A LEMBRANÇA USADA NÃO VALE DE NOVO: quem a copiou não entra depois.
    outro = TestClient(cliente.app)
    _por_lembranca(outro, primeira)
    recusada = outro.post("/api/conta/retomar", json={"cpf": DONO})
    checa(recusada.status_code == 401, "A LEMBRANÇA JÁ USADA VALEU DE NOVO")
    # A RECUSA NÃO MEXE NO COOKIE: duas abas retomando juntas, a que perde
    # não pode apagar a lembrança nova que a outra acabou de receber.
    checa("protocol_lembrar" not in recusada.headers.get("set-cookie", ""),
          "a recusa apagou o cookie, e apagaria o da aba que deu certo")
    # A LEMBRANÇA SEM O CPF DO DONO não abre nada — e é gasta na tentativa.
    _por_lembranca(cliente, segunda)
    checa(cliente.post("/api/conta/retomar", json={"cpf": SEM_EMAIL}).status_code == 401,
          "RETOMOU COM O CPF DE OUTRA PESSOA")
    checa(cliente.post("/api/conta/retomar", json={"cpf": DONO}).status_code == 401,
          "a lembrança sobreviveu a uma tentativa com o CPF errado")
    cliente.cookies.clear()
    cliente.post("/api/conta/entrar", json={**entrar, "lembrar": True})
    segunda = _lembranca_de(cliente)
    # PEDIDO VINDO DE OUTRO SITE é recusado, mesmo com o cookie.
    _por_lembranca(cliente, segunda)
    x = cliente.post("/api/conta/retomar", json={"cpf": DONO}, headers={"Sec-Fetch-Site": "cross-site"})
    checa(x.status_code == 401, f"retomou a pedido de outro site: {x.status_code}")

    # SAIR apaga a lembrança no servidor e no aparelho.
    _por_lembranca(cliente, segunda)
    v = cliente.post("/api/conta/retomar", json={"cpf": DONO})
    terceira = _lembranca_de(cliente)
    s = cliente.post("/api/acesso/sair", headers=H(v.json()["token"]))
    checa(COOKIE in s.headers.get("set-cookie", "") and "max-age=0" in s.headers.get("set-cookie", "").lower(),
          f"sair não tirou a lembrança do aparelho: {s.headers.get('set-cookie')}")
    _por_lembranca(outro, terceira)
    checa(outro.post("/api/conta/retomar", json={"cpf": DONO}).status_code == 401, "SAIU, E A LEMBRANÇA CONTINUOU VALENDO")

    # TROCAR A SENHA mata a lembrança: ela é da conta COM AQUELA SENHA.
    cliente.cookies.clear()
    cliente.post("/api/conta/entrar", json={**entrar, "lembrar": True})
    guardada = _lembranca_de(cliente)
    p = cliente.post("/api/conta/esqueci", json={"entidade": entidade, "cpf": COM_EMAIL})
    t_ = cliente.post("/api/conta/trocar-senha", json={
        "entidade": entidade, "cpf": COM_EMAIL, "codigo": p.json().get("codigo_do_ensaio"),
        "senha": "outra frase bem longa"})
    checa(t_.status_code == 200, f"trocar a senha: {t_.status_code} {t_.text[:150]}")
    _por_lembranca(cliente, guardada)
    checa(cliente.post("/api/conta/retomar", json={"cpf": DONO}).status_code == 401,
          "TROCOU A SENHA, E O APARELHO ANTIGO CONTINUOU ENTRANDO")


@teste
def a_lembranca_morre_com_o_apagamento_e_tem_validade():
    from servidor import acesso

    cliente, entidade, raiz = sindicato()
    criar(cliente, entidade, COM_EMAIL, "com@exemplo.invalid")
    cliente.cookies.clear()
    cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": COM_EMAIL, "senha": BOA, "lembrar": True})
    portao = cliente.app.state.portao
    checa(portao.esquecer(entidade, COM_EMAIL) >= 1, "esquecer não achou nada da pessoa")
    checa(cliente.post("/api/conta/retomar", json={"cpf": COM_EMAIL}).status_code == 401,
          "A PESSOA FOI APAGADA E O APARELHO DELA CONTINUOU ENTRANDO")
    # VALIDADE: depois de DIAS_DA_LEMBRANCA sem uso, não vale.
    criar(cliente, entidade, SEM_EMAIL, "sem@exemplo.invalid")
    cliente.cookies.clear()
    cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": SEM_EMAIL, "senha": BOA, "lembrar": True})
    # QUEM CRIOU A PRÓPRIA CONTA E NÃO ESTÁ NA LISTA DE ACESSO DO SINDICATO
    # também retoma (achado no navegador em 30/11/2026: era recusada).
    v = cliente.post("/api/conta/retomar", json={"cpf": SEM_EMAIL})
    checa(v.status_code == 200 and v.json().get("verificada") is False,
          f"a conta não verificada, fora do rol, não retomou: {v.status_code} {v.text[:120]}")
    import datetime as dt
    original = acesso._agora
    acesso._agora = lambda: original() + dt.timedelta(days=acesso.DIAS_DA_LEMBRANCA, minutes=1)
    try:
        checa(cliente.post("/api/conta/retomar", json={"cpf": SEM_EMAIL}).status_code == 401, "a lembrança não vence")
    finally:
        acesso._agora = original


@teste
def a_lembranca_nao_sobra_para_o_proximo_do_aparelho():
    """Revisão de 30/11/2026. Quem marcou "continuar conectado" e depois
    OUTRA pessoa entrou no mesmo navegador (sem marcar, ou por código): a
    lembrança da primeira ficava valendo, e bastava saber o CPF dela."""
    from servidor import acesso

    cliente, entidade, _ = sindicato()
    criar(cliente, entidade, COM_EMAIL, "com@exemplo.invalid")
    criar(cliente, entidade, SEM_EMAIL, "sem@exemplo.invalid")
    cliente.cookies.clear()
    cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": COM_EMAIL, "senha": BOA, "lembrar": True})
    da_primeira = _lembranca_de(cliente)
    # OUTRA PESSOA entra com a senha, sem marcar.
    r = cliente.post("/api/conta/entrar", json={"entidade": entidade, "cpf": SEM_EMAIL, "senha": BOA})
    checa("protocol_lembrar" in r.headers.get("set-cookie", "") and "max-age=0" in r.headers.get("set-cookie", "").lower(),
          f"entrar sem marcar não tirou a lembrança do aparelho: {r.headers.get('set-cookie')}")
    _por_lembranca(cliente, da_primeira)
    checa(cliente.post("/api/conta/retomar", json={"cpf": COM_EMAIL}).status_code == 401,
          "A LEMBRANÇA DA PRIMEIRA PESSOA CONTINUOU VALENDO depois de outra entrar")
    # E ENTRAR POR CÓDIGO (o gestor no mesmo computador) também a apaga.
    cliente.cookies.clear()
    cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": COM_EMAIL, "senha": BOA, "lembrar": True})
    da_primeira = _lembranca_de(cliente)
    te._token(cliente, GESTOR, entidade)
    _por_lembranca(cliente, da_primeira)
    checa(cliente.post("/api/conta/retomar", json={"cpf": COM_EMAIL}).status_code == 401,
          "a lembrança sobreviveu à entrada de outra pessoa por código")

    # TEM PRAZO TOTAL: renovar a cada uso não a faz durar para sempre.
    import datetime as dt
    cliente.cookies.clear()
    cliente.post("/api/conta/entrar", json={
        "entidade": entidade, "cpf": COM_EMAIL, "senha": BOA, "lembrar": True})
    original = acesso._agora
    try:
        for dias in (25, 50, 75):
            acesso._agora = lambda d=dias: original() + dt.timedelta(days=d)
            checa(cliente.post("/api/conta/retomar", json={"cpf": COM_EMAIL}).status_code == 200,
                  f"usada a cada 25 dias, devia valer no dia {dias}")
        acesso._agora = lambda: original() + dt.timedelta(days=acesso.DIAS_NO_MAXIMO_DA_LEMBRANCA + 1)
        checa(cliente.post("/api/conta/retomar", json={"cpf": COM_EMAIL}).status_code == 401,
              "A LEMBRANÇA RENOVADA A CADA USO NÃO TEM FIM")
    finally:
        acesso._agora = original


# ------------------------------------------- auditoria de 01/12/2026

@teste
def saber_se_um_cpf_e_da_base_nao_le_a_base_inteira():
    """Auditoria de 01/12/2026 (média). `/api/conta/confirmar` é anônima e,
    antes de qualquer teto, lia a base INTEIRA do sindicato só para saber se
    um CPF estava nela: 400 MB por pedido com 40 mil pessoas, numa máquina
    de 1 GB. A pergunta é sobre UM CPF, e é isso que se pede ao banco."""
    from servidor import banco

    cliente, entidade, _ = sindicato()
    pedidos = []
    original = banco.base
    banco.base = lambda url, ent, cpfs=None: (pedidos.append(cpfs), original(url, ent, cpfs))[1]
    try:
        cliente.post("/api/conta/confirmar", json={"entidade": entidade, "cpf": COM_EMAIL, "codigo": "000000"})
        cliente.post("/api/conta/entrar", json={"entidade": entidade, "cpf": COM_EMAIL, "senha": "qualquer uma"})
        criar(cliente, entidade, COM_EMAIL, "com@exemplo.invalid")
    finally:
        banco.base = original
    checa(pedidos and all(c is not None and len(list(c)) == 1 for c in pedidos),
          f"ROTA ANÔNIMA LEU A BASE INTEIRA: {[None if c is None else len(list(c)) for c in pedidos]}")
    # E a resposta continua certa: quem é da base cria conta, quem não é não.
    _, c = criar(cliente, entidade, SEM_EMAIL, "sem@exemplo.invalid")
    checa(c is not None and c.status_code == 200, "quem é da base deixou de conseguir criar conta")
    r = cliente.post("/api/conta/criar", json={"entidade": entidade, "cpf": DE_FORA, "email": "x@exemplo.invalid", "senha": BOA})
    checa("codigo_do_ensaio" not in r.json(), "quem não é da base recebeu código")


@teste
def pergunta_que_so_le_nao_apaga_o_retrato_do_painel():
    """Auditoria de 01/12/2026. Todo POST sob /api/entidade/<x>/ que dava
    certo mandava esquecer o retrato do painel — inclusive os que só LEEM
    (o Proto, abrir um documento). Uma sessão de escritório alternava a
    pergunta com uma leitura e obrigava a conta da base inteira em laço."""
    import asyncio

    from servidor.app import EsquecerORetratoAoMudar

    esquecidos = []
    class Retratos:
        def esquecer(self, ent): esquecidos.append(ent)
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
    camada = EsquecerORetratoAoMudar(app, Retratos())
    async def ir(caminho):
        async def nada(_m=None): return {}
        await camada({"type": "http", "method": "POST", "path": caminho}, nada, nada)
    for caminho in ("/api/entidade/x/escritorio/atendimento", "/api/entidade/x/atendimento",
                    "/api/entidade/x/identidades/ver", "/api/entidade/x/escritorio/documento"):
        asyncio.run(ir(caminho))
    checa(esquecidos == [], f"POST de leitura apagou o retrato: {esquecidos}")
    for caminho in ("/api/entidade/x/planilha", "/api/entidade/x/chamadas", "/api/entidade/x/escritorio/casos",
                    "/api/entidade/x/conferencia/abc"):
        asyncio.run(ir(caminho))
    checa(esquecidos == ["x"] * 4, f"POST que grava deixou de avisar o retrato: {esquecidos}")


@teste
def o_log_do_apagamento_nao_guarda_o_cpf_em_resumo_sem_chave():
    """Auditoria de 01/12/2026. O log do apagamento a pedido gravava o
    SHA-256 do CPF, sem segredo: o CPF tem um bilhão de valores, e quem lê
    o log o recupera em minutos — justo de quem pediu para ser esquecido."""
    import hashlib
    import logging

    cliente, entidade, _ = sindicato()
    criar(cliente, entidade, COM_EMAIL, "com@exemplo.invalid")
    linhas = []
    class Pega(logging.Handler):
        def emit(self, r): linhas.append(r.getMessage())
    pega = Pega(); raiz = logging.getLogger("protocol"); raiz.addHandler(pega)
    antes = raiz.level; raiz.setLevel(logging.INFO)
    try:
        r = te._apagar(cliente, entidade, {"cpf": COM_EMAIL, "motivo": "pedido do titular", "pedido_por": "g"},
                       te._token(cliente, GESTOR, entidade))
    finally:
        raiz.removeHandler(pega); raiz.setLevel(antes)
    checa(r.status_code == 200, f"apagar: {r.status_code}")
    resumo = hashlib.sha256(COM_EMAIL.encode()).hexdigest()
    tudo = "\n".join(linhas)
    checa("APAG" in tudo.upper(), f"o apagamento não deixou linha no log: {linhas[-3:]}")
    checa(resumo[:12] not in tudo and COM_EMAIL not in tudo, "O LOG DO APAGAMENTO GUARDA O CPF, em claro ou em resumo sem chave")


@teste
def cabecalho_de_cliente_que_nao_e_endereco_nao_vira_origem():
    """Auditoria de 01/12/2026. O cabeçalho declarado (Fly-Client-IP) era
    aceito com qualquer conteúdo como chave dos tetos por hora. O que não é
    endereço de rede não é a origem de ninguém: vale o endereço do socket."""
    from types import SimpleNamespace

    from servidor.app import _origem_crua

    cfg = SimpleNamespace(cabecalho_do_cliente="Fly-Client-IP", proxies_confiaveis=())
    def pedido(valor):
        return SimpleNamespace(client=SimpleNamespace(host="10.0.0.9"), headers={"Fly-Client-IP": valor} if valor is not None else {})
    checa(_origem_crua(pedido("203.0.113.7"), cfg) == "203.0.113.7", "endereço v4 válido")
    checa(_origem_crua(pedido("2001:db8::1"), cfg) == "2001:db8::1", "endereço v6 válido")
    for torto in ("um-texto-qualquer-0001", "203.0.113.7, 198.51.100.2", "1.2.3", ""):
        checa(_origem_crua(pedido(torto), cfg) == "10.0.0.9", f"aceitou como origem o que não é endereço: {torto!r}")
    checa(_origem_crua(pedido(None), cfg) == "10.0.0.9", "sem o cabeçalho, o socket")


@teste
def o_confere_vale_para_o_pedido_que_o_gestor_viu():
    """Auditoria de 01/12/2026 (média). O pedido de identidade era chaveado
    só pelo CPF. Quem sabia o CPF de alguém com documento na fila criava
    OUTRA conta para aquele CPF (o que troca a não verificada) e mandava um
    PDF qualquer, entre o gestor abrir o documento verdadeiro e clicar
    "confere": a conta verificada era a do intruso. A decisão agora diz
    QUAL pedido foi visto, e só vale para ele."""
    cliente, entidade, _ = sindicato()
    doc = te._pdf(["CARTEIRA DE IDENTIDADE", "SEM EMAIL (CADASTRO DE EXEMPLO)", f"CPF {SEM_EMAIL}"])
    _, c = criar(cliente, entidade, SEM_EMAIL, "dona@exemplo.invalid")
    _mandar_identidade(cliente, c.json()["token"], doc)
    g = _gestor(cliente, entidade)
    visto = cliente.get(f"/api/entidade/{entidade}/identidades", headers=g).json()["esperando"][0]
    cliente.post(f"/api/entidade/{entidade}/identidades/ver", headers=g,
                 json={"id": visto["id"], "pedido": visto["pedido"]})

    # O INTRUSO troca a conta e o pedido depois de o gestor ter aberto.
    _, c2 = criar(cliente, entidade, SEM_EMAIL, "intruso@exemplo.invalid")
    do_intruso = c2.json()["token"]
    _mandar_identidade(cliente, do_intruso, te._pdf(["QUALQUER COISA"]))
    decidir = lambda corpo: cliente.post(  # noqa: E731
        f"/api/entidade/{entidade}/identidades/decidir", headers=g, json=corpo)
    r = decidir({"id": visto["id"], "decisao": "confere", "pedido": visto["pedido"]})
    checa(r.status_code == 404, f"O CONFERE VALEU PARA UM PEDIDO QUE O GESTOR NÃO VIU: {r.status_code}")
    checa(cliente.get("/api/conta/estado", headers=H(do_intruso)).json().get("verificada") is False,
          "A CONTA DO INTRUSO SAIU VERIFICADA")
    # Sem dizer qual pedido, não decide. E o pedido novo continua na fila,
    # para o gestor abrir e decidir sobre ELE.
    checa(decidir({"id": visto["id"], "decisao": "confere"}).status_code == 422, "decidiu sem dizer qual pedido viu")
    novo = cliente.get(f"/api/entidade/{entidade}/identidades", headers=g).json()["esperando"][0]
    checa(novo["pedido"] != visto["pedido"], "o pedido refeito tem a mesma marca do anterior")
    # A FILA RECARREGADA NÃO É DOCUMENTO ABERTO (revisão de 01/12/2026). A
    # marca do pedido novo chega ao navegador pela fila; sem abrir o
    # documento DELE, o gestor decidiria o pedido do intruso tendo visto o
    # da dona. Quem decide é quem abriu AQUELE pedido.
    corpo = {"id": novo["id"], "decisao": "confere", "pedido": novo["pedido"]}
    r = decidir(corpo)
    checa(r.status_code == 409, f"DECIDIU O PEDIDO NOVO SEM ABRIR O DOCUMENTO DELE: {r.status_code}")
    checa(cliente.get("/api/conta/estado", headers=H(do_intruso)).json().get("verificada") is False,
          "A CONTA DO INTRUSO SAIU VERIFICADA pela fila recarregada")
    ver = lambda corpo: cliente.post(  # noqa: E731
        f"/api/entidade/{entidade}/identidades/ver", headers=g, json=corpo)
    checa(ver({"id": novo["id"]}).status_code == 422, "abriu sem dizer qual pedido")
    checa(ver({"id": novo["id"], "pedido": visto["pedido"]}).status_code == 404,
          "abriu o documento novo com a marca do pedido antigo")
    checa(ver({"id": novo["id"], "pedido": novo["pedido"]}).status_code == 200, "não abriu o pedido que está na fila")
    r = decidir({"id": novo["id"], "decisao": "nao_confere", "motivo": "outra_pessoa", "pedido": novo["pedido"]})
    checa(r.status_code == 200, f"recusar o pedido que está na fila: {r.status_code} {r.text[:120]}")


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
