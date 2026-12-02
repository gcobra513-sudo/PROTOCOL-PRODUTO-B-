#!/usr/bin/env python3
"""
O servidor do portal, exercitado por HTTP de ponta a ponta.

POR QUE ESTA SUÍTE BATE NO HTTP E NÃO NAS FUNÇÕES

Porque o que protege o cadastro não é nenhuma função isolada: é a ordem em que
elas são chamadas. O portão confere o código, a sessão guarda de quem é, a
validação recusa a linha, o depósito grava. Testar cada peça deixa passar
exatamente o furo que importa — alguém que chama o depósito sem passar pelo
portão, ou que manda um CPF no formulário diferente do que abriu a sessão.

E o último teste fecha o laço: pega a entrega que o servidor acabou de gravar
e manda `ferramentas/conferir_entrega.py` consumir, sem adaptação. Se o
servidor produz algo que o motor recusa, é aqui que aparece — não no
escritório, dias depois.
"""
from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

falhas: list[str] = []

#: As pastas criadas pelos cenários, para apagar no fim. Cada cenário criava
#: uma e ninguém apagava: 112 sobras em /tmp depois de alguns dias. Nenhuma
#: tem dado de gente — são CPFs sintéticos — mas suíte que acumula lixo acaba
#: sendo a suíte que enche o disco no dia errado.
_NASCIDOS: list[Path] = []


def _limpar() -> None:
    for pasta in _NASCIDOS:
        shutil.rmtree(pasta, ignore_errors=True)
    _NASCIDOS.clear()


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)
        print(f"  FALHA  {msg}")


def secao(titulo: str) -> None:
    print(f"\n-- {titulo}")


# --------------------------------------------------------------------- PDFs


def pdf_com_texto(linhas: list[str]) -> bytes:
    """PDF de uma página com texto extraível de verdade.

    Não serve `b"%PDF-1.4\\n% texto"`: o servidor confere a camada de texto
    com pypdf, e um comentário não é texto de página. Um dublê mais frouxo que
    o original produz verde que mente.
    """

    def esc(t: str) -> str:
        return t.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    conteudo = ["BT", "/F1 11 Tf", "14 TL", "40 760 Td"]
    for linha in linhas:
        conteudo += [f"({esc(linha)}) Tj", "T*"]
    conteudo.append("ET")
    fluxo = "\n".join(conteudo).encode("latin-1", "replace")

    objetos = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]"
        b"/Resources<</Font<</F1 5 0 R>>>>/Contents 4 0 R>>",
        b"<</Length %d>>\nstream\n" % len(fluxo) + fluxo + b"\nendstream",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    saida = io.BytesIO()
    saida.write(b"%PDF-1.4\n")
    deslocamentos = []
    for i, obj in enumerate(objetos, start=1):
        deslocamentos.append(saida.tell())
        saida.write(b"%d 0 obj\n" % i + obj + b"\nendobj\n")
    inicio = saida.tell()
    saida.write(b"xref\n0 %d\n" % (len(objetos) + 1))
    saida.write(b"0000000000 65535 f \n")
    for d in deslocamentos:
        saida.write(b"%010d 00000 n \n" % d)
    saida.write(
        b"trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n"
        % (len(objetos) + 1, inicio)
    )
    return saida.getvalue()


from servidor import rol
from nucleo import processo_cnj

CPF = "526.018.159-06"
CPF_DIGITOS = "52601815906"
OUTRO_CPF = "111.444.777-35"
#: Um terceiro, para os cenários com filiado + gestor + mais alguém. Dígito
#: válido e declaradamente fictício, como os outros.
TERCEIRO_CPF = "529.982.247-25"


def numero(sequencial: str, tribunal: str, origem: str, ano: str = "2019") -> str:
    """Um número CNJ com o dígito verificador CALCULADO.

    Escrever o número à mão já custou um teste vermelho nesta própria suíte: o
    `0001234-56...` que eu digitei tem dígito 70, e o validador — certo —
    reprovou. Vetor de teste escrito à mão testa a minha aritmética, não o
    código.
    """
    dv = processo_cnj.calcular_verificador(sequencial, ano, "4", tribunal, origem)
    return f"{sequencial}-{dv}.{ano}.4.{tribunal}.{origem}"


PROCESSO = numero("0001234", "01", "3400")
PROCESSO_OUTRO_TRIBUNAL = numero("0001234", "05", "8300")


def pacote(cpf: str = CPF, com_judicial: bool = False) -> list[tuple]:
    """Os arquivos do envio, no formato multipart.

    OBRIGATÓRIO É SÓ A CONTRIBUIÇÃO, e ela aceita vários: é o que prova o
    período de filiação. Sentença e certidão entram só se a pessoa tiver —
    quem não tem recebe resposta do mesmo jeito, a dela é sobre ajuizar.
    """
    base = [
        (
            "contribuicao-1.pdf",
            [
                "SINDICATO - COMPROVANTE DE CONTRIBUICAO",
                f"Filiada: FULANA DE TAL (CADASTRO DE EXEMPLO)  CPF {cpf}",
                "Competencia: 01/2003 a 12/2003",
                "Contribuicao mensal descontada em folha, sem interrupcao no",
                "periodo acima, conforme registros da secretaria.",
            ],
        ),
        (
            "contribuicao-2.pdf",
            [
                "SINDICATO - COMPROVANTE DE CONTRIBUICAO",
                f"Filiada: FULANA DE TAL (CADASTRO DE EXEMPLO)  CPF {cpf}",
                "Competencia: 01/2004 a 12/2004",
                "Contribuicao mensal descontada em folha, sem interrupcao no",
                "periodo acima, conforme registros da secretaria.",
            ],
        ),
    ]
    if com_judicial:
        base.append((
            "sentenca.pdf",
            [
                "PODER JUDICIARIO - JUSTICA FEDERAL",
                "PROCESSO: 0010391-24.2006.4.01.3400",
                f"AUTORA: FULANA DE TAL (CADASTRO DE EXEMPLO)  CPF {cpf}",
                "Ante o exposto, JULGO PROCEDENTE o pedido para condenar a",
                "Uniao ao pagamento das diferencas devidas.",
            ],
        ))
    return [
        ("arquivos", (nome, pdf_com_texto(linhas), "application/pdf"))
        for nome, linhas in base
    ]


def linha(cpf: str = CPF, **trocas) -> dict:
    """A conta do filiado, no contrato do Produto B.

    Sem procuração, sem endereço, sem matrícula: o B responde uma pergunta,
    não distribui processo. O que ele precisa é cargo (define a categoria) e
    filiação (define o período) — e é o cruzamento dos dois que diz de quais
    ações a pessoa faz parte.
    """
    base = {
        "cpf": cpf,
        "nome_completo": "FULANA DE TAL (CADASTRO DE EXEMPLO)",
        "email": "fulana@exemplo.org",
        "telefone": "(62) 99999-0000",
        "cargo": "Auditor-Fiscal da Receita Federal do Brasil",
        "situacao": "aposentado",
        "unidade": "Delegacia da Receita Federal em Goiania",
        "data_nascimento": "1958-06-27",
        "data_ingresso": "1992-04-01",
        "data_aposentadoria": "2018-06-30",
        "filiado_desde": "1992-05",
        # Vazio é resposta: ainda filiada.
        "filiado_ate": "",
        "tem_processo": "nao_sei",
        "numeros_de_processo": "",
        "ja_executou": "nao",
        "tem_acao_propria": "nao",
    }
    base.update(trocas)
    return base


# ------------------------------------------------------------------- cenário


class Cenario:
    """Um servidor em modo ensaio, com uma entidade e um rol."""

    def __init__(
        self,
        com_rol: bool = True,
        entidades_extra: tuple = (),
        limite_de_emissoes: int = 0,
        limite_por_origem: int = 0,
        proxies: tuple[str, ...] = (),
        cabecalho_do_cliente: str = "",
        origens: tuple[str, ...] = (),
        categorias: tuple[str, ...] = ("auditor-fiscal-receita-federal",),
        portal: str = "",
    ) -> None:
        from fastapi.testclient import TestClient

        from servidor import entidades as mod_entidades
        from servidor.app import criar_app
        from servidor.config import carregar

        self.raiz = Path(tempfile.mkdtemp(prefix="portal-teste-"))
        _NASCIDOS.append(self.raiz)
        # Os testes que NÃO são sobre o limite por hora pedem vários códigos,
        # e esbarrar no limite deles faria o teste falhar por motivo errado —
        # que é o que acabou de acontecer. Quem testa o limite pede o limite.
        ambiente = {
            "PROTOCOL_MODO_ENSAIO": "1",
            "PROTOCOL_RAIZ": str(self.raiz),
            "PROTOCOL_EMISSOES_POR_CPF_HORA": str(limite_de_emissoes or 50),
            "PROTOCOL_EMISSOES_POR_ORIGEM_HORA": str(
                limite_por_origem or limite_de_emissoes or 500
            ),
        }
        if portal:
            ambiente["PROTOCOL_PORTAL"] = portal
        if proxies:
            ambiente["PROTOCOL_PROXIES_CONFIAVEIS"] = ",".join(proxies)
        if cabecalho_do_cliente:
            ambiente["PROTOCOL_CABECALHO_DO_CLIENTE"] = cabecalho_do_cliente
        if origens:
            ambiente["PROTOCOL_ORIGENS"] = ",".join(origens)
        self.cfg = carregar(ambiente)
        cadastro = mod_entidades.Cadastro(self.raiz)
        self.ent = cadastro.criar("demo-teste", "Sindicato de Teste",
                                  categorias=categorias)
        for apelido, nome in entidades_extra:
            cadastro.criar(apelido, nome)
        if com_rol:
            self.escrever_rol("demo-teste", [(CPF, "fulano@exemplo.org")])
        self.cliente = TestClient(criar_app(self.cfg))

    def escrever_rol(self, apelido: str, pares: list[tuple[str, str]]) -> None:
        pasta = self.raiz / apelido
        pasta.mkdir(parents=True, exist_ok=True)
        with open(pasta / "filiados.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["cpf", "email", "nome"])
            for cpf, email in pares:
                w.writerow([cpf, email, "Fulano de Tal"])

    def escrever_gestores(self, apelido: str,
                          pares: list[tuple[str, str]]) -> None:
        pasta = self.raiz / apelido
        pasta.mkdir(parents=True, exist_ok=True)
        with open(pasta / "gestores.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["cpf", "email"])
            for cpf, email in pares:
                w.writerow([cpf, email])

    def cadastrar(self, cpf: str = CPF, **trocas):
        """Um cadastro completo, pelo caminho de produção."""
        return self.enviar(self.token(cpf), linha(cpf, **trocas), pacote(cpf))

    def token(self, cpf: str = CPF, apelido: str = "demo-teste") -> str:
        r = self.cliente.post(
            "/api/acesso/codigo", json={"entidade": apelido, "cpf": cpf}
        )
        codigo = r.json()["codigo_do_ensaio"]
        r = self.cliente.post(
            "/api/acesso/conferir",
            json={"entidade": apelido, "cpf": cpf, "codigo": codigo},
        )
        return r.json()["token"]

    def enviar(self, token: str, dados: dict, arquivos: list[tuple]):
        return self.cliente.post(
            "/api/cadastro",
            data={"token": token, "linha": json.dumps(dados)},
            files=arquivos,
        )


# -------------------------------------------------------------------- testes


def teste_saude_e_entidade():
    secao("saúde e entidade")
    c = Cenario()
    r = c.cliente.get("/saude")
    checa(r.status_code == 200 and r.json()["ok"], "saúde não responde")
    checa(
        r.json()["modo_ensaio"] is True,
        "a saúde devia dizer que está em modo ensaio",
    )
    r = c.cliente.get("/api/entidade/demo-teste")
    checa(r.json()["nome"] == "Sindicato de Teste", "nome da entidade errado")
    r = c.cliente.get("/api/entidade/nao-existe")
    checa(r.status_code == 404, "entidade inexistente devia dar 404")
    # Maiúscula no link é erro de digitação de gente, não ataque.
    r = c.cliente.get("/api/entidade/DEMO-Teste")
    checa(r.status_code == 200, "o apelido devia aceitar maiúscula do usuário")
    print("  ok     saúde, entidade e apelido com maiúscula")


def teste_rol_ausente_fecha_o_portao():
    secao("portão sem rol")
    c = Cenario(com_rol=False)
    r = c.cliente.post(
        "/api/acesso/codigo", json={"entidade": "demo-teste", "cpf": CPF}
    )
    checa(r.status_code == 202, "pedido de código devia ser aceito")
    checa(
        "codigo_do_ensaio" not in r.json(),
        "SEM ROL NÃO PODE SAIR CÓDIGO: o portão estaria aberto para qualquer "
        "CPF válido",
    )
    print("  ok     sem rol, nenhum código é entregue")


def teste_cpf_fora_do_rol_nao_se_distingue():
    secao("não revelar filiação")
    c = Cenario()
    dentro = c.cliente.post(
        "/api/acesso/codigo", json={"entidade": "demo-teste", "cpf": CPF}
    )
    fora = c.cliente.post(
        "/api/acesso/codigo", json={"entidade": "demo-teste", "cpf": OUTRO_CPF}
    )
    checa(
        dentro.status_code == fora.status_code,
        "status diferente para quem está e quem não está no rol",
    )
    checa(
        dentro.json()["aviso"] == fora.json()["aviso"],
        "o aviso difere e vira consulta de filiação",
    )
    checa(
        "codigo_do_ensaio" not in fora.json(),
        "saiu código para CPF que não está no rol",
    )
    r = c.cliente.post(
        "/api/acesso/codigo", json={"entidade": "demo-teste", "cpf": "111"}
    )
    checa(r.status_code == 400, "CPF malformado devia ser recusado na hora")
    print("  ok     quem está e quem não está no rol recebem a mesma resposta")


def teste_codigo_errado_e_forca_bruta():
    secao("código")
    c = Cenario()
    c.cliente.post("/api/acesso/codigo", json={"entidade": "demo-teste", "cpf": CPF})
    for tentativa in range(4):
        r = c.cliente.post(
            "/api/acesso/conferir",
            json={"entidade": "demo-teste", "cpf": CPF, "codigo": "000000"},
        )
        checa(
            r.status_code == 401,
            f"tentativa {tentativa + 1} errada devia dar 401, deu {r.status_code}",
        )
    r = c.cliente.post(
        "/api/acesso/conferir",
        json={"entidade": "demo-teste", "cpf": CPF, "codigo": "000000"},
    )
    checa(r.status_code == 429, "a 5ª errada devia queimar o código (429)")
    print("  ok     código errado 5 vezes queima o código")


def teste_limite_de_emissoes():
    secao("limite de emissões")
    c = Cenario(limite_de_emissoes=3)
    vistos = []
    for _ in range(4):
        r = c.cliente.post(
            "/api/acesso/codigo", json={"entidade": "demo-teste", "cpf": CPF}
        )
        vistos.append(r.status_code)
    checa(
        vistos[:3] == [202, 202, 202] and vistos[3] == 429,
        f"esperava três emissões e um 429, veio {vistos}",
    )
    print("  ok     três códigos por hora, o quarto é recusado")


def teste_o_limite_por_origem_nao_e_escolhido_por_quem_pede():
    """A CHAVE DA CONTAGEM NÃO PODE SER UM CABEÇALHO DO PEDIDO.

    `/api/acesso/codigo` é a única rota aberta que emite credencial, e a
    única contagem global que ela tem é a de emissões por origem por hora.
    `acesso.py` declara o que essa contagem sustenta: "impede varrer CPFs
    para descobrir quem é filiado. Sem ela, a resposta 'não está no rol'
    entrega o rol inteiro a quem tiver paciência."

    `_origem` devolvia o primeiro valor de `X-Forwarded-For` sempre que o
    cabeçalho existia. Como é cabeçalho de pedido, quem pede escolhia a
    chave: trocando o valor, cada pedido caía num balde novo. Auditoria
    independente mediu — com o limite em 3, vinte pedidos com o cabeçalho
    variando deram vinte 202.

    E a hipótese do comentário era falsa nas duas implantações possíveis:
    sem proxy o cabeçalho vem do atacante; com proxy conforme, o proxy
    ACRESCENTA ao fim da lista, então o primeiro valor continua sendo o que
    o cliente escreveu.
    """
    secao("limite por origem")
    c = Cenario(limite_por_origem=3)
    vistos = []
    for i in range(8):
        r = c.cliente.post(
            "/api/acesso/codigo",
            json={"entidade": "demo-teste", "cpf": CPF},
            headers={"X-Forwarded-For": f"203.0.113.{i}"},
        )
        vistos.append(r.status_code)
    checa(vistos[:3] == [202, 202, 202] and set(vistos[3:]) == {429},
          f"girar X-Forwarded-For furou o limite por origem: {vistos}")
    print("  ok     o cabeçalho não escolhe o balde da contagem")


def teste_atras_de_proxy_declarado_o_cabecalho_volta_a_valer():
    """A CORREÇÃO NÃO PODE QUEBRAR QUEM ESTÁ ATRÁS DE PROXY.

    Ignorar o cabeçalho sempre faria a contagem por origem valer para o
    mundo inteiro junto — e aí o primeiro sindicato com atendimento
    presencial fecharia o portão para a fila toda. O cabeçalho volta a
    valer, mas só quando quem fala com o servidor é um proxy DECLARADO na
    configuração, e aí o valor que conta é o ÚLTIMO, que é o que aquele
    proxy acrescentou.
    """
    c = Cenario(limite_por_origem=3, proxies=("testclient",))
    # Dois clientes distintos atrás do mesmo proxy contam separado: cada um
    # gasta a sua cota e nenhum derruba o outro.
    for cliente_real in ("198.51.100.7", "198.51.100.8"):
        vistos = []
        for _ in range(4):
            r = c.cliente.post(
                "/api/acesso/codigo",
                json={"entidade": "demo-teste", "cpf": CPF},
                headers={"X-Forwarded-For": f"9.9.9.9, {cliente_real}"},
            )
            vistos.append(r.status_code)
        checa(vistos[:3] == [202, 202, 202] and vistos[3] == 429,
              f"atrás de proxy declarado a contagem não valeu para "
              f"{cliente_real}: {vistos}")
    # E O VALOR MENTIDO PELO CLIENTE NÃO CONTA: os dois laços acima mandaram
    # `9.9.9.9` como primeiro valor. Se fosse ele a chave, o segundo cliente
    # já teria chegado recusado no primeiro pedido.
    print("  ok     atrás de proxy declarado, vale o último valor")


def teste_na_hospedagem_que_poe_o_cliente_num_cabecalho_proprio():
    """NO FLY, O ÚLTIMO VALOR DE `X-Forwarded-For` É O ENDEREÇO DO PRÓPRIO
    FLY, e não o do cliente (documentação dele, lida em 29/11/2026). Com a
    regra do "último valor", o Brasil inteiro viraria UMA origem, e o portão
    fecharia para todos depois de vinte pedidos numa hora.

    Lá o proxy escreve o cliente em `Fly-Client-IP`, por cima do que vier.
    Quando a configuração declara esse cabeçalho, é ele que conta — e o
    `X-Forwarded-For`, que o cliente pode girar, não conta nada.
    """
    c = Cenario(limite_por_origem=3, cabecalho_do_cliente="Fly-Client-IP")
    for cliente_real in ("198.51.100.7", "198.51.100.8"):
        vistos = []
        for i in range(4):
            r = c.cliente.post(
                "/api/acesso/codigo",
                json={"entidade": "demo-teste", "cpf": CPF},
                headers={"Fly-Client-IP": cliente_real,
                         # o mesmo "último valor" para todos, como no Fly;
                         # e um primeiro valor que o cliente gira.
                         "X-Forwarded-For": f"203.0.113.{i}, 66.241.124.9"},
            )
            vistos.append(r.status_code)
        checa(vistos == [202, 202, 202, 429],
              f"com Fly-Client-IP declarado, {cliente_real} devia ter a sua "
              f"cota e só ela: {vistos}")
    # SEM O CABEÇALHO, cai no endereço do socket — nunca em "todo mundo passa".
    vistos = [c.cliente.post("/api/acesso/codigo",
                             json={"entidade": "demo-teste", "cpf": CPF}).status_code
              for _ in range(4)]
    checa(vistos == [202, 202, 202, 429], f"sem o cabeçalho: {vistos}")
    # E SEM DECLARAR, o cabeçalho não vale nada: quem pede não escolhe a chave.
    c2 = Cenario(limite_por_origem=3)
    vistos = [c2.cliente.post("/api/acesso/codigo",
                              json={"entidade": "demo-teste", "cpf": CPF},
                              headers={"Fly-Client-IP": f"198.51.100.{i}"}).status_code
              for i in range(4)]
    checa(vistos == [202, 202, 202, 429],
          f"Fly-Client-IP sem declaração furou o limite: {vistos}")
    # Nome de cabeçalho torto não sobe.
    from servidor import config
    try:
        config.carregar({"PROTOCOL_MODO_ENSAIO": "1", "PROTOCOL_RAIZ": "x",
                         "PROTOCOL_CABECALHO_DO_CLIENTE": "X Forwarded\nFor"})
        checa(False, "aceitou nome de cabeçalho inválido")
    except config.ConfiguracaoInvalida:
        pass
    print("  ok     cabeçalho próprio da hospedagem, só quando declarado")


def _errado(certo):
    return "000000" if certo != "000000" else "111111"


def _errar(portao, certo, origem, vezes):
    """Quantas erradas foram ACEITAS como tentativa antes de o portão parar
    de conferir para esta origem."""
    from servidor import acesso
    contadas = 0
    for _ in range(vezes):
        try:
            portao.conferir("demo-teste", CPF, _errado(certo), origem)
        except acesso.CodigoInvalido:
            contadas += 1
        except acesso.ExcessoDeTentativas:
            contadas += 1
            break
    return contadas


def teste_seis_digitos_nao_se_adivinham_trocando_de_codigo():
    """AUDITORIA DE 29/11/2026. Cinco erradas queimavam o código — e, com o
    código queimado, o teto de três pedidos por hora deixava pedir outro. O
    único freio que sobrava era por ORIGEM, que não segura quem troca de
    endereço a cada pedido. As erradas somam POR CPF, entre códigos e entre
    endereços — com um teto de todos, mais alto que o de cada um."""
    from servidor import acesso

    c = Cenario(limite_por_origem=1000)
    portao = c.cliente.app.state.portao
    certo = portao.emitir("demo-teste", CPF, "dono")
    erradas, excesso = 0, False
    for rodada in range(acesso.ERRADAS_POR_CPF_HORA_DE_TODOS):
        try:
            portao.conferir("demo-teste", CPF, _errado(certo),
                            f"endereco-{rodada}")
        except acesso.CodigoInvalido:
            erradas += 1
            continue
        except acesso.ExcessoDeTentativas as e:
            if "para este CPF" in str(e):
                excesso = True
                break
            # O código morreu pelo teto de todos: o chutador pede outro.
            erradas += 1
            try:
                certo = portao.emitir("demo-teste", CPF, f"endereco-{rodada}")
            except acesso.ExcessoDeTentativas:
                excesso = True
                break
    checa(erradas <= acesso.ERRADAS_POR_CPF_HORA_DE_TODOS,
          f"{erradas} chutes numa hora para o mesmo CPF, trocando de endereço")
    try:
        portao.conferir("demo-teste", CPF, _errado(certo), "mais-um-endereco")
        checa(False, "aceitou conferir")
    except acesso.ExcessoDeTentativas:
        pass
    except acesso.CodigoInvalido:
        checa(False, "passado o teto de todos, um endereço novo ainda chuta")
    print("  ok     códigos errados somam por CPF, entre códigos e endereços")


def teste_quem_erra_de_um_lugar_nao_tranca_o_dono_em_outro():
    """AUDITORIA DE 01/12/2026. As erradas somavam por CPF, de QUALQUER
    endereço: um terceiro que soubesse o CPF pedia três códigos, errava
    cinco vezes cada, e o dono ficava uma hora sem entrar nem com o código
    certo. Gestor e escritório só têm essa porta. A tranca é de quem errou."""
    from servidor import acesso

    c = Cenario(limite_por_origem=1000)
    portao = c.cliente.app.state.portao
    certo = ""
    for _ in range(3):
        try:
            certo = portao.emitir("demo-teste", CPF, "terceiro")
        except acesso.ExcessoDeTentativas:
            break
        _errar(portao, certo, "terceiro", 5)
    # O último código emitido foi para a caixa do DONO, e ainda vale.
    try:
        checa(portao.conferir("demo-teste", CPF, certo, "dono"),
              "o dono não recebeu sessão")
    except PermissionError as e:
        checa(False, f"as erradas de um terceiro trancaram o dono: {e}")
    # E quem errou continua parado, mesmo se acertar depois.
    novo = portao.emitir("demo-teste", CPF, "dono")
    try:
        portao.conferir("demo-teste", CPF, novo, "terceiro")
        checa(False, "quem errou quinze vezes entrou em seguida")
    except acesso.ExcessoDeTentativas:
        pass
    print("  ok     as erradas de um endereço não trancam o dono em outro")


def teste_cinco_erradas_de_um_terceiro_nao_matam_o_codigo_do_dono():
    """O mesmo achado, um passo antes: o código morria na quinta errada de
    QUALQUER endereço. Bastava errar cinco vezes assim que o dono pedisse.
    Cada endereço tem as suas cinco; o código só morre pelo teto de todos."""
    from servidor import acesso

    c = Cenario(limite_por_origem=1000)
    portao = c.cliente.app.state.portao
    certo = portao.emitir("demo-teste", CPF, "dono")
    checa(_errar(portao, certo, "terceiro", 9) == acesso.TENTATIVAS_DO_CODIGO,
          "o terceiro errou mais vezes do que cabe a um endereço")
    try:
        checa(portao.conferir("demo-teste", CPF, certo, "dono"),
              "o dono não recebeu sessão")
    except PermissionError as e:
        checa(False, f"cinco erradas de um terceiro mataram o código: {e}")
    # Muitos endereços, cinco de cada: aí o código morre.
    certo = portao.emitir("demo-teste", CPF, "dono")
    for i in range(acesso.TENTATIVAS_DO_CODIGO_DE_TODOS):
        _errar(portao, certo, f"bot-{i}", 5)
    try:
        portao.conferir("demo-teste", CPF, certo, "dono")
        checa(False, "o código sobreviveu a chutes de muitos endereços")
    except PermissionError:
        pass
    print("  ok     o código tem cinco tentativas por endereço e um teto de todos")


def teste_quem_gastou_as_tentativas_pode_pedir_outro_codigo():
    """Antes o código morria na quinta errada e por isso dava para pedir
    outro. Agora ele continua vivo para os outros endereços — e quem errou
    de verdade (o dono, com o dedo torto) não pode ficar esperando vencer."""
    from servidor import acesso

    c = Cenario(limite_de_emissoes=3, limite_por_origem=1000)
    portao = c.cliente.app.state.portao
    for _ in range(3):
        certo = portao.emitir("demo-teste", CPF, "dono")
    _errar(portao, certo, "dono", 5)
    try:
        novo = portao.emitir("demo-teste", CPF, "dono")
    except acesso.ExcessoDeTentativas as e:
        checa(False, f"quem gastou as cinco não pôde pedir outro: {e}")
        return
    # Outro endereço, que não errou nada, não ganha a mesma passagem.
    try:
        portao.emitir("demo-teste", CPF, "terceiro")
        checa(False, "um terceiro pediu código além do teto por CPF")
    except acesso.ExcessoDeTentativas:
        pass
    checa(portao.conferir("demo-teste", CPF, novo, "dono"), "sem sessão")
    print("  ok     quem gastou as tentativas do código pede outro")


def teste_o_link_do_email_abre_a_sessao_uma_vez():
    """DECISÃO DE 02/12/2026. O código de seis dígitos precisa de teto de
    erradas, e o teto é o que deixa um estranho trancar alguém de fora. O
    e-mail passa a levar também um LINK de uso único, com um segredo que não
    se adivinha: quem tem o e-mail entra por ele, sem depender do teto."""
    from servidor import acesso

    c = Cenario(limite_por_origem=1000)
    portao = c.cliente.app.state.portao
    codigo = portao.emitir("demo-teste", CPF, "dono")
    link = portao.criar_link("demo-teste", CPF, codigo)
    checa(len(link) >= 40 and codigo not in link, f"o segredo do link é curto: {link!r}")
    for errado, por_que in ((link[:-1] + ("A" if link[-1] != "A" else "B"), "segredo trocado"),
                            ("", "vazio"), (codigo, "o código no lugar do segredo")):
        try:
            portao.entrar_por_link("demo-teste", errado, "dono")
            checa(False, f"entrou com {por_que}")
        except acesso.CodigoInvalido:
            pass
    try:
        portao.entrar_por_link("outra-entidade", link, "dono")
        checa(False, "o link de um sindicato abriu sessão em outro")
    except acesso.CodigoInvalido:
        pass
    token = portao.entrar_por_link("demo-teste", link, "dono")
    sessao = portao.abrir_sessao(token)
    checa(sessao.entidade == "demo-teste" and sessao.cpf_hash == portao.marcar_cpf(CPF)
          and not sessao.por_conta, f"a sessão do link não é a da pessoa: {sessao}")
    for de_novo, por_que in ((lambda: portao.entrar_por_link("demo-teste", link, "dono"), "o link"),
                             (lambda: portao.conferir("demo-teste", CPF, codigo, "dono"), "o código")):
        try:
            de_novo()
            checa(False, f"{por_que} valeu depois de o link ter sido usado")
        except acesso.CodigoInvalido:
            pass
    # E o contrário: usado o CÓDIGO, o link morre. E código novo mata o link velho.
    codigo = portao.emitir("demo-teste", CPF, "dono")
    link = portao.criar_link("demo-teste", CPF, codigo)
    portao.conferir("demo-teste", CPF, codigo, "dono")
    velho = portao.criar_link("demo-teste", CPF, portao.emitir("demo-teste", CPF, "dono"))
    portao.emitir("demo-teste", CPF, "dono")
    for morto in (link, velho):
        try:
            portao.entrar_por_link("demo-teste", morto, "dono")
            checa(False, "link de código já usado ou substituído ainda valeu")
        except acesso.CodigoInvalido:
            pass
    print("  ok     o link abre a sessão uma vez, e morre com o código")


def teste_o_dono_entra_pelo_link_mesmo_com_o_cpf_trancado():
    """A RAZÃO DO LINK. Sessenta códigos errados de quatro endereços ainda
    trancavam a entrada por código de um CPF por uma hora. O link não tem
    teto por CPF — não precisa: são 256 bits — e por isso ninguém o tranca.
    Quem chuta link só gasta a cota do PRÓPRIO endereço."""
    from servidor import acesso

    c = Cenario(limite_por_origem=1000)
    portao = c.cliente.app.state.portao
    codigo = portao.emitir("demo-teste", CPF, "dono")
    link = portao.criar_link("demo-teste", CPF, codigo)
    for i in range(acesso.ERRADAS_POR_CPF_HORA_DE_TODOS + 5):
        try:
            portao.conferir("demo-teste", CPF, _errado(codigo), f"bot-{i}")
        except acesso.ExcessoDeTentativas:
            # O código morreu pelo teto de todos: o atacante pede outro. O
            # dono também pede o dele — e recebe o link junto.
            try:
                codigo = portao.emitir("demo-teste", CPF, f"bot-{i}")
                link = portao.criar_link("demo-teste", CPF, codigo)
            except acesso.ExcessoDeTentativas:
                pass
        except acesso.CodigoInvalido:
            pass
    try:
        portao.conferir("demo-teste", CPF, codigo, "dono")
        checa(False, "o teste não chegou a trancar a entrada por código")
    except PermissionError:
        pass
    for i in range(30):
        try:
            portao.entrar_por_link("demo-teste", "chute-" + "x" * 40 + str(i), "bot-link")
        except PermissionError:
            pass
    try:
        checa(portao.entrar_por_link("demo-teste", link, "dono"), "sem sessão")
    except PermissionError as e:
        checa(False, f"COM O CPF TRANCADO, O DONO NÃO ENTROU NEM PELO LINK: {e}")
    # QUEM CHUTA LINK TEM TETO — o do próprio endereço.
    c = Cenario(limite_por_origem=2)
    portao = c.cliente.app.state.portao
    barrado = False
    for i in range(2 * 5 + 3):
        try:
            portao.entrar_por_link("demo-teste", "chute-" + "y" * 40 + str(i), "varredor")
        except acesso.ExcessoDeTentativas:
            barrado = True
        except acesso.CodigoInvalido:
            pass
    checa(barrado, "um endereço chutou links sem limite")
    print("  ok     com o CPF trancado, o dono entra pelo link")


def teste_o_email_leva_o_link_e_a_rota_abre_a_sessao():
    c = Cenario(portal="https://portal.exemplo.invalid/")
    r = c.cliente.post("/api/acesso/codigo", json={"entidade": "demo-teste", "cpf": CPF})
    link = r.json().get("link_do_ensaio", "")
    checa(link.startswith("https://portal.exemplo.invalid/?entidade=demo-teste#entrar="),
          f"o link não vai para o portal, com o segredo depois do #: {link!r}")
    segredo = link.split("#entrar=", 1)[-1]
    enviados = (c.raiz / "codigos_enviados.log").read_text("utf-8")
    checa(link in enviados, "o e-mail do código não levou o link")
    rota = "/api/acesso/link"
    checa(c.cliente.post(rota, json={"entidade": "demo-teste", "segredo": "x" * 43}).status_code == 401
          and c.cliente.post(rota, json={"entidade": "nao-existe", "segredo": segredo}).status_code in (401, 404),
          "segredo errado ou sindicato errado abriu sessão")
    r = c.cliente.post(rota, json={"entidade": "demo-teste", "segredo": segredo})
    checa(r.status_code == 200 and r.json().get("token") and r.json().get("entidade") == "demo-teste",
          f"o link não abriu a sessão: {r.status_code} {r.text[:160]}")
    papeis = c.cliente.get("/api/acesso/papeis", headers={"Authorization": f"Bearer {r.json()['token']}"})
    checa(papeis.status_code == 200, "a sessão aberta pelo link não vale")
    checa(c.cliente.post(rota, json={"entidade": "demo-teste", "segredo": segredo}).status_code == 401,
          "o link valeu duas vezes")
    # SEM ENDEREÇO DO PORTAL CONFIGURADO não há link a mandar — e nada quebra.
    c = Cenario()
    r = c.cliente.post("/api/acesso/codigo", json={"entidade": "demo-teste", "cpf": CPF})
    checa(r.status_code == 202 and "link_do_ensaio" not in r.json() and r.json().get("codigo_do_ensaio"),
          f"sem portal configurado: {r.status_code} {r.text[:160]}")
    print("  ok     o e-mail leva o link, e a rota abre a sessão uma vez")


def teste_enderecos_ipv6_vizinhos_sao_a_mesma_origem():
    """AUDITORIA DE 29/11/2026. Quem tem IPv6 tem um bloco inteiro (um /64:
    18 quintilhões de endereços). Contando por endereço, cada pedido vinha
    de uma "origem" nova e o teto por origem nunca enchia."""
    c = Cenario(limite_por_origem=3, cabecalho_do_cliente="Fly-Client-IP")
    vistos = []
    for i in range(5):
        r = c.cliente.post("/api/acesso/codigo",
                           json={"entidade": "demo-teste", "cpf": CPF},
                           headers={"Fly-Client-IP": f"2001:db8:aa:bb::{i + 1}"})
        vistos.append(r.status_code)
    checa(vistos == [202, 202, 202, 429, 429],
          f"endereços do mesmo bloco /64 contaram separado: {vistos}")
    # Outro bloco é outra origem; e IPv4 continua por endereço.
    r = c.cliente.post("/api/acesso/codigo", json={"entidade": "demo-teste", "cpf": CPF},
                       headers={"Fly-Client-IP": "2001:db8:aa:cc::1"})
    checa(r.status_code == 202, f"outro bloco /64: {r.status_code}")
    from servidor.app import origem_normalizada
    checa(origem_normalizada("203.0.113.7") == "203.0.113.7", "IPv4 fica como é")
    checa(origem_normalizada("2001:DB8:AA:BB:1:2:3:4") == origem_normalizada("2001:db8:aa:bb::9"),
          "o mesmo /64, escrito de outro jeito")
    checa(origem_normalizada("não é endereço") == "não é endereço",
          "o que não é endereço não quebra nada")
    print("  ok     IPv6 conta pelo bloco /64")


def teste_o_navegador_recebe_as_travas():
    """AUDITORIA DE 29/11/2026. No Fly é este servidor que entrega as telas,
    e não havia Content-Security-Policy nem HSTS: um script injetado um dia
    leria o rascunho guardado no navegador e usaria a sessão do gestor."""
    c = Cenario()
    for rota in ("/saude", "/api/entidade/demo-teste"):
        h = c.cliente.get(rota).headers
        csp = h.get("content-security-policy", "")
        for parte in ("default-src 'self'", "object-src 'none'", "base-uri 'none'",
                      "frame-ancestors 'none'", "form-action 'self'"):
            checa(parte in csp, f"{rota}: falta `{parte}` na política: {csp!r}")
        checa("unsafe-inline" not in csp.split("style-src")[0] and "unsafe-eval" not in csp,
              f"{rota}: a política deixa script solto: {csp!r}")
        checa("max-age=" in h.get("strict-transport-security", ""),
              f"{rota}: sem HSTS: {h.get('strict-transport-security')!r}")
    print("  ok     CSP e HSTS em toda resposta")


def teste_cadastro_exige_sessao():
    secao("cadastro sem sessão")
    c = Cenario()
    r = c.enviar("token-inventado", linha(), pacote())
    checa(r.status_code == 401, f"token inventado devia dar 401, deu {r.status_code}")
    print("  ok     sem sessão válida não grava")


def teste_cpf_do_formulario_tem_que_bater_com_a_sessao():
    secao("sessão x formulário")
    c = Cenario()
    c.escrever_rol(
        "demo-teste",
        [(CPF, "fulano@exemplo.org"), (OUTRO_CPF, "outro@exemplo.org")],
    )
    token = c.token(CPF)
    r = c.enviar(token, linha(OUTRO_CPF), pacote(OUTRO_CPF))
    checa(
        r.status_code == 403,
        f"cadastrar outro CPF com a própria sessão devia dar 403, deu "
        f"{r.status_code}",
    )
    print("  ok     não dá para cadastrar outra pessoa com o próprio código")


def teste_arquivos_recusados():
    secao("arquivos")
    c = Cenario()

    token = c.token()
    ruim = [("arquivos", ("../../etc/passwd", b"%PDF-1.4\n", "application/pdf"))]
    r = c.enviar(token, linha(), ruim)
    checa(r.status_code == 422, "nome de arquivo fora do contrato devia dar 422")
    checa(
        not (c.raiz / "demo-teste" / "entrega" / CPF_DIGITOS).exists(),
        "GRAVOU com nome de arquivo inválido",
    )

    token = c.token()
    nao_pdf = [
        ("arquivos", ("contribuicao-1.pdf", b"GIF89a\x00\x00", "application/pdf"))
    ]
    r = c.enviar(token, linha(), nao_pdf)
    checa(r.status_code == 422, "arquivo que não é PDF devia dar 422")

    # A REGRA MUDOU EM 10/11/2026, e este trecho media a antiga. Ele chamava
    # de "só imagem" um arquivo que é só o cabeçalho de um PDF — coisa que
    # NÃO ABRE — e exigia a recusa por falta de "texto selecionável", com a
    # mensagem "devia ser recusado AQUI, não no escritório": a hipótese do
    # Produto A. Hoje são duas perguntas: o que não abre continua recusado
    # (ninguém lê); o que abre sem texto ENTRA e fica aguardando leitura
    # humana — e isso é medido em `tests/testes_espelho.py`, com um PDF de
    # scanner de verdade.
    token = c.token()
    nao_abre = [
        ("arquivos", ("contribuicao-1.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf"))
    ]
    r = c.enviar(token, linha(), nao_abre)
    checa(
        r.status_code == 422 and "abrir" in r.json()["detail"]["erro"],
        f"PDF que não abre devia ser recusado dizendo isso: "
        f"{r.status_code} {r.text[:160]}",
    )

    # INVERTIDO EM RELAÇÃO AO PRODUTO A, e de propósito: lá, declarar
    # "tenho processo" passava a EXIGIR sentença e certidão. No Produto B
    # não exige — a pessoa pode saber o número e não ter os papéis em mãos, e
    # bloquear por isso a deixaria sem resposta nenhuma, justamente ela, que
    # é quem mais precisa.
    token = c.token()
    r = c.enviar(token, linha(tem_processo="sim",
                              numeros_de_processo=PROCESSO), pacote())
    checa(
        r.status_code == 200,
        f"declarar processo passou a exigir documento: "
        f"{r.status_code} {r.text[:200]}",
    )

    # Mas o obrigatório continua obrigatório: sem comprovante de
    # contribuição não há como saber o período de filiação, e sem ele não há
    # resposta nenhuma.
    token = c.token()
    sem_contribuicao = [
        ("arquivos", ("sentenca.pdf", pdf_com_texto(["SENTENCA", "x" * 200]),
                      "application/pdf"))
    ]
    r = c.enviar(token, linha(), sem_contribuicao)
    checa(r.status_code == 422,
          "sem comprovante de contribuição o cadastro devia reprovar")
    print("  ok     nome fora do contrato, não-PDF, só-imagem; contribuição "
          "obrigatória e judicial opcional")


def teste_linha_recusada():
    secao("linha do manifesto")
    c = Cenario()

    token = c.token()
    r = c.enviar(token, linha(**{"data_aposentadoira": "2018-06-30"}), pacote())
    checa(
        r.status_code == 422,
        "coluna com nome errado tem que ser erro, não descarte em silêncio",
    )

    token = c.token()
    # O dígito errado é o certo com um a mais, para não depender da minha conta.
    dv = int(PROCESSO.split("-")[1][:2])
    torto = PROCESSO.replace(f"-{dv:02d}.", f"-{(dv + 1) % 100:02d}.", 1)
    r = c.enviar(token, linha(numero_processo=torto), pacote())
    checa(r.status_code == 422, f"dígito verificador errado devia reprovar ({torto})")

    token = c.token()
    # Um processo íntegro, mas do TRF5. A execução é no TRF1.
    r = c.enviar(token, linha(numero_processo=PROCESSO_OUTRO_TRIBUNAL), pacote())
    checa(r.status_code == 422, "processo de outro tribunal devia reprovar")

    token = c.token()
    r = c.enviar(token, linha(ciencia_e_iniciativa=""), pacote())
    checa(r.status_code == 422, "sem a declaração final não pode gravar")

    token = c.token()
    r = c.enviar(token, linha(nome_completo="x" * 500), pacote())
    checa(r.status_code == 422, "campo acima do teto devia reprovar")
    print("  ok     coluna errada, processo inválido, sem declaração, campo gigante")


def teste_token_vale_um_envio():
    secao("token de uso único")
    c = Cenario()
    token = c.token()
    r = c.enviar(token, linha(), pacote())
    checa(r.status_code == 200, f"o envio bom falhou: {r.text[:200]}")
    r = c.enviar(token, linha(), pacote())
    checa(
        r.status_code == 401,
        "o mesmo token enviou duas vezes: um token vazado substituiria os "
        "documentos da pessoa à vontade",
    )
    print("  ok     um token, um envio")


def teste_reenvio_guarda_o_anterior():
    secao("reenvio")
    c = Cenario()
    primeiro = c.enviar(c.token(), linha(), pacote()).json()
    segundo = c.enviar(
        c.token(), linha(telefone="(62) 98888-1111"), pacote()
    ).json()
    checa(
        segundo["substituiu_protocolo"] == primeiro["protocolo"],
        "o recibo devia dizer qual protocolo foi substituído",
    )
    historico = c.raiz / "demo-teste" / "historico" / CPF_DIGITOS
    checa(
        historico.is_dir() and any(historico.iterdir()),
        "o envio anterior tinha que ir para o histórico, não desaparecer",
    )
    manifesto = (
        c.raiz / "demo-teste" / "entrega" / "manifesto.csv"
    ).read_text("utf-8")
    linhas = [l for l in manifesto.splitlines() if l.strip()]
    checa(
        len(linhas) == 2,
        f"o manifesto devia ter cabeçalho + 1 linha, tem {len(linhas)}",
    )
    checa("98888-1111" in manifesto, "o manifesto ficou com o cadastro antigo")
    print("  ok     reenvio corrige o cadastro e guarda o anterior")


def teste_isolamento_entre_entidades():
    secao("isolamento")
    c = Cenario(entidades_extra=(("demo-outro", "Outro Sindicato"),))
    c.escrever_rol("demo-outro", [(OUTRO_CPF, "outro@exemplo.org")])
    c.enviar(c.token(), linha(), pacote())
    nossa = c.raiz / "demo-teste" / "entrega" / CPF_DIGITOS
    alheia = c.raiz / "demo-outro" / "entrega" / CPF_DIGITOS
    checa(nossa.is_dir(), "a entrega não foi gravada na entidade certa")
    checa(
        not alheia.exists(),
        "a entrega apareceu na pasta da OUTRA entidade",
    )
    # Uma sessão aberta numa entidade não serve na outra: a entidade vem da
    # sessão, não do pedido, então nem há como pedir.
    token = c.token(OUTRO_CPF, apelido="demo-outro")
    r = c.enviar(token, linha(OUTRO_CPF), pacote(OUTRO_CPF))
    checa(r.status_code == 200, f"o envio da outra entidade falhou: {r.text[:150]}")
    checa(
        (c.raiz / "demo-outro" / "entrega" / "11144477735").is_dir(),
        "a segunda entidade não recebeu a própria entrega",
    )
    checa(
        not (c.raiz / "demo-teste" / "entrega" / "11144477735").exists(),
        "a entrega da segunda entidade vazou para a primeira",
    )
    print("  ok     cada entidade escreve só na própria pasta")


def teste_o_manifesto_nao_entrega_formula_viva_ao_excel():
    """O CAMPO DE TEXTO DO FILIADO VIRAVA FÓRMULA NA PLANILHA DO SINDICATO.

    `manifesto.csv` é escrito para ser ABERTO POR GENTE — o próprio código
    diz isso, ao escolher `\r\n` "porque esta planilha é aberta por gente,
    no Excel em português". E o Excel, o LibreOffice e o Google Sheets
    tratam uma célula que começa com `=`, `+`, `-` ou `@` como fórmula.

    Então um filiado que digitasse `=HYPERLINK(...)` no nome tinha isso
    executado na máquina de quem abrisse o arquivo — e quem abre é o gestor
    do sindicato, que confia no arquivo porque fomos nós que o geramos.
    Travessia de fronteira: filiado -> gestor, por um canal em que o gestor
    não tem como desconfiar.

    O conteúdo NÃO É ALTERADO: o nome continua sendo o que a pessoa
    escreveu, e quem lê o CSV por programa lê o mesmo texto. O que muda é
    que a célula deixa de ser interpretada como fórmula.
    """
    secao("o manifesto não vira fórmula")
    import json as _json

    c = Cenario()
    perigosos = {
        "nome_completo": '=HYPERLINK("http://exemplo.invalid","clique")',
        "unidade": "+1+1",
        "cargo": "-2-2",
        "telefone": "@SUM(1,1)",
    }
    dados = linha(CPF)
    dados.update(perigosos)
    r = c.enviar(c.token(CPF), dados, pacote(CPF))
    checa(r.status_code == 200,
          f"o cadastro falhou: {r.status_code} {r.text[:200]}")

    bruto = (c.raiz / "demo-teste" / "entrega" / "manifesto.csv").read_text(
        encoding="utf-8")

    # Nenhuma CÉLULA pode começar com um dos gatilhos de fórmula. Olho
    # célula por célula, com o leitor de CSV de verdade: procurar a string
    # no arquivo inteiro confundiria `=` dentro de um texto com `=` no
    # começo da célula, que é o que importa.
    import csv as _csv
    import io as _io

    gatilhos = ("=", "+", "-", "@", "\t", "\r")
    for numero, registro in enumerate(
        _csv.reader(_io.StringIO(bruto, newline="")), start=1
    ):
        for coluna, celula in enumerate(registro):
            checa(not celula.startswith(gatilhos),
                  f"linha {numero}, coluna {coluna}: a célula {celula!r} "
                  f"começa com gatilho de fórmula e o Excel vai executá-la")

    # E O DADO NÃO PODE TER SIDO PERDIDO. Neutralizar não é apagar: o
    # sindicato tem de continuar vendo o que a pessoa escreveu.
    #
    # A comparação é sobre as células JÁ LIDAS, não sobre o texto cru do
    # arquivo: um valor com aspas sai do escritor de CSV com as aspas
    # duplicadas, e procurá-lo cru acusaria perda que não houve. Foi o que
    # aconteceu na primeira versão deste teste.
    celulas = {c for registro in _csv.reader(_io.StringIO(bruto, newline=""))
               for c in registro}
    for valor in perigosos.values():
        checa(valor in celulas or f"'{valor}" in celulas,
              f"o valor {valor!r} desapareceu do manifesto — neutralizar "
              f"não é apagar. Células: {sorted(celulas)[:6]}")
    print("  ok     nenhuma célula do manifesto começa com fórmula")


def teste_manifesto_se_refaz_do_diario():
    secao("manifesto derivado")
    from servidor import deposito, entidades as mod_entidades

    c = Cenario()
    c.enviar(c.token(), linha(), pacote())
    manifesto = c.raiz / "demo-teste" / "entrega" / "manifesto.csv"
    antes = manifesto.read_text("utf-8")
    manifesto.unlink()
    ent = mod_entidades.Cadastro(c.raiz).resolver("demo-teste")
    deposito.reconstruir_manifesto(ent, c.raiz)
    checa(
        manifesto.read_text("utf-8") == antes,
        "o manifesto reconstruído do diário saiu diferente do original",
    )
    print("  ok     manifesto apagado se refaz igual a partir do diário")


def teste_o_envio_nao_rele_o_diario_inteiro_a_cada_cadastro():
    """TESTE DE CARGA DE 29/11/2026. Com 40 mil cadastros, cada envio relia
    e reescrevia o histórico inteiro (o diário, duas vezes, e o manifesto):
    0,9 s por envio, e 20 envios juntos levavam 25 s. O que o envio precisa
    saber do diário — se a pessoa já tinha cadastro — sai de um índice que
    só lê o que chegou desde a última vez."""
    secao("o envio com a base grande")
    import json as _json

    from servidor import deposito, entidades as mod_entidades

    c = Cenario()
    ent = mod_entidades.Cadastro(c.raiz).resolver("demo-teste")
    pasta = ent.pasta(c.raiz)
    primeiro = c.enviar(c.token(), linha(), pacote()).json()["protocolo"]
    checa(deposito.ja_cadastrado(ent, c.raiz, CPF) == primeiro, "o índice não viu o envio")

    # O ÍNDICE É INCREMENTAL: depois de ler, mais linhas no diário não fazem
    # reler as antigas.
    lidas = []
    original = _json.loads
    def contando(texto, *a, **k):
        lidas.append(1)
        return original(texto, *a, **k)
    modelo = deposito.ler_diario(pasta)[-1]
    with open(pasta / deposito.DIARIO, "a", encoding="utf-8") as fh:
        for i in range(300):
            fh.write(_json.dumps({**modelo, "protocolo": f"PRT-X-{i}",
                                  "linha": {**modelo["linha"], "cpf": f"{i:011d}"}}) + "\n")
    deposito.ja_cadastrado(ent, c.raiz, CPF)            # lê as 300 novas
    deposito.json.loads = contando
    try:
        checa(deposito.ja_cadastrado(ent, c.raiz, "00000000007") == "PRT-X-7"
              and deposito.ja_cadastrado(ent, c.raiz, CPF) == primeiro
              and deposito.ja_cadastrado(ent, c.raiz, "99999999999") == "",
              "o índice respondeu errado")
        checa(len(lidas) == 0, f"releu {len(lidas)} linhas do diário para responder")
    finally:
        deposito.json.loads = original

    # REDIGIR (apagamento) TROCA O ARQUIVO: o índice recomeça, e quem foi
    # apagado deixa de constar.
    deposito.redigir_no_diario(ent, c.raiz, CPF)
    checa(deposito.ja_cadastrado(ent, c.raiz, CPF) == "",
          "o índice ainda aponta o envio de quem foi apagado")

    # O MANIFESTO, na base grande, é refeito de tempos em tempos e não a
    # cada envio — e na pequena continua na hora (os outros testes cobram).
    feitas = []
    de_verdade = deposito.reconstruir_manifesto
    deposito.reconstruir_manifesto = lambda *a, **k: (feitas.append(1), de_verdade(*a, **k))[1]
    antigo = deposito.MANIFESTO_NA_HORA_ATE
    deposito.MANIFESTO_NA_HORA_ATE = 100           # esta base tem 301 linhas
    try:
        for i in range(4):
            deposito.depositar(ent, c.raiz, {**linha(), "cpf": f"{i:011d}"},
                               {"contribuicao-1.pdf": b"%PDF-1.4 x"})
        checa(len(feitas) <= 1, f"o manifesto foi refeito {len(feitas)} vezes em 4 envios seguidos")
        # ...e quem pede o manifesto em dia, tem.
        deposito.manifesto_em_dia(ent, c.raiz)
        texto = (ent.entrega(c.raiz) / deposito.MANIFESTO).read_text("utf-8")
        checa("00000000003" in texto, "o manifesto pedido em dia não trouxe o último envio")
    finally:
        deposito.reconstruir_manifesto = de_verdade
        deposito.MANIFESTO_NA_HORA_ATE = antigo
    print("  ok     índice incremental, e o manifesto sem refazer a cada envio")


def teste_o_retrato_so_vale_enquanto_nada_mudou():
    """TESTE DE CARGA DE 29/11/2026: as telas do gestor recalculavam a base
    inteira a cada abertura. O cálculo fica guardado — e só é servido se o
    carimbo da base é o mesmo. Carimbo novo, cálculo novo, sempre."""
    secao("o retrato da base")
    import threading
    import time as _time

    from servidor import retrato

    r = retrato.Retratos(sindicatos=2)
    feitos = []
    def calcular(valor):
        def f():
            feitos.append(valor); _time.sleep(0.05); return valor
        return f
    checa(r.de("s1", "base", "c1", calcular("A")) == "A"
          and r.de("s1", "base", "c1", calcular("B")) == "A" and feitos == ["A"],
          f"mesmo carimbo recalculou: {feitos}")
    checa(r.de("s1", "base", "c2", calcular("C")) == "C",
          "CARIMBO NOVO E O VALOR VELHO FOI SERVIDO")
    checa(r.de("s1", "outro", "c2", calcular("D")) == "D"
          and r.de("s2", "base", "c2", calcular("E")) == "E",
          "um nome ou um sindicato respondeu pelo outro")
    # QUATRO TELAS JUNTAS: uma calcula, as outras esperam o resultado dela.
    feitos.clear()
    saidas = []
    linhas = [threading.Thread(target=lambda: saidas.append(
        r.de("s1", "pesado", "c9", calcular("X")))) for _ in range(4)]
    [l.start() for l in linhas]; [l.join() for l in linhas]
    checa(saidas == ["X"] * 4 and feitos == ["X"], f"calculou {len(feitos)} vezes para 4 pedidos juntos")
    # Só os últimos sindicatos ficam na memória.
    r.de("s3", "base", "c", calcular("F"))
    feitos.clear()
    r.de("s1", "pesado", "c9", calcular("Y")); r.de("s3", "base", "c", calcular("Z"))
    checa(feitos == [], f"o sindicato recém-usado foi despejado: {feitos}")
    r.de("s2", "base", "c2", calcular("W"))
    checa(feitos == ["W"], "guardou mais sindicatos do que o limite")
    print("  ok     carimbo igual serve; carimbo novo recalcula; um cálculo por vez")


def teste_o_retrato_lento_e_servido_com_a_hora_enquanto_se_refaz():
    """DECISÃO DE 30/11/2026. Num sindicato grande o cálculo do painel leva
    mais de dez segundos, e durante uma campanha a base muda o tempo todo:
    toda abertura esperava. Quando o cálculo é LENTO, o painel mostra os
    números de até cinco minutos atrás — dizendo a hora — e refaz por trás.
    Quando é rápido (sindicato pequeno), continua exato, na hora."""
    secao("o retrato com hora")
    from servidor import retrato

    relogio = [1000.0]
    fila = []
    r = retrato.Retratos(sindicatos=2, agora=lambda: relogio[0],
                         em_fundo=fila.append)
    feitos = []
    def calcular(valor, custo):
        def f():
            feitos.append(valor); relogio[0] += custo; return valor
        return f

    # RÁPIDO: carimbo novo, valor novo, na hora. Nada por trás.
    r.de("s", "base", "c1", calcular("A", 0.1), atraso=300)
    checa(r.de("s", "base", "c2", calcular("B", 0.1), atraso=300) == "B" and fila == [],
          "cálculo rápido serviu número velho")

    # LENTO: carimbo novo, serve o que tem e manda refazer — UMA vez.
    r.de("g", "base", "c1", calcular("X", 12.0), atraso=300)
    relogio[0] += 30
    checa(r.de("g", "base", "c2", calcular("Y", 12.0), atraso=300) == "X"
          and r.de("g", "base", "c2", calcular("Y", 12.0), atraso=300) == "X"
          and len(fila) == 1 and feitos[-1] == "X",
          f"lento: devia servir o guardado e refazer uma vez só: {feitos} {len(fila)}")
    fila.pop()()                                     # o cálculo de trás termina
    checa(r.de("g", "base", "c2", calcular("Z", 12.0), atraso=300) == "Y" and fila == [],
          "o refeito por trás não entrou")
    # Mais velho que o atraso tolerado: ESPERA o cálculo, não serve.
    relogio[0] += 400
    checa(r.de("g", "base", "c3", calcular("W", 12.0), atraso=300) == "W",
          "serviu número mais velho que o atraso tolerado")
    # QUEM PEDE EXATO (decisão, exportação) nunca recebe o guardado velho.
    checa(r.de("g", "base", "c4", calcular("E", 12.0)) == "E", "o pedido exato recebeu número velho")
    # E quem ESQUECE (o gestor acabou de mudar algo) também não.
    r.esquecer("g")
    checa(r.de("g", "base", "c5", calcular("F", 12.0), atraso=300) == "F",
          "depois de esquecer, serviu o guardado")
    # O cálculo de trás que FALHA não derruba nada, e o próximo tenta de novo.
    relogio[0] += 30
    def quebra():
        raise RuntimeError("banco fora")
    checa(r.de("g", "base", "c6", quebra, atraso=300) == "F" and len(fila) == 1, "lento com falha")
    fila.pop()()
    checa(r.de("g", "base", "c6", calcular("G", 12.0), atraso=300) == "F" and len(fila) == 1,
          "depois da falha por trás, não tentou de novo")
    # ESQUECER NO MEIO DE UM CÁLCULO: o resultado dele é da base de antes
    # e não fica guardado.
    def calcula_e_alguem_esquece():
        r.esquecer("h"); relogio[0] += 12; return "DE ANTES"
    r.de("h", "base", "c1", calcula_e_alguem_esquece)
    checa(r.de("h", "base", "c1", calcular("DE AGORA", 12.0), atraso=300) == "DE AGORA",
          "o cálculo que começou antes de esquecer ficou guardado")
    print("  ok     lento: serve com atraso e refaz por trás; rápido e exato: na hora")


def teste_a_conferencia_de_producao_acusa_o_que_esta_aberto():
    """`ferramentas/conferir_producao.py` é o que diz "pode entrar o
    primeiro sindicato". Uma conferência que aprova tudo não confere nada:
    ela tem de PASSAR num servidor fechado, FALHAR quando uma rota responde
    sem sessão, e nunca chamar de aprovado o que não pôde conferir."""
    secao("a conferência de produção")
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "conferir_producao", RAIZ / "ferramentas" / "conferir_producao.py")
    conf = importlib.util.module_from_spec(spec); spec.loader.exec_module(conf)

    c = Cenario()
    def pedir(metodo, caminho, cabecalhos=None, corpo=None, formulario=False):
        if formulario:
            r = c.cliente.request(metodo, caminho, content=conf.FORMULARIO, headers={
                **(cabecalhos or {}),
                "Content-Type": f"multipart/form-data; boundary={conf._BORDA}"})
        else:
            r = c.cliente.request(metodo, caminho, headers=cabecalhos or {},
                                  json=corpo if corpo is not None else None)
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, r.text

    rotas = conf.rotas_do_codigo()
    checa(len(rotas) >= 40 and ("POST", "/api/cadastro") in rotas,
          f"a lista de rotas não saiu do código: {len(rotas)}")
    checa(set(conf.PUBLICAS) - {"/saude"} <= {c_ for _, c_ in rotas},
          f"rota 'pública' que não existe mais: "
          f"{set(conf.PUBLICAS) - {'/saude'} - {c_ for _, c_ in rotas}}")
    r = {o: (s_, d) for s_, o, d in conf.conferir(pedir, rotas=rotas)}
    das_rotas = [k for k in r if "rotas que exigem sessão" in k][0]
    checa(r[das_rotas][0] == "PASSOU", f"servidor fechado e a conferência acusou: {r[das_rotas]}")
    # Este servidor de teste está em ENSAIO: a conferência tem de dizer.
    checa(r["fora do modo ensaio"][0] == "FALHOU", "aprovou um servidor em modo ensaio")
    checa(r["http é levado para https"][0] == "NAO_CONFERIDO"
          and all(v[0] == "NAO_CONFERIDO" for k, v in r.items() if "origem" in k),
          "chamou de aprovado o que não conferiu")

    # UMA ROTA ABERTA: responde 200 a quem não tem sessão.
    def com_furo(metodo, caminho, *a, **k):
        if caminho.endswith("/pessoas"):
            return 200, {}, "{}"
        return pedir(metodo, caminho, *a, **k)
    r = {o: (s_, d) for s_, o, d in conf.conferir(com_furo, rotas=rotas)}
    das_rotas = [k for k in r if "rotas que exigem sessão" in k][0]
    checa(r[das_rotas][0] == "FALHOU" and "/pessoas" in r[das_rotas][1],
          f"uma rota aberta passou pela conferência: {r[das_rotas]}")
    print("  ok     fechado passa; rota aberta e modo ensaio são acusados; dúvida não aprova")


def teste_as_telas_do_filiado_nao_releem_a_base_inteira():
    """TESTE DE CARGA DE 29/11/2026. Com 40 mil filiados, pedir o código de
    acesso relia a lista inteira de filiados (0,2 s), e cada tela do filiado
    relia a lista E o diário inteiro, calculando 40 mil marcadores para
    achar uma pessoa (0,4 a 0,6 s por tela). São as telas de MAIS gente."""
    secao("as telas do filiado com a base grande")
    from servidor import deposito, rol
    from servidor import entidades as mod_entidades

    c = Cenario()
    ent = mod_entidades.Cadastro(c.raiz).resolver("demo-teste")
    pasta = ent.pasta(c.raiz)

    # O ROL: lido uma vez, e de novo só quando o arquivo muda.
    um = rol.carregar(pasta)
    checa(rol.carregar(pasta) is um, "o rol foi relido sem o arquivo ter mudado")
    rol.acrescentar(pasta, [("52998224725", "nova@exemplo.invalid")])
    checa(rol.carregar(pasta).email_de("52998224725") == "nova@exemplo.invalid",
          "O ROL MUDOU E O VELHO FOI SERVIDO")

    # O DIÁRIO: as linhas de UMA pessoa, sem ler as das outras.
    token = c.token()
    c.enviar(token, linha(), pacote())
    c.enviar(c.token(), {**linha(), "telefone": "(61) 98888-1111"}, pacote())
    dela = deposito.linhas_de(pasta, CPF)
    checa(len(dela) == 2 and dela[-1]["telefone"] == "(61) 98888-1111"
          and deposito.linhas_de(pasta, "52998224725") == [],
          f"as linhas da pessoa: {len(dela)}")
    lidos = []
    original = deposito.ler_diario
    deposito.ler_diario = lambda *a, **k: (lidos.append(1), original(*a, **k))[1]
    try:
        r = c.cliente.get("/api/minhas-acoes",
                          headers={"Authorization": f"Bearer {c.token()}"})
        checa(r.status_code == 200, f"minhas-acoes: {r.status_code}")
        checa(lidos == [], "a tela do filiado leu o diário INTEIRO")
    finally:
        deposito.ler_diario = original
    # E quem foi apagado some das linhas (a redação troca o arquivo).
    deposito.redigir_no_diario(ent, c.raiz, CPF)
    checa(deposito.linhas_de(pasta, CPF) == [], "as linhas de quem foi apagado continuam")
    print("  ok     rol guardado enquanto não muda; diário lido só na parte da pessoa")


def main() -> int:
    print("=" * 70)
    print("SERVIDOR DO PORTAL")
    print("=" * 70)
    try:
        import fastapi  # noqa: F401
        from fastapi.testclient import TestClient  # noqa: F401
    except ImportError as e:
        print(f"PULADO: {e}. pip install fastapi httpx python-multipart")
        return 0

    for teste in TESTES:
        try:
            teste()
        except Exception as e:  # noqa: BLE001
            import traceback

            falhas.append(f"{teste.__name__}: {e}")
            print(f"  ERRO   {teste.__name__}: {e}")
            traceback.print_exc()

    _limpar()

    print("\n" + "-" * 70)
    if falhas:
        print(f"{len(falhas)} falha(s)")
        return 1
    print(f"{len(TESTES)} grupos de teste passaram")
    return 0




TESTES = [
    teste_saude_e_entidade,
    teste_rol_ausente_fecha_o_portao,
    teste_cpf_fora_do_rol_nao_se_distingue,
    teste_codigo_errado_e_forca_bruta,
    teste_limite_de_emissoes,
    teste_o_limite_por_origem_nao_e_escolhido_por_quem_pede,
    teste_atras_de_proxy_declarado_o_cabecalho_volta_a_valer,
    teste_na_hospedagem_que_poe_o_cliente_num_cabecalho_proprio,
    teste_seis_digitos_nao_se_adivinham_trocando_de_codigo,
    teste_enderecos_ipv6_vizinhos_sao_a_mesma_origem,
    teste_o_navegador_recebe_as_travas,
    teste_cadastro_exige_sessao,
    teste_cpf_do_formulario_tem_que_bater_com_a_sessao,
    teste_arquivos_recusados,
    teste_linha_recusada,
    teste_token_vale_um_envio,
    teste_reenvio_guarda_o_anterior,
    teste_isolamento_entre_entidades,
    teste_o_manifesto_nao_entrega_formula_viva_ao_excel,
    teste_manifesto_se_refaz_do_diario,
    teste_o_envio_nao_rele_o_diario_inteiro_a_cada_cadastro,
    teste_o_retrato_so_vale_enquanto_nada_mudou,
    teste_as_telas_do_filiado_nao_releem_a_base_inteira,
    teste_a_conferencia_de_producao_acusa_o_que_esta_aberto,
    teste_o_retrato_lento_e_servido_com_a_hora_enquanto_se_refaz,
]


def teste_modo_ensaio_so_atende_entidade_de_demonstracao():
    """A trava que torna seguro publicar o servidor em modo ensaio.

    Em modo ensaio o código de acesso volta na RESPOSTA HTTP. Isso é o certo
    para teste e inaceitável com gente real — e um servidor publicado assim
    fica a um cadastro de distância de virar vazamento: basta alguém
    registrar um sindicato de verdade e subir o rol.

    Então o modo ensaio atende SÓ entidades cujo apelido começa com `demo-`.
    Qualquer outra é recusada, com o motivo escrito.
    """
    from servidor import entidades as mod_entidades

    c = Cenario(com_rol=False)
    cadastro = mod_entidades.Cadastro(c.raiz)
    cadastro.criar("demo-sindicato", "Sindicato de Demonstração")
    c.escrever_rol("demo-sindicato", [(CPF, "fulano@exemplo.org")])
    # Uma entidade que NÃO é de demonstração, criada aqui de propósito.
    cadastro.criar("sindicato-real", "Sindicato de Verdade")
    c.escrever_rol("sindicato-real", [(CPF, "fulano@exemplo.org")])

    r = c.cliente.post("/api/acesso/codigo",
                       json={"entidade": "demo-sindicato", "cpf": CPF})
    checa(r.status_code == 202,
          f"entidade demo devia ser atendida em ensaio, deu {r.status_code}")
    checa("codigo_do_ensaio" in r.json(),
          "a entidade demo não recebeu o código do ensaio")

    r = c.cliente.post("/api/acesso/codigo",
                       json={"entidade": "sindicato-real", "cpf": CPF})
    checa(r.status_code == 403,
          f"entidade NÃO-demo devia ser recusada em ensaio, deu "
          f"{r.status_code}")
    checa("ensaio" in r.text.lower(),
          f"a recusa não explica que o servidor está em ensaio: {r.text[:160]}")
    checa("codigo_do_ensaio" not in r.text,
          "VAZOU o código do ensaio para uma entidade que não é de demonstração")
    print("  ok     modo ensaio só atende entidade de demonstração")


TESTES.append(teste_modo_ensaio_so_atende_entidade_de_demonstracao)




def teste_a_entidade_se_declara_demonstracao():
    """Quem abre a página precisa saber que não é para valer.

    O servidor em ensaio tem disco volátil e rol sintético. Nada ali é
    serviço de verdade — e quem chega pelo link não tem como adivinhar isso.
    Então a própria resposta da entidade diz.
    """
    c = Cenario()
    r = c.cliente.get("/api/entidade/demo-teste")
    checa(r.status_code == 200, f"entidade não respondeu: {r.status_code}")
    corpo = r.json()
    checa(corpo.get("demonstracao") is True,
          f"a entidade não se declarou demonstração: {corpo}")
    checa(bool(corpo.get("aviso_demonstracao")),
          "veio a marca de demonstração sem texto para mostrar na tela")
    checa("document" in (corpo.get("aviso_demonstracao") or "").lower(),
          f"o aviso não fala de documento: {corpo.get('aviso_demonstracao')!r}")
    print("  ok     a entidade se declara demonstração")


TESTES.append(teste_a_entidade_se_declara_demonstracao)


# ---------------------------------------------------------- acompanhamento (B)

def _numero_estadual(sequencial: str = "0007654", tribunal: str = "07",
                     origem: str = "0001", ano: str = "2019") -> str:
    """Um número do TJDFT: segmento 8, não 4. O `numero()` acima fixa o 4
    porque o Produto A só vive na Justiça Federal; o acompanhamento do
    Produto B não tem esse limite — são 65 tribunais no DataJud."""
    dv = processo_cnj.calcular_verificador(sequencial, ano, "8", tribunal, origem)
    return f"{sequencial}-{dv}.{ano}.8.{tribunal}.{origem}"


def teste_acompanhar_aceita_qualquer_tribunal_e_nao_repete():
    secao("acompanhamento: N processos, 65 tribunais")
    from nucleo import cadastro as conta

    estadual = _numero_estadual()
    base = linha(numeros_de_processo=f"{PROCESSO};{estadual};{PROCESSO}")
    problemas = conta.conferir(base)
    checa(problemas == [],
          f"recusou lista legítima de acompanhamento: {problemas}")

    limpa = conta.normalizar(base)
    partes = [p for p in limpa["numeros_de_processo"].split(";") if p]
    checa(len(partes) == 2,
          f"não removeu o número repetido: {partes}")
    checa(all(p.isdigit() and len(p) == 20 for p in partes),
          f"não normalizou para 20 dígitos: {partes}")
    checa(partes[0] == processo_cnj.so_digitos(PROCESSO),
          "a ordem de chegada não foi preservada — a primeira menção é a que "
          "a pessoa digitou primeiro")
    print("  ok     aceita TRF1 e TJDFT na mesma lista, normaliza e deduplica")


def teste_acompanhar_recusa_numero_que_nao_fecha():
    from nucleo import cadastro as conta

    dv = int(PROCESSO.split("-")[1][:2])
    torto = PROCESSO.replace(f"-{dv:02d}.", f"-{(dv + 1) % 100:02d}.", 1)
    problemas = conta.conferir(linha(numeros_de_processo=torto))
    checa(problemas != [],
          f"aceitou número de acompanhamento com dígito errado ({torto})")
    print("  ok     dígito errado no acompanhamento reprova")


def teste_acompanhar_tem_teto():
    """Teto porque o campo é livre e vem de fora: 200 números numa linha é
    erro de quem digitou ou abuso de quem testou, e nos dois casos a coleta
    seguinte faria 200 consultas de 30 s por causa de uma linha."""
    from nucleo import cadastro as conta

    maximo = conta.MAXIMO_DE_PROCESSOS
    demais = ";".join([PROCESSO] * (maximo + 1))
    checa(conta.conferir(linha(numeros_de_processo=demais)) != [],
          f"aceitou mais de {maximo} números de acompanhamento")
    print(f"  ok     acompanhamento tem teto de {maximo} números")


def teste_numero_do_processo_continua_exigindo_trf1():
    """REGRESSÃO DELIBERADA, e a razão precisa ficar escrita.

    `numero_processo` é o processo da SENTENÇA DE ORIGEM, e é dele que sai o
    juízo da execução (CPC, art. 516, II). O Produto A protocola no TRF1: uma
    sentença do TRF5 se executa no TRF5, e protocolar no TRF1 seria
    incompetência garantida. Então aqui a trava fica.

    Quem quer apenas ACOMPANHAR processo de outro tribunal usa `acompanhar`,
    que aceita os 65. São campos diferentes porque são perguntas diferentes.
    """
    from nucleo import cadastro as conta

    checa(conta.conferir(linha(numero_processo=PROCESSO_OUTRO_TRIBUNAL)) != [],
          "numero_processo deixou de exigir TRF1 — a execução iria para a "
          "vara errada")
    checa(conta.conferir(linha(numeros_de_processo=PROCESSO_OUTRO_TRIBUNAL)) == [],
          "acompanhar devia aceitar outro tribunal")
    print("  ok     numero_processo exige TRF1; acompanhar aceita qualquer um")


def teste_quer_aviso_so_aceita_sim_ou_vazio():
    from nucleo import cadastro as conta

    checa(conta.conferir(linha(quer_aviso="sim")) == [],
          "recusou o opt-in marcado")
    checa(conta.conferir(linha(quer_aviso="")) == [],
          "recusou o opt-in não marcado")
    checa(conta.conferir(linha(quer_aviso="talvez")) != [],
          "aceitou valor que não é sim nem vazio")
    print("  ok     opt-in de aviso aceita só sim ou vazio")


TESTES.extend([
    teste_acompanhar_aceita_qualquer_tribunal_e_nao_repete,
    teste_acompanhar_recusa_numero_que_nao_fecha,
    teste_acompanhar_tem_teto,
    teste_numero_do_processo_continua_exigindo_trf1,
    teste_quer_aviso_so_aceita_sim_ou_vazio,
])

# ------------------------------------------------------------- consulta (B)

def teste_meus_processos_exige_sessao():
    secao("consulta do filiado")
    c = Cenario()
    for cabecalho in ({}, {"Authorization": "Bearer invalido"}):
        r = c.cliente.get("/api/meus-processos", headers=cabecalho)
        checa(r.status_code == 401,
              f"consulta aberta sem sessão válida: {r.status_code}")
    print("  ok     sem sessão válida, 401")


def teste_filiado_so_ve_os_processos_dele():
    """A rota NÃO aceita CPF por parâmetro: ela filtra pelo CPF que abriu a
    sessão. Aceitar parâmetro transformaria a consulta na pesquisa de
    filiação que o portão se recusa a ser."""
    c = Cenario()
    c.escrever_rol("demo-teste", [(CPF, "fulano@exemplo.org"),
                                  (OUTRO_CPF, "outro@exemplo.org")])
    c.cadastrar(CPF, numeros_de_processo=PROCESSO)
    c.cadastrar(OUTRO_CPF, numeros_de_processo=PROCESSO_OUTRO_TRIBUNAL)

    r = c.cliente.get("/api/meus-processos",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    checa(r.status_code == 200, f"não respondeu: {r.status_code} {r.text[:200]}")
    numeros = {p["numero"] for p in r.json()["processos"]}
    meu = processo_cnj.so_digitos(PROCESSO)
    do_outro = processo_cnj.so_digitos(PROCESSO_OUTRO_TRIBUNAL)
    checa(numeros == {meu},
          f"deveria ver só o processo dele; veio {numeros}")
    checa(do_outro not in numeros, "VAZOU o processo do outro filiado")
    print("  ok     o filiado vê só o que é dele")


def teste_consulta_nao_aceita_cpf_por_parametro():
    c = Cenario()
    c.escrever_rol("demo-teste", [(CPF, "fulano@exemplo.org"),
                                  (OUTRO_CPF, "outro@exemplo.org")])
    c.cadastrar(OUTRO_CPF, numeros_de_processo=PROCESSO_OUTRO_TRIBUNAL)
    r = c.cliente.get(f"/api/meus-processos?cpf={OUTRO_CPF}",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    checa(r.status_code == 200, f"não respondeu: {r.status_code}")
    checa(r.json()["processos"] == [],
          f"o parâmetro cpf foi obedecido e vazou: {r.json()}")
    print("  ok     parâmetro cpf é ignorado, não obedecido")


def teste_cadastro_nao_altera_o_rol():
    """Se o filiado pudesse trocar o próprio e-mail, o código de acesso
    viraria enfeite: eu digito o CPF de outra pessoa, ponho o meu e-mail e
    vejo o cadastro dela. O filiado PROPÕE; o sindicato homologa."""
    secao("o e-mail do portão vem do sindicato")
    c = Cenario()
    antes = rol.carregar(c.ent.pasta(c.raiz)).email_de(CPF)
    r = c.cadastrar(CPF, email="invasor@exemplo.org")
    checa(r.status_code == 200, f"o cadastro falhou: {r.status_code} {r.text[:200]}")
    depois = rol.carregar(c.ent.pasta(c.raiz)).email_de(CPF)
    checa(depois == antes,
          f"o rol foi alterado pelo cadastro: {antes} -> {depois}")
    print(f"  ok     o rol seguiu com {antes!r}, não com o e-mail enviado")


def teste_completude_exige_token_de_gestor():
    secao("painel do gestor")
    c = Cenario()
    r = c.cliente.get("/api/entidade/demo-teste/completude")
    checa(r.status_code == 401, f"painel aberto sem autenticação: {r.status_code}")

    # Token legítimo, mas de filiado: não é gestor.
    r = c.cliente.get("/api/entidade/demo-teste/completude",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    checa(r.status_code == 403,
          f"token de filiado abriu o painel do sindicato: {r.status_code}")
    print("  ok     sem token, 401; com token de filiado, 403")


def teste_gestor_ve_o_retrato_da_propria_entidade():
    c = Cenario()
    c.escrever_gestores("demo-teste", [(OUTRO_CPF, "gestor@exemplo.org")])
    c.cadastrar(CPF, numeros_de_processo=PROCESSO, quer_aviso="sim")

    r = c.cliente.get("/api/entidade/demo-teste/completude",
                      headers={"Authorization": f"Bearer {c.token(OUTRO_CPF)}"})
    checa(r.status_code == 200, f"não respondeu: {r.status_code} {r.text[:200]}")
    corpo = r.json()
    retrato = corpo["retrato"]
    # Sem acervo ingerido, quem se cadastrou conta como FORA DO ACERVO — e
    # está certo: o sindicato ainda não mandou a base dele. `tem_acervo`
    # existe para a tela poder dizer isso em vez de mostrar zeros sem
    # explicação.
    checa(corpo["tem_acervo"] is False,
          "disse que tem acervo sem nenhuma ingestão")
    checa(retrato["fora_do_acervo"] == 1,
          f"o cadastro não apareceu: {retrato}")
    checa(retrato["cadastrados"] == 0,
          f"contou como cadastrado alguém que não está no acervo: {retrato}")
    checa(retrato["querem_aviso"] == 1,
          f"opt-in não contado: {retrato}")
    checa(retrato["acompanhando"] == 1 and retrato["processos_acompanhados"] == 1,
          f"acompanhamento não contado: {retrato}")
    checa("manchete" in corpo and corpo["manchete"],
          "o painel veio sem manchete")
    print("  ok     gestor vê o retrato, com manchete e tem_acervo=False")


def teste_gestor_de_uma_entidade_nao_abre_o_painel_de_outra():
    c = Cenario(entidades_extra=(("demo-outra", "Outro Sindicato"),))
    c.escrever_gestores("demo-teste", [(OUTRO_CPF, "gestor@exemplo.org")])
    c.escrever_rol("demo-outra", [(CPF, "fulano@exemplo.org")])
    token = c.token(OUTRO_CPF, apelido="demo-teste")
    r = c.cliente.get("/api/entidade/demo-outra/completude",
                      headers={"Authorization": f"Bearer {token}"})
    checa(r.status_code in (401, 403, 404),
          f"token de demo-teste abriu demo-outra: {r.status_code}")
    print("  ok     token não atravessa entidade")


def teste_gestor_fora_do_rol_de_filiados_recebe_codigo():
    """O gerente do sindicato não é necessariamente filiado. Se o código só
    fosse para quem está em filiados.csv, não haveria como ele entrar."""
    c = Cenario()
    c.escrever_gestores("demo-teste", [(OUTRO_CPF, "gestor@exemplo.org")])
    r = c.cliente.post("/api/acesso/codigo",
                       json={"entidade": "demo-teste", "cpf": OUTRO_CPF})
    checa(r.status_code == 202, f"não emitiu: {r.status_code}")
    checa("codigo_do_ensaio" in r.json(),
          f"gestor fora do rol não recebeu código: {r.json()}")
    print("  ok     gestor recebe código pelo rol de gestores")


TESTES.extend([
    teste_meus_processos_exige_sessao,
    teste_filiado_so_ve_os_processos_dele,
    teste_consulta_nao_aceita_cpf_por_parametro,
    teste_cadastro_nao_altera_o_rol,
    teste_completude_exige_token_de_gestor,
    teste_gestor_ve_o_retrato_da_propria_entidade,
    teste_gestor_de_uma_entidade_nao_abre_o_painel_de_outra,
    teste_gestor_fora_do_rol_de_filiados_recebe_codigo,
])


def teste_painel_diz_o_NOME_de_quem_nao_se_alcanca():
    """A spec pede "a lista nominal de quem precisa ser procurado" (§1).

    CPF é pouco melhor que contagem: o gestor não liga para um número, liga
    para a Carla. O nome está no acervo; não mostrá-lo seria guardar a
    informação útil e entregar a inútil.
    """
    import json as _json

    c = Cenario()
    c.escrever_gestores("demo-teste", [(OUTRO_CPF, "gestor@exemplo.org")])
    pasta = c.ent.pasta(c.raiz)
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "acervo.jsonl").write_text(
        _json.dumps({
            "ingerido_em": "2026-10-29T12:00:00+00:00",
            "pessoas": [{
                "cpf": "24843803480",
                "linha_no_arquivo": 7,
                "campos": {"nome_completo": "CARLA DE EXEMPLO (FICTICIO)",
                           "cpf": "248.438.034-80", "email": ""},
                "achados": [{"coluna": "email", "estado": "FALTA",
                             "detalhe": "sem e-mail o código não tem para onde ir"}],
            }],
        }, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    r = c.cliente.get("/api/entidade/demo-teste/completude",
                      headers={"Authorization": f"Bearer {c.token(OUTRO_CPF)}"})
    checa(r.status_code == 200, f"não respondeu: {r.status_code} {r.text[:200]}")
    lista = r.json().get("inalcancaveis") or []
    checa(len(lista) == 1, f"a lista nominal veio com {len(lista)} item(ns)")
    if lista:
        checa("CARLA" in (lista[0].get("nome") or ""),
              f"veio sem nome: {lista[0]}")
        checa("e-mail" in (lista[0].get("motivo") or ""),
              f"veio sem motivo: {lista[0]}")
    print("  ok     o painel diz o nome, não só o CPF")


TESTES.append(teste_painel_diz_o_NOME_de_quem_nao_se_alcanca)


def teste_cors_permite_o_cabecalho_authorization():
    """ACHADO CONDUZINDO O NAVEGADOR DE VERDADE, em 29/10/2026.

    O portal e o servidor vivem em origens DIFERENTES em produção — o portal
    na Netlify, o servidor na Render. As telas de consulta mandam
    `Authorization: Bearer ...`, e o CORS estava liberando só
    `content-type`: o preflight reprovava e as duas telas não carregavam
    nada. Zero testes Python pegavam isso, porque o TestClient não faz
    preflight de navegador.

    Este teste faz o preflight na mão. É a única defesa que resta contra
    alguém mexer em `allow_headers` e quebrar a consulta de novo.
    """
    c = Cenario(origens=("https://portal.exemplo.org",))
    r = c.cliente.options(
        "/api/meus-processos",
        headers={
            "Origin": "https://portal.exemplo.org",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    checa(r.status_code == 200,
          f"o preflight do navegador reprovou: {r.status_code}")
    permitidos = (r.headers.get("access-control-allow-headers") or "").lower()
    checa("authorization" in permitidos,
          f"Authorization não está entre os cabeçalhos permitidos: "
          f"{permitidos!r} — as telas de consulta não carregariam")
    print("  ok     o preflight aceita Authorization")


TESTES.append(teste_cors_permite_o_cabecalho_authorization)


# ------------------------------------------------- achados da revisão (C1, I5)

def _corpo_comparavel(r):
    """A resposta como quem está de fora a vê: status e corpo."""
    try:
        corpo = dict(r.json())
    except Exception:  # noqa: BLE001
        corpo = {"_texto": r.text}
    # O código do ensaio volta só para quem ESTÁ no rol — é a diferença
    # legítima, e em produção ele não existe. Fora dele, tudo tem de bater.
    corpo.pop("codigo_do_ensaio", None)
    corpo.pop("ensaio", None)
    return r.status_code, corpo


def teste_pedir_codigo_responde_igual_dentro_e_fora_do_rol():
    """C1 — ACHADO NA REVISÃO, reproduzido.

    `gestores.csv` malformado fazia a busca do e-mail do gestor levantar
    ValueError SÓ no ramo em que o CPF não estava em `filiados.csv`. Resultado:
    202 para quem está no rol, 500 para quem não está — um oráculo de filiação
    sindical, sem autenticação, para qualquer CPF. Filiação sindical é dado
    sensível (LGPD, art. 11).

    Este teste é a defesa estrutural que faltava: percorre TODOS os estados dos
    dois arquivos e exige a MESMA resposta para dentro e fora do rol.
    """
    secao("o portão não revela filiação (C1)")
    import csv as _csv

    estados = {
        "sem gestores.csv": None,
        "gestores.csv normal": "cpf,email\n529.982.247-25,g@exemplo.org\n",
        "gestores.csv com ';' (Excel pt-BR)": "cpf;email\n529.982.247-25;g@exemplo.org\n",
        "gestores.csv sem cabeçalho certo": "documento,contato\n529.982.247-25,g@exemplo.org\n",
        "gestores.csv vazio": "",
    }
    for rotulo, conteudo in estados.items():
        c = Cenario()
        caminho = c.ent.pasta(c.raiz) / "gestores.csv"
        if conteudo is None:
            caminho.unlink(missing_ok=True)
        else:
            caminho.parent.mkdir(parents=True, exist_ok=True)
            caminho.write_text(conteudo, encoding="utf-8")

        dentro = _corpo_comparavel(c.cliente.post(
            "/api/acesso/codigo",
            json={"entidade": "demo-teste", "cpf": CPF}))
        fora = _corpo_comparavel(c.cliente.post(
            "/api/acesso/codigo",
            json={"entidade": "demo-teste", "cpf": OUTRO_CPF}))
        checa(dentro == fora,
              f"[{rotulo}] a resposta revela filiação: dentro={dentro} "
              f"fora={fora}")
    print(f"  ok     resposta idêntica em {len(estados)} estados do gestores.csv")


def teste_quem_enviou_o_cadastro_continua_podendo_ler():
    """MEDIDO em 12/11/2026, no navegador: quatro áreas, quatro pedidos de
    código — e o limite é de três por hora. Metade do defeito era daqui:
    "um token, um envio" matava a sessão INTEIRA, e a pessoa que acabava de
    se cadastrar precisava de outro código para ver "de quais ações faço
    parte", que é o que o cadastro promete na última tela.

    O que o uso único protege é o ENVIO: um token vazado substituiria os
    documentos da pessoa à vontade. Ler com ele não dá a quem o achou nada
    que o token ainda não gasto já não desse.
    """
    c = Cenario()
    token = c.token()
    cabecalho = {"Authorization": f"Bearer {token}"}
    r = c.enviar(token, linha(), pacote())
    checa(r.status_code == 200, f"o envio bom falhou: {r.text[:200]}")
    for rota in ("/api/minhas-acoes", "/api/meus-processos",
                 "/api/meu-cadastro"):
        r = c.cliente.get(rota, headers=cabecalho)
        checa(r.status_code == 200,
              f"depois do cadastro, {rota} pede outro código: {r.status_code}")
    r = c.cliente.post("/api/atendimento", headers=cabecalho,
                       json={"pergunta": "Em quais processos eu estou?"})
    checa(r.status_code == 200,
          f"depois do cadastro, o atendimento pede outro código: {r.status_code}")
    r = c.enviar(token, linha(), pacote())
    checa(r.status_code == 401,
          "ler voltou a valer — e ENVIAR de novo com o mesmo token também")
    print("  ok     depois de enviar: a sessão lê, e não envia de novo")


def teste_sair_encerra_a_sessao():
    """O portal é usado no computador da sede, por uma pessoa depois da
    outra. "Sair" tem de matar a sessão NO SERVIDOR: apagar o token só da
    tela deixaria a credencial valendo por quatro horas para quem a achasse.

    E a resposta é a mesma para token que existe e que não existe: a rota
    não pode servir para testar se um token é válido.
    """
    c = Cenario()
    token = c.token()
    cabecalho = {"Authorization": f"Bearer {token}"}
    checa(c.cliente.get("/api/meu-cadastro", headers=cabecalho).status_code
          == 200, "o preparo: a sessão devia valer")
    r = c.cliente.post("/api/acesso/sair", headers=cabecalho)
    checa(r.status_code == 200, f"sair: {r.status_code} {r.text[:120]}")
    checa(c.cliente.get("/api/meu-cadastro", headers=cabecalho).status_code
          == 401, "saiu, e a sessão continua valendo no servidor")
    de_novo = c.cliente.post("/api/acesso/sair", headers=cabecalho)
    inventado = c.cliente.post("/api/acesso/sair",
                               headers={"Authorization": "Bearer nao-existe"})
    sem_nada = c.cliente.post("/api/acesso/sair")
    checa({(x.status_code, x.text) for x in (r, de_novo, inventado, sem_nada)}
          == {(r.status_code, r.text)},
          "a resposta de sair muda conforme o token existe ou não")
    # Sair não é apagar: a pessoa entra de novo com um código novo.
    outro = c.token()
    checa(c.cliente.get("/api/meu-cadastro",
                        headers={"Authorization": f"Bearer {outro}"}
                        ).status_code == 200,
          "depois de sair, um código novo não abriu sessão")
    print("  ok     sair mata a sessão no servidor, e não serve de oráculo")


def _expirar_codigos(c) -> None:
    """Envelhece os códigos vivos, para não esperar 15 minutos no teste."""
    import sqlite3

    from servidor.acesso import ARQUIVO

    cx = sqlite3.connect(c.raiz / ARQUIVO)
    cx.execute("UPDATE codigos SET expira_em = '2000-01-01T00:00:00+00:00' "
               "WHERE usado_em IS NULL")
    cx.commit()
    cx.close()


def teste_falha_de_envio_nao_revela_filiacao():
    """O 502 ERA ALCANÇÁVEL SÓ PARA QUEM ESTÁ NO ROL.

    `pedir_codigo` devolve 202 e para, logo, quando `destino is None` — CPF
    fora dos dois róis. Só depois disso vinha o `correio.enviar`, e o
    `except` dele levantava 502. Ou seja: qualquer falha de entrega era, por
    construção, uma AFIRMAÇÃO de que aquele CPF está no cadastro.

    E não é estado exótico. Em produção o remetente é sempre SMTP, e
    `send_message` levanta quando o relay recusa o destinatário — um e-mail
    velho ou digitado errado numa linha de `filiados.csv`, que é rotina numa
    base de sindicato, dá um 502 permanente e estável para exatamente aquele
    CPF.

    `app.py` abre dizendo: "O QUE A RESPOSTA NUNCA DIZ: se um CPF está ou não
    no rol da entidade." O teste estrutural que existia percorre cinco
    estados do `gestores.csv` — mas nenhum deles passa pelo ramo de ENVIO, e
    era ali que a igualdade caía.
    """
    secao("falha de envio não revela filiação")
    from servidor import remetente as mod_remetente

    original = mod_remetente.ParaArquivo.enviar

    def quebrado(self, *a, **k):
        raise RuntimeError("relay recusou o destinatário")

    mod_remetente.ParaArquivo.enviar = quebrado
    try:
        c = Cenario()
        dentro = _corpo_comparavel(c.cliente.post(
            "/api/acesso/codigo",
            json={"entidade": "demo-teste", "cpf": CPF}))
        fora = _corpo_comparavel(c.cliente.post(
            "/api/acesso/codigo",
            json={"entidade": "demo-teste", "cpf": OUTRO_CPF}))
    finally:
        mod_remetente.ParaArquivo.enviar = original

    checa(dentro == fora,
          f"com o envio falhando, a resposta revela filiação: "
          f"dentro={dentro} fora={fora}")
    checa(dentro[0] == 202,
          f"a falha de envio virou status próprio: {dentro}")
    print("  ok     envio quebrado responde igual dentro e fora do rol")


def teste_terceiro_nao_tranca_o_filiado_fora_do_portao():
    """TRÊS PEDIDOS ANÔNIMOS TIRAVAM UMA PESSOA NOMEADA DO PORTÃO.

    O teto por CPF é contado por `cpf_hash`, e `/api/acesso/codigo` é
    anônima: quem pede não prova relação nenhuma com aquele CPF. Então um
    terceiro gastava a cota de um filiado com três pedidos.

    E o bloqueio era completo, não uma corrida, porque as duas janelas não
    se encaixavam: o código vale 15 minutos e a contagem olha 60. Do minuto
    15 ao 60 a vítima não tinha código válido E não conseguia emitir outro.
    Este portão é a única porta: sem ele a pessoa não envia cadastro, não lê
    o próprio cadastro, não lê as próprias ações nem os próprios processos.

    A regra passa a ser: recusa ENQUANTO existe código vivo — e aí a
    mensagem é verdadeira, porque o código está na caixa de entrada dela.
    Sem código vivo, recusar não protege ninguém e só tranca o dono.
    """
    secao("o teto não tranca o dono do CPF")
    # O teto por ORIGEM fica alto de propósito: o que está sob teste é o
    # teto por CPF, e esbarrar no outro faria o teste falhar por motivo
    # errado — que foi o que aconteceu na primeira tentativa.
    c = Cenario(limite_de_emissoes=3, limite_por_origem=500)

    for _ in range(3):
        c.cliente.post("/api/acesso/codigo",
                       json={"entidade": "demo-teste", "cpf": CPF})

    # Enquanto o código VIVE, recusar é honesto: ela tem um na caixa.
    r = c.cliente.post("/api/acesso/codigo",
                       json={"entidade": "demo-teste", "cpf": CPF})
    checa(r.status_code == 429,
          f"deixou de limitar o volume de e-mail: {r.status_code}")

    # Expirado o código, a vítima TEM de conseguir entrar.
    _expirar_codigos(c)
    r = c.cliente.post("/api/acesso/codigo",
                       json={"entidade": "demo-teste", "cpf": CPF})
    checa(r.status_code == 202,
          f"a pessoa ficou trancada fora do portão sem ter código válido: "
          f"{r.status_code} {r.text[:200]}")

    # E o código tem de SERVIR — 202 com código inútil não é acesso.
    codigo = r.json().get("codigo_do_ensaio")
    checa(bool(codigo), f"202 sem código utilizável: {r.json()}")
    r2 = c.cliente.post("/api/acesso/conferir",
                        json={"entidade": "demo-teste", "cpf": CPF,
                              "codigo": codigo})
    checa(r2.status_code == 200 and r2.json().get("token"),
          f"o código novo não abriu sessão: {r2.status_code} "
          f"{r2.text[:200]}")
    print("  ok     recusa só enquanto há código vivo; o dono sempre entra")


def teste_openapi_nao_fica_aberto_em_producao():
    """O ESQUEMA DA API NÃO É DOCUMENTAÇÃO PÚBLICA DESTE PRODUTO.

    `criar_app` já desligava `docs_url` e `redoc_url`, mas `openapi_url`
    fica em `/openapi.json` por padrão — e ele publica, a um anônimo, a
    lista de rotas, a forma de cada corpo e cada resposta, e os nomes
    internos. Não é vulnerabilidade por si: é o mapa que torna todo o resto
    mais fácil, inclusive enumerar rotas que ninguém divulgou.

    Em MODO ENSAIO continua ligado de propósito: lá não há dado de pessoa, e
    quem está desenvolvendo precisa dele. A diferença entre os dois é o
    ponto do teste — desligar nos dois seria pagar conveniência por nada.
    """
    secao("o esquema da API não é público")
    import tempfile as _tempfile

    from fastapi.testclient import TestClient

    from servidor import entidades as mod_entidades
    from servidor.app import criar_app
    from servidor.config import carregar

    # Em ensaio: continua servindo, porque é ferramenta de quem desenvolve.
    c = Cenario()
    r = c.cliente.get("/openapi.json")
    checa(r.status_code == 200,
          f"o ensaio perdeu o esquema, que é ferramenta de desenvolvimento: "
          f"{r.status_code}")

    # Fora do ensaio: não serve.
    raiz = Path(_tempfile.mkdtemp(prefix="openapi-teste-"))
    _NASCIDOS.append(raiz)
    mod_entidades.Cadastro(raiz).criar("demo-prod", "Demonstração")
    cfg = carregar({
        "PROTOCOL_RAIZ": str(raiz),
        "PROTOCOL_SEGREDO": "segredo-de-teste-com-tamanho-suficiente",
        "PROTOCOL_SMTP_HOST": "smtp.exemplo.invalid",
        "PROTOCOL_SMTP_REMETENTE": "naoresponda@exemplo.invalid",
        "PROTOCOL_REGIAO": "sa-east-1",
        "PROTOCOL_AGENDAR": "0",
    })
    checa(cfg.modo_ensaio is False, "o cenário de produção saiu em ensaio")
    producao = TestClient(criar_app(cfg))
    for rota in ("/openapi.json", "/docs", "/redoc"):
        r = producao.get(rota)
        checa(r.status_code == 404,
              f"{rota} responde {r.status_code} em produção, e devia ser 404")

    # E O QUE O MONITOR PRECISA CONTINUA DE PÉ: desligar o esquema não pode
    # ter derrubado a saúde junto.
    r = producao.get("/saude")
    checa(r.status_code == 200, f"a saúde caiu junto: {r.status_code}")
    print("  ok     esquema servido em ensaio, 404 em produção")


def teste_corpo_grande_e_recusado_antes_de_ser_lido():
    """O TETO DO CORPO NÃO PODE DEPENDER DE UM PROXY QUE NÃO ESTÁ NO REPO.

    Numa requisição `multipart`, o FastAPI precisa ler o corpo INTEIRO para
    montar os parâmetros do handler — e o Starlette, ao ler, derrama cada
    arquivo: até 1 MiB em memória, acima disso num arquivo em `/tmp`. Só
    DEPOIS disso o nosso código roda, e é lá que o token é conferido e que
    os tetos de 25 MB por arquivo e 60 MB por pacote são aplicados.

    A ordem estava errada: quem não tem token nenhum fazia o servidor
    escrever em disco antes de receber o 401. Os tetos existiam e rodavam
    tarde.

    A auditoria classificou isso como dependente da implantação, porque com
    um proxy reverso na frente (o nginx recusa acima de 1 MB por padrão) a
    requisição nem chega. Mas `servidor/__main__.py` sobe o uvicorn direto,
    e uma defesa que mora fora do repositório é a mesma hipótese não medida
    que produziu os outros achados. Então o teto passa a valer aqui.

    O teste exige as DUAS coisas: que o corpo grande seja recusado, e que o
    cadastro normal continue passando — um teto que recusa tudo não é
    defesa, é apagão.
    """
    secao("teto de corpo na aplicação")
    from servidor.config import LIMITE_PACOTE_BYTES

    c = Cenario()

    # 1) Sem token válido E com corpo acima do teto: tem de ser recusado por
    #    TAMANHO, e não chegar a ser lido. Content-Length declarado é o
    #    caminho barato: dá para recusar antes de ler um byte.
    grande = b"x" * (LIMITE_PACOTE_BYTES + 1024)
    r = c.cliente.post(
        "/api/cadastro",
        content=grande,
        headers={"Content-Type": "multipart/form-data; boundary=abc",
                 "Content-Length": str(len(grande))},
    )
    checa(r.status_code == 413,
          f"corpo de {len(grande)} bytes, acima do teto de "
          f"{LIMITE_PACOTE_BYTES}, respondeu {r.status_code} e devia ser 413")

    # 2) E a recusa vem ANTES do token: um anônimo não deve conseguir fazer
    #    o servidor materializar o corpo só para depois levar 401.
    checa("413" in str(r.status_code),
          f"a recusa por tamanho não precedeu a de sessão: {r.status_code}")

    # 3) O cadastro NORMAL continua passando. Sem isto, o teto é apagão.
    r = c.enviar(c.token(CPF), linha(CPF), pacote(CPF))
    checa(r.status_code == 200,
          f"o teto derrubou o cadastro legítimo: {r.status_code} "
          f"{r.text[:200]}")

    # 4) E as rotas pequenas não foram afetadas.
    r = c.cliente.post("/api/acesso/codigo",
                       json={"entidade": "demo-teste", "cpf": CPF})
    checa(r.status_code == 202,
          f"o teto atingiu uma rota que não tem upload: {r.status_code}")
    print("  ok     corpo acima do teto dá 413 antes de ser lido")


def teste_rol_em_latin1_nao_fecha_o_portao():
    """I5 — ACHADO NA REVISÃO.

    `rol.py` abria só com utf-8-sig. A MESMA exportação de Excel que
    `acervo.py` foi ensinado a ler em três encodings derrubava o portão
    inteiro: UnicodeDecodeError vira ValueError, o servidor loga ROL INVÁLIDO
    e devolve 202 para todo mundo. O sindicato veria o painel acender e o
    portal recusar silenciosamente cada filiado.
    """
    c = Cenario()
    caminho = c.ent.pasta(c.raiz) / "filiados.csv"
    caminho.write_bytes(
        f"cpf;email;nome\n{CPF};fulano@exemplo.org;JOSÉ DA CONCEIÇÃO\n"
        .encode("latin-1")
    )
    lista = rol.carregar(c.ent.pasta(c.raiz))
    checa(lista.email_de(CPF) == "fulano@exemplo.org",
          f"rol em latin-1 com ';' não foi lido: {lista.por_cpf}")

    r = c.cliente.post("/api/acesso/codigo",
                       json={"entidade": "demo-teste", "cpf": CPF})
    checa("codigo_do_ensaio" in r.json(),
          "o portão não emitiu código com rol em latin-1 — ele fecharia para "
          "todos os filiados do sindicato")
    print("  ok     rol em latin-1 com ';' abre o portão")


def teste_acompanhar_aceita_20_numeros_formatados():
    """I6 — ACHADO NA REVISÃO.

    O teto era 20*21=420 caracteres, mas o contrato anuncia 20 números e o
    portal mostra o número FORMATADO (25 caracteres). Na prática o campo
    parava perto de 16, e a mensagem culpava o tamanho em caracteres em vez
    da causa.
    """
    from nucleo import cadastro as conta

    maximo = conta.MAXIMO_DE_PROCESSOS
    formatados = ";".join(
        processo_cnj.normalizar(numero("%07d" % (1000 + i), "01", "3400"))
        for i in range(maximo)
    )
    # Formatados de verdade, com pontuação, como o portal exibe.
    bonitos = ";".join(
        processo_cnj.decompor(processo_cnj.so_digitos(n)).formatado
        for n in formatados.split(";")
    )
    problemas = conta.conferir(linha(numeros_de_processo=bonitos))
    checa(problemas == [],
          f"{maximo} números formatados foram recusados: {problemas}")
    print(f"  ok     {maximo} números formatados cabem no campo")


TESTES.extend([
    teste_pedir_codigo_responde_igual_dentro_e_fora_do_rol,
    teste_falha_de_envio_nao_revela_filiacao,
    teste_quem_enviou_o_cadastro_continua_podendo_ler,
    teste_sair_encerra_a_sessao,
    teste_openapi_nao_fica_aberto_em_producao,
    teste_corpo_grande_e_recusado_antes_de_ser_lido,
    teste_terceiro_nao_tranca_o_filiado_fora_do_portao,
    teste_rol_em_latin1_nao_fecha_o_portao,
    teste_acompanhar_aceita_20_numeros_formatados,
])


# ======================================================= minhas ações (7c)
#
# A TELA QUE O CADASTRO PROMETE. O último aviso de `Confirmar.tsx` diz: "a
# gente lê os seus documentos e mostra de quais ações você faz parte e o que
# pode ser feito em cada uma". Até aqui o motor calculava isso e ninguém via.
#
# E o que esta rota NÃO pode fazer é tão importante quanto o que ela faz:
# nenhuma das travas do portão pode ser frouxa por ser "só consulta". É
# consulta de dado sensível de uma pessoa nomeada.


def teste_minhas_acoes_exige_sessao():
    secao("minhas ações")
    c = Cenario()
    for cabecalho in ({}, {"Authorization": "Bearer invalido"}):
        r = c.cliente.get("/api/minhas-acoes", headers=cabecalho)
        checa(r.status_code == 401,
              f"consulta aberta sem sessão válida: {r.status_code}")
    print("  ok     sem sessão válida, 401")


def teste_minhas_acoes_nao_aceita_cpf_por_parametro():
    """Mesma trava de `/api/meus-processos`: aceitar CPF de fora
    transformaria a consulta na pesquisa de filiação que o portão se recusa a
    ser."""
    c = Cenario()
    c.escrever_rol("demo-teste", [(CPF, "fulano@exemplo.org"),
                                  (OUTRO_CPF, "outro@exemplo.org")])
    c.cadastrar(OUTRO_CPF)
    r = c.cliente.get(f"/api/minhas-acoes?cpf={OUTRO_CPF}",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    checa(r.status_code == 200, f"não respondeu: {r.status_code} {r.text[:200]}")
    corpo = r.json()
    checa(corpo["oportunidades"] == [],
          f"o parâmetro cpf foi obedecido e vazou: {corpo}")
    checa(corpo["filiado"] == "",
          f"vazou o nome de quem não abriu a sessão: {corpo['filiado']!r}")
    print("  ok     parâmetro cpf é ignorado, não obedecido")


def teste_entidade_sem_categoria_nao_recebe_veredicto_nem_erro():
    """FAIL-CLOSED, e sem parecer defeito. Um sindicato cuja categoria não
    foi declarada não pode receber o catálogo dos outros — e também não pode
    receber erro 500, que mandaria a pessoa ligar."""
    c = Cenario(categorias=())
    c.cadastrar(CPF)
    r = c.cliente.get("/api/minhas-acoes",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    checa(r.status_code == 200, f"deu erro em vez de resposta: {r.status_code}")
    corpo = r.json()
    checa(corpo["oportunidades"] == [] and corpo["acoes"] == [],
          f"entidade sem categoria recebeu veredicto: {corpo}")
    checa(corpo["categorias"] == [], f"veio {corpo['categorias']}")
    checa(bool(corpo.get("aviso", "").strip()),
          "não explicou por que a lista está vazia")
    print("  ok     sem categoria contratada: lista vazia, com explicação")


def teste_o_filiado_ve_as_acoes_da_categoria_contratada():
    c = Cenario()
    c.cadastrar(CPF)
    r = c.cliente.get("/api/minhas-acoes",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    checa(r.status_code == 200, f"não respondeu: {r.status_code} {r.text[:300]}")
    corpo = r.json()
    checa("GIFA-2006" in [a["id"] for a in corpo["acoes"]],
          f"a ação da categoria contratada não apareceu: {corpo['acoes']}")
    checa("GIFA-2006" in [o["referencia"] for o in corpo["oportunidades"]],
          "a oportunidade da ação não apareceu")
    checa(corpo["filiado"].startswith("FULANA"),
          f"o nome do filiado não veio: {corpo['filiado']!r}")
    checa("auditor-fiscal-receita-federal@" in corpo["catalogo"],
          f"a assinatura do catálogo não veio: {corpo['catalogo']!r}")
    print(f"  ok     {len(corpo['acoes'])} ação(ões), "
          f"{len(corpo['oportunidades'])} oportunidade(s)")


def teste_outra_categoria_nao_ve_a_acao():
    """O isolamento que o exemplo da PFDF/PMDF exige: a ação da GIFA é da
    carreira de Auditor-Fiscal, e um sindicato de outra categoria não a vê."""
    c = Cenario(categorias=("analista-tributario-receita-federal",))
    c.cadastrar(CPF)
    r = c.cliente.get("/api/minhas-acoes",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    checa(r.status_code == 200, f"não respondeu: {r.status_code}")
    corpo = r.json()
    checa("GIFA-2006" not in [a["id"] for a in corpo["acoes"]],
          f"VAZOU a ação de outra categoria: {corpo['acoes']}")
    print("  ok     a ação de outra categoria não aparece")


def teste_nada_homologado_nada_de_PODE():
    """A trava que vem de fora do código: nada nominal sai sem advogado. O
    catálogo em disco tem `homologado = "N"` em tudo, e nenhuma resposta pode
    dizer PODE enquanto for assim."""
    c = Cenario()
    c.cadastrar(CPF)
    r = c.cliente.get("/api/minhas-acoes",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    pode = [o for o in r.json()["oportunidades"] if o["veredicto"] == "PODE"]
    checa(pode == [],
          f"disse PODE com o catálogo não homologado: {pode}")
    print("  ok     catálogo não homologado: nenhum PODE")


def teste_toda_pendencia_chega_com_dono_e_as_tres_chaves():
    """O que faz a tela cortar telefonema. Saco único de pendências é o que
    faz a pessoa ligar para descobrir o que é tarefa dela."""
    from nucleo import pendencia

    c = Cenario()
    c.cadastrar(CPF)
    r = c.cliente.get("/api/minhas-acoes",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    corpo = r.json()
    grupos = corpo["pendencias"]
    checa([g["quem"] for g in grupos] == list(pendencia.DONOS),
          f"as três chaves não vieram na ordem: {[g['quem'] for g in grupos]}")
    for g in grupos:
        checa(bool(g["titulo"]) and bool(g["explicacao"]),
              f"{g['quem']} sem texto para a pessoa ler")
    for o in corpo["oportunidades"]:
        for f in o["falta"]:
            checa(f["quem"] in pendencia.DONOS,
                  f"falta sem dono conhecido na resposta: {f}")
    com_itens = [g["quem"] for g in grupos if g["itens"]]
    checa(bool(com_itens), "nenhuma pendência veio, e o catálogo não está "
                           "homologado — devia haver pelo menos a conferência")
    print(f"  ok     pendências por dono: {', '.join(com_itens)}")


def teste_a_resposta_diz_que_nao_e_parecer():
    """Nada nominal sai sem homologação humana, e a pessoa tem de ler isso na
    própria resposta — não no rodapé de uma página que ela não abriu."""
    c = Cenario()
    c.cadastrar(CPF)
    r = c.cliente.get("/api/minhas-acoes",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    aviso = r.json().get("aviso", "").lower()
    checa("parecer" in aviso, f"a resposta não diz que não é parecer: {aviso!r}")
    checa("escritório" not in aviso and "escritorio" not in aviso,
          f"REGRA ZERO: o aviso do filiado fala de escritório: {aviso!r}")
    print("  ok     a resposta diz que não é parecer")


def teste_quem_nao_tem_cadastro_recebe_lista_vazia_e_nao_erro():
    """Quem passou pelo portão mas ainda não cadastrou existe: é a pessoa que
    entrou para ver antes de enviar. Erro aqui a manda ligar."""
    c = Cenario()
    r = c.cliente.get("/api/minhas-acoes",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    checa(r.status_code == 200, f"deu erro: {r.status_code} {r.text[:200]}")
    corpo = r.json()
    checa(corpo["oportunidades"] == [] and corpo["filiado"] == "",
          f"inventou resposta para quem não cadastrou: {corpo}")
    checa(bool(corpo.get("aviso", "").strip()), "não explicou o vazio")
    print("  ok     sem cadastro: vazio com explicação, não erro")


TESTES.extend([
    teste_minhas_acoes_exige_sessao,
    teste_minhas_acoes_nao_aceita_cpf_por_parametro,
    teste_entidade_sem_categoria_nao_recebe_veredicto_nem_erro,
    teste_o_filiado_ve_as_acoes_da_categoria_contratada,
    teste_outra_categoria_nao_ve_a_acao,
    teste_nada_homologado_nada_de_PODE,
    teste_toda_pendencia_chega_com_dono_e_as_tres_chaves,
    teste_a_resposta_diz_que_nao_e_parecer,
    teste_quem_nao_tem_cadastro_recebe_lista_vazia_e_nao_erro,
])


# ========================================== panorama do sindicato (8)
#
# A MESMA RESPOSTA DO FILIADO, SOMADA. `completude` conta o estado da BASE —
# quem não se alcança, que campo falta —, que é o retrato da primeira semana.
# O panorama responde a pergunta da terceira: "o que eu faço primeiro?".
#
# As travas são as do painel, inteiras: é lista NOMINAL de quem tem o quê, e
# "é só um resumo" não a torna menos sensível.


def teste_panorama_exige_token_de_gestor():
    secao("panorama do sindicato")
    c = Cenario()
    r = c.cliente.get("/api/entidade/demo-teste/panorama")
    checa(r.status_code == 401,
          f"panorama aberto sem autenticação: {r.status_code}")
    r = c.cliente.get("/api/entidade/demo-teste/panorama",
                      headers={"Authorization": f"Bearer {c.token(CPF)}"})
    checa(r.status_code == 403,
          f"token de filiado abriu o panorama: {r.status_code}")
    print("  ok     sem token, 401; com token de filiado, 403")


def teste_panorama_nao_atravessa_entidade():
    c = Cenario(entidades_extra=(("demo-outra", "Outro Sindicato"),))
    c.escrever_gestores("demo-teste", [(OUTRO_CPF, "gestor@exemplo.org")])
    c.escrever_gestores("demo-outra", [(OUTRO_CPF, "gestor@exemplo.org")])
    c.escrever_rol("demo-outra", [(CPF, "fulano@exemplo.org")])
    token = c.token(OUTRO_CPF, apelido="demo-teste")
    r = c.cliente.get("/api/entidade/demo-outra/panorama",
                      headers={"Authorization": f"Bearer {token}"})
    # O MESMO CPF É GESTOR DAS DUAS, e ainda assim a sessão não atravessa:
    # a sessão é de UMA entidade, e quem quer ver a outra entra por ela.
    checa(r.status_code in (401, 403, 404),
          f"sessão de demo-teste abriu o panorama de demo-outra: "
          f"{r.status_code}")
    print("  ok     nem o gestor das duas atravessa com uma sessão só")


def teste_gestor_ve_o_panorama_da_propria_base():
    c = Cenario()
    c.escrever_rol("demo-teste", [(CPF, "fulano@exemplo.org"),
                                  (OUTRO_CPF, "gestor@exemplo.org")])
    c.escrever_gestores("demo-teste", [(OUTRO_CPF, "gestor@exemplo.org")])
    c.cadastrar(CPF)

    r = c.cliente.get("/api/entidade/demo-teste/panorama",
                      headers={"Authorization": f"Bearer {c.token(OUTRO_CPF)}"})
    checa(r.status_code == 200,
          f"não respondeu: {r.status_code} {r.text[:300]}")
    corpo = r.json()
    checa(corpo["pessoas"] == 1, f"contou {corpo['pessoas']} pessoas")
    checa("GIFA-2006" in [a["acao"] for a in corpo["por_acao"]],
          f"a ação da categoria contratada não apareceu: {corpo['por_acao']}")
    checa(bool(corpo["gargalos"]), "nenhum gargalo apurado")
    checa(bool(corpo["manchete"].strip()), "veio sem manchete")
    checa(corpo["leu_documentos"] is False,
          "disse que leu documentos, e o panorama não abre PDF")
    print(f"  ok     {corpo['manchete']}")


def teste_cada_leitor_le_a_frase_escrita_para_ele():
    """T7. O filiado abria "Minhas ações" e lia "esta pessoa consta do
    rol" — a frase do veredicto guardado, na tela de quem ela descreve. E o
    gestor lia, no painel, "O que depende de você" sobre uma pendência que é
    do filiado. Cada leitor passa a ler o texto escrito para ele.

    Este teste não confere a redação — isso é de `testes_dois_publicos.py`.
    Confere que cada ROTA entrega o texto do leitor DELA.
    """
    import re

    terceira = re.compile(r"\besta pessoa\b|\ba pessoa\b|\bdela\b|\bdele\b",
                          re.IGNORECASE)
    c = Cenario()
    c.escrever_rol("demo-teste", [(CPF, "fulano@exemplo.org"),
                                  (OUTRO_CPF, "gestor@exemplo.org")])
    c.escrever_gestores("demo-teste", [(OUTRO_CPF, "gestor@exemplo.org")])
    # Sem responder "já executei?" e "já tenho ação própria?": é o caso com
    # mais frases sobre a pessoa.
    c.cadastrar(CPF, ja_executou="", tem_acao_propria="")
    filiado = {"Authorization": f"Bearer {c.token(CPF)}"}

    corpo = c.cliente.get("/api/minhas-acoes", headers=filiado).json()
    frases = [m for a in corpo["acoes"] for m in a["motivos"]]
    frases += [m for o in corpo["oportunidades"]
               for m in (*o["motivos"], *o["notas"])]
    checa(len(frases) >= 5, f"poucas frases para conferir: {frases}")
    for frase in frases:
        checa(terceira.search(frase) is None,
              f"a tela do FILIADO fala dele em terceira pessoa: {frase!r}")
    # AS AÇÕES TAMBÉM (um mutante sobreviveu aqui: só as oportunidades eram
    # conferidas). Nada homologado, o motivo de cada ação é a homologação —
    # e a redação do guardado fala em "o motor", que o filiado não conhece.
    das_acoes = [m for a in corpo["acoes"] for m in a["motivos"]]
    checa(das_acoes and not any("o motor prepara" in m for m in das_acoes),
          f"as AÇÕES mostram ao filiado a frase do guardado: {das_acoes}")
    checa(any(re.search(r"\bvocê\b|\bseu\b|\bsua\b", f) for f in frases),
          f"nenhuma frase fala com o filiado: {frases}")

    r = c.cliente.post("/api/atendimento", headers=filiado,
                       json={"pergunta": "O que eu posso fazer hoje?"})
    dito = " ".join(r.json().get("resposta", []))
    checa(r.status_code == 200 and terceira.search(dito) is None,
          f"o ATENDIMENTO fala do filiado em terceira pessoa: {dito[:300]!r}")

    painel = c.cliente.get(
        "/api/entidade/demo-teste/panorama",
        headers={"Authorization": f"Bearer {c.token(OUTRO_CPF)}"}).json()
    donos = {g["quem"]: g for g in painel["gargalos"]}
    checa("VOCE" in donos, f"o cenário não tem pendência do filiado: {donos}")
    for g in painel["gargalos"]:
        checa(not re.search(r"\bvocê\b", g["titulo"] + " " + g["explicacao"],
                            re.IGNORECASE),
              f"o PAINEL chama o gestor de você: {g['titulo']!r} / "
              f"{g['explicacao']!r}")
    if "VOCE" in donos:
        checa("filiado" in donos["VOCE"]["titulo"].lower(),
              f"a pendência do filiado, no painel: {donos['VOCE']['titulo']!r}")
    print("  ok     o filiado lê com ele, o gestor lê sobre o filiado")


def teste_os_gargalos_vem_do_maior_para_o_menor_com_dono():
    from nucleo import pendencia

    c = Cenario()
    c.escrever_rol("demo-teste", [(CPF, "a@exemplo.org"),
                                  (OUTRO_CPF, "b@exemplo.org"),
                                  (TERCEIRO_CPF, "c@exemplo.org")])
    c.escrever_gestores("demo-teste", [(TERCEIRO_CPF, "c@exemplo.org")])
    c.cadastrar(CPF)
    c.cadastrar(OUTRO_CPF)

    r = c.cliente.get("/api/entidade/demo-teste/panorama",
                      headers={"Authorization":
                               f"Bearer {c.token(TERCEIRO_CPF)}"})
    gargalos = r.json()["gargalos"]
    quantidades = [g["pessoas"] for g in gargalos]
    checa(quantidades == sorted(quantidades, reverse=True),
          f"não vieram do maior para o menor: {quantidades}")
    for g in gargalos:
        checa(g["quem"] in pendencia.DONOS, f"gargalo sem dono: {g}")
        checa(g["titulo"] and g["explicacao"],
              f"gargalo sem texto para o gestor ler: {g}")
    checa(gargalos[0]["pessoas"] == 2,
          f"o maior gargalo devia segurar as 2 pessoas: {gargalos[0]}")
    print(f"  ok     {len(gargalos)} gargalos, maior com "
          f"{gargalos[0]['pessoas']} pessoas")


def teste_o_panorama_so_mostra_gente_da_propria_entidade():
    """A trava que importa, e ela é NOMINAL: os exemplos trazem nome."""
    c = Cenario(entidades_extra=(("demo-outra", "Outro Sindicato"),))
    c.escrever_rol("demo-teste", [(CPF, "a@exemplo.org"),
                                  (TERCEIRO_CPF, "c@exemplo.org")])
    c.escrever_rol("demo-outra", [(OUTRO_CPF, "b@exemplo.org")])
    c.escrever_gestores("demo-teste", [(TERCEIRO_CPF, "c@exemplo.org")])
    c.cadastrar(CPF, nome_completo="FULANA DAQUI (CADASTRO DE EXEMPLO)")
    c.enviar(c.token(OUTRO_CPF, apelido="demo-outra"),
             linha(OUTRO_CPF, nome_completo="BELTRANO DE FORA (EXEMPLO)"),
             pacote(OUTRO_CPF))

    r = c.cliente.get("/api/entidade/demo-teste/panorama",
                      headers={"Authorization":
                               f"Bearer {c.token(TERCEIRO_CPF)}"})
    corpo = r.json()
    nomes = [n for g in corpo["gargalos"] for n in g["exemplos"]]
    checa(corpo["pessoas"] == 1,
          f"contou gente de outra entidade: {corpo['pessoas']}")
    checa(not any("FORA" in n for n in nomes),
          f"VAZOU nome de outra entidade: {nomes}")
    checa(any("DAQUI" in n for n in nomes),
          f"não trouxe o nome de quem é desta entidade: {nomes}")
    print("  ok     só gente da própria entidade, e com nome")


def teste_entidade_sem_categoria_tem_panorama_vazio_e_nao_erro():
    c = Cenario(categorias=())
    c.escrever_rol("demo-teste", [(CPF, "a@exemplo.org"),
                                  (OUTRO_CPF, "b@exemplo.org")])
    c.escrever_gestores("demo-teste", [(OUTRO_CPF, "b@exemplo.org")])
    c.cadastrar(CPF)
    r = c.cliente.get("/api/entidade/demo-teste/panorama",
                      headers={"Authorization": f"Bearer {c.token(OUTRO_CPF)}"})
    checa(r.status_code == 200, f"deu erro em vez de resposta: {r.status_code}")
    corpo = r.json()
    checa(corpo["por_acao"] == [] and corpo["gargalos"] == [],
          f"entidade sem categoria recebeu panorama: {corpo}")
    checa("categoria" in corpo["manchete"].lower(),
          f"a manchete não explica o vazio: {corpo['manchete']!r}")
    print("  ok     sem categoria: vazio com explicação, não erro")


def teste_quem_entregou_sentenca_nao_e_cobrado_dela_no_painel():
    """O número falso que quase foi dito ao diretor: sem olhar os arquivos
    entregues, "falta a sentença" apareceria para a base inteira."""
    from nucleo import pendencia

    c = Cenario()
    c.escrever_rol("demo-teste", [(CPF, "a@exemplo.org"),
                                  (OUTRO_CPF, "b@exemplo.org")])
    c.escrever_gestores("demo-teste", [(OUTRO_CPF, "b@exemplo.org")])
    # `pacote(com_judicial=True)` manda sentença e certidão junto.
    c.enviar(c.token(CPF), linha(CPF), pacote(CPF, com_judicial=True))

    r = c.cliente.get("/api/entidade/demo-teste/panorama",
                      headers={"Authorization": f"Bearer {c.token(OUTRO_CPF)}"})
    donos = {g["quem"] for g in r.json()["gargalos"]
             if "sentença" in g["o_que"].lower()}
    checa(pendencia.VOCE not in donos,
          f"cobrou a sentença de quem já entregou: {donos}")
    print("  ok     sentença entregue não é cobrada da pessoa")


TESTES.extend([
    teste_panorama_exige_token_de_gestor,
    teste_panorama_nao_atravessa_entidade,
    teste_gestor_ve_o_panorama_da_propria_base,
    teste_cada_leitor_le_a_frase_escrita_para_ele,
    teste_os_gargalos_vem_do_maior_para_o_menor_com_dono,
    teste_o_panorama_so_mostra_gente_da_propria_entidade,
    teste_entidade_sem_categoria_tem_panorama_vazio_e_nao_erro,
    teste_quem_entregou_sentenca_nao_e_cobrado_dela_no_painel,
])


# ------------------------------------------------ o rol que a planilha escreve

NOVO_NO_ROL = "11144477735"


def teste_o_rol_cresce_no_dialeto_que_o_sindicato_mandou():
    """O rol vem do Excel em português: `;`, CRLF, latin-1, colunas a mais
    e em qualquer ordem. Acrescentar em UTF-8 com vírgula quebraria o
    arquivo para quem já estava nele."""
    pasta = Path(tempfile.mkdtemp(prefix="rol-"))
    original = ("matricula;cpf;nome;email\r\n"
                f"7;{CPF_DIGITOS};JOSÉ DA CONCEIÇÃO (CADASTRO DE EXEMPLO);"
                "jose@exemplo.invalid\r\n").encode("latin-1")
    (pasta / rol.ARQUIVO).write_bytes(original)
    checa(rol.acrescentar(pasta, [(NOVO_NO_ROL, "novo@exemplo.invalid")]) == 1,
          "não acrescentou")
    bruto = (pasta / rol.ARQUIVO).read_bytes()
    checa(bruto.startswith(original),
          "as linhas de quem já estava mudaram de bytes")
    checa(bruto.endswith(f";{NOVO_NO_ROL};;novo@exemplo.invalid\r\n".encode()),
          f"a linha nova não está no dialeto do arquivo: {bruto[-60:]!r}")
    lista = rol.carregar(pasta)
    checa(lista.email_de(CPF_DIGITOS) == "jose@exemplo.invalid"
          and lista.email_de(NOVO_NO_ROL) == "novo@exemplo.invalid",
          f"o rol não lê os dois: {lista.por_cpf}")
    # A troca muda SÓ a célula do e-mail, e só na linha da pessoa.
    checa(rol.trocar_email(pasta, CPF_DIGITOS, "ze@exemplo.invalid") == 1, "não trocou")
    lista = rol.carregar(pasta)
    checa(lista.email_de(CPF_DIGITOS) == "ze@exemplo.invalid"
          and lista.email_de(NOVO_NO_ROL) == "novo@exemplo.invalid",
          f"a troca errou a linha: {lista.por_cpf}")
    checa("JOSÉ DA CONCEIÇÃO".encode("latin-1")
          in (pasta / rol.ARQUIVO).read_bytes(),
          "a troca perdeu o latin-1 das outras colunas")
    print("  ok     acrescentar e trocar preservam `;`, CRLF, latin-1 e colunas")


def teste_quem_escreve_o_rol_segura_a_trava():
    """A planilha ACRESCENTA ao rol, o apagamento TIRA do rol, e os dois
    reescrevem o arquivo inteiro. Sem trava, a planilha que leu antes e
    gravou depois devolve ao arquivo a linha de quem acabou de pedir para
    sair — e a varredura de vestígios já tinha dito que não sobrou nada.

    O que se mede: no instante em que cada função vai trocar o arquivo, a
    trava do rol está tomada.
    """
    import fcntl
    import os

    pasta = Path(tempfile.mkdtemp(prefix="rol-"))
    (pasta / rol.ARQUIVO).write_text(
        f"cpf,email\n{CPF_DIGITOS},a@exemplo.invalid\n")
    visto: list[bool] = []

    def tomada() -> bool:
        fd = os.open(pasta / rol.TRAVA, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        finally:
            os.close(fd)

    original = Path.replace

    def espia(self, destino):
        visto.append(tomada())
        return original(self, destino)

    Path.replace = espia
    try:
        rol.acrescentar(pasta, [(NOVO_NO_ROL, "n@exemplo.invalid")])
        rol.trocar_email(pasta, CPF_DIGITOS, "b@exemplo.invalid")
        rol.remover(pasta, NOVO_NO_ROL)
    finally:
        Path.replace = original
    checa(visto == [True, True, True],
          f"o rol foi reescrito sem a trava (acrescentar, trocar, remover): "
          f"{visto}")
    checa(not tomada(), "a trava ficou presa depois da escrita")
    print("  ok     acrescentar, trocar e remover escrevem com a trava tomada")


TESTES.extend([
    teste_o_rol_cresce_no_dialeto_que_o_sindicato_mandou,
    teste_quem_escreve_o_rol_segura_a_trava,
])


# -------------------------------------- o lembrete de pedido que espera

def _lembrar(raiz: Path, entidade: str, destino: str | None):
    import os

    ambiente = {k: v for k, v in os.environ.items()
                if not k.startswith("PROTOCOL_")}
    if destino is not None:
        ambiente["PROTOCOL_EMAIL_DE_QUEM_OPERA"] = destino
    # Em ensaio: fora dele, sem servidor de e-mail a ferramenta se recusa.
    ambiente["PROTOCOL_MODO_ENSAIO"] = "1"
    return subprocess.run(
        [sys.executable, str(RAIZ / "ferramentas" / "avisar_pedidos.py"),
         "--raiz", str(raiz), "--entidade", entidade],
        capture_output=True, text=True, env=ambiente)


def teste_o_lembrete_diario_de_pedido_que_espera():
    """O e-mail da hora pode se perder — correio fora, endereço ainda não
    configurado. O lembrete roda todo dia pelo agendador e repete ENQUANTO
    houver pedido esperando: um pedido esquecido é um filiado sem entrar.

    Sem a quem avisar, e havendo pedido, a ferramenta sai com 1: é o que faz
    o agendador registrar FALHA, e a falha aparecer em `/saude`. Sem pedido,
    sai com 0 e não manda nada — não há o que lembrar.
    """
    from servidor import trocas

    secao("o lembrete de pedido que espera")
    c = Cenario()
    pasta = c.ent.pasta(c.raiz)
    log = c.raiz / "mensagens_enviadas.log"

    r = _lembrar(c.raiz, "demo-teste", "nos@exemplo.invalid")
    checa(r.returncode == 0 and not log.exists(),
          f"sem pedido nenhum, lembrou: {r.returncode} {r.stdout} {r.stderr}")

    trocas.pedir(pasta, cpf=CPF_DIGITOS, de="fulano@exemplo.org",
                 para="outro@exemplo.invalid")
    trocas.pedir(pasta, cpf=NOVO_NO_ROL, de="", para="outro@exemplo.invalid")

    def para(destino: str) -> str:
        """Só as mensagens que foram para este endereço."""
        if not log.exists():
            return ""
        return "".join(m for m in log.read_text(encoding="utf-8").split("=== ")
                       if f"\t{destino}\t" in m)

    r = _lembrar(c.raiz, "demo-teste", None)
    checa(r.returncode == 1 and para("nos@exemplo.invalid") == "",
          f"pedido esperando e NINGUÉM a avisar tem de ser falha: "
          f"{r.returncode} {r.stdout} {r.stderr}")
    checa(CPF_DIGITOS not in r.stdout + r.stderr
          and "fulano@" not in r.stdout + r.stderr,
          "a saída da ferramenta vai para o log do agendador e diz quem é")
    # O DONO do e-mail de antes foi avisado MESMO ASSIM: a mensagem a ele
    # não depende de a nossa caixa estar configurada.
    checa(para("fulano@exemplo.org").count("Pediram a troca") == 1,
          "sem endereço nosso, o dono do e-mail deixou de ser avisado")

    r = _lembrar(c.raiz, "demo-teste", "nos@exemplo.invalid")
    texto = para("nos@exemplo.invalid")
    checa(r.returncode == 0 and texto,
          f"o lembrete não saiu: {r.returncode} {r.stdout} {r.stderr}")
    checa(para("fulano@exemplo.org").count("Pediram a troca") == 1,
          "o lembrete do dia seguinte avisou o dono DE NOVO")
    checa("1 troca" in texto and "1 entrada" in texto
          and "demo-teste" in texto,
          f"o lembrete não diz quantos nem onde: {texto}")
    for dado in (CPF_DIGITOS, NOVO_NO_ROL, "fulano@exemplo.org",
                 "outro@exemplo.invalid"):
        checa(dado not in texto,
              f"O LEMBRETE LEVA DADO DE FILIADO PARA A CAIXA DE E-MAIL: {dado}")

    # Decididos os dois, não há mais o que lembrar.
    trocas.recusar(pasta, CPF_DIGITOS)
    trocas.recusar(pasta, NOVO_NO_ROL)
    antes = log.read_text(encoding="utf-8")
    r = _lembrar(c.raiz, "demo-teste", "nos@exemplo.invalid")
    checa(r.returncode == 0 and log.read_text(encoding="utf-8") == antes,
          "lembrou de pedido que já foi decidido")

    # A FUNÇÃO, sem a ferramenta na frente: sem pedido, ela mesma não manda
    # nada. A ferramenta e a rota conferem antes de chamar — e é por isso
    # que a conferência DELA só se prova chamando direto.
    class Espia:
        chamadas = 0

        def enviar_mensagem(self, destino, assunto, corpo):
            Espia.chamadas += 1

    n = trocas.avisar_quem_opera(
        pasta, apelido="demo-teste", nome="Sindicato de Teste", raiz=c.raiz,
        correio=Espia(), destino="nos@exemplo.invalid")
    checa(n == 0 and Espia.chamadas == 0,
          f"sem pedido esperando, a função mandou e-mail: {n}, "
          f"{Espia.chamadas} chamada(s)")
    print("  ok     lembra enquanto espera; sem a quem avisar, falha; sem pedido, cala")


def teste_o_lembrete_e_tarefa_do_agendador():
    from servidor import agenda
    from servidor.config import carregar

    checa("pedidos" in agenda.TAREFAS,
          f"o lembrete não é tarefa do agendador: {agenda.TAREFAS}")
    cfg = carregar({"PROTOCOL_RAIZ": "dados_portal",
                    "PROTOCOL_MODO_ENSAIO": "1"})
    checa("pedidos" in agenda.tarefas_padrao(cfg),
          "a tarefa `pedidos` não está ligada a ferramenta nenhuma")
    print("  ok     `pedidos` é tarefa do agendador, e está ligada")


def teste_o_endereco_de_quem_opera_na_configuracao():
    """Endereço torto é erro de quem sobe o servidor, e tem de aparecer NA
    SUBIDA — não no dia em que o primeiro pedido não chegar a ninguém.
    Ausente não impede subir: avisa, em voz alta."""
    from servidor.config import ConfiguracaoInvalida, carregar

    base = {"PROTOCOL_RAIZ": "dados_portal", "PROTOCOL_MODO_ENSAIO": "1"}
    cfg = carregar({**base, "PROTOCOL_EMAIL_DE_QUEM_OPERA":
                    " nos@exemplo.invalid "})
    checa(cfg.email_de_quem_opera == "nos@exemplo.invalid",
          f"não leu o endereço: {cfg.email_de_quem_opera!r}")
    try:
        carregar({**base, "PROTOCOL_EMAIL_DE_QUEM_OPERA": "sem-arroba"})
        checa(False, "endereço torto de quem opera passou na subida")
    except ConfiguracaoInvalida:
        pass
    cfg = carregar(base)
    checa(cfg.email_de_quem_opera == ""
          and any("PROTOCOL_EMAIL_DE_QUEM_OPERA" in a for a in cfg.avisos),
          f"sem endereço, a subida não avisa: {cfg.avisos}")
    print("  ok     endereço torto não sobe; ausente sobe avisando")


def teste_o_aviso_ao_dono_nao_reescreve_quem_pediu_para_sair():
    """REVISÃO DE 02/12/2026. O aviso de troca mandava o e-mail e depois
    anotava "dono avisado" com o CPF e o e-mail pedido — sem olhar de novo.
    Quem pedisse apagamento durante o envio voltava ao arquivo."""
    from servidor import trocas

    c = Cenario()
    pasta = c.ent.pasta(c.raiz)
    trocas.pedir(pasta, cpf=CPF_DIGITOS, de="fulano@exemplo.org",
                 para="pedido@exemplo.invalid")

    class ApagaNoMeio:
        def enviar_mensagem(self, destino, assunto, corpo):
            trocas.remover_pessoa(pasta, CPF_DIGITOS)

    trocas.avisar_donos(pasta, nome="Sindicato de Teste", correio=ApagaNoMeio())
    texto = (pasta / trocas.ARQUIVO).read_text("utf-8") if (pasta / trocas.ARQUIVO).exists() else ""
    checa(CPF_DIGITOS not in texto and "pedido@exemplo.invalid" not in texto,
          "O CPF DE QUEM PEDIU PARA SAIR VOLTOU AO ARQUIVO pelo aviso de troca")
    print("  ok     o aviso de troca não reescreve quem saiu durante o envio")


def teste_o_aviso_ao_dono_nunca_vai_para_o_endereco_pedido():
    """O aviso ao dono vai para o e-mail que o PORTÃO tem hoje. Quando não
    há nenhum — a pessoa saiu do acesso com a troca ainda pedida, ou é uma
    entrada nova segurada —, a resposta é não mandar. Mandar para o
    endereço PEDIDO seria avisar justamente quem fez o pedido, se ele for
    indevido."""
    from servidor import trocas

    c = Cenario()
    pasta = c.ent.pasta(c.raiz)
    enviados: list[str] = []

    class Espia:
        def enviar_mensagem(self, destino, assunto, corpo):
            enviados.append(destino)

    trocas.pedir(pasta, cpf=CPF_DIGITOS, de="fulano@exemplo.org",
                 para="pedido@exemplo.invalid")
    trocas.pedir(pasta, cpf=NOVO_NO_ROL, de="", para="pedido@exemplo.invalid")
    rol.remover(pasta, CPF_DIGITOS)
    resultado = trocas.avisar_donos(pasta, nome="Sindicato de Teste",
                                    correio=Espia())
    checa(enviados == [] and resultado == (0, 0),
          f"o aviso ao dono foi para um endereço que não é o do portão: "
          f"{enviados} {resultado}")
    print("  ok     sem e-mail no portão, o aviso ao dono não vai a lugar nenhum")


def teste_a_caixa_e_o_dominio_de_um_endereco():
    """As duas perguntas que a regra de entrada faz a um endereço: em que
    CAIXA ele cai, e de que DONO é o domínio.

    Os dois erram para o lado de JUNTAR. Juntar demais segura uma entrada
    que alguém confere; separar demais deixa uma caixa receber o código de
    várias pessoas.
    """
    secao("a caixa e o domínio de um endereço")
    for a, b in (
        ("joana+boleto@exemplo.invalid", "joana@exemplo.invalid"),
        ("Joana@Exemplo.Invalid", "joana@exemplo.invalid"),
        # No Gmail o ponto não distingue caixa, e googlemail é o mesmo.
        ("j.o.ana+x@GoogleMail.com", "joana@gmail.com"),
    ):
        checa(rol.caixa(a) == rol.caixa(b), f"{a} e {b} são a mesma caixa")
    # Fora do Gmail o ponto DISTINGUE: juntar aqui seria inventar regra.
    checa(rol.caixa("a.b@exemplo.invalid") != rol.caixa("ab@exemplo.invalid"),
          "o ponto foi ignorado fora do Gmail")
    for endereco, dominio in (
        ("x@mail.exemplo.com", "exemplo.com"),
        ("x@a.b.exemplo.com.br", "exemplo.com.br"),
        ("x@rfb.gov.br", "rfb.gov.br"),
        ("x@Exemplo.ORG.BR", "exemplo.org.br"),
        # Categoria que não está na lista: junta pela categoria inteira.
        ("x@loja.floripa.br", "floripa.br"),
    ):
        checa(rol.dominio_registravel(endereco) == dominio,
              f"{endereco}: {rol.dominio_registravel(endereco)!r}, "
              f"esperava {dominio!r}")
    checa("gmail.com" in rol.PROVEDORES_COMUNS
          and "exemplo.invalid" not in rol.PROVEDORES_COMUNS,
          "a lista de provedores comuns está errada")
    print("  ok     +etiqueta e ponto do Gmail juntam; subdomínio junta")


def teste_o_atendimento_entende_as_perguntas_de_sempre():
    """O atendimento NÃO é um modelo de linguagem — dado de filiado não vai
    para modelo de linguagem, e essa é regra da casa. Ele reconhece as
    perguntas que o filiado faz por telefone, pelas palavras, e responde com
    o que as telas já dizem. O que não reconhece, diz que não entendeu: não
    chuta um assunto."""
    from nucleo import atendimento

    secao("o atendimento automático")
    casos = {
        "em quais processos eu estou inscrito?": "processos",
        "Quais ações eu faço parte": "processos",
        "mudou alguma coisa no meu processo?": "novidades",
        "teve andamento? alguma novidade": "novidades",
        "meus documentos estão certos?": "documentos",
        "vocês receberam minha sentença": "documentos",
        "o que falta eu fazer": "falta",
        "tem alguma pendência minha?": "falta",
        "eu tenho direito a receber?": "direitos",
        "posso executar": "direitos",
        "quanto eu vou receber": "valor",
        "qual o valor": "valor",
        "meus dados estão atualizados? quero trocar meu e-mail": "dados",
        "bom dia": "ajuda",
        "o que você faz?": "ajuda",
        "qual a previsão do tempo": "nao_entendi",
        "": "ajuda",
    }
    for pergunta, esperado in casos.items():
        checa(atendimento.entender(pergunta) == esperado,
              f"{pergunta!r}: entendeu {atendimento.entender(pergunta)!r}, "
              f"esperava {esperado!r}")
    print("  ok     reconhece as perguntas de sempre, e diz quando não entende")


def teste_o_servidor_entrega_o_portal_no_mesmo_endereco():
    """Um webapp num endereço só: o servidor entrega as páginas E a API.
    A rota da API tem de continuar sendo da API — um arquivo estático não
    pode ficar na frente de `/saude` nem de `/api/...`."""
    from fastapi.testclient import TestClient

    from servidor.app import criar_app
    from servidor.config import ConfiguracaoInvalida, carregar

    raiz = Path(tempfile.mkdtemp(prefix="estatico-"))
    _NASCIDOS.append(raiz)
    portal = raiz / "portal"
    portal.mkdir()
    (portal / "index.html").write_text("<!doctype html><title>PORTAL-DE-TESTE</title>")
    base = {"PROTOCOL_MODO_ENSAIO": "1", "PROTOCOL_RAIZ": str(raiz / "dados")}
    cliente = TestClient(criar_app(carregar(
        {**base, "PROTOCOL_PORTAL_ESTATICO": str(portal)})))
    r = cliente.get("/")
    checa(r.status_code == 200 and "PORTAL-DE-TESTE" in r.text,
          f"o servidor não entrega a página do portal: {r.status_code}")
    r = cliente.get("/saude")
    checa(r.status_code == 200 and "ok" in r.json(),
          "o portal estático ficou na frente da rota de saúde")
    r = cliente.post("/api/acesso/codigo", json={"entidade": "x", "cpf": "1"})
    checa(r.headers["content-type"].startswith("application/json"),
          "o portal estático ficou na frente da API")
    try:
        carregar({**base, "PROTOCOL_PORTAL_ESTATICO": str(raiz / "nao-existe")})
        checa(False, "pasta de portal que não existe passou na subida")
    except ConfiguracaoInvalida:
        pass
    sem = TestClient(criar_app(carregar(base)))
    checa(sem.get("/").status_code == 404,
          "sem a variável, o servidor entregou página de algum lugar")
    print("  ok     páginas e API no mesmo endereço, sem uma tapar a outra")


TESTES.extend([
    teste_o_atendimento_entende_as_perguntas_de_sempre,
    teste_o_servidor_entrega_o_portal_no_mesmo_endereco,
    teste_a_caixa_e_o_dominio_de_um_endereco,
    teste_o_aviso_ao_dono_nunca_vai_para_o_endereco_pedido,
    teste_o_lembrete_diario_de_pedido_que_espera,
    teste_o_lembrete_e_tarefa_do_agendador,
    teste_o_endereco_de_quem_opera_na_configuracao,
])


def teste_a_saude_denuncia_o_envio_de_email_parado():
    """Visto ao ensaiar a implantação: o servidor de e-mail recusava, a
    pessoa lia "código enviado" e nada chegava — e `/saude` dizia `ok`.
    Quem tem de ficar sabendo é quem opera.

    MAS NÃO O ANÔNIMO. A auditoria de 16/11 mostrou o furo da primeira
    versão: uma entrega só é tentada para CPF que ESTÁ no rol, então uma
    palavra pública que muda com o resultado de UMA entrega diz a quem pede
    um código para um CPF alheio se aquele CPF é filiado. A entrega só
    aparece para quem manda a chave do monitor; sem ela, a saúde mostra só
    a conferência da conexão, que não depende de quem pede."""
    secao("o envio de e-mail parado aparece na saúde — para o monitor")
    from fastapi.testclient import TestClient

    from servidor import remetente
    from servidor.app import criar_app
    from servidor.config import ConfiguracaoInvalida, carregar

    chave = "chave-do-monitor-de-teste-0123456789"
    c = Cenario()
    base = {"PROTOCOL_MODO_ENSAIO": "1", "PROTOCOL_RAIZ": str(c.raiz),
            "PROTOCOL_EMISSOES_POR_CPF_HORA": "50",
            "PROTOCOL_EMISSOES_POR_ORIGEM_HORA": "500"}
    cliente = TestClient(criar_app(carregar(
        {**base, "PROTOCOL_CHAVE_DO_MONITOR": chave})))
    monitor = {"Authorization": f"Bearer {chave}"}

    def publico():
        d = cliente.get("/saude").json()
        return {k: d.get(k) for k in ("ok", "envio", "entrega")}

    cliente.get("/saude")          # dispara a conferência da conexão
    import time as _t
    for _ in range(40):
        if publico()["envio"] != "conferindo":
            break
        _t.sleep(0.05)
    antes = publico()
    checa(antes["ok"] is True and antes["envio"] == "ok"
          and antes["entrega"] is None,
          f"saúde anônima inesperada antes de qualquer falha: {antes}")

    original = remetente.ParaArquivo.enviar

    def fora_do_ar(self, *a, **k):
        raise ConnectionRefusedError("servidor de e-mail fora do ar")

    remetente.ParaArquivo.enviar = fora_do_ar
    try:
        r = cliente.post("/api/acesso/codigo",
                         json={"entidade": "demo-teste", "cpf": CPF})
    finally:
        remetente.ParaArquivo.enviar = original
    checa(r.status_code == 202,
          f"a falha de envio mudou a resposta a quem pede: {r.status_code}")

    # O ANÔNIMO NÃO VÊ DIFERENÇA NENHUMA: é isso que fecha o oráculo.
    checa(publico() == antes,
          f"a saúde ANÔNIMA mudou depois de uma entrega falhar — quem pediu "
          f"o código ficou sabendo que o CPF está no rol: {antes} -> "
          f"{publico()}")
    # O MONITOR, COM A CHAVE, VÊ.
    visto = cliente.get("/saude", headers=monitor).json()
    checa(visto["ok"] is False and visto.get("entrega") == "falhando",
          f"com a chave do monitor, a entrega parada não aparece: {visto}")
    cru = json.dumps(visto)
    checa("fulano@" not in cru and CPF_DIGITOS not in cru
          and "fora do ar" not in cru,
          f"a saúde publicou detalhe da falha: {cru}")
    # Chave errada é anônimo — e a resposta é a do anônimo, sem erro que
    # sirva para testar chave.
    errada = cliente.get("/saude",
                         headers={"Authorization": "Bearer " + "x" * 36})
    checa(errada.status_code == 200 and "entrega" not in errada.json(),
          f"chave errada viu a entrega: {errada.status_code} {errada.text[:120]}")

    cliente.post("/api/acesso/codigo",
                 json={"entidade": "demo-teste", "cpf": CPF})
    volta = cliente.get("/saude", headers=monitor).json()
    checa(volta["ok"] is True and volta.get("entrega") == "ok",
          f"o envio voltou e a saúde do monitor não: {volta}")

    # SEM CHAVE CONFIGURADA, ninguém vê a entrega — nem com cabeçalho.
    sem = TestClient(criar_app(carregar(base)))
    checa("entrega" not in sem.get("/saude", headers=monitor).json(),
          "sem chave configurada, um cabeçalho qualquer abriu a entrega")
    # E chave curta não sobe: uma chave adivinhável é o oráculo de volta.
    try:
        carregar({**base, "PROTOCOL_CHAVE_DO_MONITOR": "curta"})
        checa(False, "chave do monitor de 5 caracteres passou na subida")
    except ConfiguracaoInvalida:
        pass
    print("  ok     entrega parada: só o monitor com a chave vê")


def teste_o_segredo_curto_nao_sobe():
    """Do segredo derivam os marcadores do portão. Um caractere passava
    (auditoria de segurança, item em aberto — e listado num documento que
    ficou público)."""
    from servidor.config import ConfiguracaoInvalida, carregar

    raiz = Path(tempfile.mkdtemp(prefix="portal-teste-"))
    _NASCIDOS.append(raiz)
    base = {"PROTOCOL_RAIZ": str(raiz),
            "PROTOCOL_SMTP_HOST": "smtp.exemplo.invalid",
            "PROTOCOL_SMTP_REMETENTE": "naoresponda@exemplo.invalid",
            "PROTOCOL_REGIAO": "sa-east-1", "PROTOCOL_AGENDAR": "0"}
    for curto in ("x", "segredo", "a" * 23):
        try:
            carregar({**base, "PROTOCOL_SEGREDO": curto})
            checa(False, f"segredo de {len(curto)} caractere(s) passou")
        except ConfiguracaoInvalida:
            pass
    carregar({**base, "PROTOCOL_SEGREDO": "a1" * 12})   # 24: passa
    print("  ok     segredo curto não sobe")


def teste_as_respostas_levam_os_cabecalhos_de_protecao():
    """Na implantação quem põe estes cabeçalhos é o Caddy — e a
    demonstração hospedada não tem Caddy na frente: medido em 16/11, o link
    público respondia sem nenhum. O servidor passa a mandar os que não
    dependem de onde ele está. E, em demonstração, pede para não ser
    indexado: demo não é para aparecer em busca."""
    from fastapi.testclient import TestClient

    from servidor import entidades as mod_entidades
    from servidor.app import criar_app
    from servidor.config import carregar

    c = Cenario()
    for rota in ("/saude", "/api/entidade/demo-teste", "/api/nao-existe"):
        h = c.cliente.get(rota).headers
        checa(h.get("x-content-type-options") == "nosniff"
              and h.get("x-frame-options") == "DENY"
              and h.get("referrer-policy") == "no-referrer",
              f"{rota}: faltam cabeçalhos de proteção: {dict(h)}")
        checa("noindex" in h.get("x-robots-tag", ""),
              f"{rota}: a demonstração não pede para ficar fora das buscas")
    raiz = Path(tempfile.mkdtemp(prefix="portal-teste-"))
    _NASCIDOS.append(raiz)
    mod_entidades.Cadastro(raiz).criar("demo-prod", "Demonstração")
    producao = TestClient(criar_app(carregar({
        "PROTOCOL_RAIZ": str(raiz),
        "PROTOCOL_SEGREDO": "segredo-de-teste-com-tamanho-suficiente",
        "PROTOCOL_SMTP_HOST": "smtp.exemplo.invalid",
        "PROTOCOL_SMTP_REMETENTE": "naoresponda@exemplo.invalid",
        "PROTOCOL_REGIAO": "sa-east-1", "PROTOCOL_AGENDAR": "0"})))
    h = producao.get("/saude").headers
    checa(h.get("x-frame-options") == "DENY", "produção sem X-Frame-Options")
    checa("x-robots-tag" not in h,
          "fora da demonstração o servidor mandou noindex: o portal de "
          "verdade tem de poder ser achado")
    print("  ok     cabeçalhos de proteção em toda resposta")


TESTES.extend([
    teste_a_saude_denuncia_o_envio_de_email_parado,
    teste_o_segredo_curto_nao_sobe,
    teste_as_respostas_levam_os_cabecalhos_de_protecao,
])


def teste_os_acessos_da_demonstracao_so_saem_em_ensaio():
    """Visto na primeira demonstração hospedada: a pessoa abria o portal,
    clicava em "Começar", a tela pedia um CPF — e ela não tinha como saber
    qual. Os CPFs fictícios estavam no terminal de quem subiu a demo.

    Em ensaio, a entidade de demonstração pode dizer na tela com que CPF
    entrar. FORA do ensaio isso nunca sai, nem com o arquivo no lugar: seria
    publicar CPF a quem não tem sessão."""
    secao("os acessos da demonstração aparecem — e só em ensaio")
    from fastapi.testclient import TestClient

    from servidor import entidades as mod_entidades
    from servidor.app import criar_app
    from servidor.config import carregar

    acessos = [{"quem": "Gestor do sindicato", "cpf": "00000900184",
                "area": "painel"},
               {"quem": "Filiado com processo", "cpf": "00000910490",
                "area": "cadastro"}]
    c = Cenario()
    arquivo = c.raiz / "demo-teste" / "acessos_da_demonstracao.json"
    corpo = c.cliente.get("/api/entidade/demo-teste").json()
    checa("acessos_da_demonstracao" not in corpo,
          f"sem o arquivo, inventou acessos: {corpo}")
    arquivo.write_text(json.dumps(acessos), encoding="utf-8")
    corpo = c.cliente.get("/api/entidade/demo-teste").json()
    checa(corpo.get("acessos_da_demonstracao") == acessos,
          f"em ensaio, os acessos não vieram: {corpo}")

    # Arquivo estragado não derruba a página de entrada.
    arquivo.write_text("{isto não é json", encoding="utf-8")
    r = c.cliente.get("/api/entidade/demo-teste")
    checa(r.status_code == 200
          and "acessos_da_demonstracao" not in r.json(),
          f"arquivo estragado: {r.status_code} {r.text[:120]}")
    # Nem o que não tem a forma certa (um CPF que não é só dígitos).
    arquivo.write_text(json.dumps([{"quem": "x", "cpf": "<b>1</b>",
                                    "area": "painel"}]), encoding="utf-8")
    checa("acessos_da_demonstracao"
          not in c.cliente.get("/api/entidade/demo-teste").json(),
          "publicou um acesso que não tem forma de CPF")

    # FORA DO ENSAIO: o mesmo arquivo, e nada sai.
    raiz = Path(tempfile.mkdtemp(prefix="portal-teste-"))
    _NASCIDOS.append(raiz)
    mod_entidades.Cadastro(raiz).criar("demo-prod", "Demonstração")
    (raiz / "demo-prod").mkdir(parents=True, exist_ok=True)
    (raiz / "demo-prod" / "acessos_da_demonstracao.json").write_text(
        json.dumps(acessos), encoding="utf-8")
    producao = TestClient(criar_app(carregar({
        "PROTOCOL_RAIZ": str(raiz),
        "PROTOCOL_SEGREDO": "segredo-de-teste-com-tamanho-suficiente",
        "PROTOCOL_SMTP_HOST": "smtp.exemplo.invalid",
        "PROTOCOL_SMTP_REMETENTE": "naoresponda@exemplo.invalid",
        "PROTOCOL_REGIAO": "sa-east-1",
        "PROTOCOL_AGENDAR": "0",
    })))
    r = producao.get("/api/entidade/demo-prod")
    checa("acessos_da_demonstracao" not in r.text and "00000900184" not in r.text,
          f"FORA do ensaio o servidor publicou CPF de acesso: {r.text[:200]}")
    print("  ok     acessos na tela em ensaio; fora dele, nunca")


TESTES.extend([
    teste_os_acessos_da_demonstracao_so_saem_em_ensaio,
])


def teste_o_proto_do_gestor_entende_as_perguntas_da_diretoria():
    """O Proto também responde ao gestor do sindicato. As perguntas são as
    da diretoria — quantos são, com quantos consigo falar, o que resolvo
    primeiro — e a regra é a mesma do filiado: reconhece PELAS PALAVRAS,
    numa lista fechada, e o que não reconhece diz que não entendeu."""
    from nucleo import atendimento_do_gestor as proto

    secao("o Proto do gestor")
    casos = {
        "Quantos filiados estão na base?": "base",
        "quantas pessoas eu tenho no acervo": "base",
        "Com quantos eu não consigo falar?": "contato",
        "quantos estão sem contato": "contato",
        "Quantos já entraram no portal?": "portal",
        "quantos filiados ainda não se cadastraram": "portal",
        "Quantos documentos esperam leitura?": "leitura",
        "tem documento para eu ler?": "leitura",
        "O que resolver primeiro?": "primeiro",
        "por onde eu começo": "primeiro",
        "quais são as pendências da base": "pendencias",
        "o que depende do tribunal": "pendencias",
        "Quantos já podem fazer alguma coisa?": "podem",
        "quantos têm sentença pronta para cobrar": "podem",
        "Como envio a planilha?": "envios",
        "onde eu mando o rol de substituídos": "envios",
        "como atendo um pedido de apagamento": "envios",
        "quanto o sindicato vai receber": "valor",
        "qual o valor total das ações": "valor",
        "bom dia": "ajuda",
        "": "ajuda",
        "qual a previsão do tempo": "nao_entendi",
    }
    for pergunta, esperado in casos.items():
        checa(proto.entender(pergunta) == esperado,
              f"{pergunta!r}: entendeu {proto.entender(pergunta)!r}, "
              f"esperava {esperado!r}")
    # Toda sugestão que ele oferece é uma pergunta que ele entende.
    for sugestao in proto.SUGESTOES:
        checa(proto.entender(sugestao) not in ("nao_entendi", "ajuda"),
              f"oferece {sugestao!r} e não a entende")

    # AS FRASES SAEM DOS NÚMEROS QUE RECEBE, e de mais nada.
    completude = {"manchete": "Você tem 42 filiados no acervo.",
                  "retrato": {"total": 42, "inalcancaveis": 7,
                              "cadastrados": 19, "sem_cadastro": 23,
                              "falta_por_campo": {"email": 5}}}
    panorama = {"manchete": "42 pessoa(s) na base.", "aptos": 0,
                "por_acao": [{"rotulo": "Ação X", "participam": 30,
                              "indeterminados": 12}],
                "gargalos": [
                    {"quem": "VOCE", "o_que": "enviar a sentença",
                     "pessoas": 40, "onde": "",
                     "exemplos": ["FULANA DE TAL (CADASTRO DE EXEMPLO)"]},
                    {"quem": "CONFERENCIA", "o_que": "o rol de substituídos",
                     "pessoas": 35, "onde": "rol-de-substituidos",
                     "exemplos": ["FULANA DE TAL (CADASTRO DE EXEMPLO)"]},
                ],
                "aguardando_leitura": {"documentos": 3, "pessoas": 2,
                                       "ilegiveis": 0, "sem_banco": False}}
    dados = {"completude": completude, "panorama": panorama}
    contato = " ".join(proto.responder("contato", **dados))
    checa("7" in contato and "Filiados" in contato,
          f"contato: não diz quantos, ou onde está a lista: {contato}")
    portal_ = " ".join(proto.responder("portal", **dados))
    checa("19" in portal_ and "23" in portal_, f"portal: {portal_}")
    leitura = " ".join(proto.responder("leitura", **dados))
    checa("3" in leitura and "Documentos para ler" in leitura,
          f"leitura: {leitura}")
    primeiro = " ".join(proto.responder("primeiro", **dados))
    checa("o rol de substituídos" in primeiro and "35" in primeiro,
          "o que resolver primeiro tem de ser o maior que o SINDICATO "
          f"destrava, não o maior da base: {primeiro}")
    checa("enviar a sentença" not in primeiro.split(".")[0],
          f"apontou como primeiro o que depende do filiado: {primeiro}")
    # NOME DE GENTE NÃO ENTRA NA CONVERSA: é contagem, e a lista fica na aba.
    for assunto in proto.ASSUNTOS:
        texto = " ".join(proto.responder(assunto, **dados))
        checa("FULANA" not in texto,
              f"o Proto do gestor escreveu nome de filiado ({assunto})")
    # SEM SABER, NÃO DIZ ZERO.
    sem = {"completude": completude,
           "panorama": {**panorama, "aguardando_leitura": {
               "documentos": 0, "pessoas": 0, "ilegiveis": 0,
               "sem_banco": True}}}
    leitura = " ".join(proto.responder("leitura", **sem))
    checa("não" in leitura.lower() and "nenhum documento" not in leitura.lower(),
          f"sem banco, disse que não há nada para ler: {leitura}")
    valor = " ".join(proto.responder("valor", **dados))
    checa("não calculamos" in valor.lower() and "R$" not in valor,
          f"valor: {valor}")
    print("  ok     entende as perguntas da diretoria, conta e não nomeia")


TESTES.extend([
    teste_o_proto_do_gestor_entende_as_perguntas_da_diretoria,
])


def teste_a_sessao_diz_que_papeis_a_pessoa_tem():
    """O menu mostrava tudo para todos: o filiado via "Painel do sindicato",
    o gestor via as áreas de filiado. Para o portal mostrar só o que é de
    quem entrou, o servidor diz — DEPOIS do portão, e só sobre quem abriu a
    sessão — se aquela pessoa é filiada, gestora, ou as duas coisas."""
    secao("os papéis de quem entrou")
    c = Cenario()
    gestor, os_dois = "529.982.247-25", "111.444.777-35"
    c.escrever_rol("demo-teste", [(CPF, "fulano@exemplo.org"),
                                  (os_dois, "duas@exemplo.org")])
    c.escrever_gestores("demo-teste", [(gestor, "g@exemplo.org"),
                                       (os_dois, "duas@exemplo.org")])

    def papeis(cpf):
        r = c.cliente.get("/api/acesso/papeis", headers={
            "Authorization": f"Bearer {c.token(cpf)}"})
        checa(r.status_code == 200, f"{cpf}: {r.status_code} {r.text[:120]}")
        return r.json()

    checa(papeis(CPF) == {"filiado": True, "gestor": False, "escritorio": False},
          f"filiado: {papeis(CPF)}")
    checa(papeis(gestor) == {"filiado": False, "gestor": True, "escritorio": False},
          f"gestor: {papeis(gestor)}")
    checa(papeis(os_dois) == {"filiado": True, "gestor": True, "escritorio": False},
          f"filiado e gestor: {papeis(os_dois)}")

    # SEM SESSÃO NÃO HÁ PERGUNTA: a rota não recebe CPF, então não serve
    # para sondar quem é gestor.
    r = c.cliente.get("/api/acesso/papeis")
    checa(r.status_code == 401, f"sem sessão: {r.status_code}")
    r = c.cliente.get("/api/acesso/papeis?cpf=52998224725")
    checa(r.status_code == 401, f"com CPF na URL e sem sessão: {r.status_code}")
    # O arquivo de gestores estragado não derruba a entrada do filiado: ele
    # só não é gestor.
    t = c.token(CPF)
    (c.raiz / "demo-teste" / "gestores.csv").write_text("isto não é um rol")
    r = c.cliente.get("/api/acesso/papeis",
                      headers={"Authorization": f"Bearer {t}"})
    checa(r.status_code == 200 and r.json() == {"filiado": True,
                                                "gestor": False,
                                                "escritorio": False},
          f"gestores ilegível: {r.status_code} {r.text[:120]}")
    print("  ok     filiado, gestor, ou os dois — e só de quem abriu a sessão")


TESTES.extend([
    teste_a_sessao_diz_que_papeis_a_pessoa_tem,
])


def teste_so_digitos_e_um_so_e_so_aceita_os_dez_algarismos():
    """Havia duas implementações e elas divergiam de verdade: uma aceitava
    "²" e os algarismos de outros alfabetos, a outra não. Um CPF que uma
    metade do servidor lê de um jeito e a outra de outro é um CPF com duas
    identidades. (Item aberto da auditoria de segurança.)"""
    from nucleo import cadastro
    from servidor import validacao

    checa(validacao.so_digitos is cadastro.so_digitos,
          "continuam existindo duas implementações de `so_digitos`")
    for texto, esperado in (("529.982.247-25", "52998224725"),
                            ("12²3", "123"), ("١٢٣", ""), ("１２３", ""),
                            ("", ""), (None, "")):
        checa(cadastro.so_digitos(texto) == esperado,
              f"so_digitos({texto!r}) = {cadastro.so_digitos(texto)!r}, "
              f"esperava {esperado!r}")
    print("  ok     uma só `so_digitos`, e só de 0 a 9")


def teste_sem_a_biblioteca_de_pdf_o_servidor_nao_sobe():
    """Sem `pypdf`, a conferência de PDF respondia "abre, e tem texto" —
    isto é, APROVAVA tudo. Dúvida não vira permissão: sem a biblioteca o
    servidor não sobe, e diz o que instalar."""
    from servidor import app as mod
    from servidor.config import ConfiguracaoInvalida

    try:
        mod.exigir_bibliotecas(achar=lambda nome: None if nome == "pypdf"
                               else object())
        checa(False, "sem pypdf, o servidor subiria")
    except ConfiguracaoInvalida as e:
        checa("pypdf" in str(e), f"não disse o que falta: {e}")
    mod.exigir_bibliotecas()        # nesta máquina está tudo instalado
    print("  ok     sem a biblioteca de PDF não sobe")


def teste_o_teto_do_pacote_e_configuravel_para_baixo():
    """A demonstração hospedada roda em 512 MB com o banco junto, e um
    pacote de 60 MB lido na memória derruba a máquina. O teto pode ser
    baixado por configuração — e NUNCA levantado acima do que a casa mediu."""
    from fastapi.testclient import TestClient

    from servidor.app import criar_app
    from servidor.config import ConfiguracaoInvalida, carregar

    c = Cenario()
    base = {"PROTOCOL_MODO_ENSAIO": "1", "PROTOCOL_RAIZ": str(c.raiz)}
    cliente = TestClient(criar_app(carregar(
        {**base, "PROTOCOL_TETO_DO_PACOTE_MB": "1"})))
    r = cliente.post("/api/cadastro", data={"token": "x", "linha": "{}"},
                     files=[("arquivos", ("a.pdf", b"0" * (2 * 1024 * 1024),
                                          "application/pdf"))])
    checa(r.status_code == 413, f"2 MB com teto de 1 MB: {r.status_code}")
    r = c.cliente.post("/api/cadastro", data={"token": "x", "linha": "{}"},
                       files=[("arquivos", ("a.pdf", b"0" * (2 * 1024 * 1024),
                                            "application/pdf"))])
    checa(r.status_code != 413, "sem a configuração, o teto padrão caiu")
    for errado in ("0", "61", "muito"):
        try:
            carregar({**base, "PROTOCOL_TETO_DO_PACOTE_MB": errado})
            checa(False, f"teto {errado!r} passou na subida")
        except ConfiguracaoInvalida:
            pass
    print("  ok     teto do pacote: baixa por configuração, nunca sobe")


def teste_o_envio_para_arquivo_so_existe_em_ensaio():
    """`ParaArquivo` grava e-mail e código em claro num arquivo, sem prazo.
    Quem o escolhia nas ferramentas era só a AUSÊNCIA de servidor de e-mail
    configurado — então uma ferramenta rodada sem o ambiente, numa máquina
    de verdade, passava a escrever endereços de filiados num arquivo, calada.
    Agora isso só acontece em modo ensaio; fora dele, falha e diz por quê."""
    import os

    from servidor import remetente

    raiz = Path(tempfile.mkdtemp(prefix="portal-teste-"))
    _NASCIDOS.append(raiz)
    guardado = {k: os.environ.pop(k, None)
                for k in ("PROTOCOL_SMTP_HOST", "PROTOCOL_MODO_ENSAIO")}
    try:
        try:
            remetente.pelo_ambiente(raiz)
            checa(False, "sem e-mail configurado e fora do ensaio, escolheu "
                  "gravar em arquivo")
        except remetente.SemComoEnviar as e:
            checa("PROTOCOL_SMTP_HOST" in str(e), f"não disse o que falta: {e}")
        os.environ["PROTOCOL_MODO_ENSAIO"] = "1"
        checa(isinstance(remetente.pelo_ambiente(raiz), remetente.ParaArquivo),
              "em ensaio, deixou de gravar em arquivo")
    finally:
        for k, v in guardado.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    print("  ok     envio para arquivo: só em ensaio")


TESTES.extend([
    teste_so_digitos_e_um_so_e_so_aceita_os_dez_algarismos,
    teste_sem_a_biblioteca_de_pdf_o_servidor_nao_sobe,
    teste_o_teto_do_pacote_e_configuravel_para_baixo,
    teste_o_envio_para_arquivo_so_existe_em_ensaio,
])


# =====================================================================
# O RESTO DOS 40 ITENS DE ENDURECIMENTO da auditoria de segurança de
# 31/10/2026. Cada teste diz qual item fecha (hN-M é o código dele lá).
# =====================================================================

def _sqlite_do_portao(c):
    import sqlite3
    # PELO NOME: desde 29/11/2026 a raiz tem também o arquivo das contas, e
    # "o primeiro .sqlite3 que aparecer" deixou de ser o do portão.
    from servidor import acesso
    return sqlite3.connect(c.raiz / acesso.ARQUIVO)


def teste_o_portao_poda_o_que_ja_nao_conta():
    """h1-3. `codigos` e `emissoes` nunca eram podadas, e a rota que as
    alimenta é anônima: o arquivo crescia para sempre a partir de pedidos de
    qualquer um."""
    c = Cenario()
    c.token(CPF)
    velho = "2020-01-01T00:00:00+00:00"
    with _sqlite_do_portao(c) as cx:
        cx.execute("INSERT INTO emissoes (origem_hash, criado_em) "
                   "VALUES ('velha', ?)", (velho,))
        cx.execute("INSERT INTO codigos (entidade, cpf_hash, codigo_hash, "
                   "criado_em, expira_em, usado_em) VALUES "
                   "('demo-teste', 'h', 'c', ?, ?, ?)", (velho, velho, velho))
        cx.execute("INSERT INTO sessoes (token_hash, entidade, cpf_hash, "
                   "criado_em, expira_em) VALUES ('t-velho', 'demo-teste', "
                   "'h', ?, ?)", (velho, velho))
    t = c.token(CPF)            # qualquer emissão nova dispara a poda
    with _sqlite_do_portao(c) as cx:
        def conta(tabela, coluna):
            return cx.execute(f"SELECT count(*) FROM {tabela} WHERE "
                              f"{coluna} = ?", (velho,)).fetchone()[0]
        checa(conta("emissoes", "criado_em") == 0, "emissão de 2020 ficou")
        checa(conta("codigos", "criado_em") == 0, "código de 2020 ficou")
        checa(conta("sessoes", "criado_em") == 0, "sessão vencida em 2020 ficou")
    r = c.cliente.get("/api/acesso/papeis",
                      headers={"Authorization": f"Bearer {t}"})
    checa(r.status_code == 200, "a poda levou a sessão que acabou de nascer")
    print("  ok     o portão poda o que já não conta")


def teste_conferir_codigo_tem_teto_por_origem_e_confere_o_cpf():
    """h1-4 e h1-5. `/api/acesso/conferir` não tinha teto por origem (medido:
    267 tentativas por segundo) nem conferia o CPF, ao contrário da rota
    irmã. Cada código aceita 5 tentativas; o teto é 5 por código que aquela
    origem pode pedir."""
    c = Cenario(limite_por_origem=2)
    estados = []
    for i in range(14):
        r = c.cliente.post("/api/acesso/conferir", json={
            "entidade": "demo-teste", "cpf": CPF, "codigo": f"{i:06d}"})
        estados.append(r.status_code)
    checa(estados[:10] == [401] * 10,
          f"as 10 primeiras tinham de ser só 'código inválido': {estados}")
    checa(estados[10:] == [429] * 4,
          f"depois de 10 (2 códigos x 5), a origem tinha de parar: {estados}")

    # CPF que não é CPF: a mesma resposta de código errado, e o portão nem é
    # consultado.
    from servidor import acesso
    c2 = Cenario()
    chamadas = []
    original = acesso.Portao.conferir
    acesso.Portao.conferir = lambda self, *a, **k: (
        chamadas.append(a), original(self, *a, **k))[1]
    try:
        r = c2.cliente.post("/api/acesso/conferir", json={
            "entidade": "demo-teste", "cpf": "123", "codigo": "000000"})
    finally:
        acesso.Portao.conferir = original
    checa(r.status_code == 401 and not chamadas,
          f"CPF malformado chegou ao portão: {r.status_code}, {chamadas}")
    print("  ok     conferir: teto por origem, e CPF conferido antes")


def teste_sindicato_suspenso_responde_como_inexistente():
    """h2-H3. 404 era "não existe" e 403 era "existe e está suspenso": um
    anônimo enumerava assim quem é cliente e quem está inadimplente."""
    from servidor import entidades as mod

    c = Cenario(entidades_extra=(("demo-suspenso", "Sindicato Suspenso"),))
    mod.Cadastro(c.raiz).alterar("demo-suspenso", ativa=False)
    a = c.cliente.get("/api/entidade/demo-suspenso")
    b = c.cliente.get("/api/entidade/demo-nunca-existiu")
    checa(a.status_code == b.status_code == 404 and a.json() == b.json(),
          f"suspenso e inexistente respondem diferente: {a.status_code} "
          f"{a.text[:80]} / {b.status_code} {b.text[:80]}")
    print("  ok     suspenso responde como inexistente")


def teste_a_saude_so_conta_os_sindicatos_para_o_monitor():
    """h5-2. A lista de apelidos já tinha saído de `/saude`; ficou o TOTAL de
    sindicatos, que é número de clientes — informação comercial numa rota
    sem sessão."""
    from fastapi.testclient import TestClient

    from servidor.app import criar_app
    from servidor.config import carregar

    chave = "chave-do-monitor-de-teste-0123456789"
    c = Cenario()
    cliente = TestClient(criar_app(carregar({
        "PROTOCOL_MODO_ENSAIO": "1", "PROTOCOL_RAIZ": str(c.raiz),
        "PROTOCOL_CHAVE_DO_MONITOR": chave})))
    checa("entidades" not in cliente.get("/saude").json(),
          "a saúde anônima ainda diz quantos sindicatos há")
    com = cliente.get("/saude", headers={"Authorization": f"Bearer {chave}"})
    checa(com.json().get("entidades") == 1, f"o monitor não vê: {com.json()}")
    print("  ok     quantos sindicatos: só o monitor")


def teste_as_ferramentas_escolhem_o_envio_pela_regra_do_servidor():
    """h5-3. O servidor só usa SMTP com HOST **e** REMETENTE; as ferramentas
    olhavam só o HOST, e com o REMETENTE vazio abriam SMTP de verdade com o
    campo "De" vazio enquanto `/saude` dizia "arquivo"."""
    import os

    from servidor import remetente

    raiz = Path(tempfile.mkdtemp(prefix="portal-teste-"))
    _NASCIDOS.append(raiz)
    nomes = ("PROTOCOL_SMTP_HOST", "PROTOCOL_SMTP_REMETENTE",
             "PROTOCOL_MODO_ENSAIO")
    guardado = {k: os.environ.pop(k, None) for k in nomes}
    try:
        os.environ["PROTOCOL_SMTP_HOST"] = "smtp.exemplo.invalid"
        try:
            remetente.pelo_ambiente(raiz)
            checa(False, "com HOST e sem REMETENTE, abriria SMTP com 'De' vazio")
        except remetente.SemComoEnviar as e:
            checa("PROTOCOL_SMTP_REMETENTE" in str(e), f"não diz o que falta: {e}")
        os.environ["PROTOCOL_SMTP_REMETENTE"] = "portal@exemplo.invalid"
        checa(isinstance(remetente.pelo_ambiente(raiz), remetente.PorSmtp),
              "com os dois, não escolheu SMTP")
    finally:
        for k, v in guardado.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
    print("  ok     ferramentas e servidor escolhem o envio pela mesma regra")


def teste_o_aviso_de_movimentacao_nao_confunde_nem_obedece_o_tribunal():
    """h5-6 e h5-7. A chave que diz "este andamento já foi avisado" juntava
    os campos com `|` sem escapar: dois andamentos diferentes podiam dar a
    MESMA chave, e o segundo nunca era avisado. E o nome do andamento, que
    vem do tribunal, ia cru para o corpo do e-mail."""
    from nucleo import aviso
    from servidor import acompanhamento

    M = aviso.Movimento
    a = M(numero="1", grau="G1", data="2026-01-01", nome="x|y")
    b = M(numero="1", grau="G1|2026-01-01", data="x", nome="y")
    checa(aviso.chave(a) != aviso.chave(b),
          f"dois andamentos diferentes, uma chave só: {aviso.chave(a)!r}")
    comum = M(numero="00103912420064013400", grau="G1", data="2026-11-10",
              nome="Conclusos para decisão")
    checa(aviso.chave(comum)
          == "00103912420064013400|G1|2026-11-10|Conclusos para decisão",
          "a chave dos andamentos comuns MUDOU: todo mundo seria avisado de "
          f"novo de tudo: {aviso.chave(comum)!r}")
    igual = acompanhamento.Movimento(numero="1", grau="G1",
                                     data="2026-01-01", nome="x|y")
    checa(igual.chave == aviso.chave(a),
          "a coleta e o aviso calculam chaves diferentes para o mesmo andamento")

    hostil = M(numero="1", grau="G1", data="2026-01-01",
               nome="Juntada\r\n\r\nClique em http://golpe.exemplo.invalid "
                    + "A" * 2000)
    corpo = aviso._corpo("Fulana", {"1": [hostil]}, "")
    linhas = [l for l in corpo.split("\n") if "Juntada" in l]
    checa(len(linhas) == 1 and len(linhas[0]) < 300,
          f"o nome do andamento quebrou linha ou veio sem teto: {linhas!r:.300}")
    checa(all("golpe" not in l or "Juntada" in l for l in corpo.split("\n")),
          "texto do tribunal virou linha própria no e-mail do sindicato")
    print("  ok     chave sem colisão (e a comum não muda); nome com teto")


def teste_planilha_gravada_estragada_nao_vira_erro_cru():
    """h6-4. `acervo.jsonl` truncado ou com chave a mais fazia o painel do
    gestor devolver 500 "Internal Server Error", sem dizer o que fazer."""
    c = Cenario()
    gestor = "529.982.247-25"
    c.escrever_gestores("demo-teste", [(gestor, "g@exemplo.org")])
    cab = {"Authorization": f"Bearer {c.token(gestor)}"}
    for estragado in ('{"pessoas": [{"cpf": "1", "achados": [{"x": 1}]}]}\n',
                      '{"pessoas": [{"cpf"\n'):
        (c.raiz / "demo-teste" / "acervo.jsonl").write_text(estragado)
        r = c.cliente.get("/api/entidade/demo-teste/completude", headers=cab)
        checa(r.status_code == 503 and "planilha" in r.text.lower(),
              f"acervo estragado: {r.status_code} {r.text[:120]}")
    print("  ok     planilha gravada estragada: recusa que diz o que fazer")


def teste_a_recusa_por_regiao_nao_devolve_a_regiao_configurada():
    """h6-5. O 503 da trava de região devolvia `PROTOCOL_REGIAO` cru a quem
    pedia — anônimo. A explicação fica; o valor configurado não."""
    from fastapi.testclient import TestClient

    from servidor import entidades as mod_entidades
    from servidor.app import criar_app
    from servidor.config import carregar

    raiz = Path(tempfile.mkdtemp(prefix="portal-teste-"))
    _NASCIDOS.append(raiz)
    mod_entidades.Cadastro(raiz).criar("sind-real", "Sindicato Real")
    cliente = TestClient(criar_app(carregar({
        "PROTOCOL_RAIZ": str(raiz),
        "PROTOCOL_SEGREDO": "segredo-de-teste-com-tamanho-suficiente",
        "PROTOCOL_SMTP_HOST": "smtp.exemplo.invalid",
        "PROTOCOL_SMTP_REMETENTE": "naoresponda@exemplo.invalid",
        "PROTOCOL_REGIAO": "us-west-2-cluster-interno-7",
        "PROTOCOL_AGENDAR": "0"})))
    r = cliente.get("/api/entidade/sind-real")
    checa(r.status_code == 503, f"{r.status_code}")
    checa("cluster-interno" not in r.text and "us-west-2" not in r.text,
          f"a recusa devolveu a região configurada: {r.text[:200]}")
    checa("região brasileira" in r.text,
          f"a recusa deixou de dizer por quê: {r.text[:200]}")
    print("  ok     recusa por região: explica, sem devolver a configuração")


def teste_a_api_nao_fica_em_cache():
    """h6-6. As respostas da API levam dado de pessoa, e nenhuma dizia para
    não guardar: um computador compartilhado, ou um proxy no caminho, podia
    devolver à pessoa seguinte o que a anterior viu."""
    c = Cenario()
    for rota in ("/api/entidade/demo-teste", "/saude", "/api/acesso/papeis"):
        cc = c.cliente.get(rota).headers.get("cache-control", "")
        checa("no-store" in cc, f"{rota}: sem `no-store` ({cc!r})")
    print("  ok     nenhuma resposta da API fica em cache")


def teste_o_servidor_avisa_que_ensaio_e_um_processo_so():
    """h1-2. Em ensaio o segredo é sorteado POR PROCESSO: com dois, o código
    emitido por um não é reconhecido pelo outro, e o portão falha sem erro
    que explique."""
    from servidor.config import carregar

    raiz = Path(tempfile.mkdtemp(prefix="portal-teste-"))
    _NASCIDOS.append(raiz)
    cfg = carregar({"PROTOCOL_MODO_ENSAIO": "1", "PROTOCOL_RAIZ": str(raiz)})
    checa(any("um processo" in a.lower() for a in cfg.avisos),
          f"o aviso do ensaio não fala de processo único: {cfg.avisos}")
    print("  ok     ensaio: o aviso diz que é um processo só")


def teste_os_dois_ramos_do_pedido_de_codigo_ficam_no_registro():
    """h1-6. Só o ramo de quem está FORA do rol escrevia no registro
    ("codigo sem destino"). Um registro que só fala de um dos lados é, por
    omissão, uma lista do outro."""
    import logging

    c = Cenario()
    visto: list[str] = []

    class Escuta(logging.Handler):
        def emit(self, r):
            visto.append(r.getMessage())

    escuta = Escuta()
    logging.getLogger("protocol.portal").addHandler(escuta)
    antes = logging.getLogger("protocol.portal").level
    logging.getLogger("protocol.portal").setLevel(logging.INFO)
    try:
        for cpf in (CPF, "111.444.777-35"):
            c.cliente.post("/api/acesso/codigo",
                           json={"entidade": "demo-teste", "cpf": cpf})
    finally:
        logging.getLogger("protocol.portal").removeHandler(escuta)
        logging.getLogger("protocol.portal").setLevel(antes)
    pedidos = [m for m in visto if m.startswith("codigo pedido ")]
    checa(len(pedidos) == 2,
          f"cada pedido de código tinha de deixar UMA linha igual: {visto}")
    checa(not any("sem destino" in m for m in visto),
          "o registro ainda tem uma linha só de quem está fora do rol")
    print("  ok     pedido de código: os dois ramos deixam a mesma linha")


def teste_o_documento_do_sindicato_nao_passa_por_cima_do_do_filiado():
    """h3. A gravação dos documentos que o sindicato manda escrevia direto
    na pasta da pessoa, sem a trava do depósito — e sobrescrevia o documento
    que o filiado já tinha enviado, se fosse do mesmo tipo."""
    import types

    from servidor import entidades as mod
    from servidor import ingestao

    c = Cenario()
    ent = mod.Cadastro(c.raiz).resolver("demo-teste")
    pasta = ent.entrega(c.raiz) / CPF_DIGITOS
    pasta.mkdir(parents=True)
    (pasta / "sentenca.pdf").write_bytes(b"DO FILIADO")
    doc = types.SimpleNamespace(tipo="sentenca", corpo=b"DO SINDICATO")
    n = ingestao._gravar_documentos(ent, c.raiz, {CPF_DIGITOS: [doc]}, "")
    checa(n == 1, f"gravou {n}")
    checa((pasta / "sentenca.pdf").read_bytes() == b"DO FILIADO",
          "o documento do sindicato passou por cima do que o filiado enviou")
    checa(any(f.read_bytes() == b"DO SINDICATO" for f in pasta.iterdir()),
          "o documento do sindicato não foi gravado em lugar nenhum")
    # O mesmo arquivo, de novo: não multiplica.
    ingestao._gravar_documentos(ent, c.raiz, {CPF_DIGITOS: [doc]}, "")
    checa(len(list(pasta.iterdir())) == 2,
          f"reenviar o mesmo documento criou outra cópia: "
          f"{sorted(f.name for f in pasta.iterdir())}")
    # AUDITORIA DE 29/11/2026: e o reenvio da PESSOA não leva o do sindicato
    # para o histórico. O nome é o que diz de quem é o arquivo.
    from servidor import cofre

    checa(sorted(f.name for f in pasta.iterdir())
          == ["sentenca-s1.pdf", "sentenca.pdf"],
          f"nomes: {sorted(f.name for f in pasta.iterdir())}")
    outro = types.SimpleNamespace(tipo="sentenca", corpo=b"OUTRA DO SINDICATO")
    ingestao._gravar_documentos(ent, c.raiz, {CPF_DIGITOS: [outro]}, "")
    checa((pasta / "sentenca-s2.pdf").is_file(), "a segunda do sindicato")
    cofre.padrao(c.raiz).trocar(ent, CPF_DIGITOS, "p-reenvio",
                                {"sentenca.pdf": b"NOVA DO FILIADO"})
    checa(sorted(f.name for f in pasta.iterdir())
          == ["sentenca-s1.pdf", "sentenca-s2.pdf", "sentenca.pdf"]
          and (pasta / "sentenca-s1.pdf").read_bytes() == b"DO SINDICATO",
          f"o reenvio levou o do sindicato: {sorted(f.name for f in pasta.iterdir())}")
    print("  ok     documento do sindicato não sobrescreve o do filiado")


def teste_o_que_era_do_produto_A_saiu():
    """h6-7 e h6-2. Três funções de `validacao.py` conferiam o manifesto do
    PRODUTO A e nada no B as chamava; e o `requirements.txt` da raiz trazia
    pandas, Jinja2, python-docx e playwright, do motor de lá."""
    from servidor import validacao

    for nome in ("conferir_linha", "normalizar_linha", "conferir_pacote"):
        checa(not hasattr(validacao, nome),
              f"`validacao.{nome}` valida o manifesto do Produto A e "
              "continua aqui")
    # Só as linhas que INSTALAM: o comentário do arquivo conta a história.
    raiz = "\n".join(
        l.split("#")[0] for l in
        (RAIZ / "requirements.txt").read_text("utf-8").lower().splitlines())
    for pacote in ("pandas", "jinja2", "python-docx", "playwright"):
        checa(pacote not in raiz,
              f"requirements.txt da raiz ainda instala {pacote}")
    print("  ok     o que era do Produto A saiu")


TESTES.extend([
    teste_o_aviso_ao_dono_nao_reescreve_quem_pediu_para_sair,
    teste_o_link_do_email_abre_a_sessao_uma_vez,
    teste_o_dono_entra_pelo_link_mesmo_com_o_cpf_trancado,
    teste_o_email_leva_o_link_e_a_rota_abre_a_sessao,
    teste_quem_erra_de_um_lugar_nao_tranca_o_dono_em_outro,
    teste_cinco_erradas_de_um_terceiro_nao_matam_o_codigo_do_dono,
    teste_quem_gastou_as_tentativas_pode_pedir_outro_codigo,
    teste_o_portao_poda_o_que_ja_nao_conta,
    teste_conferir_codigo_tem_teto_por_origem_e_confere_o_cpf,
    teste_sindicato_suspenso_responde_como_inexistente,
    teste_a_saude_so_conta_os_sindicatos_para_o_monitor,
    teste_as_ferramentas_escolhem_o_envio_pela_regra_do_servidor,
    teste_o_aviso_de_movimentacao_nao_confunde_nem_obedece_o_tribunal,
    teste_planilha_gravada_estragada_nao_vira_erro_cru,
    teste_a_recusa_por_regiao_nao_devolve_a_regiao_configurada,
    teste_a_api_nao_fica_em_cache,
    teste_o_servidor_avisa_que_ensaio_e_um_processo_so,
    teste_os_dois_ramos_do_pedido_de_codigo_ficam_no_registro,
    teste_o_documento_do_sindicato_nao_passa_por_cima_do_do_filiado,
    teste_o_que_era_do_produto_A_saiu,
])


if __name__ == "__main__":
    raise SystemExit(main())
