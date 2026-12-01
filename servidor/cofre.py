"""
O cofre: onde os documentos das pessoas ficam guardados.

SÃO DOIS, COM O MESMO CONTRATO. `NoDisco` é a pasta do servidor, do jeito que
sempre foi (`entrega/<cpf>/`, `historico/<cpf>/…`), e continua sendo o que a
demonstração e os testes usam. `NoS3` é um depósito privado na nuvem, falado
no padrão S3 — que a Supabase, a AWS e o Google aceitam, de modo que trocar
de fornecedor é trocar o endereço na configuração, e não reescrever isto.

SÓ OS PDFs MORAM AQUI. O diário, o rol e as planilhas continuam onde estão:
são pequenos, e é o diário — não o cofre — que diz quem enviou o quê. O
cofre é burro de propósito: guarda bytes sob (sindicato, CPF, nome) e nada
decide.

AS TRÊS REGRAS QUE ESTE ARQUIVO EXISTE PARA GARANTIR:

**Nada vindo de fora vira caminho.** Sindicato, CPF, protocolo e nome de
arquivo passam por uma forma fechada antes de compor qualquer chave. No S3
não existe `..`, mas existe prefixo: `sind/0000091006` é prefixo de
`sind/00000910066`, e é por isso que toda listagem termina em barra.

**Um sindicato não alcança o outro.** A chave começa pelo apelido, que vem
do cadastro e nunca do pedido. Não há operação aqui que receba um caminho
pronto.

**O depósito na nuvem fica no Brasil e fala cifrado.** A região é conferida
contra uma lista, e `http://` é recusado. Configuração pela metade não cai
no disco em silêncio: o servidor não sobe. Na dúvida, falha fechado.

A ORDEM DO REENVIO NO S3 — copiar o antigo para o histórico, apagar o
antigo, gravar o novo — é a que GRITA se cair no meio: sobra pasta vazia com
linha no diário, e o verificador reprova. A ordem "gravar por cima e limpar
depois" deixaria um conjunto misturado, metade de cada envio, com cara de
inteiro. É a mesma escolha de `deposito.py`: entre o erro que aparece e o
que não aparece, o que aparece.
"""

from __future__ import annotations

import datetime as dt
import contextlib
import os
import pathlib
import re
import shutil
import time
from dataclasses import dataclass, field

from .entidades import APELIDO, Entidade

#: A forma do contrato: minúsculas, dígitos, hífen, sublinhado — e `.pdf`
#: (`certidao_transito.pdf`, `sentenca-2.pdf`). Sem espaço, sem barra, sem
#: ponto no meio. O nome que o usuário deu ao arquivo nunca chega aqui; quem
#: nomeia é `validacao` e `ingestao`.
_NOME = re.compile(r"^[a-z0-9](?:[a-z0-9_-]{0,62})\.pdf\Z")
_CPF = re.compile(r"^[0-9]{11}\Z")
_PROTOCOLO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}\Z")

ENTREGA = "entrega"
HISTORICO = "historico"
PARCIAL = ".parcial"
#: O envio de uma conta que ainda não provou ser a pessoa. Fica FORA da
#: pasta dela: nada que lê a pasta (o sindicato, o escritório, a leitura dos
#: documentos) o encontra, e é o lugar, não uma marca, que garante isso.
ESPERA = "espera"
#: O documento de identidade de quem pediu a verificação. Vive só até alguém
#: conferir: decidido, é apagado — guardar RG de quem já foi conferido é
#: guardar o que não se usa mais.
IDENTIDADE = "identidade"
_DA_IDENTIDADE = "documento.pdf"

MODO_PASTA = 0o700
MODO_ARQUIVO = 0o600

#: Onde o depósito pode estar. "Dado de filiado não sai do Brasil" deixa de
#: ser combinado e vira conferência: região fora desta lista não sobe.
#: (`sa-east-1` é São Paulo na AWS e na Supabase; `southamerica-east1`, no
#: Google.)
REGIOES_NO_BRASIL = frozenset({"sa-east-1", "southamerica-east1"})


class Recusado(ValueError):
    """Um identificador não tem a forma do contrato. Nada foi tocado."""


class NaoHa(LookupError):
    """Não existe esse documento para essa pessoa nesse sindicato."""


class AjusteRecusado(ValueError):
    """A configuração do depósito na nuvem está errada ou pela metade."""


def _conferir(ent: Entidade, cpf: str, *, nomes=(), protocolos=()) -> None:
    # O apelido já foi validado no cadastro; conferir de novo custa nada e
    # tira deste arquivo a dependência de que todo chamador tenha passado
    # por lá.
    if not APELIDO.match(ent.apelido):
        raise Recusado("sindicato fora da forma")
    if not isinstance(cpf, str) or not _CPF.match(cpf):
        raise Recusado("o cofre exige CPF de 11 dígitos")
    for nome in nomes:
        if not isinstance(nome, str) or not _NOME.match(nome):
            raise Recusado("nome de arquivo fora do contrato")
    for p in protocolos:
        if not isinstance(p, str) or not _PROTOCOLO.match(p):
            raise Recusado("protocolo fora da forma")


def _marca(protocolo: str) -> str:
    # O PROTOCOLO VAI NO NOME: só com o segundo, dois reenvios da mesma
    # pessoa no mesmo segundo cairiam no mesmo lugar do histórico.
    agora = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S")
    return f"{agora}-{protocolo}"


#: O DOCUMENTO QUE O SINDICATO MANDOU TEM NOME PRÓPRIO: `<tipo>-s<N>.pdf`.
#: É o nome que diz de quem é o arquivo, e não uma tabela ao lado, porque o
#: cofre tem de saber disso sozinho: o reenvio da pessoa troca os documentos
#: DELA, e o que o sindicato mandou continua onde está. (O tipo continua no
#: começo do nome, que é por onde o resto do sistema o lê.)
_DO_SINDICATO = re.compile(r"-s[0-9]{1,4}\.pdf\Z")


def e_do_sindicato(nome: str) -> bool:
    return bool(_DO_SINDICATO.search(nome))


def nome_do_sindicato(tipo: str, indice: int) -> str:
    return f"{tipo}-s{indice}.pdf"


def _so_da_pessoa(arquivos) -> None:
    """O envio da pessoa não grava com nome de documento do sindicato: ele
    passaria a sobreviver aos reenvios dela, e a parecer de outra origem."""
    for nome in arquivos:
        if e_do_sindicato(nome):
            raise Recusado(f"nome reservado ao sindicato: {nome!r}")


# ----------------------------------------------------------------- disco


class NoDisco:
    """A pasta do servidor. O formato é o que `conferir_entrega.py` abre."""

    def __init__(self, raiz: pathlib.Path) -> None:
        self._raiz = pathlib.Path(raiz)

    def _atual(self, ent: Entidade, cpf: str) -> pathlib.Path:
        return ent.pasta(self._raiz) / ENTREGA / cpf

    def _historico(self, ent: Entidade, cpf: str) -> pathlib.Path:
        return ent.pasta(self._raiz) / HISTORICO / cpf

    def nomes(self, ent: Entidade, cpf: str) -> list[str]:
        _conferir(ent, cpf)
        pasta = self._atual(ent, cpf)
        if not pasta.is_dir():
            return []
        return sorted(a.name for a in pasta.glob("*.pdf") if a.is_file())

    def ler(self, ent: Entidade, cpf: str, nome: str) -> bytes:
        _conferir(ent, cpf, nomes=[nome])
        try:
            return (self._atual(ent, cpf) / nome).read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            raise NaoHa(nome) from None

    def trocar(self, ent: Entidade, cpf: str, protocolo: str,
               arquivos: dict[str, bytes]) -> str:
        _conferir(ent, cpf, nomes=arquivos, protocolos=[protocolo])
        _so_da_pessoa(arquivos)
        pasta = ent.pasta(self._raiz)

        # Montados de lado e trocados de uma vez.
        montagem = pasta / PARCIAL / protocolo
        if montagem.exists():
            shutil.rmtree(montagem)
        montagem.mkdir(parents=True)
        os.chmod(montagem, MODO_PASTA)
        for nome, corpo in arquivos.items():
            alvo = montagem / nome
            alvo.write_bytes(corpo)
            os.chmod(alvo, MODO_ARQUIVO)

        entrega = pasta / ENTREGA
        entrega.mkdir(parents=True, exist_ok=True)
        os.chmod(entrega, MODO_PASTA)
        destino = entrega / cpf

        # O QUE O SINDICATO MANDOU ENTRA NA MONTAGEM ANTES DA TROCA, por
        # ligação: em nenhum instante ele deixa de existir em algum lugar,
        # e a troca da pasta continua sendo um movimento só.
        do_sindicato, da_pessoa = [], []
        if destino.is_dir():
            for velho in sorted(destino.iterdir()):
                (do_sindicato if e_do_sindicato(velho.name)
                 else da_pessoa).append(velho.name)
        for nome in do_sindicato:
            try:
                os.link(destino / nome, montagem / nome)
            except OSError:
                shutil.copy2(destino / nome, montagem / nome)

        substituiu = ""
        if da_pessoa:
            guarda = self._historico(ent, cpf) / _marca(protocolo)
            guarda.parent.mkdir(parents=True, exist_ok=True)
            destino.replace(guarda)
            montagem.replace(destino)
            # No histórico fica o que a PESSOA tinha enviado.
            for nome in do_sindicato:
                (guarda / nome).unlink()
            substituiu = str(guarda.relative_to(pasta))
        elif destino.exists():
            sai = pasta / PARCIAL / (protocolo + "-sai")
            if sai.exists():
                shutil.rmtree(sai)
            destino.replace(sai)
            montagem.replace(destino)
            shutil.rmtree(sai)
        else:
            montagem.replace(destino)
        try:
            (pasta / PARCIAL).rmdir()
        except OSError:
            pass
        return substituiu

    def acrescentar(self, ent: Entidade, cpf: str, nome: str,
                    corpo: bytes) -> None:
        _conferir(ent, cpf, nomes=[nome])
        destino = self._atual(ent, cpf)
        destino.mkdir(parents=True, exist_ok=True)
        (destino / nome).write_bytes(corpo)

    def _espera(self, ent: Entidade, cpf: str) -> pathlib.Path:
        return ent.pasta(self._raiz) / ESPERA / cpf

    def guardar_a_espera(self, ent: Entidade, cpf: str,
                         arquivos: dict[str, bytes]) -> None:
        _conferir(ent, cpf, nomes=arquivos)
        _so_da_pessoa(arquivos)
        alvo = self._espera(ent, cpf)
        if alvo.exists():
            shutil.rmtree(alvo)
        alvo.mkdir(parents=True)
        os.chmod(alvo.parent, MODO_PASTA)
        os.chmod(alvo, MODO_PASTA)
        for nome, corpo in arquivos.items():
            (alvo / nome).write_bytes(corpo)
            os.chmod(alvo / nome, MODO_ARQUIVO)

    def a_espera(self, ent: Entidade, cpf: str) -> dict[str, bytes]:
        _conferir(ent, cpf)
        alvo = self._espera(ent, cpf)
        if not alvo.is_dir():
            return {}
        return {a.name: a.read_bytes() for a in sorted(alvo.glob("*.pdf"))
                if a.is_file() and _NOME.match(a.name)}

    def soltar_a_espera(self, ent: Entidade, cpf: str) -> int:
        _conferir(ent, cpf)
        alvo = self._espera(ent, cpf)
        if not alvo.is_dir():
            return 0
        foram = sum(1 for f in alvo.rglob("*") if f.is_file())
        shutil.rmtree(alvo)
        return foram

    def _identidade(self, ent: Entidade, cpf: str) -> pathlib.Path:
        return ent.pasta(self._raiz) / IDENTIDADE / cpf

    def guardar_identidade(self, ent: Entidade, cpf: str, corpo: bytes) -> None:
        _conferir(ent, cpf)
        alvo = self._identidade(ent, cpf)
        alvo.mkdir(parents=True, exist_ok=True)
        os.chmod(alvo.parent, MODO_PASTA)
        os.chmod(alvo, MODO_PASTA)
        (alvo / _DA_IDENTIDADE).write_bytes(corpo)
        os.chmod(alvo / _DA_IDENTIDADE, MODO_ARQUIVO)

    def identidade(self, ent: Entidade, cpf: str) -> bytes | None:
        _conferir(ent, cpf)
        try:
            return (self._identidade(ent, cpf) / _DA_IDENTIDADE).read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            return None

    def soltar_identidade(self, ent: Entidade, cpf: str) -> int:
        _conferir(ent, cpf)
        alvo = self._identidade(ent, cpf)
        if not alvo.is_dir():
            return 0
        foram = sum(1 for f in alvo.rglob("*") if f.is_file())
        shutil.rmtree(alvo)
        return foram

    def contar(self, ent: Entidade, cpf: str) -> dict[str, int]:
        _conferir(ent, cpf)
        achado = {}
        for rotulo, alvo in ((ENTREGA, self._atual(ent, cpf)),
                             (HISTORICO, self._historico(ent, cpf)),
                             (ESPERA, self._espera(ent, cpf)),
                             (IDENTIDADE, self._identidade(ent, cpf))):
            if alvo.is_dir():
                n = sum(1 for f in alvo.rglob("*") if f.is_file())
                if n:
                    achado[rotulo] = n
        return achado

    def apagar(self, ent: Entidade, cpf: str, protocolos) -> int:
        protocolos = list(protocolos)
        _conferir(ent, cpf, protocolos=protocolos)
        pasta = ent.pasta(self._raiz)
        alvos = [self._atual(ent, cpf), self._historico(ent, cpf),
                 self._espera(ent, cpf), self._identidade(ent, cpf)]
        # A ÁREA DE MONTAGEM é indexada por protocolo: um envio que caiu
        # entre montar e trocar deixa o documento ali.
        alvos += [pasta / PARCIAL / p for p in protocolos]
        # e a pasta de saída de uma troca que caiu no meio (`trocar`)
        alvos += [pasta / PARCIAL / (p + "-sai") for p in protocolos]
        foram = 0
        for alvo in alvos:
            if alvo.is_dir():
                foram += sum(1 for f in alvo.rglob("*") if f.is_file())
                shutil.rmtree(alvo)
        return foram


    def esvaziar(self, ent: Entidade) -> int:
        """Tira TODOS os documentos de um sindicato. Só a demonstração
        chama, ao recomeçar do zero."""
        _conferir(ent, "00000000000")
        pasta = ent.pasta(self._raiz)
        foram = 0
        for alvo in (pasta / ENTREGA, pasta / HISTORICO, pasta / PARCIAL,
                     pasta / ESPERA, pasta / IDENTIDADE):
            if alvo.is_dir():
                # O manifesto mora em `entrega/` e não é documento de ninguém.
                foram += sum(1 for f in alvo.rglob("*.pdf") if f.is_file())
                for filho in alvo.iterdir():
                    if filho.is_dir():
                        shutil.rmtree(filho)
        return foram


# -------------------------------------------------------------------- S3


class NoS3:
    """Um depósito privado, no padrão S3.

    A chave é `<sindicato>/<cpf>/atual/<nome>` e
    `<sindicato>/<cpf>/historico/<quando>-<protocolo>/<nome>`.

    O CPF ESTÁ NA CHAVE, em claro, e é decisão: o banco que mora no mesmo
    projeto já guarda o CPF em claro (`documento.cpf`), então escondê-lo
    aqui não protegeria nada — e um embaralhamento com segredo criaria um
    jeito novo de perder documento: perdeu o segredo, perdeu o endereço de
    todos.
    """

    def __init__(self, cliente, balde: str) -> None:
        self._s3 = cliente
        self._balde = balde

    # A BARRA NO FIM É A REGRA: sem ela, o prefixo de um CPF ou de um
    # sindicato alcança o vizinho cujo nome começa igual.
    @staticmethod
    def _da_pessoa(ent: Entidade, cpf: str) -> str:
        return f"{ent.apelido}/{cpf}/"

    def _atual(self, ent: Entidade, cpf: str) -> str:
        return self._da_pessoa(ent, cpf) + "atual/"

    def _chaves(self, prefixo: str) -> list[str]:
        assert prefixo.endswith("/"), "listagem sem barra alcança o vizinho"
        chaves: list[str] = []
        continua = None
        while True:
            extra = {"ContinuationToken": continua} if continua else {}
            pagina = self._s3.list_objects_v2(
                Bucket=self._balde, Prefix=prefixo, **extra)
            chaves += [o["Key"] for o in pagina.get("Contents", [])]
            if not pagina.get("IsTruncated"):
                return chaves
            continua = pagina["NextContinuationToken"]

    def _gravar(self, chave: str, corpo: bytes) -> None:
        self._s3.put_object(Bucket=self._balde, Key=chave, Body=corpo,
                            ContentType="application/pdf")

    def _gravar_todos(self, prefixo: str, arquivos: dict[str, bytes]) -> None:
        """Grava o conjunto INTEIRO, ou nada dele.

        A nuvem falha no meio — é rede. Cada arquivo é tentado três vezes;
        se mesmo assim um não entra, os que já entraram SAEM e o erro sobe.
        Sem isto ficava metade de um envio na pasta, com a linha do diário
        dizendo o envio todo: o conjunto misturado, com cara de inteiro,
        que o cabeçalho deste arquivo diz que não pode existir.
        """
        gravados: list[str] = []
        try:
            for nome, corpo in arquivos.items():
                for tentativa in range(3):
                    try:
                        self._gravar(prefixo + nome, corpo)
                        break
                    except Exception:  # noqa: BLE001
                        if tentativa == 2:
                            raise
                        time.sleep(0.2 * (tentativa + 1))
                gravados.append(prefixo + nome)
        except Exception:
            for chave in gravados:
                try:
                    self._s3.delete_object(Bucket=self._balde, Key=chave)
                except Exception:  # noqa: BLE001
                    pass        # o que sobrar, o verificador acusa
            raise

    def _tamanhos(self, prefixo: str) -> dict[str, int]:
        """chave -> tamanho, de tudo sob o prefixo. Para a cópia."""
        assert prefixo.endswith("/"), "listagem sem barra alcança o vizinho"
        achado: dict[str, int] = {}
        continua = None
        while True:
            extra = {"ContinuationToken": continua} if continua else {}
            pagina = self._s3.list_objects_v2(
                Bucket=self._balde, Prefix=prefixo, **extra)
            for o in pagina.get("Contents", []):
                achado[o["Key"]] = int(o["Size"])
            if not pagina.get("IsTruncated"):
                return achado
            continua = pagina.get("NextContinuationToken")

    def nomes(self, ent: Entidade, cpf: str) -> list[str]:
        _conferir(ent, cpf)
        prefixo = self._atual(ent, cpf)
        return sorted(
            c[len(prefixo):] for c in self._chaves(prefixo)
            if _NOME.match(c[len(prefixo):])
        )

    def ler(self, ent: Entidade, cpf: str, nome: str) -> bytes:
        _conferir(ent, cpf, nomes=[nome])
        try:
            resposta = self._s3.get_object(
                Bucket=self._balde, Key=self._atual(ent, cpf) + nome)
        except self._s3.exceptions.NoSuchKey:
            raise NaoHa(nome) from None
        return resposta["Body"].read()

    def trocar(self, ent: Entidade, cpf: str, protocolo: str,
               arquivos: dict[str, bytes]) -> str:
        _conferir(ent, cpf, nomes=arquivos, protocolos=[protocolo])
        _so_da_pessoa(arquivos)
        atual = self._atual(ent, cpf)
        # Só o que a PESSOA enviou sai: o do sindicato fica onde está.
        antigos = [c for c in self._chaves(atual) if not e_do_sindicato(c)]

        substituiu = ""
        if antigos:
            guarda = (f"{self._da_pessoa(ent, cpf)}{HISTORICO}/"
                      f"{_marca(protocolo)}/")
            for chave in antigos:
                self._s3.copy_object(
                    Bucket=self._balde, Key=guarda + chave[len(atual):],
                    CopySource={"Bucket": self._balde, "Key": chave})
            # Só depois de TODOS copiados. Ver o cabeçalho para a ordem.
            for chave in antigos:
                self._s3.delete_object(Bucket=self._balde, Key=chave)
            substituiu = guarda.rstrip("/")[len(ent.apelido) + 1:]

        self._gravar_todos(atual, arquivos)
        return substituiu

    def acrescentar(self, ent: Entidade, cpf: str, nome: str,
                    corpo: bytes) -> None:
        _conferir(ent, cpf, nomes=[nome])
        self._gravar(self._atual(ent, cpf) + nome, corpo)

    def _espera(self, ent: Entidade, cpf: str) -> str:
        return self._da_pessoa(ent, cpf) + ESPERA + "/"

    def guardar_a_espera(self, ent: Entidade, cpf: str,
                         arquivos: dict[str, bytes]) -> None:
        _conferir(ent, cpf, nomes=arquivos)
        _so_da_pessoa(arquivos)
        prefixo = self._espera(ent, cpf)
        for chave in self._chaves(prefixo):
            self._s3.delete_object(Bucket=self._balde, Key=chave)
        self._gravar_todos(prefixo, arquivos)

    def a_espera(self, ent: Entidade, cpf: str) -> dict[str, bytes]:
        _conferir(ent, cpf)
        prefixo = self._espera(ent, cpf)
        achado = {}
        for chave in sorted(self._chaves(prefixo)):
            nome = chave[len(prefixo):]
            if _NOME.match(nome):
                achado[nome] = self._s3.get_object(
                    Bucket=self._balde, Key=chave)["Body"].read()
        return achado

    def soltar_a_espera(self, ent: Entidade, cpf: str) -> int:
        _conferir(ent, cpf)
        chaves = self._chaves(self._espera(ent, cpf))
        for chave in chaves:
            self._s3.delete_object(Bucket=self._balde, Key=chave)
        return len(chaves)

    def _identidade(self, ent: Entidade, cpf: str) -> str:
        return f"{self._da_pessoa(ent, cpf)}{IDENTIDADE}/{_DA_IDENTIDADE}"

    def guardar_identidade(self, ent: Entidade, cpf: str, corpo: bytes) -> None:
        _conferir(ent, cpf)
        self._gravar(self._identidade(ent, cpf), corpo)

    def identidade(self, ent: Entidade, cpf: str) -> bytes | None:
        _conferir(ent, cpf)
        try:
            return self._s3.get_object(
                Bucket=self._balde,
                Key=self._identidade(ent, cpf))["Body"].read()
        except self._s3.exceptions.NoSuchKey:
            return None

    def soltar_identidade(self, ent: Entidade, cpf: str) -> int:
        _conferir(ent, cpf)
        chaves = self._chaves(f"{self._da_pessoa(ent, cpf)}{IDENTIDADE}/")
        for chave in chaves:
            self._s3.delete_object(Bucket=self._balde, Key=chave)
        return len(chaves)

    def contar(self, ent: Entidade, cpf: str) -> dict[str, int]:
        _conferir(ent, cpf)
        base = self._da_pessoa(ent, cpf)
        achado: dict[str, int] = {}
        for chave in self._chaves(base):
            resto = chave[len(base):]
            rotulo = (ENTREGA if resto.startswith("atual/")
                      else IDENTIDADE if resto.startswith(IDENTIDADE + "/")
                      else ESPERA if resto.startswith(ESPERA + "/")
                      else HISTORICO)
            achado[rotulo] = achado.get(rotulo, 0) + 1
        return achado

    def apagar(self, ent: Entidade, cpf: str, protocolos) -> int:
        # Os protocolos não mudam nada aqui — no S3 não há área de montagem,
        # tudo dela mora sob o prefixo dela — mas são conferidos do mesmo
        # jeito, para os dois cofres recusarem as mesmas coisas.
        _conferir(ent, cpf, protocolos=list(protocolos))
        chaves = self._chaves(self._da_pessoa(ent, cpf))
        for chave in chaves:
            self._s3.delete_object(Bucket=self._balde, Key=chave)
        return len(chaves)


    def esvaziar(self, ent: Entidade) -> int:
        """Tira TODOS os documentos de um sindicato. Só a demonstração
        chama, ao recomeçar do zero."""
        _conferir(ent, "00000000000")
        # COM A BARRA: `sind/` não é prefixo de `sind-a/`.
        chaves = self._chaves(f"{ent.apelido}/")
        for chave in chaves:
            self._s3.delete_object(Bucket=self._balde, Key=chave)
        return len(chaves)


# ---------------------------------------------------------- configuração

_VARIAVEIS = {
    "endereco": "PROTOCOL_COFRE_ENDERECO",
    "regiao": "PROTOCOL_COFRE_REGIAO",
    "balde": "PROTOCOL_COFRE_BALDE",
    "chave_id": "PROTOCOL_COFRE_CHAVE_ID",
    "segredo": "PROTOCOL_COFRE_SEGREDO",
}


@dataclass(frozen=True)
class Ajuste:
    endereco: str
    regiao: str
    balde: str
    chave_id: str = field(repr=False)
    #: FORA DO `repr`: um ajuste impresso num log de erro não leva a chave.
    segredo: str = field(repr=False)


#: A CÓPIA DE SEGURANÇA dos documentos: um SEGUNDO depósito, com as mesmas
#: exigências do primeiro. As cinco: PROTOCOL_COPIA_ENDERECO,
#: PROTOCOL_COPIA_REGIAO, PROTOCOL_COPIA_BALDE, PROTOCOL_COPIA_CHAVE_ID e
#: PROTOCOL_COPIA_SEGREDO.
_VARIAVEIS_DA_COPIA = {
    "endereco": "PROTOCOL_COPIA_ENDERECO",
    "regiao": "PROTOCOL_COPIA_REGIAO",
    "balde": "PROTOCOL_COPIA_BALDE",
    "chave_id": "PROTOCOL_COPIA_CHAVE_ID",
    "segredo": "PROTOCOL_COPIA_SEGREDO",
}


def ajuste_do_ambiente(amb) -> Ajuste | None:
    """O depósito na nuvem, se configurado. `None` é "use o disco".

    TUDO OU NADA. Quatro variáveis de cinco não é "quase configurado": é um
    servidor que o operador acha que grava na nuvem e grava no disco — que,
    numa hospedagem sem disco permanente, some no reinício. Não sobe.
    """
    return _ajuste(amb, _VARIAVEIS, "depósito de documentos")


def ajuste_da_copia(amb) -> Ajuste | None:
    """O depósito da CÓPIA, se configurado. `None` é "não há cópia"."""
    return _ajuste(amb, _VARIAVEIS_DA_COPIA, "cópia dos documentos")


def conferir_que_sao_dois(principal: Ajuste | None,
                          copia: Ajuste | None) -> None:
    """A cópia no mesmo depósito do principal não é cópia: o erro, ou o
    acidente, que leva um leva o outro."""
    if (principal is not None and copia is not None
            and (principal.endereco.rstrip("/"), principal.balde)
            == (copia.endereco.rstrip("/"), copia.balde)):
        raise AjusteRecusado(
            "a cópia dos documentos aponta para o MESMO depósito do "
            "principal — isso não é uma cópia")


def _ajuste(amb, variaveis: dict, o_que: str) -> Ajuste | None:
    valores = {k: (amb.get(v) or "").strip() for k, v in variaveis.items()}
    if not any(valores.values()):
        return None
    faltam = [variaveis[k] for k, v in valores.items() if not v]
    if faltam:
        raise AjusteRecusado(
            f"{o_que} configurado pela metade — falta "
            + ", ".join(sorted(faltam)))
    if not valores["endereco"].startswith("https://"):
        raise AjusteRecusado(
            f"{variaveis['endereco']} precisa começar com https:// — "
            "documento de filiado não trafega sem cifra")
    if valores["regiao"] not in REGIOES_NO_BRASIL:
        raise AjusteRecusado(
            f"{variaveis['regiao']}={valores['regiao']!r} não é uma região "
            "no Brasil — dado de filiado não sai do país. Aceitas: "
            + ", ".join(sorted(REGIOES_NO_BRASIL)))
    return Ajuste(**valores)


def copia(raiz: pathlib.Path, amb=None):
    """O depósito da cópia de segurança, pelo ambiente — ou `None`."""
    amb = os.environ if amb is None else amb
    ajuste = ajuste_da_copia(amb)
    if ajuste is None:
        return None
    conferir_que_sao_dois(ajuste_do_ambiente(amb), ajuste)
    if ajuste not in _clientes_da_copia:
        _clientes_da_copia.clear()
        _clientes_da_copia[ajuste] = abrir(raiz, ajuste)
    return _clientes_da_copia[ajuste]


def espelhar(origem, destino, ent: Entidade, *,
             pasta: pathlib.Path | None = None) -> dict[str, int]:
    """Leva para a cópia o que ela ainda não tem DESTE sindicato.

    NUNCA APAGA NA CÓPIA. Se o principal for esvaziado por engano, por um
    defeito ou por alguém, a cópia é o que sobra — e uma cópia que seguisse
    o principal em tudo sumiria junto. Quem tira da cópia é o apagamento a
    pedido, pessoa por pessoa (`apagamento.apagar`).

    "Já tem" é mesmo caminho E mesmo tamanho: o reenvio regrava
    `atual/sentenca.pdf`, e o que estava lá já foi para o histórico (que
    também é copiado), então regravar por cima na cópia não perde nada.
    """
    _conferir(ent, "00000000000")
    prefixo = f"{ent.apelido}/"
    la = destino._tamanhos(prefixo)
    copiados = ja = 0
    for chave, tamanho in sorted(origem._tamanhos(prefixo).items()):
        if la.get(chave) == tamanho:
            ja += 1
            continue
        # CADA DOCUMENTO É COPIADO COM A TRAVA DO APAGAMENTO SEGURADA, e
        # lido DENTRO dela. Sem isso, um apagamento que caísse entre a
        # leitura e a gravação tirava o documento dos dois lugares e a
        # cópia o regravava em seguida — para sempre, porque ela nunca
        # apaga (auditoria de 01/12/2026). A trava é por documento, não
        # pela rodada: o apagamento não espera a cópia inteira.
        with _trava_do_apagamento(pasta):
            try:
                corpo = origem._s3.get_object(
                    Bucket=origem._balde, Key=chave)["Body"].read()
            except Exception as e:  # noqa: BLE001
                # SUMIU DO PRINCIPAL depois da lista: foi apagado. Pula.
                if _nao_existe(e):
                    continue
                raise
            destino._gravar(chave, corpo)
        copiados += 1
    return {"copiados": copiados, "ja_estavam": ja}


@contextlib.contextmanager
def _trava_do_apagamento(pasta):
    """A trava do apagamento desta entidade — ou nada, para quem chama sem
    pasta (não há apagamento concorrente a temer num teste de cofre)."""
    if pasta is None:
        yield
        return
    from . import deposito

    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        yield


def _nao_existe(erro: Exception) -> bool:
    codigo = getattr(erro, "response", {}).get("Error", {}).get("Code", "")
    return codigo in ("NoSuchKey", "404", "NotFound")


_clientes: dict = {}
_clientes_da_copia: dict = {}


def padrao(raiz: pathlib.Path, amb=None):
    """O cofre que ESTE processo deve usar, pelo ambiente.

    É O PADRÃO DE TODO MUNDO — servidor e ferramentas de linha de comando —
    e isso é de propósito. Se cada chamador escolhesse, bastaria um esquecer
    para a ferramenta de apagamento olhar o disco, não achar nada e declarar
    "não sobrou documento" com todos eles inteiros na nuvem.
    """
    ajuste = ajuste_do_ambiente(os.environ if amb is None else amb)
    if ajuste is None:
        return NoDisco(raiz)
    # O cliente é reaproveitado: abrir conexão cifrada a cada documento
    # custaria mais que o documento.
    if ajuste not in _clientes:
        _clientes.clear()
        _clientes[ajuste] = abrir(raiz, ajuste)
    return _clientes[ajuste]


def abrir(raiz: pathlib.Path, ajuste: Ajuste | None):
    """O cofre deste servidor: o da nuvem se há ajuste, senão o disco."""
    if ajuste is None:
        return NoDisco(raiz)
    # Importado AQUI: quem usa o disco não carrega a biblioteca da nuvem.
    import boto3
    from boto3.session import Config

    cliente = boto3.client(
        "s3",
        endpoint_url=ajuste.endereco,
        region_name=ajuste.regiao,
        aws_access_key_id=ajuste.chave_id,
        aws_secret_access_key=ajuste.segredo,
        config=Config(
            signature_version="s3v4",
            # `path`: o depósito vai no caminho, não no nome do servidor —
            # é o que a Supabase e os compatíveis esperam.
            s3={"addressing_style": "path"},
            # Um depósito lento não pode prender o pedido de uma pessoa
            # para sempre.
            connect_timeout=10, read_timeout=60,
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )
    return NoS3(cliente, ajuste.balde)
