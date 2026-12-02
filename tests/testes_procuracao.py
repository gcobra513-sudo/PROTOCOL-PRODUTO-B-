#!/usr/bin/env python3
"""
O MODELO DE PROCURAÇÃO — do escritório, liberado pelo sindicato, baixado
pelo filiado.

Para o escritório representar o filiado, ele precisa da procuração assinada.
O documento assinado já era um dos que o filiado envia; o que faltava era o
caminho ANTES disso: de onde vem o modelo. Decidido em 01/12/2026:

1. O ESCRITÓRIO envia o modelo DELE (um PDF), para uma ação que é dele neste
   sindicato, ou um geral. O texto e os nomes são do escritório: o produto
   não redige procuração.
2. O SINDICATO LIBERA. Quem fala com o filiado é o sindicato; enquanto o
   gestor não libera, nenhum filiado vê o modelo. E libera AQUELE arquivo:
   se o escritório trocar depois de o gestor abrir, a liberação não vale.
3. O FILIADO baixa o modelo SÓ do escritório a quem foi encaminhado, assina
   por fora (à mão ou pelo gov.br) e envia como qualquer documento.
4. Um escritório não vê nem troca o modelo de outro. Um sindicato não vê o
   de outro: o modelo é de cada sindicato.
5. O arquivo é conferido: PDF que abre, sem conteúdo ativo (script, ação ao
   abrir, arquivo embutido) — é um arquivo de terceiro que o filiado abre.
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "tests"))

URL = os.environ.get("PROTOCOL_DATABASE_URL", "").strip()
if not URL:
    print("PULADO: defina PROTOCOL_DATABASE_URL (a base vem do banco). "
          "Suíte pulada não está testada.")
    raise SystemExit(0)

import testes_escritorios as tesc  # noqa: E402
import testes_espelho as te  # noqa: E402

from servidor import procuracoes as proc  # noqa: E402

falhas: list[str] = []
TESTES: list = []


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)


def teste(f):
    TESTES.append(f)
    return f


def modelo(marca: str = "um") -> bytes:
    return te._pdf(["PROCURAÇÃO (MODELO DE EXEMPLO, FICTÍCIO)",
                    f"Outorgado: Escritório de Exemplo ({marca})",
                    "Poderes: representar o outorgante na ação indicada."])


def _recusa(fazer) -> str:
    try:
        fazer()
    except proc.Recusada as e:
        return str(e) or "recusou"
    return ""


# ------------------------------------------------------------- o miolo

@teste
def o_escritorio_envia_e_nada_vale_antes_de_o_sindicato_liberar():
    pasta = tesc.pasta_nova()
    m = proc.enviar(pasta, escritorio="exemplo-a", acao="ACAO-1", corpo=modelo())
    checa(m.situacao == "proposta" and len(m.sha) == 64, f"{m}")
    checa(proc.vigente(pasta, "exemplo-a", "ACAO-1") is None,
          "O MODELO VALEU ANTES DE O SINDICATO LIBERAR")
    checa([(p.escritorio, p.acao) for p in proc.pendentes(pasta)]
          == [("exemplo-a", "ACAO-1")], f"pendentes: {proc.pendentes(pasta)}")
    proc.liberar(pasta, "exemplo-a", "ACAO-1", m.sha)
    v = proc.vigente(pasta, "exemplo-a", "ACAO-1")
    checa(v is not None and v.sha == m.sha and proc.ler(pasta, v) == modelo(),
          "liberado, o modelo não é o que foi enviado")
    checa(proc.pendentes(pasta) == (), "liberado e ainda pendente")


@teste
def so_para_acao_do_proprio_escritorio_e_so_pdf():
    pasta = tesc.pasta_nova()
    checa(_recusa(lambda: proc.enviar(pasta, escritorio="exemplo-a",
                                      acao="ACAO-2", corpo=modelo())),
          "enviou modelo para ação de OUTRO escritório")
    checa(_recusa(lambda: proc.enviar(pasta, escritorio="nao-existe",
                                      acao="", corpo=modelo())),
          "escritório que não existe enviou modelo")
    checa(_recusa(lambda: proc.enviar(pasta, escritorio="exemplo-a",
                                      acao="ACAO-1", corpo=b"MZ\x90 nao e pdf")),
          "aceitou o que não é PDF")
    checa(_recusa(lambda: proc.enviar(pasta, escritorio="exemplo-a", acao="ACAO-1",
                                      corpo=b"%PDF-" + b"0" * (proc.TETO_EM_BYTES + 1))),
          "aceitou arquivo acima do teto")
    # O GERAL (ação vazia) vale para as ações dele que não têm modelo próprio.
    g = proc.enviar(pasta, escritorio="exemplo-a", acao="", corpo=modelo("geral"))
    proc.liberar(pasta, "exemplo-a", "", g.sha)
    checa(proc.vigente(pasta, "exemplo-a", "ACAO-1").sha == g.sha,
          "o modelo geral não serviu à ação sem modelo próprio")
    e = proc.enviar(pasta, escritorio="exemplo-a", acao="ACAO-1", corpo=modelo("da ação"))
    proc.liberar(pasta, "exemplo-a", "ACAO-1", e.sha)
    checa(proc.vigente(pasta, "exemplo-a", "ACAO-1").sha == e.sha,
          "o modelo da ação não passou à frente do geral")
    checa(proc.vigente(pasta, "exemplo-b", "ACAO-1") is None
          and proc.vigente(pasta, "exemplo-b", "ACAO-2") is None,
          "UM ESCRITÓRIO RECEBEU O MODELO DO OUTRO")


@teste
def a_liberacao_vale_para_o_arquivo_que_o_gestor_viu():
    pasta = tesc.pasta_nova()
    visto = proc.enviar(pasta, escritorio="exemplo-a", acao="ACAO-1", corpo=modelo("um"))
    trocado = proc.enviar(pasta, escritorio="exemplo-a", acao="ACAO-1", corpo=modelo("dois"))
    checa(_recusa(lambda: proc.liberar(pasta, "exemplo-a", "ACAO-1", visto.sha)),
          "LIBEROU UM ARQUIVO TROCADO DEPOIS DE VISTO")
    checa(proc.vigente(pasta, "exemplo-a", "ACAO-1") is None, "valeu mesmo assim")
    proc.liberar(pasta, "exemplo-a", "ACAO-1", trocado.sha)
    # MODELO NOVO NÃO DERRUBA O LIBERADO: o filiado continua com o que o
    # sindicato aprovou até o gestor liberar o novo.
    novo = proc.enviar(pasta, escritorio="exemplo-a", acao="ACAO-1", corpo=modelo("três"))
    checa(proc.vigente(pasta, "exemplo-a", "ACAO-1").sha == trocado.sha,
          "a proposta nova passou a valer sem liberação")
    proc.nao_liberar(pasta, "exemplo-a", "ACAO-1", novo.sha)
    checa(proc.pendentes(pasta) == ()
          and proc.vigente(pasta, "exemplo-a", "ACAO-1").sha == trocado.sha,
          "não liberar mexeu no que estava valendo")
    proc.retirar(pasta, "exemplo-a", "ACAO-1")
    checa(proc.vigente(pasta, "exemplo-a", "ACAO-1") is None, "retirado e ainda vale")


@teste
def o_escritorio_nao_enche_a_fila_do_gestor():
    pasta = tesc.pasta_nova()
    for i in range(proc.ENVIOS_POR_DIA):
        proc.enviar(pasta, escritorio="exemplo-a", acao="ACAO-1", corpo=modelo(str(i)))
    checa(_recusa(lambda: proc.enviar(pasta, escritorio="exemplo-a", acao="ACAO-1",
                                      corpo=modelo("mais um"))),
          "o escritório enviou modelos sem limite no dia")
    # E o disco não guarda os que foram substituídos sem nunca valer.
    guardados = list((pasta / proc.PASTA).glob("*.pdf"))
    checa(len(guardados) == 1, f"ficaram {len(guardados)} arquivos de modelo no disco")


@teste
def arquivo_estragado_no_disco_nao_e_servido():
    pasta = tesc.pasta_nova()
    m = proc.enviar(pasta, escritorio="exemplo-a", acao="ACAO-1", corpo=modelo())
    proc.liberar(pasta, "exemplo-a", "ACAO-1", m.sha)
    (pasta / proc.PASTA / f"{m.sha}.pdf").write_bytes(modelo("adulterado"))
    try:
        proc.ler(pasta, proc.vigente(pasta, "exemplo-a", "ACAO-1"))
        checa(False, "SERVIU UM ARQUIVO QUE NÃO É O QUE FOI LIBERADO")
    except proc.Recusada:
        pass


# ------------------------------------------------------- pelas portas

def _cenario(entidade: str):
    cliente, ent, raiz = te._servidor(entidade)
    te._cadastrar_escritorios(ent, raiz)
    te._cadastrar_com_titulo(cliente, te.A, entidade)
    return cliente, ent, raiz


def _enviar(cliente, entidade, cab, corpo: bytes, acao="GIFA-2006"):
    return cliente.post(f"/api/entidade/{entidade}/escritorio/procuracao",
                        headers=cab, data={"acao": acao},
                        files={"arquivo": ("procuracao.pdf", corpo, "application/pdf")})


@teste
def a_ponte_inteira_pelas_portas_de_quem_usa():
    from servidor import remetente

    entidade = "demo-proc-1"
    cliente, ent, raiz = _cenario(entidade)
    adv_a = lambda: te._de(cliente, te.ADV_A, entidade)  # noqa: E731
    adv_b = lambda: te._de(cliente, te.ADV_B, entidade)  # noqa: E731
    g = lambda: te._gestor(cliente, entidade)  # noqa: E731
    fil = lambda: te._de(cliente, te.A, entidade)  # noqa: E731
    do_esc = f"/api/entidade/{entidade}/escritorio/procuracao"
    do_sind = f"/api/entidade/{entidade}/procuracoes"

    # SÓ O ESCRITÓRIO ENVIA.
    checa(_enviar(cliente, entidade, {}, modelo()).status_code == 401
          and _enviar(cliente, entidade, fil(), modelo()).status_code == 403
          and _enviar(cliente, entidade, g(), modelo()).status_code == 403,
          "quem não é do escritório enviou modelo de procuração")
    checa(_enviar(cliente, entidade, adv_b(), modelo()).status_code == 422,
          "um escritório enviou modelo para a ação de outro")
    checa(_enviar(cliente, entidade, adv_a(), b"isto nao e pdf").status_code == 422,
          "aceitou o que não é PDF")

    idos = []
    original = remetente.ParaArquivo.enviar_mensagem
    remetente.ParaArquivo.enviar_mensagem = (
        lambda self, destino, assunto, corpo: idos.append((destino, assunto + " " + corpo)))
    try:
        r = _enviar(cliente, entidade, adv_a(), modelo())
        checa(r.status_code == 200 and r.json()["situacao"] == "proposta",
              f"enviar: {r.status_code} {r.text[:200]}")
        sha = r.json()["sha"]
        checa(any(d == "gestor@exemplo.org" for d, _ in idos),
              f"o gestor não foi avisado: {[d for d, _ in idos]}")
        # O ENCAMINHAMENTO: A vai para o escritório A.
        r = cliente.post(f"/api/entidade/{entidade}/encaminhamentos", headers=g(),
                         json={"acao": "GIFA-2006", "escritorio": "exemplo-a"})
        checa(r.status_code == 200, f"encaminhar: {r.status_code} {r.text[:200]}")

        # ANTES DE LIBERAR: o filiado não vê nem baixa.
        caso = cliente.get("/api/minhas-acoes", headers=fil()).json()["encaminhamentos"][0]
        checa(caso.get("procuracao") is False,
              f"O FILIADO VIU MODELO QUE O SINDICATO NÃO LIBEROU: {caso}")
        checa(cliente.post("/api/minha-procuracao", headers=fil(),
                           json={"acao": "GIFA-2006"}).status_code == 404,
              "O FILIADO BAIXOU MODELO NÃO LIBERADO")

        # CADA ESCRITÓRIO VÊ O SEU; o gestor vê os que esperam.
        dele = cliente.get(do_esc, headers=adv_a()).json()
        linha = {m["acao"]: m for m in dele["modelos"]}["GIFA-2006"]
        checa(linha["proposta"]["sha"] == sha and linha["vigente"] is None, f"{dele}")
        checa(all(m["proposta"] is None for m in cliente.get(do_esc, headers=adv_b()).json()["modelos"]),
              "um escritório viu o modelo do outro")
        checa(cliente.post(do_esc + "/ver", headers=adv_b(),
                           json={"acao": "GIFA-2006", "sha": sha}).status_code == 404,
              "UM ESCRITÓRIO ABRIU O MODELO DO OUTRO")
        fila = cliente.get(do_sind, headers=g()).json()["modelos"]
        checa(len(fila) == 1 and fila[0]["escritorio"] == "exemplo-a"
              and fila[0]["proposta"]["sha"] == sha, f"a fila do gestor: {fila}")
        checa(cliente.get(do_sind, headers=adv_a()).status_code == 403
              and cliente.get(do_sind, headers=fil()).status_code == 403,
              "quem não é gestor viu a fila de modelos")
        ver = cliente.post(do_sind + "/ver", headers=g(),
                           json={"escritorio": "exemplo-a", "acao": "GIFA-2006", "sha": sha})
        checa(ver.status_code == 200 and ver.content == modelo()
              and ver.headers["content-type"] == "application/pdf"
              and ver.headers.get("x-content-type-options") == "nosniff",
              f"o gestor não abriu o modelo: {ver.status_code}")

        # SÓ O GESTOR LIBERA, e libera o arquivo que viu.
        liberar = {"ato": "liberar", "escritorio": "exemplo-a", "acao": "GIFA-2006", "sha": sha}
        checa(cliente.post(do_sind, headers=adv_a(), json=liberar).status_code == 403,
              "O ESCRITÓRIO LIBEROU O PRÓPRIO MODELO")
        trocado = _enviar(cliente, entidade, adv_a(), modelo("trocado")).json()["sha"]
        checa(cliente.post(do_sind, headers=g(), json=liberar).status_code == 422,
              "LIBEROU UM MODELO TROCADO DEPOIS DE VISTO")
        idos.clear()
        r = cliente.post(do_sind, headers=g(), json={**liberar, "sha": trocado})
        checa(r.status_code == 200 and r.json()["situacao"] == "liberada",
              f"liberar: {r.status_code} {r.text[:200]}")
        checa(any(d == "a@exemplo-a.invalid" for d, _ in idos),
              f"o escritório não soube da liberação: {[d for d, _ in idos]}")
    finally:
        remetente.ParaArquivo.enviar_mensagem = original

    # LIBERADO: o filiado encaminhado vê e baixa. Sem CPF no pedido.
    caso = cliente.get("/api/minhas-acoes", headers=fil()).json()["encaminhamentos"][0]
    checa(caso.get("procuracao") is True, f"o filiado não vê que há modelo: {caso}")
    r = cliente.post("/api/minha-procuracao", headers=fil(), json={"acao": "GIFA-2006"})
    checa(r.status_code == 200 and r.content == modelo("trocado")
          and "attachment" in r.headers.get("content-disposition", "")
          and r.headers.get("cache-control") == "no-store",
          f"o filiado não baixou o modelo: {r.status_code} {dict(r.headers)}")
    # QUEM NÃO FOI ENCAMINHADO NÃO BAIXA — nem gestor, nem outro escritório.
    for cab, quem in ((g(), "o gestor"), (adv_b(), "outro escritório")):
        checa(cliente.post("/api/minha-procuracao", headers=cab,
                           json={"acao": "GIFA-2006"}).status_code in (401, 403, 404),
              f"{quem} baixou a procuração como se fosse filiado encaminhado")
    checa(cliente.post("/api/minha-procuracao", json={"acao": "GIFA-2006"}).status_code == 401,
          "baixou sem sessão")
    checa(cliente.post("/api/minha-procuracao", headers=fil(),
                       json={"acao": "OUTRA-ACAO"}).status_code == 404,
          "baixou modelo de ação em que não tem caso")

    # RETIRADO PELO GESTOR: some para o filiado.
    r = cliente.post(do_sind, headers=g(), json={"ato": "retirar", "escritorio": "exemplo-a",
                                                 "acao": "GIFA-2006"})
    checa(r.status_code == 200, f"retirar: {r.status_code} {r.text[:120]}")
    checa(cliente.post("/api/minha-procuracao", headers=fil(),
                       json={"acao": "GIFA-2006"}).status_code == 404,
          "o modelo retirado continuou sendo servido")


@teste
def um_sindicato_nao_recebe_o_modelo_de_outro():
    cliente, ent, raiz = _cenario("demo-proc-2")
    cliente2, ent2, raiz2 = _cenario("demo-proc-3")
    sha = _enviar(cliente, "demo-proc-2", te._de(cliente, te.ADV_A, "demo-proc-2"),
                  modelo()).json()["sha"]
    cliente.post("/api/entidade/demo-proc-2/procuracoes",
                 headers=te._gestor(cliente, "demo-proc-2"),
                 json={"ato": "liberar", "escritorio": "exemplo-a", "acao": "GIFA-2006", "sha": sha})
    checa(proc.vigente(ent.pasta(raiz), "exemplo-a", "GIFA-2006") is not None
          and proc.vigente(ent2.pasta(raiz2), "exemplo-a", "GIFA-2006") is None,
          "O MODELO DE UM SINDICATO APARECEU NO OUTRO")
    r = cliente2.post("/api/entidade/demo-proc-3/procuracoes/ver",
                      headers=te._gestor(cliente2, "demo-proc-3"),
                      json={"escritorio": "exemplo-a", "acao": "GIFA-2006", "sha": sha})
    checa(r.status_code == 404, f"o gestor de outro sindicato abriu o modelo: {r.status_code}")


@teste
def pdf_com_conteudo_ativo_e_recusado():
    """É um arquivo de terceiro que o filiado vai abrir no aparelho dele."""
    import io

    from pypdf import PdfWriter

    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    w.add_js("app.alert('oi');")
    b = io.BytesIO()
    w.write(b)
    cliente, ent, raiz = _cenario("demo-proc-4")
    r = _enviar(cliente, "demo-proc-4", te._de(cliente, te.ADV_A, "demo-proc-4"), b.getvalue())
    checa(r.status_code == 422 and "script" in r.text.lower(),
          f"ACEITOU PDF COM SCRIPT: {r.status_code} {r.text[:160]}")
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    w.add_attachment("extra.txt", b"arquivo embutido")
    b = io.BytesIO()
    w.write(b)
    r = _enviar(cliente, "demo-proc-4", te._de(cliente, te.ADV_A, "demo-proc-4"), b.getvalue())
    checa(r.status_code == 422, f"aceitou PDF com arquivo embutido: {r.status_code}")


@teste
def o_detector_olha_campos_de_formulario_links_e_o_arquivo_inteiro():
    """REVISÃO DE 02/12/2026. Três jeitos de passar pelo detector: script na
    ação de um CAMPO de formulário (só o desenho do campo era olhado), link
    para fora, e conteúdo depois da página 600 (só as primeiras eram lidas)."""
    import io

    from pypdf import PdfWriter
    from pypdf.generic import (ArrayObject, DictionaryObject, NameObject,
                               NumberObject, TextStringObject)

    from servidor import pdf_isolado

    def pdf(mexer, paginas=1):
        w = PdfWriter()
        for _ in range(paginas):
            w.add_blank_page(width=200, height=200)
        mexer(w)
        b = io.BytesIO()
        w.write(b)
        return b.getvalue()

    def js():
        return DictionaryObject({NameObject("/S"): NameObject("/JavaScript"),
                                 NameObject("/JS"): TextStringObject("app.alert(1)")})

    def campo_com_script(w):
        campo = DictionaryObject({
            NameObject("/FT"): NameObject("/Tx"), NameObject("/T"): TextStringObject("nome"),
            NameObject("/AA"): DictionaryObject({NameObject("/K"): js()})})
        w._root_object[NameObject("/AcroForm")] = DictionaryObject({
            NameObject("/Fields"): ArrayObject([w._add_object(campo)])})

    def link_para_fora(w, pagina=0):
        anot = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Link"),
            NameObject("/Rect"): ArrayObject([NumberObject(0), NumberObject(0), NumberObject(50), NumberObject(50)]),
            NameObject("/A"): DictionaryObject({NameObject("/S"): NameObject("/URI"),
                                                NameObject("/URI"): TextStringObject("https://exemplo.invalid/")})})
        w.pages[pagina][NameObject("/Annots")] = ArrayObject([w._add_object(anot)])

    checa(pdf_isolado.abrir(pdf(campo_com_script)).ativo != "",
          "PASSOU script na ação de um campo de formulário")
    checa(pdf_isolado.abrir(pdf(link_para_fora)).ativo != "", "PASSOU link para fora")
    checa(pdf_isolado.abrir(pdf(lambda w: None)).ativo == "", "PDF limpo foi acusado")
    # MODELO DE PROCURAÇÃO NÃO TEM DEZENAS DE PÁGINAS: o que não dá para
    # olhar inteiro não é aceito.
    cliente, ent, raiz = _cenario("demo-proc-5")
    r = _enviar(cliente, "demo-proc-5", te._de(cliente, te.ADV_A, "demo-proc-5"),
                pdf(lambda w: None, paginas=proc.PAGINAS_NO_MAXIMO + 1))
    checa(r.status_code == 422 and "página" in r.text, f"aceitou modelo comprido: {r.status_code} {r.text[:120]}")


def main() -> int:
    print("=" * 70)
    print("PROCURAÇÃO — o modelo do escritório, liberado pelo sindicato")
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
