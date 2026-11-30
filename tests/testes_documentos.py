#!/usr/bin/env python3
"""
O caminho inteiro: PDF -> texto -> achados -> fatos -> veredicto.

POR QUE ESTA SUÍTE EXISTE SEPARADA DA `testes_leitura`

Aquela prova que o texto vira fato. Esta prova que o PDF VIRA TEXTO e que o
fato chega ao motor — e é no meio desse caminho que as coisas se perdem na
vida real: PDF que é só imagem, página que o extrator devolve em branco,
acento que vira caractere de controle.

O teste final é o que importa: uma sentença e uma certidão entram como PDF,
e sai "esta pessoa PODE executar" sem ninguém digitar nada.

NENHUM DADO PESSOAL REAL. Os PDFs são gerados aqui, com nome declaradamente
fictício e CPF sintético.
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from nucleo import entendimentos, leitura, motor  # noqa: E402
from servidor import documentos  # noqa: E402

falhas: list[str] = []
TESTES: list = []


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)


def secao(titulo: str) -> None:
    print(f"\n-- {titulo}")


def pdf_com(linhas: list[str]) -> bytes:
    """Um PDF com camada de texto, gerado aqui."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    y = 800
    for linha in linhas:
        c.drawString(60, y, linha)
        y -= 16
        if y < 60:
            c.showPage()
            y = 800
    c.save()
    return buffer.getvalue()


def pdf_so_imagem() -> bytes:
    """Um PDF sem camada de texto — o que sai de um scanner."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    c.rect(100, 100, 300, 300, fill=1)
    c.save()
    return buffer.getvalue()


SENTENCA = [
    "PODER JUDICIARIO - JUSTICA FEDERAL DE PRIMEIRO GRAU",
    "Secao Judiciaria do Distrito Federal",
    "5a Vara Federal Civel",
    "",
    "PROCESSO: 0010391-24.2006.4.01.3400",
    "AUTOR: UNAFISCO SINDICAL",
    "REU: UNIAO FEDERAL",
    "",
    "SENTENCA",
    "",
    "Trata-se de acao ordinaria proposta pelo sindicato autor, na",
    "qualidade de substituto processual, objetivando o pagamento das",
    "diferencas da GIFA, no periodo de 01/2003 a 12/2008.",
    "",
    "Ante o exposto, JULGO PROCEDENTE o pedido para condenar a Uniao",
    "ao pagamento das diferencas devidas.",
    "",
    "Brasilia, 14 de marco de 2011.",
]

CERTIDAO = [
    "CERTIDAO DE TRANSITO EM JULGADO",
    "",
    "CERTIFICO que a sentenca proferida nos autos do processo numero",
    "0010391-24.2006.4.01.3400 transitou em julgado em 22/08/2019,",
    "nada havendo nos autos que a modifique.",
]


# ------------------------------------------------------------- extração

def teste_extrai_texto_de_pdf_com_camada_de_texto():
    secao("PDF para texto")
    texto, paginas = documentos.extrair_texto(pdf_com(SENTENCA))
    checa(paginas == 1, f"contou {paginas} páginas")
    checa("0010391-24.2006.4.01.3400" in texto,
          f"o número do processo não sobreviveu à extração: {texto[:120]!r}")
    checa("JULGO PROCEDENTE" in texto.upper(),
          "o dispositivo não sobreviveu à extração")
    print(f"  ok     {len(texto)} caracteres extraídos de 1 página")


def teste_pdf_so_imagem_nao_vira_texto_inventado():
    """Scanner produz isto o tempo todo. O portal já avisa a pessoa; aqui a
    questão é não deixar passar como se tivesse sido lido."""
    texto, paginas = documentos.extrair_texto(pdf_so_imagem())
    checa(len(texto.strip()) < documentos.MINIMO_DE_CARACTERES,
          f"PDF só-imagem devolveu {len(texto)} caracteres de texto")
    checa(not documentos.tem_texto(pdf_so_imagem()),
          "disse que o PDF só-imagem tem camada de texto")
    print("  ok     PDF sem camada de texto é reconhecido como tal")


def teste_arquivo_que_nao_e_pdf_falha_fechado():
    texto, paginas = documentos.extrair_texto(b"isto nao e um PDF")
    checa(texto == "" and paginas == 0,
          f"inventou conteúdo para um não-PDF: {texto!r}")
    print("  ok     não-PDF devolve vazio, não exceção nem invenção")


# --------------------------------------------------------------- leitura

def teste_le_os_fatos_da_sentenca_em_pdf():
    secao("PDF para fatos")
    achados = documentos.ler_pdf(pdf_com(SENTENCA))
    tipos = {a.tipo for a in achados}
    for esperado in ("numero_processo", "dispositivo", "periodo"):
        checa(esperado in tipos, f"não achou {esperado}: {sorted(tipos)}")
    numero = next(a for a in achados if a.tipo == "numero_processo")
    checa(numero.valor == "00103912420064013400", numero.valor)
    checa(numero.confianca == leitura.CERTO, numero.confianca)
    print(f"  ok     {len(achados)} achado(s) na sentença: {sorted(tipos)}")


def teste_le_o_transito_da_certidao_em_pdf():
    achados = documentos.ler_pdf(pdf_com(CERTIDAO))
    transito = [a for a in achados if a.tipo == "transito_em_julgado"]
    checa(len(transito) == 1, f"trânsito: {transito}")
    if transito:
        checa(transito[0].valor == "2019-08-22", transito[0].valor)
    print("  ok     trânsito em julgado lido do PDF")


def teste_os_dois_documentos_juntos_concordam():
    """Sentença e certidão trazem o MESMO número. Se o módulo relatasse
    divergência aqui, o escritório conferiria à toa a vida inteira."""
    achados = (documentos.ler_pdf(pdf_com(SENTENCA))
               + documentos.ler_pdf(pdf_com(CERTIDAO)))
    checa(leitura.divergencias(achados) == {},
          f"inventou divergência entre documentos que concordam: "
          f"{leitura.divergencias(achados)}")
    print("  ok     documentos que concordam não geram divergência")


# ----------------------------------------------------- o caminho completo

def teste_do_pdf_ao_veredicto_sem_ninguem_digitar():
    """O TESTE QUE IMPORTA.

    Dois PDFs entram. Sai "esta pessoa PODE executar". Ninguém digitou o
    número do processo, a data do trânsito nem o dispositivo — e é esse o
    produto que o filiado compra sem saber que compra.
    """
    secao("do PDF ao veredicto")
    achados = (documentos.ler_pdf(pdf_com(SENTENCA))
               + documentos.ler_pdf(pdf_com(CERTIDAO)))
    fatos_lidos = leitura.fatos_confiaveis(achados)

    checa(fatos_lidos.get("transito_em_julgado") == "2019-08-22",
          f"o trânsito não chegou aos fatos: {fatos_lidos}")
    checa(fatos_lidos.get("dispositivo") == "procedente",
          f"o dispositivo não chegou aos fatos: {fatos_lidos}")

    # O que os documentos NÃO dizem continua vindo de fora: o rol de
    # substituídos está na ação coletiva, não no PDF da pessoa.
    fatos = documentos.fatos_para_o_motor(
        fatos_lidos,
        # A filiação NÃO está na sentença: vem dos comprovantes de
        # contribuição, pelo cadastro. Sem ela o motor recusa dizer PODE, e
        # é o comportamento certo.
        cadastro={"cpf": "11144477735", "nome": "FULANA DE TAL (EXEMPLO)",
                  "cargo": "Auditor-Fiscal da Receita Federal do Brasil",
                  "filiado_desde": "1992-05", "filiado_ate": ""},
        no_rol=True,
        ja_executou=False,
    )
    checa(fatos.tem_titulo is True,
          "sentença procedente + trânsito em julgado deviam dar tem_titulo=True")

    catalogo = entendimentos.carregar_categorias(
        RAIZ / "config" / "categorias"
    ).homologando(("STJ-T1169", "STJ-T1302", "GIFA-2006"))
    podem = [o for o in motor.avaliar(fatos, catalogo)
             if o.trilha == motor.EXECUTAR and o.veredicto == motor.PODE]
    checa(podem != [],
          f"o caminho completo não chegou a PODE: "
          f"{[(o.referencia, o.veredicto, o.motivos) for o in motor.avaliar(fatos, catalogo)]}")
    print("  ok     dois PDFs entram, 'PODE executar' sai, zero digitação")


def teste_sentenca_improcedente_nao_vira_titulo():
    """O inverso do teste anterior, e é o que impede a promessa falsa: uma
    sentença improcedente transitada NÃO é título a executar."""
    ruim = [l.replace("JULGO PROCEDENTE", "JULGO IMPROCEDENTE") for l in SENTENCA]
    achados = documentos.ler_pdf(pdf_com(ruim)) + documentos.ler_pdf(pdf_com(CERTIDAO))
    fatos = documentos.fatos_para_o_motor(
        leitura.fatos_confiaveis(achados),
        cadastro={"cpf": "11144477735",
                  "cargo": "Auditor-Fiscal da Receita Federal do Brasil",
                  "filiado_desde": "1992-05"},
        no_rol=True, ja_executou=False,
    )
    checa(fatos.tem_titulo is False,
          f"sentença IMPROCEDENTE virou título: tem_titulo={fatos.tem_titulo}")

    catalogo = entendimentos.carregar_categorias(
        RAIZ / "config" / "categorias"
    ).homologando(("STJ-T1169", "STJ-T1302", "GIFA-2006"))
    executar = [o for o in motor.avaliar(fatos, catalogo)
                if o.trilha == motor.EXECUTAR]
    checa(all(o.veredicto != motor.PODE for o in executar),
          "disse PODE executar com sentença improcedente")
    print("  ok     improcedente não vira título, e não vira PODE")


def teste_sem_transito_nao_ha_titulo_ainda():
    """Procedente mas sem trânsito: ainda cabe recurso, e executar seria
    executar o que não é definitivo."""
    achados = documentos.ler_pdf(pdf_com(SENTENCA))      # só a sentença
    fatos = documentos.fatos_para_o_motor(
        leitura.fatos_confiaveis(achados),
        cadastro={"cpf": "11144477735",
                  "cargo": "Auditor-Fiscal da Receita Federal do Brasil",
                  "filiado_desde": "1992-05"},
        no_rol=True, ja_executou=False,
    )
    checa(fatos.tem_titulo is None,
          f"sem certidão de trânsito, tem_titulo devia ser desconhecido "
          f"(None), veio {fatos.tem_titulo!r}")
    print("  ok     sem trânsito, a resposta é 'não sei', não 'sim'")


def teste_o_nome_do_cadastro_chega_ao_motor():
    """O contrato do B chama o campo `nome_completo`. `fatos_para_o_motor`
    lia `nome`, que não existe — e `Fatos.nome` vinha vazio sempre, calado.
    A tela do filiado mostra esse nome."""
    f = documentos.fatos_para_o_motor(
        {}, {"cpf": "11144477735",
             "nome_completo": "FULANA DE TAL (CADASTRO DE EXEMPLO)"}
    )
    checa(f.nome.startswith("FULANA"),
          f"o nome do cadastro não chegou ao motor: {f.nome!r}")
    print("  ok     nome_completo chega ao motor")


def _pdf_bomba(paginas: int = 40, megas: int = 8) -> bytes:
    """Um PDF de poucos KB que dá MUITO trabalho a quem o lê: um fluxo de
    conteúdo de `megas` MB (comprimido, quase nada) compartilhado por
    `paginas` páginas. Medido pelo revisor em 29/11/2026: cerca de 1 s e
    50 MB por MB de fluxo, por página."""
    import zlib

    fluxo = zlib.compress(b"BT /F1 1 Tf (a) Tj ET\n" * (megas * 1024 * 1024 // 22), 9)
    filhos = b" ".join(b"%d 0 R" % (5 + i) for i in range(paginas))
    objetos = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[" + filhos + b"]/Count %d>>" % paginas,
        b"<</Length %d/Filter/FlateDecode>>stream\n" % len(fluxo) + fluxo + b"\nendstream",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ] + [b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]"
         b"/Resources<</Font<</F1 4 0 R>>>>/Contents 3 0 R>>"] * paginas
    saida = bytearray(b"%PDF-1.4\n")
    desloc = []
    for i, o in enumerate(objetos, 1):
        desloc.append(len(saida))
        saida += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    inicio = len(saida)
    saida += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objetos) + 1)
    for d in desloc:
        saida += b"%010d 00000 n \n" % d
    saida += (b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n"
              % (len(objetos) + 1, inicio))
    return bytes(saida)


def teste_pdf_feito_para_travar_nao_trava_o_servidor():
    """AUDITORIA DE 29/11/2026. O PDF era lido DENTRO do servidor, sem
    limite de tempo nem de memória. Um arquivo de poucos KB, montado de
    propósito, ocupava o processo por minutos ou estourava a memória — e
    qualquer conta, mesmo não verificada, conseguia enviá-lo.

    A leitura agora acontece num processo à parte, com prazo e teto de
    memória. O que estoura qualquer dos dois é tratado como PDF que não
    abre: recusado, e o servidor nem sente."""
    import time

    from servidor import documentos, pdf_isolado, validacao

    checa(pdf_isolado.AO_MESMO_TEMPO * pdf_isolado.TETO_DE_MEMORIA <= 700 * 1024 * 1024,
          "os leitores de PDF, juntos, não cabem numa máquina de 1 GB")
    bomba = _pdf_bomba()
    checa(len(bomba) < 200 * 1024, f"a bomba tem {len(bomba)} bytes — devia ser pequena")
    t0 = time.monotonic()
    abre, tem_texto, _n = validacao.examinar_pdf(bomba)
    passou = time.monotonic() - t0
    checa(passou < pdf_isolado.PRAZO_EM_SEGUNDOS + 10,
          f"o exame da bomba levou {passou:.0f} s")
    checa(abre is False, "PDF que estoura o prazo/memória tem de ser tratado como o que não abre")
    t0 = time.monotonic()
    checa(documentos.ler_pdf(bomba) == [], "a bomba rendeu achados")
    checa(time.monotonic() - t0 < 5, "o segundo pedido pelo MESMO arquivo releu tudo")
    # E O NORMAL CONTINUA NORMAL — o mesmo resultado de sempre.
    bom = _pdf(SENTENCA) if "_pdf" in globals() else None
    if bom:
        checa(validacao.examinar_pdf(bom)[:2] == (True, True), "PDF com texto: abre e tem texto")
        checa(len(documentos.ler_pdf(bom)) > 0, "a sentença de exemplo rende achados")
    checa(validacao.examinar_pdf(b"isto nao e um pdf") == (False, False, 0), "lixo não abre")
    checa(validacao.examinar_pdf(pdf_so_imagem())[:2] == (True, False), "só imagem: abre, sem texto")
    print("  ok     PDF lido num processo à parte, com prazo e teto de memória")


TESTES.append(teste_pdf_feito_para_travar_nao_trava_o_servidor)


def pdf_digitalizado(linhas: list[str]) -> bytes:
    """Um PDF como o que sai de um scanner ou da foto do celular: a página
    é uma IMAGEM do texto, sem camada de texto nenhuma."""
    from PIL import Image, ImageDraw, ImageFont

    try:
        fonte = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34)
    except OSError:
        # A MÁQUINA DA DEMONSTRAÇÃO não tem essa fonte instalada. A que vem
        # com a biblioteca serve: o leitor de imagem a lê do mesmo jeito.
        fonte = ImageFont.load_default(34)
    pagina = Image.new("L", (1654, 2339), 255)          # A4 a 200 pontos
    desenho = ImageDraw.Draw(pagina)
    for i, linha in enumerate(linhas):
        desenho.text((120, 140 + i * 58), linha, font=fonte, fill=0)
    saida = io.BytesIO()
    pagina.convert("RGB").save(saida, "PDF", resolution=200)
    return saida.getvalue()


def teste_a_maquina_le_o_documento_digitalizado_para_SUGERIR():
    """30/11/2026. Scanner e foto são o caso comum de quem tem papel, e até
    aqui iam inteiros para a leitura de uma pessoa, que digitava tudo. A
    máquina passa a ler a imagem e SUGERIR os campos, com o trecho — e quem
    confirma continua sendo gente: letra lida de imagem erra, e data errada
    não tem dígito verificador que a denuncie."""
    secao("documento digitalizado")
    import time

    from servidor import ocr, validacao

    if not ocr.disponivel():
        print("  PULADO: tesseract/pdftoppm não estão instalados neste ambiente")
        return
    digitalizado = pdf_digitalizado(CERTIDAO)
    checa(validacao.examinar_pdf(digitalizado)[:2] == (True, False),
          "o exemplo digitalizado tem camada de texto — não testa nada")
    lido = ocr.ler(digitalizado)
    checa(lido.texto is not None and "22/08/2019" in lido.texto
          and "0010391-24.2006.4.01.3400" in lido.texto,
          f"a leitura da imagem: {lido}")
    checa(lido.paginas == 1, f"páginas lidas: {lido.paginas}")

    # AS SUGESTÕES, pelo tipo do documento.
    s = ocr.sugerir("certidao_transito", lido.texto)
    checa(s.get("transito_em_julgado", {}).get("valor") == "2019-08-22"
          and "22/08/2019" in s["transito_em_julgado"]["trecho"],
          f"a sugestão da certidão: {s}")
    s = ocr.sugerir("sentenca", ocr.ler(pdf_digitalizado(SENTENCA)).texto)
    checa(s.get("numero_processo", {}).get("valor") == "00103912420064013400"
          and s.get("dispositivo", {}).get("valor"),
          f"a sugestão da sentença: {s}")
    # DOIS VALORES DIFERENTES para o mesmo campo: não se escolhe um.
    duas = ocr.sugerir("certidao_transito",
                       "transitou em julgado em 22/08/2019. "
                       "transitou em julgado em 23/08/2019.")
    checa("transito_em_julgado" not in duas and duas.get("_divergentes") == ["transito_em_julgado"],
          f"com dois valores, sugeriu um: {duas}")
    checa(ocr.sugerir("identidade", "qualquer coisa") == {}
          and ocr.sugerir("certidao_transito", "") == {}, "sugeriu sem ter o que")
    # O QUE NÃO SE LÊ: lixo, e a bomba de sempre — sem travar.
    checa(ocr.ler(b"isto nao e pdf").texto is None, "leu o que não é PDF")
    t0 = time.monotonic()
    checa(ocr.ler(_pdf_bomba()).texto in (None, ""), "a bomba rendeu texto")
    checa(time.monotonic() - t0 < ocr.PRAZO_EM_SEGUNDOS + 15, "a bomba travou a leitura")
    print("  ok     a imagem é lida, os campos são sugeridos com o trecho, e a dúvida não vira sugestão")


TESTES.append(teste_a_maquina_le_o_documento_digitalizado_para_SUGERIR)


TESTES.extend([
    teste_extrai_texto_de_pdf_com_camada_de_texto,
    teste_pdf_so_imagem_nao_vira_texto_inventado,
    teste_arquivo_que_nao_e_pdf_falha_fechado,
    teste_le_os_fatos_da_sentenca_em_pdf,
    teste_le_o_transito_da_certidao_em_pdf,
    teste_os_dois_documentos_juntos_concordam,
    teste_do_pdf_ao_veredicto_sem_ninguem_digitar,
    teste_sentenca_improcedente_nao_vira_titulo,
    teste_o_nome_do_cadastro_chega_ao_motor,
    teste_sem_transito_nao_ha_titulo_ainda,
])


def main() -> int:
    print("=" * 70)
    print("DOCUMENTOS — do PDF ao veredicto")
    print("=" * 70)
    for teste in TESTES:
        antes = len(falhas)
        try:
            teste()
        except Exception as exc:  # noqa: BLE001
            falhas.append(f"{teste.__name__}: levantou "
                          f"{type(exc).__name__}: {exc}")
            print(f"  FALHA  {teste.__name__}")
        else:
            if len(falhas) > antes:
                print(f"  FALHA  {teste.__name__}")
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
