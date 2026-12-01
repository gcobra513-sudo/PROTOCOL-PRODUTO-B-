#!/usr/bin/env python3
"""
O cofre — onde os documentos das pessoas ficam guardados.

Há dois cofres, e os dois obedecem ao MESMO contrato: a pasta no disco do
servidor (o que sempre existiu) e o depósito privado na nuvem, falado no
padrão S3. Cada teste daqui roda nos dois. É isso que permite trocar um pelo
outro sem que o resto do sistema perceba — e sem que uma regra valha num e
não no outro.

O QUE ESTES TESTES FIXAM:

1. O que se guarda se lê de volta, byte a byte.
2. Reenvio troca o conjunto inteiro, e o anterior vai para o histórico —
   ninguém perde documento por ter corrigido o próprio cadastro.
3. Documento do sindicato entra ao lado, sem apagar o que a pessoa mandou.
4. Uma pessoa não lê o documento de outra, nem um sindicato o de outro.
5. Nome de arquivo e CPF que não têm a forma do contrato são RECUSADOS —
   nenhum pedaço vindo de fora vira caminho.
6. Apagar leva tudo: o atual, o histórico e o que ficou pela metade.
7. O depósito na nuvem só aceita endereço cifrado e região no Brasil.
"""
from __future__ import annotations

import pathlib
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from servidor import cofre  # noqa: E402
from servidor.entidades import Entidade  # noqa: E402

falhas: list[str] = []
TESTES: list = []

BALDE = "cofre-de-teste"


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)


def ent(apelido: str) -> Entidade:
    return Entidade(apelido=apelido, nome=apelido, ativa=True,
                    criada_em="2026-01-01")


A, B = "00000910066", "00000910147"
SIND, OUTRO = ent("sind-a"), ent("sind-b")


def nos_dois(teste):
    """Roda o mesmo teste no disco e no depósito S3 (de mentira, local)."""

    def rodar() -> None:
        from moto import mock_aws
        import boto3

        with tempfile.TemporaryDirectory() as d:
            teste(cofre.NoDisco(pathlib.Path(d)), "disco")
        with mock_aws():
            cliente = boto3.client(
                "s3", region_name="sa-east-1",
                aws_access_key_id="teste", aws_secret_access_key="teste")
            cliente.create_bucket(
                Bucket=BALDE,
                CreateBucketConfiguration={"LocationConstraint": "sa-east-1"})
            teste(cofre.NoS3(cliente, BALDE), "s3")

    rodar.__name__ = teste.__name__
    TESTES.append(rodar)
    return rodar


@nos_dois
def guarda_e_le_de_volta(c, onde):
    c.trocar(SIND, A, "p1", {"sentenca.pdf": b"%PDF-um", "rg.pdf": b"%PDF-dois"})
    # OS NOMES DO CONTRATO, todos: um cofre que recusa `certidao_transito.pdf`
    # recusa o cadastro de todo mundo. (Aconteceu: a primeira forma não
    # aceitava sublinhado.)
    from servidor import validacao
    for nome in sorted(validacao.NOMES_DE_ARQUIVO) + ["sentenca-2.pdf", "outro-3.pdf"]:
        c.acrescentar(SIND, B, nome, b"x")
    c.apagar(SIND, B, [])
    checa(c.nomes(SIND, A) == ["rg.pdf", "sentenca.pdf"],
          f"[{onde}] nomes: {c.nomes(SIND, A)}")
    checa(c.ler(SIND, A, "sentenca.pdf") == b"%PDF-um", f"[{onde}] leitura")
    checa(c.nomes(SIND, B) == [], f"[{onde}] quem não mandou não tem nada")


@nos_dois
def reenvio_troca_tudo_e_guarda_o_anterior(c, onde):
    c.trocar(SIND, A, "p1", {"sentenca.pdf": b"velha", "rg.pdf": b"rg"})
    foi = c.trocar(SIND, A, "p2", {"sentenca.pdf": b"nova"})
    checa(bool(foi), f"[{onde}] o reenvio diz para onde foi o anterior")
    checa(c.nomes(SIND, A) == ["sentenca.pdf"],
          f"[{onde}] o rg do envio antigo não sobra no atual: {c.nomes(SIND, A)}")
    checa(c.ler(SIND, A, "sentenca.pdf") == b"nova", f"[{onde}] vale o novo")
    checa(c.contar(SIND, A) == {"entrega": 1, "historico": 2},
          f"[{onde}] contagem: {c.contar(SIND, A)}")
    # Três reenvios seguidos não se atropelam no histórico.
    c.trocar(SIND, A, "p3", {"sentenca.pdf": b"3"})
    c.trocar(SIND, A, "p4", {"sentenca.pdf": b"4"})
    checa(c.contar(SIND, A)["historico"] == 4,
          f"[{onde}] histórico de 4: {c.contar(SIND, A)}")


@nos_dois
def o_reenvio_da_pessoa_nao_leva_o_que_o_sindicato_mandou(c, onde):
    """AUDITORIA DE 29/11/2026. O reenvio mandava a pasta INTEIRA para o
    histórico — com a sentença que o sindicato tinha mandado. No banco ela
    continuava na fila de conferência; o arquivo, ninguém mais abria."""
    c.trocar(SIND, A, "p1", {"sentenca.pdf": b"da pessoa", "rg.pdf": b"rg"})
    c.acrescentar(SIND, A, "sentenca-s1.pdf", b"do sindicato")
    c.acrescentar(SIND, A, "certidao_transito-s1.pdf", b"certidao")
    c.trocar(SIND, A, "p2", {"sentenca.pdf": b"nova"})
    checa(c.nomes(SIND, A) == ["certidao_transito-s1.pdf", "sentenca-s1.pdf",
                               "sentenca.pdf"],
          f"[{onde}] o do sindicato fica, o rg antigo sai: {c.nomes(SIND, A)}")
    checa(c.ler(SIND, A, "sentenca-s1.pdf") == b"do sindicato",
          f"[{onde}] e fica inteiro")
    checa(c.ler(SIND, A, "sentenca.pdf") == b"nova", f"[{onde}] vale o novo")
    # No histórico vão só os DOIS da pessoa: o do sindicato não é cópia.
    checa(c.contar(SIND, A) == {"entrega": 3, "historico": 2},
          f"[{onde}] contagem: {c.contar(SIND, A)}")
    # Quem só tem documento do sindicato e envia pela primeira vez: não
    # substituiu nada DELE.
    c.acrescentar(SIND, B, "sentenca-s1.pdf", b"x")
    checa(c.trocar(SIND, B, "p9", {"rg.pdf": b"rg"}) == "",
          f"[{onde}] primeiro envio da pessoa não tem anterior")
    checa(c.nomes(SIND, B) == ["rg.pdf", "sentenca-s1.pdf"],
          f"[{onde}] {c.nomes(SIND, B)}")
    # E a pessoa não escreve com nome de documento do sindicato.
    try:
        c.trocar(SIND, B, "p10", {"sentenca-s1.pdf": b"falso"})
        checa(False, f"[{onde}] o envio da pessoa gravou com nome do sindicato")
    except cofre.Recusado:
        pass
    checa(c.ler(SIND, B, "sentenca-s1.pdf") == b"x", f"[{onde}] e nada mudou")


@nos_dois
def o_que_espera_a_verificacao_fica_a_parte(c, onde):
    """AUDITORIA DE 29/11/2026. O envio de uma conta que ainda não provou
    ser a pessoa não entra na pasta DELA: fica à espera, onde ninguém que
    lê a pasta o encontra."""
    c.trocar(SIND, A, "p1", {"sentenca.pdf": b"da pessoa"})
    c.guardar_a_espera(SIND, A, {"sentenca.pdf": b"de quem?", "rg.pdf": b"rg"})
    checa(c.nomes(SIND, A) == ["sentenca.pdf"]
          and c.ler(SIND, A, "sentenca.pdf") == b"da pessoa",
          f"[{onde}] o que espera não aparece na pasta: {c.nomes(SIND, A)}")
    checa(c.a_espera(SIND, A) == {"sentenca.pdf": b"de quem?", "rg.pdf": b"rg"},
          f"[{onde}] e é lido de volta")
    checa(c.contar(SIND, A) == {"entrega": 1, "espera": 2},
          f"[{onde}] a contagem enxerga: {c.contar(SIND, A)}")
    # Mandar de novo TROCA o que esperava — não há histórico de espera.
    c.guardar_a_espera(SIND, A, {"rg.pdf": b"outro"})
    checa(c.a_espera(SIND, A) == {"rg.pdf": b"outro"}, f"[{onde}] troca inteira")
    checa(c.a_espera(SIND, B) == {} and c.a_espera(ent("sind-c"), A) == {},
          f"[{onde}] de mais ninguém")
    checa(c.soltar_a_espera(SIND, A) == 1 and c.a_espera(SIND, A) == {}
          and c.contar(SIND, A) == {"entrega": 1},
          f"[{onde}] soltar leva só o que esperava: {c.contar(SIND, A)}")
    # O APAGAMENTO LEVA o que espera, junto com o resto.
    c.guardar_a_espera(SIND, B, {"rg.pdf": b"x"})
    checa(c.apagar(SIND, B, []) == 1 and c.contar(SIND, B) == {},
          f"[{onde}] apagar não deixa o que esperava: {c.contar(SIND, B)}")
    # E a espera recusa o que a pasta recusa.
    for ruim in ({"../x.pdf": b"x"}, {"sentenca-s1.pdf": b"x"}):
        try:
            c.guardar_a_espera(SIND, A, ruim)
            checa(False, f"[{onde}] a espera aceitou {list(ruim)}")
        except cofre.Recusado:
            pass


@nos_dois
def o_documento_de_identidade_fica_a_parte_e_some_quando_decidido(c, onde):
    c.trocar(SIND, A, "p1", {"sentenca.pdf": b"da pessoa"})
    checa(c.identidade(SIND, A) is None, f"[{onde}] sem documento, nada")
    c.guardar_identidade(SIND, A, b"rg 1")
    c.guardar_identidade(SIND, A, b"rg 2")
    checa(c.identidade(SIND, A) == b"rg 2", f"[{onde}] vale o último")
    checa(c.nomes(SIND, A) == ["sentenca.pdf"] and c.a_espera(SIND, A) == {},
          f"[{onde}] não aparece na pasta nem na espera")
    checa(c.contar(SIND, A) == {"entrega": 1, "identidade": 1},
          f"[{onde}] a contagem enxerga: {c.contar(SIND, A)}")
    checa(c.identidade(SIND, B) is None and c.identidade(ent("sind-c"), A) is None,
          f"[{onde}] de mais ninguém")
    checa(c.soltar_identidade(SIND, A) == 1 and c.identidade(SIND, A) is None
          and c.soltar_identidade(SIND, A) == 0, f"[{onde}] soltar")
    c.guardar_identidade(SIND, B, b"x")
    checa(c.apagar(SIND, B, []) == 1 and c.contar(SIND, B) == {},
          f"[{onde}] o apagamento leva: {c.contar(SIND, B)}")


@nos_dois
def primeiro_envio_nao_substitui_nada(c, onde):
    checa(c.trocar(SIND, A, "p1", {"rg.pdf": b"x"}) == "",
          f"[{onde}] primeiro envio não tem anterior")


@nos_dois
def documento_do_sindicato_entra_ao_lado(c, onde):
    c.trocar(SIND, A, "p1", {"sentenca.pdf": b"da pessoa"})
    c.acrescentar(SIND, A, "sentenca-2.pdf", b"do sindicato")
    checa(c.nomes(SIND, A) == ["sentenca-2.pdf", "sentenca.pdf"],
          f"[{onde}] os dois ficam: {c.nomes(SIND, A)}")
    checa(c.ler(SIND, A, "sentenca.pdf") == b"da pessoa",
          f"[{onde}] o da pessoa não foi tocado")
    # E vale para quem nunca enviou nada pelo portal.
    c.acrescentar(SIND, B, "procuracao.pdf", b"x")
    checa(c.nomes(SIND, B) == ["procuracao.pdf"], f"[{onde}] pasta nova")


@nos_dois
def ninguem_le_o_que_nao_e_seu(c, onde):
    c.trocar(SIND, A, "p1", {"rg.pdf": b"da A"})
    c.trocar(OUTRO, A, "p9", {"rg.pdf": b"no outro sindicato"})
    for quem, de in ((SIND, B), (ent("sind-c"), A)):
        try:
            c.ler(quem, de, "rg.pdf")
            checa(False, f"[{onde}] leu o que não existe para {quem.apelido}/{de}")
        except cofre.NaoHa:
            pass
    checa(c.ler(SIND, A, "rg.pdf") == b"da A",
          f"[{onde}] o mesmo CPF em dois sindicatos não se mistura")
    checa(c.ler(OUTRO, A, "rg.pdf") == b"no outro sindicato", f"[{onde}] idem")


@nos_dois
def nada_de_fora_vira_caminho(c, onde):
    c.trocar(SIND, A, "p1", {"rg.pdf": b"x"})
    ruins = ["../rg.pdf", "a/b.pdf", "", ".pdf", "rg.PDF", "rg.pdf/", "rg.exe",
             "..", "rg.pdf\x00", "RG.pdf", "r g.pdf"]
    for nome in ruins:
        for acao in (lambda n=nome: c.ler(SIND, A, n),
                     lambda n=nome: c.acrescentar(SIND, A, n, b"y"),
                     lambda n=nome: c.trocar(SIND, A, "p2", {n: b"y"})):
            try:
                acao()
                checa(False, f"[{onde}] aceitou o nome {nome!r}")
            except cofre.Recusado:
                pass
    for cpf_ruim in ["", "123", "../" + A, A + "/x", "0000091006a", A + "0"]:
        for acao in (lambda x=cpf_ruim: c.nomes(SIND, x),
                     lambda x=cpf_ruim: c.ler(SIND, x, "rg.pdf"),
                     lambda x=cpf_ruim: c.trocar(SIND, x, "p2", {"rg.pdf": b"y"}),
                     lambda x=cpf_ruim: c.apagar(SIND, x, [])):
            try:
                acao()
                checa(False, f"[{onde}] aceitou o CPF {cpf_ruim!r}")
            except cofre.Recusado:
                pass
    for prot in ["", "../p", "a/b", "p 1"]:
        try:
            c.trocar(SIND, A, prot, {"rg.pdf": b"y"})
            checa(False, f"[{onde}] aceitou o protocolo {prot!r}")
        except cofre.Recusado:
            pass
    # A recusa não deixou nada pela metade.
    checa(c.nomes(SIND, A) == ["rg.pdf"] and c.ler(SIND, A, "rg.pdf") == b"x",
          f"[{onde}] recusa não altera o que estava guardado")


@nos_dois
def apagar_leva_tudo_e_so_o_dela(c, onde):
    c.trocar(SIND, A, "p1", {"rg.pdf": b"1"})
    c.trocar(SIND, A, "p2", {"rg.pdf": b"2", "sentenca.pdf": b"s"})
    c.trocar(SIND, B, "p3", {"rg.pdf": b"da B"})
    c.trocar(OUTRO, A, "p4", {"rg.pdf": b"outro sindicato"})
    foram = c.apagar(SIND, A, ["p1", "p2"])
    checa(foram == 3, f"[{onde}] apagou {foram}, eram 3 (2 atuais + 1 histórico)")
    checa(c.nomes(SIND, A) == [] and c.contar(SIND, A) == {},
          f"[{onde}] não sobra nada dela: {c.contar(SIND, A)}")
    checa(c.ler(SIND, B, "rg.pdf") == b"da B", f"[{onde}] a vizinha fica")
    checa(c.ler(OUTRO, A, "rg.pdf") == b"outro sindicato",
          f"[{onde}] o cadastro dela em OUTRO sindicato fica")
    checa(c.apagar(SIND, A, []) == 0, f"[{onde}] apagar de novo é zero")


@nos_dois
def esvaziar_um_sindicato_nao_toca_o_vizinho(c, onde):
    """A demonstração recomeça do zero a cada reinício, e o depósito na nuvem
    não recomeça sozinho: sem isto, o documento fictício de ontem reaparece
    na pasta de quem se cadastrar hoje com o mesmo CPF de teste."""
    c.trocar(ent("sind"), A, "p1", {"rg.pdf": b"1"})
    c.trocar(ent("sind"), A, "p2", {"rg.pdf": b"2"})
    c.trocar(ent("sind"), B, "p3", {"rg.pdf": b"3"})
    c.trocar(ent("sind-a"), A, "p4", {"rg.pdf": b"vizinho"})
    foram = c.esvaziar(ent("sind"))
    checa(foram == 3, f"[{onde}] esvaziou {foram}, eram 3")
    checa(c.nomes(ent("sind"), A) == [] and c.contar(ent("sind"), B) == {},
          f"[{onde}] não sobra nada do sindicato esvaziado")
    checa(c.ler(ent("sind-a"), A, "rg.pdf") == b"vizinho",
          f"[{onde}] `sind` esvaziado alcançou `sind-a`")
    checa(c.esvaziar(ent("sind")) == 0, f"[{onde}] esvaziar de novo é zero")


def t_a_gravacao_que_cai_no_meio_nao_deixa_envio_pela_metade():
    """AUDITORIA DE 29/11/2026, item 10. Três arquivos, e a nuvem falha no
    segundo: ficava UM arquivo na pasta, com a linha do diário dizendo três
    — metade de um envio, com cara de inteiro. Agora tenta de novo, e se
    não der, tira o que gravou: pasta vazia, que o verificador reprova."""
    import boto3
    from moto import mock_aws

    with mock_aws():
        cliente = boto3.client("s3", region_name="sa-east-1")
        cliente.create_bucket(Bucket=BALDE, CreateBucketConfiguration={
            "LocationConstraint": "sa-east-1"})
        c = cofre.NoS3(cliente, BALDE)
        de_verdade = cliente.put_object
        falhas = {"restam": 0, "chamadas": 0}

        def falhando(**k):
            falhas["chamadas"] += 1
            if falhas["chamadas"] >= 2 and falhas["restam"] > 0:
                falhas["restam"] -= 1
                raise ConnectionError("a nuvem caiu")
            return de_verdade(**k)

        cliente.put_object = falhando
        tres = {"a.pdf": b"1", "b.pdf": b"2", "c.pdf": b"3"}

        # Uma falha passageira: tenta de novo e o envio entra INTEIRO.
        falhas.update(restam=1, chamadas=0)
        c.trocar(SIND, A, "p1", tres)
        checa(c.nomes(SIND, A) == ["a.pdf", "b.pdf", "c.pdf"],
              f"a falha passageira derrubou o envio: {c.nomes(SIND, A)}")

        # A nuvem fora de vez: levanta, e NÃO sobra envio pela metade.
        falhas.update(restam=99, chamadas=0)
        try:
            c.trocar(SIND, B, "p2", tres)
            checa(False, "a gravação falhou e ninguém ficou sabendo")
        except cofre.Recusado:
            checa(False, "falha da nuvem saiu como recusa de nome")
        except Exception:  # noqa: BLE001
            pass
        falhas["restam"] = 0
        checa(c.nomes(SIND, B) == [],
              f"sobrou envio pela metade: {c.nomes(SIND, B)}")
        falhas.update(restam=99, chamadas=0)
        try:
            c.guardar_a_espera(SIND, B, tres)
        except Exception:  # noqa: BLE001
            pass
        falhas["restam"] = 0
        checa(c.a_espera(SIND, B) == {}, "sobrou espera pela metade")


TESTES.append(t_a_gravacao_que_cai_no_meio_nao_deixa_envio_pela_metade)


def t_a_copia_dos_documentos_nunca_apaga_sozinha():
    """30/11/2026. O plano pago do banco copia o BANCO; os PDFs não entram.
    Um segundo depósito recebe, todo dia, o que ainda não tem — e NUNCA
    apaga por conta própria: um erro que esvazie o depósito principal não
    pode esvaziar a cópia junto. Só sai da cópia quem pediu para ser
    apagado."""
    import boto3
    from moto import mock_aws

    with mock_aws():
        cliente = boto3.client("s3", region_name="sa-east-1")
        for balde in ("principal", "copia"):
            cliente.create_bucket(Bucket=balde, CreateBucketConfiguration={
                "LocationConstraint": "sa-east-1"})
        principal, copia = cofre.NoS3(cliente, "principal"), cofre.NoS3(cliente, "copia")
        outro = ent("sind-c")
        principal.trocar(SIND, A, "p1", {"sentenca.pdf": b"um", "rg.pdf": b"rg"})
        principal.acrescentar(SIND, A, "sentenca-s1.pdf", b"do sindicato")
        principal.guardar_a_espera(SIND, B, {"rg.pdf": b"espera"})
        principal.trocar(outro, A, "p9", {"rg.pdf": b"de outro sindicato"})

        feito = cofre.espelhar(principal, copia, SIND)
        checa(feito == {"copiados": 4, "ja_estavam": 0},
              f"primeira cópia: {feito}")
        checa(copia.ler(SIND, A, "sentenca.pdf") == b"um"
              and copia.a_espera(SIND, B) == {"rg.pdf": b"espera"}
              and copia.contar(outro, A) == {},
              "a cópia não tem o que devia, ou levou o de outro sindicato")
        checa(cofre.espelhar(principal, copia, SIND) == {"copiados": 0, "ja_estavam": 4},
              "copiou de novo o que já estava")
        # Reenvio: o antigo vai para o histórico NOS DOIS, o novo é copiado.
        principal.trocar(SIND, A, "p2", {"sentenca.pdf": b"dois, maior"})
        feito = cofre.espelhar(principal, copia, SIND)
        checa(copia.ler(SIND, A, "sentenca.pdf") == b"dois, maior" and feito["copiados"] >= 1,
              f"o reenvio não chegou à cópia: {feito}")
        # O PRINCIPAL É ESVAZIADO POR ENGANO: a cópia fica.
        antes = copia.contar(SIND, A)
        principal.esvaziar(SIND)
        cofre.espelhar(principal, copia, SIND)
        checa(copia.contar(SIND, A) == antes and copia.ler(SIND, A, "sentenca.pdf") == b"dois, maior",
              "A CÓPIA FOI ESVAZIADA JUNTO COM O PRINCIPAL")
        # Só o apagamento a pedido tira da cópia — e só daquela pessoa.
        checa(copia.apagar(SIND, A, []) > 0 and copia.contar(SIND, A) == {}
              and copia.a_espera(SIND, B) == {"rg.pdf": b"espera"},
              "o apagamento na cópia")

    # A cópia é configurada como o depósito: tudo ou nada, no Brasil, cifrada.
    boa = {"PROTOCOL_COPIA_ENDERECO": "https://copia.exemplo.invalid/s3",
           "PROTOCOL_COPIA_REGIAO": "sa-east-1", "PROTOCOL_COPIA_BALDE": "copia",
           "PROTOCOL_COPIA_CHAVE_ID": "id", "PROTOCOL_COPIA_SEGREDO": "segredo"}
    checa(cofre.ajuste_da_copia({}) is None and cofre.ajuste_da_copia(boa).balde == "copia",
          "o ajuste da cópia")
    for mudanca in ({"PROTOCOL_COPIA_REGIAO": "us-east-1"},
                    {"PROTOCOL_COPIA_ENDERECO": "http://copia.exemplo.invalid"},
                    {"PROTOCOL_COPIA_SEGREDO": ""}):
        try:
            cofre.ajuste_da_copia({**boa, **mudanca})
            checa(False, f"aceitou a cópia com {mudanca}")
        except cofre.AjusteRecusado:
            pass
    # A CÓPIA NO MESMO LUGAR do principal não é cópia.
    try:
        cofre.conferir_que_sao_dois(
            cofre.ajuste_do_ambiente({k.replace("COPIA", "COFRE"): v for k, v in boa.items()}),
            cofre.ajuste_da_copia(boa))
        checa(False, "aceitou a cópia no mesmo depósito do principal")
    except cofre.AjusteRecusado:
        pass


TESTES.append(t_a_copia_dos_documentos_nunca_apaga_sozinha)


def t_prefixo_de_cpf_nao_alcanca_o_vizinho():
    """No S3 o "diretório" é só um prefixo de texto. Sem a barra no fim,
    apagar `sind-a/0000091006` levaria junto `sind-a/00000910066`…"""
    from moto import mock_aws
    import boto3

    with mock_aws():
        cliente = boto3.client("s3", region_name="sa-east-1",
                               aws_access_key_id="t", aws_secret_access_key="t")
        cliente.create_bucket(
            Bucket=BALDE,
            CreateBucketConfiguration={"LocationConstraint": "sa-east-1"})
        c = cofre.NoS3(cliente, BALDE)
        c.trocar(ent("sind"), A, "p1", {"rg.pdf": b"a"})
        c.trocar(ent("sind-a"), A, "p1", {"rg.pdf": b"b"})
        c.apagar(ent("sind"), A, ["p1"])
        checa(c.ler(ent("sind-a"), A, "rg.pdf") == b"b",
              "apagar em `sind` alcançou `sind-a`")


TESTES.append(t_prefixo_de_cpf_nao_alcanca_o_vizinho)


def t_o_deposito_na_nuvem_so_no_brasil_e_cifrado():
    bom = {
        "PROTOCOL_COFRE_ENDERECO": "https://exemplo.storage.supabase.co/storage/v1/s3",
        "PROTOCOL_COFRE_REGIAO": "sa-east-1",
        "PROTOCOL_COFRE_BALDE": "documentos",
        "PROTOCOL_COFRE_CHAVE_ID": "id",
        "PROTOCOL_COFRE_SEGREDO": "segredo",
    }
    checa(cofre.ajuste_do_ambiente({}) is None,
          "sem nenhuma variável, o cofre é o disco")
    aj = cofre.ajuste_do_ambiente(bom)
    checa(aj is not None and aj.balde == "documentos", "ajuste completo é aceito")
    checa("segredo" not in repr(aj), "o segredo não aparece ao imprimir o ajuste")

    def recusa(mudanca: dict, porque: str) -> None:
        amb = {**bom, **mudanca}
        amb = {k: v for k, v in amb.items() if v is not None}
        try:
            cofre.ajuste_do_ambiente(amb)
            checa(False, f"aceitou: {porque}")
        except cofre.AjusteRecusado:
            pass

    recusa({"PROTOCOL_COFRE_REGIAO": "us-east-2"}, "região fora do Brasil")
    recusa({"PROTOCOL_COFRE_REGIAO": ""}, "região vazia")
    recusa({"PROTOCOL_COFRE_ENDERECO": "http://exemplo.supabase.co/s3"},
           "endereço sem cifra (http)")
    recusa({"PROTOCOL_COFRE_SEGREDO": None}, "configuração pela metade")
    recusa({"PROTOCOL_COFRE_BALDE": None}, "sem o nome do depósito")
    recusa({"PROTOCOL_COFRE_ENDERECO": None},
           "sem endereço (cairia na AWS dos EUA por omissão)")


TESTES.append(t_o_deposito_na_nuvem_so_no_brasil_e_cifrado)


def t_o_deposito_grava_no_cofre_e_o_diario_fica_no_disco():
    """O caminho de verdade: `deposito.depositar` com o cofre da nuvem. O
    diário e o manifesto ficam no disco; NENHUM PDF fica."""
    from moto import mock_aws
    import boto3

    from servidor import deposito

    linha = {"cpf": A, "nome": "FULANA DE TAL (CADASTRO DE EXEMPLO)"}
    with mock_aws(), tempfile.TemporaryDirectory() as d:
        raiz = pathlib.Path(d)
        cliente = boto3.client("s3", region_name="sa-east-1",
                               aws_access_key_id="t", aws_secret_access_key="t")
        cliente.create_bucket(
            Bucket=BALDE,
            CreateBucketConfiguration={"LocationConstraint": "sa-east-1"})
        c = cofre.NoS3(cliente, BALDE)
        r1 = deposito.depositar(SIND, raiz, linha,
                                {"sentenca.pdf": b"%PDF-1"}, guarda=c)
        r2 = deposito.depositar(SIND, raiz, linha,
                                {"sentenca.pdf": b"%PDF-2"}, guarda=c)
        checa(r1.substituiu == "" and r2.substituiu.startswith(A + "/historico/"),
              f"o recibo diz o que substituiu: {r2.substituiu!r}")
        checa(c.ler(SIND, A, "sentenca.pdf") == b"%PDF-2", "vale o último envio")
        checa(len(deposito.ler_diario(SIND.pasta(raiz))) == 2,
              "o diário tem os dois envios, no disco")
        checa((SIND.entrega(raiz) / deposito.MANIFESTO).is_file(),
              "o manifesto continua no disco")
        pdfs = [str(f) for f in raiz.rglob("*.pdf")]
        checa(pdfs == [], f"sobrou PDF no disco com o cofre na nuvem: {pdfs}")


TESTES.append(t_o_deposito_grava_no_cofre_e_o_diario_fica_no_disco)


def t_o_padrao_segue_o_ambiente():
    """Servidor e ferramentas pegam o MESMO cofre, pelo ambiente — é o que
    impede a ferramenta de apagamento de olhar o disco com os documentos na
    nuvem."""
    with tempfile.TemporaryDirectory() as d:
        raiz = pathlib.Path(d)
        checa(isinstance(cofre.padrao(raiz, {}), cofre.NoDisco),
              "sem variável, disco")
        amb = {
            "PROTOCOL_COFRE_ENDERECO": "https://exemplo.invalid/storage/v1/s3",
            "PROTOCOL_COFRE_REGIAO": "sa-east-1",
            "PROTOCOL_COFRE_BALDE": "documentos",
            "PROTOCOL_COFRE_CHAVE_ID": "id",
            "PROTOCOL_COFRE_SEGREDO": "segredo",
        }
        um = cofre.padrao(raiz, amb)
        checa(isinstance(um, cofre.NoS3), "com as cinco, nuvem")
        checa(cofre.padrao(raiz, amb) is um, "o cliente é reaproveitado")
        try:
            cofre.padrao(raiz, {**amb, "PROTOCOL_COFRE_REGIAO": "us-east-1"})
            checa(False, "padrao aceitou região fora do Brasil")
        except cofre.AjusteRecusado:
            pass


TESTES.append(t_o_padrao_segue_o_ambiente)


def t_a_demonstracao_repassa_so_o_cofre():
    """A demonstração liga o servidor SEM as `PROTOCOL_*` de quem a chamou
    (para não mandar e-mail de verdade, por exemplo). As do cofre são a
    exceção, e só elas: sem repassá-las, a demonstração esvaziaria o depósito
    na nuvem e o servidor gravaria no disco — cada um num lugar."""
    from ferramentas import demo

    amb = {
        "PROTOCOL_COFRE_ENDERECO": "https://x.invalid/s3",
        "PROTOCOL_COFRE_SEGREDO": "s",
        "PROTOCOL_SMTP_HOST": "smtp.de.verdade",
        "PROTOCOL_DATABASE_URL": "postgresql://producao",
        "PATH": "/bin",
    }
    checa(demo.do_cofre(amb) == {
        "PROTOCOL_COFRE_ENDERECO": "https://x.invalid/s3",
        "PROTOCOL_COFRE_SEGREDO": "s",
    }, f"repassou errado: {sorted(demo.do_cofre(amb))}")


TESTES.append(t_a_demonstracao_repassa_so_o_cofre)


def t_a_copia_nao_ressuscita_quem_foi_apagado():
    """Auditoria de 01/12/2026. A cópia diária lia o documento no depósito
    principal e o gravava na cópia SEM a trava do apagamento: um apagamento
    que caísse entre as duas coisas tirava o documento dos dois lugares e a
    cópia o regravava em seguida — para sempre, porque a cópia nunca apaga.
    Agora cada documento é copiado com a trava segurada, e o que sumiu do
    principal nesse meio tempo é pulado."""
    import fcntl
    import os
    import tempfile

    import boto3
    from moto import mock_aws

    from servidor import deposito

    with mock_aws(), tempfile.TemporaryDirectory() as d:
        pasta = pathlib.Path(d)
        cliente = boto3.client("s3", region_name="sa-east-1")
        for balde in ("principal", "copia"):
            cliente.create_bucket(Bucket=balde, CreateBucketConfiguration={"LocationConstraint": "sa-east-1"})
        principal, copia = cofre.NoS3(cliente, "principal"), cofre.NoS3(cliente, "copia")
        principal.trocar(SIND, A, "p1", {"sentenca.pdf": b"um"})
        principal.trocar(SIND, B, "p2", {"rg.pdf": b"dois"})

        # A TRAVA ESTÁ SEGURADA enquanto a cópia grava.
        travada = []
        gravar = copia._gravar
        def espia(chave, corpo):
            fd = os.open(pasta / deposito.TRAVA_DO_APAGAMENTO, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                travada.append(False); fcntl.flock(fd, fcntl.LOCK_UN)
            except BlockingIOError:
                travada.append(True)
            finally:
                os.close(fd)
            return gravar(chave, corpo)
        copia._gravar = espia
        # E A PESSOA B É APAGADA depois de a lista ser feita, antes da vez dela.
        tamanhos = principal._tamanhos
        def lista_e_apaga(prefixo):
            saida = tamanhos(prefixo)
            principal.apagar(SIND, B, [])
            return saida
        principal._tamanhos = lista_e_apaga
        feito = cofre.espelhar(principal, copia, SIND, pasta=pasta)
        checa(travada and all(travada), f"a cópia gravou sem segurar a trava do apagamento: {travada}")
        checa(copia.contar(SIND, B) == {} and copia.ler(SIND, A, "sentenca.pdf") == b"um",
              f"O DOCUMENTO DE QUEM FOI APAGADO VOLTOU NA CÓPIA: {copia.contar(SIND, B)}")
        checa(feito["copiados"] >= 1, f"a conta da cópia: {feito}")


TESTES.append(t_a_copia_nao_ressuscita_quem_foi_apagado)


def main() -> int:
    print("=" * 70)
    print("COFRE — onde os documentos ficam, no disco e na nuvem")
    print("=" * 70)
    for teste in TESTES:
        try:
            teste()
        except Exception as exc:  # noqa: BLE001
            falhas.append(f"{teste.__name__}: levantou "
                          f"{type(exc).__name__}: {exc}")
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
