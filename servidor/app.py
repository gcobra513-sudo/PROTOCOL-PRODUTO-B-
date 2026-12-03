"""
A aplicação HTTP do portal.

O QUE NUNCA ENTRA NO LOG: CPF, código de acesso, token de sessão, nome,
endereço, e-mail e conteúdo de arquivo. O log registra o que aconteceu, com o
marcador HMAC do CPF quando precisa correlacionar dois eventos. Log é a fuga
de dados pessoais mais comum que existe, porque ninguém o trata como se fosse
um banco de dados — e ele é, só que sem controle de acesso e com backup
automático.

O QUE A RESPOSTA NUNCA DIZ: se um CPF está ou não no rol da entidade. Pedir
código devolve a mesma coisa nos dois casos. A diferença é que num deles sai
e-mail. Qualquer outra escolha transforma o portal numa consulta de filiação.

Essa frase já foi falsa por um ramo. A falha de ENTREGA virava 502, e o 502
só era alcançável quando o CPF está num dos róis — o de fora já tinha
voltado 202 antes. Hoje a falha de entrega vai para o log e a resposta não
muda. FICA UM CANAL ABERTO, e é melhor dizer do que esconder: o ramo de quem
está no rol executa a entrega DENTRO do pedido, então ele demora mais.
Medido com o remetente mais barato que existe, a diferença de mediana foi de
0,855 ms; com SMTP de verdade é maior. Fechar isso exige tirar a entrega do
caminho do pedido, e isso é mudança de desenho, não ajuste de ramo.
"""

from __future__ import annotations

import contextlib
import csv
import dataclasses
import hashlib
import hmac
import io
import json
import logging
import datetime as dt
import pathlib
import ipaddress
import re
import threading
import time
from typing import Annotated

from fastapi import (
    Body, FastAPI, File, Form, HTTPException, Request, UploadFile,
)
from starlette.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

# `conta` e não `cadastro`: `entidades.Cadastro` já ocupa esse nome aqui,
# e a colisão deixava o módulo do contrato invisível em silêncio.
from nucleo import atendimento, atendimento_do_gestor
from nucleo import cadastro as conta
from nucleo import entendimentos, leitura, motor, panorama
from nucleo import dito, participacao, pendencia, teses

from . import cofre as cofres
from . import pdf_isolado
from . import contas as contas_
from . import despacho as despacho_
from . import triagem
from . import documentos_do_sindicato as lote
from . import (
    acervo,
    agenda,
    atendimento_do_escritorio,
    apagamento,
    conferencia,
    conferidas,
    documentos,
    acesso,
    banco,
    chamadas,
    acompanhamento,
    completude,
    deposito,
    entidades,
    escritorios,
    identidade,
    procuracoes,
    ingestao,
    ocr,
    remetente,
    retrato,
    retrato_da_base,
    rol,
    fichas,
    substituidos,
    temas_incluidos,
    trocas,
    validacao,
    vigia,
)
from .config import (
    LIMITE_ARQUIVO_BYTES,
    LIMITE_PACOTE_BYTES,
    MINUTOS_DO_CODIGO,
    Config,
    ConfiguracaoInvalida,
    carregar,
)

log = logging.getLogger("protocol.portal")

#: De quanto em quanto tempo `/saude` manda conferir a conexão com o servidor
#: de e-mail. Cinco minutos: curto o bastante para o monitor saber no mesmo
#: quarto de hora, longo o bastante para que a rota, que é anônima, não
#: sirva para fazer o portal martelar o provedor.
CONFERIR_ENVIO_A_CADA = 300

#: Quantos nomes a lista de "quem você não alcança" leva para a tela. A
#: contagem vai inteira; a lista completa é a planilha da base.
INALCANCAVEIS_NA_TELA = 200


def _hash_curto(texto: str) -> str:
    """Marcador para o log de auditoria. NUNCA o CPF em claro: um log cheio
    de CPF é um segundo banco de dado pessoal, com retenção mais longa e
    menos cuidado que o primeiro."""
    import hashlib

    return hashlib.sha256(str(texto or "").encode("utf-8")).hexdigest()


def _pendencias_vazias() -> list[dict]:
    """As três chaves, vazias. A tela não deve ter de adivinhar a diferença
    entre "nada aqui" e "não calculado"."""
    return [
        {
            "quem": dono,
            "titulo": pendencia.TITULOS[dono],
            "explicacao": pendencia.EXPLICACOES[dono],
            "itens": [],
        }
        for dono in pendencia.DONOS
    ]

PEDACO = 64 * 1024

#: `contribuicao-3.pdf` ou `sentenca.pdf`. Nada de barra, nada de ponto-ponto:
#: o nome vem do cliente e não pode virar caminho.
_NOME_DE_DOCUMENTO = re.compile(r"^[a-z_]+(-\d{1,2})?\.pdf$")

#: Em MODO ENSAIO o servidor devolve o código de acesso na própria resposta
#: HTTP. Isso é o certo para teste e inaceitável com gente real — e um
#: servidor publicado assim fica a UM cadastro de distância de virar
#: vazamento: basta alguém registrar um sindicato de verdade e subir o rol.
#:
#: Então, em ensaio, só se atende entidade cujo apelido começa com isto. A
#: trava é de código, não de procedimento: procedimento se esquece.
#:
#: REEXPORTADO, não redefinido. Uma segunda cópia desta constante é uma
#: divergência esperando acontecer, e foi uma regra escrita em dois lugares
#: que deixou o agendador atender quem o HTTP recusava.
PREFIXO_DEMO = entidades.PREFIXO_DEMO


def _problema(status: int, mensagem: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"erro": mensagem, **extra})


async def _ler_limitado(arquivo: UploadFile, teto: int) -> bytes:
    """Lê com teto. `await arquivo.read()` sem limite é um upload de 4 GB."""
    pedacos: list[bytes] = []
    total = 0
    while True:
        pedaco = await arquivo.read(PEDACO)
        if not pedaco:
            break
        total += len(pedaco)
        if total > teto:
            raise _problema(
                413, f"o arquivo {arquivo.filename!r} passa do limite permitido"
            )
        pedacos.append(pedaco)
    return b"".join(pedacos)


class TetoDeCorpo:
    """Recusa requisição acima do teto ANTES de o corpo ser lido.

    POR QUE NA APLICAÇÃO, E NÃO NO PROXY.

    Numa requisição `multipart`, o FastAPI precisa ler o corpo INTEIRO para
    montar os parâmetros do handler, e o Starlette, ao ler, derrama cada
    arquivo: até 1 MiB em memória, acima disso num arquivo em `/tmp`. Só
    depois disso o corpo da rota roda — e é lá que o token é conferido e que
    os tetos de `LIMITE_ARQUIVO_BYTES` e `LIMITE_PACOTE_BYTES` são
    aplicados. A ordem estava errada: quem não tem token nenhum fazia o
    servidor escrever em disco antes de levar 401.

    A auditoria classificou isso como dependente da implantação, e com
    razão: com um proxy reverso na frente — o nginx recusa acima de 1 MB por
    padrão — a requisição nem chega. Mas `servidor/__main__.py` sobe o
    uvicorn direto, e uma defesa que mora fora do repositório é a mesma
    hipótese não medida que produziu os outros achados desta auditoria. Aqui
    o teto vale em qualquer implantação, inclusive no dia em que alguém
    trocar o proxy sem avisar.

    DOIS CAMINHOS, e os dois MEDIDOS contra um uvicorn de verdade em
    loopback, com 200 MiB tentados contra um teto de 60 MiB:

    - Com `Content-Length` — o que todo navegador manda, e o que o nosso
      portal manda: **413, e o cliente enviou 0 byte de corpo**. A recusa
      sai do cabeçalho, antes de qualquer leitura.
    - Sem `Content-Length`, corpo em pedaços: só dá para contar enquanto
      chega. Medido, a conexão foi cortada depois de **2,7 MiB** dos 200 MiB
      tentados — o controle de fluxo do uvicorn para de puxar quando
      deixamos de alimentar o corpo. Em nenhum dos dois caminhos ficou
      arquivo temporário em disco.

    A primeira versão deste docstring afirmava que a conexão cai no segundo
    caminho, sem que eu tivesse medido. Era o mesmo tipo de hipótese não
    verificada que produziu os sete achados desta auditoria, e só por sorte
    estava na direção certa. Os números acima vieram da medição.
    """

    def __init__(self, app, teto: int) -> None:
        self.app = app
        self.teto = teto

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        declarado = self._declarado(scope)
        if declarado is not None and declarado > self.teto:
            await self._recusar(send)
            return

        lidos = 0

        async def contando():
            nonlocal lidos
            evento = await receive()
            if evento.get("type") == "http.request":
                lidos += len(evento.get("body", b"") or b"")
                if lidos > self.teto:
                    # Corta o fornecimento. O corpo da rota vê o pedido
                    # morrer e nada chega a disco além do que já passou,
                    # que é no máximo um pedaço.
                    return {"type": "http.disconnect"}
            return evento

        await self.app(scope, contando, send)

    def _declarado(self, scope) -> int | None:
        for nome, valor in scope.get("headers") or ():
            if nome == b"content-length":
                try:
                    return int(valor)
                except ValueError:
                    # Cabeçalho ilegível não vale como declaração; o
                    # contador adiante resolve. Não dá para confiar nele
                    # para liberar, só para recusar.
                    return None
        return None

    async def _recusar(self, send) -> None:
        corpo = json.dumps({
            "detail": {
                "erro": f"o pedido passa do limite de "
                        f"{self.teto // (1024 * 1024)} MB por envio"
            }
        }).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(corpo)).encode("ascii")),
            ],
        })
        await send({"type": "http.response.body", "body": corpo})


def origem_normalizada(endereco: str) -> str:
    """O endereço como CHAVE de contagem.

    IPv6 conta pelo BLOCO /64, não pelo endereço: quem tem IPv6 recebe um
    bloco inteiro (18 quintilhões de endereços) e trocava de "origem" a cada
    pedido — o teto por origem nunca enchia (auditoria de 29/11/2026). IPv4
    fica como é. O que não é endereço volta igual: aqui não é lugar de
    recusar ninguém.
    """
    import ipaddress

    try:
        ip = ipaddress.ip_address((endereco or "").strip())
    except ValueError:
        return endereco
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


def _origem(pedido: Request, cfg: Config) -> str:
    return origem_normalizada(_origem_crua(pedido, cfg))


def _origem_crua(pedido: Request, cfg: Config) -> str:
    """Quem está pedindo, para a contagem por hora.

    O ENDEREÇO DO SOCKET MANDA, e o cabeçalho só entra quando quem fala com
    este servidor é um proxy DECLARADO em `PROTOCOL_PROXIES_CONFIAVEIS`.

    Antes era o contrário: devolvia o primeiro valor de `X-Forwarded-For`
    sempre que o cabeçalho existia. Como é cabeçalho de PEDIDO, quem pede
    escolhia a chave da contagem — girando o valor, cada pedido caía num
    balde novo. Medido: com o limite em 3, oito pedidos com o cabeçalho
    variando deram oito 202. E a contagem por origem é o que `acesso.py`
    declara como a defesa contra varrer CPFs para descobrir quem é filiado.

    O comentário antigo dizia que o primeiro valor é o cliente. É o
    contrário: proxy conforme ACRESCENTA ao fim o endereço de quem lhe
    falou, preservando o que veio antes. Então o que o cliente escreveu
    fica no começo, e o que o nosso proxy observou fica no FIM. Por isso o
    último, e por isso só de um proxy que a gente declarou.

    Ignorar o cabeçalho sempre não serve: atrás de proxy todo mundo viraria
    uma origem só, e o primeiro sindicato com atendimento presencial
    fecharia o portão para a fila inteira.

    Supõe UM salto confiável, que é a implantação descrita. Com dois proxies
    nossos em série, o último valor passa a ser o do proxy de dentro, e aqui
    é o lugar de consertar isso — não no cabeçalho.
    """
    peer = pedido.client.host if pedido.client else ""
    # A HOSPEDAGEM QUE ESCREVE O CLIENTE NUM CABEÇALHO PRÓPRIO. No Fly o
    # último valor de `X-Forwarded-For` é o endereço do próprio Fly — a
    # regra de baixo poria o país inteiro numa origem só. Lá o proxy
    # sobrescreve `Fly-Client-IP`, e o servidor só é alcançável por ele. Só
    # vale quando DECLARADO na configuração: sem isso, é cabeçalho de pedido
    # como outro qualquer, e quem pede escolheria a chave.
    if cfg.cabecalho_do_cliente:
        declarado = pedido.headers.get(cfg.cabecalho_do_cliente, "").strip()
        # SÓ UM ENDEREÇO DE REDE É ORIGEM. Texto qualquer, ou uma lista,
        # não é o que o proxy escreve — e aceito como chave deixaria quem
        # pede inventar uma origem nova a cada pedido.
        try:
            declarado = str(ipaddress.ip_address(declarado))
        except ValueError:
            declarado = ""
        # Sem o cabeçalho, cai no endereço do socket — nunca em "passa".
        return declarado or peer or "desconhecido"
    if peer and peer in cfg.proxies_confiaveis:
        encaminhado = pedido.headers.get("x-forwarded-for", "")
        if encaminhado:
            partes = [p.strip() for p in encaminhado.split(",") if p.strip()]
            if partes:
                return partes[-1]
    return peer or "desconhecido"


def exigir_bibliotecas(achar=None) -> None:
    """O servidor não sobe sem o que ele precisa para DIZER NÃO.

    Sem `pypdf`, a conferência de PDF respondia "abre, e tem texto" — isto
    é, aprovava qualquer arquivo. A dúvida nunca vira permissão: é melhor
    não subir, dizendo o que instalar, do que subir aceitando tudo.

    `achar` existe para o teste simular a biblioteca ausente.
    """
    import importlib.util

    achar = achar or importlib.util.find_spec
    faltam = [nome for nome in ("pypdf", "openpyxl", "multipart")
              if achar(nome) is None]
    if faltam:
        raise ConfiguracaoInvalida(
            "faltam bibliotecas que o servidor usa para conferir o que "
            f"recebe: {', '.join(faltam)}. Instale com "
            "`pip install -r servidor/requirements.txt`.")


class EsquecerORetratoAoMudar:
    """O GESTOR QUE MUDOU A BASE VÊ O NÚMERO NOVO. Todo pedido de gravação
    que deu certo nas rotas de um sindicato (`POST /api/entidade/<x>/…`)
    manda esquecer o retrato guardado dele — o painel pode mostrar número de
    minutos atrás a quem só olha, nunca a quem acabou de enviar a planilha.

    Num lugar só, e não rota por rota: rota nova de gravação que esquecesse
    de avisar mostraria o número de antes, com a hora ao lado, a quem acabou
    de mudá-lo. ASGI puro, sem ler o corpo.
    """

    _ROTA = re.compile(r"^/api/entidade/([^/]+)/")
    #: POST QUE SÓ LÊ. Usam POST para o CPF e a pergunta não irem na linha do
    #: endereço, e não mudam a base. Sem esta lista, uma sessão de escritório
    #: alternava a pergunta ao Proto com uma leitura e obrigava a conta da
    #: base inteira em laço (auditoria de 01/12/2026). Rota nova de gravação
    #: continua avisando sozinha: a lista é do que NÃO grava.
    _SO_LEEM = re.compile(
        r"^/api/entidade/[^/]+/"
        r"(atendimento|escritorio/atendimento|escritorio/documento|"
        r"identidades/ver)/?$")

    def __init__(self, app, retratos) -> None:
        self.app = app
        self.retratos = retratos

    async def __call__(self, scope, receive, send):
        casou = (self._ROTA.match(scope.get("path", ""))
                 if scope["type"] == "http" and scope.get("method") == "POST"
                 else None)
        if casou is None or self._SO_LEEM.match(scope.get("path", "")):
            await self.app(scope, receive, send)
            return

        async def enviar(mensagem):
            if (mensagem["type"] == "http.response.start"
                    and mensagem["status"] < 400):
                self.retratos.esquecer(casou.group(1))
            await send(mensagem)

        await self.app(scope, receive, enviar)


class CabecalhosDeProtecao:
    """Acrescenta os cabeçalhos que não dependem de onde o servidor está.

    ASGI puro, sem ler o corpo. `nao_indexar` é para a demonstração: demo
    não é para aparecer em busca. O portal de verdade não leva.
    """

    def __init__(self, app, nao_indexar: bool = False) -> None:
        self.app = app
        self.extra = [
            # NADA DAQUI FICA GUARDADO: as respostas da API levam dado de
            # pessoa, e um computador compartilhado ou um proxy no caminho
            # não pode devolver à pessoa seguinte o que a anterior viu. Só
            # vale para o que ainda não disse o contrário — os arquivos do
            # portal (JS, CSS) são servidos pelo Caddy, não por aqui.
            (b"cache-control", b"no-store"),
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"referrer-policy", b"no-referrer"),
            # O QUE O NAVEGADOR PODE CARREGAR E PARA ONDE PODE FALAR: só
            # daqui. Hoje não há por onde um texto de filiado virar script
            # (o React escapa tudo); esta linha é para o dia em que houver —
            # um script injetado leria o rascunho guardado no navegador e
            # usaria a sessão de um gestor. `'unsafe-inline'` vale SÓ para
            # estilo, que o React escreve no próprio elemento.
            (b"content-security-policy",
             b"default-src 'self'; script-src 'self'; "
             b"style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
             b"font-src 'self' data:; connect-src 'self'; "
             b"frame-src 'self' blob:; object-src 'none'; base-uri 'none'; "
             b"frame-ancestors 'none'; form-action 'self'"),
            # SEMPRE POR HTTPS, depois da primeira visita. O redirecionamento
            # da hospedagem não protege quem digita o endereço sem o `https`.
            (b"strict-transport-security", b"max-age=31536000"),
        ]
        if nao_indexar:
            self.extra.append((b"x-robots-tag", b"noindex, nofollow"))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def enviar(mensagem):
            if mensagem["type"] == "http.response.start":
                ja = {nome.lower() for nome, _ in mensagem.get("headers", [])}
                mensagem = {**mensagem, "headers": [
                    *mensagem.get("headers", []),
                    *[(n, v) for n, v in self.extra if n not in ja]]}
            await send(mensagem)

        await self.app(scope, receive, enviar)


def criar_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or carregar()
    for aviso in cfg.avisos:
        log.warning("CONFIGURAÇÃO: %s", aviso)

    exigir_bibliotecas()
    cfg.raiz.mkdir(parents=True, exist_ok=True)
    cadastro = entidades.Cadastro(cfg.raiz)
    # O SEGREDO É O MESMO DE SEMPRE? Em ensaio ele é sorteado a cada subida,
    # e lá não há quem proteger; fora dele, trocar o segredo desfaz os
    # apagamentos em silêncio (`acesso.fixar_segredo`).
    if not cfg.modo_ensaio:
        acesso.fixar_segredo(cfg.raiz, cfg.segredo)
    portao = acesso.Portao(
        cfg.raiz,
        cfg.segredo,
        emissoes_por_cpf_hora=cfg.emissoes_por_cpf_hora,
        emissoes_por_origem_hora=cfg.emissoes_por_origem_hora,
    )
    #: id(rol lido) -> (o rol, {marcador: cpf}). Ver `_cpf_da_sessao`.
    marcadores_do_rol: dict[int, tuple] = {}
    trava_dos_marcadores = threading.Lock()
    # O que custa caro calcular sobre a base inteira. Ver `retrato.py`.
    retratos = retrato.Retratos()
    retrato.dar_a_vez_mais_vezes()
    # AS CONTAS DOS FILIADOS (CPF + senha). Ver `contas.py`.
    contas = contas_.Contas(cfg.raiz, cfg.segredo)
    # VIGIADO: todo envio deste processo passa por aqui, e o resultado fica
    # onde `/saude` lê. Ver `remetente.Vigiado`.
    correio = remetente.Vigiado(
        remetente.PorSmtp(
            cfg.smtp_host,
            cfg.smtp_porta,
            cfg.smtp_usuario,
            cfg.smtp_senha,
            cfg.smtp_remetente,
        )
        if cfg.tem_remetente
        else remetente.ParaArquivo(cfg.raiz)
    )

    # O E-MAIL DO CÓDIGO SAI POR FORA DO PEDIDO quando há servidor de e-mail
    # de verdade: o tempo de resposta não pode dizer se o CPF é do cadastro
    # (`despacho.py`). Com o remetente de arquivo, do ensaio, a escrita é
    # local e fica onde está.
    despacho = despacho_.Despacho() if cfg.tem_remetente else None

    def _despachar(entregar) -> None:  # noqa: ANN001
        if despacho is None:
            entregar()
        else:
            despacho.mandar(entregar)

    if cfg.semente_demo:
        # Onde o disco não é persistente, a entidade de demonstração some a
        # cada reinício e a página sobe sem ninguém poder entrar. A semente
        # só roda em MODO ENSAIO e só escreve CPF sintético — ver
        # `servidor/semente.py`.
        from . import semente

        try:
            log.warning("SEMENTE: entidade de demonstração %s recriada",
                        semente.semear(cfg))
        except semente.SementeRecusada as e:
            log.error("SEMENTE recusada: %s", e)

    # O ESQUEMA DA API SÓ EM ENSAIO.
    #
    # `docs_url` e `redoc_url` já estavam desligados, mas `openapi_url` fica
    # em `/openapi.json` por padrão — e ele publica, a um anônimo, a lista de
    # rotas, a forma de cada corpo e de cada resposta, e os nomes internos.
    # Não é vulnerabilidade por si: é o mapa que torna todo o resto mais
    # fácil, inclusive achar rota que ninguém divulgou.
    #
    # Em ensaio continua ligado porque lá não há dado de pessoa e quem
    # desenvolve precisa dele. Desligar nos dois seria pagar conveniência
    # por nada.
    # O QUE SOBE E DESCE COM O SERVIDOR. Cada item é `(comecar, parar)`; a
    # lista é preenchida logo abaixo e lida só quando o servidor sobe.
    ciclo: list[tuple] = []

    @contextlib.asynccontextmanager
    async def vida(_app):
        for comecar, _ in ciclo:
            comecar()
        try:
            yield
        finally:
            for _, parar in ciclo:
                parar()

    app = FastAPI(
        title="Portal do sindicato",
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json" if cfg.modo_ensaio else None,
        lifespan=vida,
    )

    # O TRABALHO DE FUNDO SOBE COM O SERVIDOR.
    #
    # Aqui e não num cron de fora por um motivo concreto: o aviso toca CPF,
    # nome e e-mail, e por isso tem de rodar onde a API roda — que tem de ser
    # região brasileira. O coletor poderia viver em qualquer agendador (ele
    # só toca número de processo), mas separar os dois em lugares diferentes
    # dobraria o que há para configurar e esquecer.
    #
    # Em THREAD, nunca no laço de eventos: a coleta leva de 22 a 43 s por
    # processo, medidos, e isso dentro do laço travaria o portal inteiro.
    #
    # E só com banco: sem ele não há arrendamento entre instâncias nem
    # registro de execução — e agendador sem registro é agendador que morre
    # calado.
    if cfg.tem_banco and cfg.agendar:
        ciclo.append(agenda.subir(cfg))
    app.state.cfg = cfg
    app.state.cadastro = cadastro
    app.state.portao = portao
    app.state.contas = contas
    app.state.retratos = retratos
    app.state.despacho = despacho

    if cfg.origens:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cfg.origens),
            allow_methods=["GET", "POST"],
            # `authorization` entra porque as telas de consulta mandam
            # `Authorization: Bearer ...`. Sem ele o PREFLIGHT do navegador
            # reprova e as telas não carregam nada — e isso não aparece em
            # teste de TestClient, que não faz preflight. Achado conduzindo o
            # navegador de verdade em 29/10/2026, com o portal e o servidor em
            # origens diferentes, que é como eles vivem em produção.
            allow_headers=["content-type", "authorization"],
        )

    # O TETO DE CORPO VAI POR FORA DE TUDO, e por isso é o ÚLTIMO a ser
    # acrescentado.
    #
    # `Starlette.add_middleware` faz `insert(0, ...)`: quem entra depois fica
    # mais por fora e roda primeiro — conferido no fonte, não suposto. Este
    # tem de decidir antes de qualquer outra camada tocar o corpo.
    app.add_middleware(TetoDeCorpo, teto=cfg.teto_do_pacote)

    # OS CABEÇALHOS DE PROTEÇÃO, em TODA resposta — inclusive o 413 do teto,
    # e por isso esta camada fica por fora dele. Ela não toca o corpo: só
    # acrescenta cabeçalho na saída, então o teto continua decidindo antes
    # de qualquer leitura. Na implantação o Caddy manda os mesmos; aqui é
    # para o servidor não depender de quem está na frente — a demonstração
    # hospedada não tinha ninguém, e respondia sem nenhum (medido em 16/11).
    app.add_middleware(CabecalhosDeProtecao, nao_indexar=cfg.modo_ensaio)
    app.add_middleware(EsquecerORetratoAoMudar, retratos=retratos)

    def _entidade(apelido: str) -> entidades.Entidade:
        try:
            ent = cadastro.resolver(apelido)
        except entidades.EntidadeDesconhecida:
            raise _problema(404, "entidade não encontrada") from None
        except entidades.EntidadeSuspensa:
            # A MESMA RESPOSTA DE QUEM NÃO EXISTE. Com 403 aqui, um anônimo
            # enumerava quem é cliente e quem está suspenso — e suspensão,
            # num produto por contrato, costuma querer dizer inadimplência.
            # Quem opera vê no registro.
            log.info("entidade suspensa pedida: %s",
                     (apelido or "").strip().lower()[:64])
            raise _problema(404, "entidade não encontrada") from None
        # AS TRÊS TRAVAS VIVEM EM `entidades.atendivel`, e não aqui.
        #
        # Viviam aqui, e por isso valiam só no HTTP: o laço do agendador
        # resolve entidade por `Cadastro.todas()` e não passava por esta
        # função. O MESMO servidor devolvia 403 para um sindicato e, no
        # mesmo processo, lia os dados nominais dele e mandava o e-mail.
        # Uma regra escrita numa porta e não na outra é como este defeito
        # nasce. A decisão é uma; aqui fica só a tradução para HTTP.
        recusa = entidades.atendivel(ent, cfg)
        if recusa is not None:
            log.error("%s recusou a entidade %s (regiao=%r, ensaio=%s, "
                      "banco=%s)", recusa.motivo.upper(), ent.apelido,
                      cfg.regiao, cfg.modo_ensaio, cfg.tem_banco)
            raise _problema(recusa.estado, recusa.explicacao)

        return ent

    # ------------------------------------------------------------- diagnóstico

    GUARDAR_A_SAUDE_POR = 30
    _saude_guardada: dict = {"ate": 0.0, "valor": None}

    def _estado_do_agendador() -> tuple[dict, int, int]:
        por_tarefa: dict[str, dict] = {
            t: {"tarefa": t, "entidades": 0, "atrasadas": 0,
                "ultima_boa": None, "alguma_falhou": False}
            for t in agenda.TAREFAS
        }
        ilegivel = 0
        atrasados = 0
        if cfg.tem_banco:
            for ent in cadastro.todas():
                try:
                    for e in agenda.estado(cfg.banco_url, ent.apelido):
                        linha = por_tarefa.setdefault(
                            e["tarefa"],
                            {"tarefa": e["tarefa"], "entidades": 0,
                             "atrasadas": 0, "ultima_boa": None,
                             "alguma_falhou": False},
                        )
                        linha["entidades"] += 1
                        if e["atrasado"]:
                            linha["atrasadas"] += 1
                            atrasados += 1
                        if e["ultima_falhou"]:
                            linha["alguma_falhou"] = True
                        boa = e["ultima_boa"]
                        # A MAIS ANTIGA MANDA. Se UMA entidade parou, a
                        # tarefa está parada; a mais recente esconderia
                        # exatamente a que precisa aparecer.
                        if boa and (linha["ultima_boa"] is None
                                    or boa < linha["ultima_boa"]):
                            linha["ultima_boa"] = boa
                except Exception:  # noqa: BLE001
                    # NÃO ENGOLIR. Visto no vivo, com a tabela ainda não
                    # criada: a consulta falhava, a lista ficava vazia, e a
                    # saúde respondia `ok: true` — exatamente o silêncio que
                    # este checkpoint existe para impedir. Não saber como
                    # está o trabalho é um estado RUIM, não um estado bom.
                    # O apelido e o tipo do erro vão para o LOG, que é
                    # canal de operador; para fora sai só a contagem.
                    log.exception("estado do agendador falhou para %s",
                                  ent.apelido)
                    ilegivel += 1
        return por_tarefa, ilegivel, atrasados

    @app.get("/saude")
    def saude(pedido: Request) -> dict:
        # O ESTADO DO TRABALHO DE FUNDO VAI NA SAÚDE, e é o ponto inteiro
        # deste checkpoint: um agendador que parou tem de aparecer em algum
        # lugar que alguém olhe. `ok: false` quando alguma tarefa está
        # atrasada — monitor que só confere se a porta responde não percebe
        # que os avisos pararam.
        # AGREGADO POR TAREFA, NÃO UMA LINHA POR SINDICATO. Esta rota não
        # exige sessão, e uma linha por entidade entregava a um anônimo a
        # lista de todos os clientes — informação comercial, e o apelido é
        # a chave das rotas públicas. A pergunta que o monitor faz é "o
        # trabalho parou?", e ela se responde sem nomear ninguém.
        # GUARDADO POR ALGUNS SEGUNDOS. Esta rota é anônima, e a conta
        # abaixo abre uma conexão com o banco POR SINDICATO: sem guardar,
        # algumas dezenas de pedidos por segundo esgotavam as conexões e
        # ninguém mais entrava (auditoria de 29/11/2026). O monitor pergunta
        # a cada meio minuto; uma resposta de até 30 s atrás diz o mesmo.
        agora_ = time.monotonic()
        if _saude_guardada["ate"] > agora_:
            por_tarefa, ilegivel, atrasados = _saude_guardada["valor"]
        else:
            por_tarefa, ilegivel, atrasados = _estado_do_agendador()
            _saude_guardada.update(
                ate=agora_ + GUARDAR_A_SAUDE_POR,
                valor=(por_tarefa, ilegivel, atrasados))
        # O ENVIO DE E-MAIL PARADO É SAÚDE RUIM. Sem código ninguém entra,
        # e a tela de quem pede não pode dizer que falhou (seria dizer a um
        # anônimo que o CPF está no rol) — então é AQUI que aparece. A
        # conferência é disparada por esta rota, em fundo e no máximo a cada
        # `CONFERIR_ENVIO_A_CADA` segundos, para pegar o provedor que parou
        # mesmo sem ninguém pedindo código.
        correio.conferir_em_fundo(CONFERIR_ENVIO_A_CADA)
        # A PALAVRA PÚBLICA É SÓ A DA CONEXÃO. A da entrega muda com o
        # resultado de um envio, e envio só existe para quem está no rol:
        # pública, ela diria a um anônimo se um CPF é filiado.
        envio = correio.conexao()
        corpo = {
            "ok": not atrasados and not ilegivel and envio != "falhando",
            "trabalho_de_fundo": list(por_tarefa.values()),
            "atrasados": atrasados,
            "estado_ilegivel": ilegivel,
            "modo_ensaio": cfg.modo_ensaio,
            "envio_de_email": "smtp" if cfg.tem_remetente else "arquivo",
            "envio": envio,
        }
        # COM A CHAVE DO MONITOR, a entrega aparece e entra no `ok`. Chave
        # errada ou ausente recebe a MESMA resposta de quem não mandou nada:
        # um erro aqui serviria para testar chave.
        bruto = pedido.headers.get("authorization") or ""
        chave = bruto[7:] if bruto.lower().startswith("bearer ") else ""
        if cfg.chave_do_monitor and hmac.compare_digest(
                chave.encode(), cfg.chave_do_monitor.encode()):
            entrega = correio.entrega()
            corpo["entrega"] = entrega
            corpo["ok"] = corpo["ok"] and entrega != "falhando"
            # QUANTOS SINDICATOS HÁ é número de clientes: só para o monitor.
            corpo["entidades"] = len(cadastro.todas())
        return corpo

    #: O que a tela mostra quando o servidor é de demonstração. Texto aqui,
    #: e não no portal, porque quem sabe que isto é demonstração é o
    #: SERVIDOR — o portal é o mesmo código nos dois casos, e deixá-lo
    #: adivinhar pelo endereço seria errar no dia em que o endereço mudasse.
    AVISO_DEMONSTRACAO = (
        "Esta é uma demonstração. Não envie documentos de verdade: o "
        "servidor é de teste, os dados são apagados a cada reinício e o "
        "cadastro aceito é fictício."
    )

    @app.get("/api/entidade/{apelido}")
    def ver_entidade(apelido: str) -> dict:
        ent = _entidade(apelido)
        # O nome, para o portal escrever "Sindicato X" no cabeçalho. E, em
        # ensaio, a marca de demonstração: quem chega pelo link não tem como
        # adivinhar que não é para valer, e aqui alguém poderia enviar
        # identidade e procuração de verdade para um servidor de teste.
        corpo = {"apelido": ent.apelido, "nome": ent.nome}
        if cfg.modo_ensaio:
            corpo["demonstracao"] = True
            corpo["aviso_demonstracao"] = AVISO_DEMONSTRACAO
            acessos = _acessos_da_demonstracao(ent)
            if acessos:
                corpo["acessos_da_demonstracao"] = acessos
        return corpo

    def _acessos_da_demonstracao(ent) -> list[dict]:
        """Com que CPF FICTÍCIO entrar, para a tela dizer.

        Visto na primeira demonstração hospedada: a tela pedia um CPF e
        quem abria o link não tinha como saber qual — eles estavam no
        terminal de quem subiu a demo.

        SÓ É CHAMADA EM ENSAIO, e quem a chama é que garante isso: esta
        rota não exige sessão, e fora do ensaio isto seria publicar CPF. O
        arquivo é escrito por `ferramentas/demo.py`; o servidor não inventa
        acesso nenhum. Qualquer coisa fora da forma esperada: nada sai.
        """
        try:
            bruto = json.loads((ent.pasta(cfg.raiz)
                                / "acessos_da_demonstracao.json")
                               .read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(bruto, list):
            return []
        limpos = []
        for item in bruto[:12]:
            if not isinstance(item, dict):
                return []
            quem, cpf, area = (str(item.get(k, "")) for k in
                               ("quem", "cpf", "area"))
            if not (cpf.isdigit() and len(cpf) == 11 and 0 < len(quem) <= 60
                    and area in ("cadastro", "painel", "escritorio")):
                return []
            limpos.append({"quem": quem, "cpf": cpf, "area": area})
        return limpos

    # ------------------------------------------------------------------ portão

    @app.post("/api/acesso/codigo")
    def pedir_codigo(corpo: dict, pedido: Request) -> JSONResponse:
        ent = _entidade(str(corpo.get("entidade", "")))
        cpf = str(corpo.get("cpf", ""))
        if not validacao.cpf_valido(cpf):
            # Aqui a resposta PODE ser específica: um CPF com dígito
            # verificador errado não é um CPF de ninguém, então dizer isso não
            # revela nada sobre filiação — e poupar a pessoa de esperar um
            # e-mail que nunca vem vale mais.
            raise _problema(400, "CPF inválido")

        marca = portao.marcar_cpf(cpf)[:12]
        try:
            codigo = portao.emitir(ent.apelido, cpf, _origem(pedido, cfg))
        except acesso.ExcessoDeTentativas as e:
            log.info("codigo recusado por contagem ent=%s cpf=%s", ent.apelido, marca)
            raise _problema(429, str(e)) from None

        resposta: dict = {
            "enviado": True,
            "minutos": MINUTOS_DO_CODIGO,
            "aviso": (
                "Se este CPF estiver no cadastro da entidade, o código chega "
                "no e-mail registrado lá."
            ),
        }

        try:
            lista = rol.carregar(ent.pasta(cfg.raiz))
        except rol.RolAusente:
            # Fail-closed e em voz alta: sem rol nenhum FILIADO entra, e o
            # operador tem que ver isso no log, não descobrir pelo filiado
            # reclamando.
            #
            # O GESTOR ENTRA, e isso mudou de propósito. Antes este ramo
            # devolvia 202 para todos, e o sindicato novo não tinha como
            # enviar a planilha que CRIA o rol sem que nós puséssemos um
            # arquivo vazio antes. O que a regra protege é o portão não
            # abrir para qualquer CPF — e um rol vazio continua não abrindo
            # para ninguém além de quem está em `gestores.csv`, que também
            # vem da entidade.
            log.error(
                "ROL AUSENTE em %s: nenhum filiado recebe código até a "
                "entidade enviar a lista",
                ent.apelido,
            )
            lista = rol.Rol(caminho=ent.pasta(cfg.raiz) / rol.ARQUIVO,
                            por_cpf={}, recusados=())
        except ValueError as e:
            log.error("ROL INVÁLIDO em %s: %s", ent.apelido, e)
            return JSONResponse(resposta, status_code=202)

        # O gerente do sindicato não é necessariamente filiado. Se o código
        # só fosse para quem está em filiados.csv, não haveria como ele
        # entrar no painel — e inventar um login de gestor seria inventar uma
        # senha para guardar.
        #
        # OS DOIS RÓIS SÃO CARREGADOS ANTES DO RAMO, e isso não é estilo.
        # Carregar o de gestores só quando o CPF falta no de filiados fazia um
        # `gestores.csv` malformado — o `;` do Excel em português basta —
        # levantar exceção SÓ para quem não está no rol: 202 para quem está,
        # 500 para quem não está. Oráculo de filiação sindical, sem
        # autenticação, para qualquer CPF. Filiação sindical é dado sensível
        # (LGPD, art. 11), e este módulo abre dizendo que a resposta tem de ser
        # a mesma nos dois casos.
        try:
            dos_gestores = rol.carregar_gestores(ent.pasta(cfg.raiz))
        except (rol.RolAusente, ValueError) as e:
            # Mesmo tratamento do rol de filiados: erra alto no log, e a
            # resposta não muda.
            log.error("GESTORES INVÁLIDO em %s: %s", ent.apelido, e)
            dos_gestores = None

        # A ORDEM É DA CAIXA QUE O GESTOR NÃO ESCOLHE PARA A QUE ELE ESCOLHE:
        # gestores (quem opera cadastra), escritório contratado, e só então
        # a lista de filiados — que vem da planilha que o próprio gestor
        # envia. Era o contrário, e o gestor punha na planilha o CPF de um
        # advogado com um e-mail dele: o código ia para a caixa do gestor, e
        # a sessão abria a fila do escritório — neste sindicato e nos outros
        # que contrataram o mesmo escritório (auditoria de 29/11/2026).
        #
        # Em todos os casos o e-mail vem de cadastro que o SINDICATO mantém,
        # nunca de quem digita. Cadastro ilegível é ninguém
        # (`escritorios.cadastrados`).
        destino = (dos_gestores.email_de(cpf) if dos_gestores else None) \
            or escritorios.email_de(ent.pasta(cfg.raiz), cpf) \
            or lista.email_de(cpf)
        # QUEM PEDIU PARA SAIR NÃO RECEBE CREDENCIAL NOSSA, e a forma como
        # isso é feito importa.
        #
        # Três comportamentos eram possíveis e só um não tem defeito:
        # não consultar o tombstone manda o código para quem pediu para
        # sair, que é a substância da violação; RECUSAR no portão cria um
        # ORÁCULO, porque um anônimo passaria a descobrir quais CPFs foram
        # apagados a pedido; e consultar sem mandar deixa a resposta
        # idêntica à de qualquer CPF desconhecido.
        #
        # É o terceiro. A pessoa continua podendo PEDIR — a rota não a
        # recusa —, só não há a quem entregar. E a simetria desta resposta é
        # a mesma que impede o portão de virar consulta de filiação.
        #
        # O MESMO TRABALHO PARA QUEM ESTÁ E PARA QUEM NÃO ESTÁ NO ROL
        # (revisão de 02/12/2026). A resposta já era igual; o TEMPO não era:
        # só para quem tinha destino o servidor consultava o banco e gravava
        # no arquivo de acesso — dezenas de milissegundos que diziam, de
        # fora, quem é filiado. Agora a consulta e as gravações acontecem
        # nos dois casos, e só o envio (que já sai em fundo) difere.
        if cfg.tem_banco:
            try:
                if portao.marcar_cpf(cpf) in banco.tombstones(
                        cfg.banco_url, ent.apelido):
                    destino = None
            except Exception:  # noqa: BLE001
                # SEM CONSEGUIR CONFERIR, NÃO ENTREGA — e isto NÃO fecha o
                # portão.
                #
                # A escolha anterior aqui era deixar passar, pelo raciocínio
                # de que recusar pararia o portal para todos os filiados por
                # causa de um banco fora do ar. O raciocínio estava errado
                # porque supunha só duas saídas, passar ou recusar. Há uma
                # terceira: tratar a falha DAQUELE pedido como "sem
                # destino" — mesmo 202, mesmo corpo, nada para para quem
                # pede, nenhum oráculo novo — e simplesmente não entregar
                # credencial a quem pode ter pedido para sair.
                #
                # O custo é real e é o lado certo de errar: enquanto o banco
                # estiver fora, ninguém recebe código, e a falha fica no log.
                # A dúvida nunca vira permissão.
                log.exception("não deu para conferir apagamento ent=%s "
                              "cpf=%s — não entregamos o código",
                              ent.apelido, marca)
                destino = None

        # UMA LINHA POR PEDIDO, IGUAL NOS DOIS RAMOS. Só o ramo de quem
        # está FORA do rol escrevia aqui ("codigo sem destino"): um registro
        # que só fala de um dos lados é, por omissão, a lista do outro — e
        # registro é o que um dia sai da máquina. O que distingue os ramos
        # fica no campo, para quem opera diagnosticar "não recebi o código".
        log.info("codigo pedido ent=%s cpf=%s destino=%s", ent.apelido,
                 marca, "sim" if destino is not None else "nao")
        # A SESSÃO VAI SABER PARA ONDE O CÓDIGO FOI: é o que ela prova. (E
        # a gravação acontece também para quem não tem destino: ver acima.)
        portao.anotar_destino(ent.apelido, cpf, codigo, destino or "")
        if destino is None:
            if cfg.portal:
                portao.criar_link(ent.apelido, cpf, codigo)
            return JSONResponse(resposta, status_code=202)

        # O LINK DE ENTRADA, a segunda chave do mesmo pedido. O SEGREDO VAI
        # DEPOIS DO "#": o navegador não manda essa parte ao servidor, então
        # ele não fica em log de acesso nem em cabeçalho de origem. Só existe
        # com o endereço do portal configurado.
        link = ""
        if cfg.portal:
            segredo = portao.criar_link(ent.apelido, cpf, codigo)
            if segredo:
                link = (f"{cfg.portal.split('#')[0].split('?')[0]}"
                        f"?entidade={ent.apelido}#entrar={segredo}")

        try:
            _despachar(lambda: correio.enviar(
                destino, codigo, ent.nome, MINUTOS_DO_CODIGO, link))
        except Exception as falha:  # noqa: BLE001
            # FALHA DE ENTREGA NÃO VIRA STATUS, e isto é a correção de um
            # oráculo de filiação.
            #
            # Este ramo só é alcançado quando `destino` existe — isto é, só
            # para quem ESTÁ num dos dois róis; o CPF de fora já voltou 202
            # acima. Então o 502 que havia aqui era, por construção, uma
            # AFIRMAÇÃO de que aquele CPF está no cadastro do sindicato,
            # dada a um anônimo. Filiação sindical é dado sensível (LGPD,
            # art. 11), e é o próprio dado que este produto existe para
            # proteger.
            #
            # E não era estado exótico: em produção o remetente é sempre
            # SMTP, e `send_message` levanta quando o relay recusa o
            # destinatário. Um e-mail velho numa linha de `filiados.csv` —
            # rotina numa base de sindicato — dava um 502 permanente e
            # estável para exatamente aquele CPF.
            #
            # Falha de entrega é problema do operador, e o lugar dela é o
            # log. Sem o texto da exceção em resposta nenhuma: ele costuma
            # trazer o endereço de destino.
            #
            # E SÓ O TIPO do erro vai para o log: o texto de uma recusa de
            # SMTP traz o endereço, e este log, numa hospedagem, é o serviço
            # de logs dela — fora do disco e do banco auditado.
            log.error("falha ao enviar código ent=%s cpf=%s: %s",
                      ent.apelido, marca, type(falha).__name__)

        if cfg.modo_ensaio:
            resposta["codigo_do_ensaio"] = codigo
            if link:
                resposta["link_do_ensaio"] = link
            resposta["ensaio"] = (
                "MODO ENSAIO: o código vem na resposta. Não use com dados de "
                "pessoas reais."
            )
        return JSONResponse(resposta, status_code=202)

    @app.post("/api/acesso/sair")
    def sair(pedido: Request) -> JSONResponse:
        """Encerra a sessão NO SERVIDOR. É o botão "Sair" do portal, que
        existe por causa do computador da sede: uma pessoa depois da outra,
        no mesmo navegador.

        A RESPOSTA É SEMPRE A MESMA — token válido, vencido, inventado ou
        ausente. Uma rota que respondesse diferente serviria para testar
        token.
        """
        bruto = pedido.headers.get("authorization") or ""
        token = bruto[7:] if bruto.lower().startswith("bearer ") else bruto
        portao.encerrar_sessao(token)
        # SAIR É SAIR DO APARELHO: a lembrança de "continuar conectado"
        # morre no servidor e some do navegador. Com ou sem ela, a resposta
        # é a mesma.
        portao.esquecer_lembranca(pedido.cookies.get("protocol_lembrar") or "")
        resposta = JSONResponse({"saiu": True})
        resposta.set_cookie("protocol_lembrar", "", httponly=True,
                            samesite="strict", secure=not cfg.modo_ensaio,
                            path="/api", max_age=0)
        return resposta

    @app.get("/api/acesso/papeis")
    def ver_papeis(pedido: Request) -> dict:
        """Se quem abriu a sessão é filiado, gestor, ou as duas coisas.

        Existe para o MENU: o portal mostrava tudo para todos, e o filiado
        via "Painel do sindicato". NÃO É PERMISSÃO — cada rota continua
        conferindo por conta própria (`_gestor_de`); isto só decide o que a
        tela oferece.

        NÃO RECEBE CPF, como as outras rotas de sessão: responde sobre quem
        passou pelo portão, e por isso não serve para sondar quem é gestor.
        Rol ilegível conta como "não é": menos menu, nunca mais.
        """
        sessao = _sessao_de(pedido, aceita_nao_verificada=True)
        if sessao.por_conta:
            # SESSÃO DE CONTA É SÓ DE FILIADO. Conta só existe para quem
            # está na base; e gestor e escritório entram pelo código que
            # vai para o e-mail que o sindicato cadastrou — nunca por aqui.
            return {"filiado": True, "gestor": False, "escritorio": False}
        pasta = _entidade(sessao.entidade).pasta(cfg.raiz)

        def consta(carregar) -> bool:
            try:
                cpfs = carregar(pasta).por_cpf
            except (rol.RolAusente, ValueError):
                return False
            return any(portao.marcar_cpf(c) == sessao.cpf_hash for c in cpfs)

        return {"filiado": consta(rol.carregar),
                "gestor": consta(rol.carregar_gestores),
                "escritorio": _escritorio_da_sessao(pasta, sessao) is not None}

    @app.post("/api/acesso/conferir")
    def conferir_codigo(corpo: dict, pedido: Request) -> dict:
        ent = _entidade(str(corpo.get("entidade", "")))
        cpf = str(corpo.get("cpf", ""))
        codigo = str(corpo.get("codigo", "")).strip()
        # O QUE NÃO É CPF NÃO CHEGA AO PORTÃO — como na rota irmã, que emite.
        # A resposta é a de código errado: dizer "CPF inválido" aqui seria
        # uma terceira resposta numa rota que só pode ter duas.
        if not validacao.cpf_valido(cpf):
            raise _problema(401, "código inválido ou expirado")
        try:
            token = portao.conferir(ent.apelido, cpf, codigo,
                                    _origem(pedido, cfg))
        except acesso.ExcessoDeTentativas as e:
            raise _problema(429, str(e)) from None
        except acesso.CodigoInvalido as e:
            raise _problema(401, str(e)) from None
        return _sem_lembranca(pedido, {"token": token,
                                       "entidade": ent.apelido,
                                       "nome": ent.nome})

    @app.post("/api/acesso/link")
    def entrar_pelo_link(corpo: dict, pedido: Request):
        """Entra quem trouxe o SEGREDO do link que foi no e-mail do código
        (`acesso.entrar_por_link`). Uma vez só.

        POST, E O SEGREDO NO CORPO: o portal o tira do endereço (da parte
        depois do "#") e só o manda quando a pessoa aperta "Entrar" — um
        leitor de e-mail que abre links sozinho não gasta o link de ninguém.
        Segredo errado, vencido, usado e sindicato errado respondem IGUAL.
        """
        nao_vale = _problema(401, "este link não vale mais; peça outro código")
        try:
            ent = _entidade(str(corpo.get("entidade", "")))
        except HTTPException:
            raise nao_vale from None
        try:
            token = portao.entrar_por_link(
                ent.apelido, str(corpo.get("segredo") or ""),
                _origem(pedido, cfg))
        except acesso.ExcessoDeTentativas as e:
            raise _problema(429, str(e)) from None
        except acesso.CodigoInvalido:
            raise nao_vale from None
        return _sem_lembranca(pedido, {"token": token,
                                       "entidade": ent.apelido,
                                       "nome": ent.nome})

    def _sem_lembranca(pedido: Request, resposta: dict):
        """OUTRA PESSOA ENTROU NESTE NAVEGADOR: a lembrança de "continuar
        conectado" de quem veio antes morre aqui — no servidor e no
        aparelho. Sem isto ela valia por semanas, e bastava saber o CPF da
        primeira pessoa para retomar a sessão dela. Sem lembrança no
        pedido, a resposta sai como sempre saiu."""
        antiga = pedido.cookies.get("protocol_lembrar") or ""
        if not antiga:
            return resposta
        portao.esquecer_lembranca(antiga)
        saida = JSONResponse(resposta)
        saida.set_cookie("protocol_lembrar", "", httponly=True,
                         samesite="strict", secure=not cfg.modo_ensaio,
                         path="/api", max_age=0)
        return saida

    # ------------------------------------------------------------- a conta
    #
    # O FILIADO CRIA A PRÓPRIA CONTA, com o e-mail dele e uma senha (decisão
    # de 29/11/2026). O que protege a porta está em dois lugares: a conta
    # nasce NÃO VERIFICADA (`contas.py`), e a sessão dela é recusada em toda
    # rota que não diga o contrário (`_sessao_de`).

    def _da_base(ent: entidades.Entidade, cpf: str) -> bool:
        """Este CPF é de alguém da base do sindicato — e que não pediu para
        sair? Só para esses existe conta."""
        digitos = validacao.so_digitos(cpf)
        # A PERGUNTA É SOBRE UM CPF, E É UM CPF QUE SE PEDE AO BANCO. Lia a
        # base inteira do sindicato (400 MB com 40 mil pessoas) a cada
        # pedido de rotas ANÔNIMAS — confirmar, entrar, criar —, antes de
        # qualquer teto (auditoria de 01/12/2026).
        na_base = digitos in ingestao.cpfs_da_base(
            cfg.banco_url if cfg.tem_banco else "", ent.apelido,
            ent.pasta(cfg.raiz), so=[digitos])
        if not na_base or not cfg.tem_banco:
            return na_base
        try:
            return portao.marcar_cpf(cpf) not in banco.tombstones(
                cfg.banco_url, ent.apelido)
        except Exception:  # noqa: BLE001
            # Na dúvida sobre quem pediu para sair, não se cria conta.
            log.exception("não deu para conferir apagamento ao criar conta "
                          "ent=%s", ent.apelido)
            return False

    def _email_do_sindicato(ent: entidades.Entidade, cpf: str) -> str:
        try:
            return (rol.carregar(ent.pasta(cfg.raiz)).email_de(cpf) or ""
                    ).strip().lower()
        except (rol.RolAusente, ValueError):
            return ""

    def _com_ensaio(resposta: dict, codigo: str | None) -> JSONResponse:
        if codigo is not None and cfg.modo_ensaio:
            resposta = {**resposta, "codigo_do_ensaio": codigo, "ensaio": (
                "MODO ENSAIO: o código vem na resposta. Não use com dados "
                "de pessoas reais.")}
        return JSONResponse(resposta, status_code=202)

    def _mandar_codigo(ent, destino: str, codigo: str, marca: str) -> None:
        try:
            _despachar(lambda: correio.enviar(
                destino, codigo, ent.nome, contas_.MINUTOS_DO_CODIGO))
        except Exception as falha:  # noqa: BLE001
            # Só o TIPO: o texto de uma recusa de SMTP traz o endereço.
            log.error("falha ao enviar código de conta ent=%s cpf=%s: %s",
                      ent.apelido, marca, type(falha).__name__)

    @app.post("/api/conta/criar")
    def criar_conta(corpo: dict, pedido: Request) -> JSONResponse:
        """Primeiro tempo: pede a conta. O código vai para o e-mail que a
        PESSOA informou.

        A RESPOSTA É A MESMA para quem é da base e para quem não é — quem
        não é só não recebe e-mail. Dizer "este CPF não é filiado" seria
        responder a pergunta que um curioso veio fazer. CPF e senha
        inválidos, esses sim, têm resposta própria: não dizem nada sobre
        ninguém, e poupam a pessoa de esperar um e-mail que não vem.
        """
        ent = _entidade(str(corpo.get("entidade", "")))
        cpf = str(corpo.get("cpf", ""))
        email = str(corpo.get("email", ""))
        senha = str(corpo.get("senha", ""))
        if not validacao.cpf_valido(cpf):
            raise _problema(400, "CPF inválido")
        marca = portao.marcar_cpf(cpf)[:12]
        resposta = {"enviado": True, "minutos": contas_.MINUTOS_DO_CODIGO,
                    "aviso": ("Se este CPF for de um filiado, o código chega "
                              "no e-mail informado.")}
        try:
            contas_.conferir_senha(senha, cpf=cpf, email=email.strip().lower())
            codigo = contas.pedir(ent.apelido, cpf, email, senha,
                                  origem=_origem(pedido, cfg))
        except contas_.SenhaFraca as e:
            raise _problema(400, str(e)) from None
        except contas_.Excesso as e:
            raise _problema(429, str(e)) from None
        except contas_.Recusa as e:
            if "E-mail" in str(e):
                raise _problema(400, str(e)) from None
            # Conta já verificada: mesma resposta de sempre, e nada enviado.
            log.info("conta recusada ent=%s cpf=%s", ent.apelido, marca)
            return _com_ensaio(resposta, None)
        if not _da_base(ent, cpf):
            log.info("conta pedida por quem não é da base ent=%s cpf=%s",
                     ent.apelido, marca)
            # O PEDIDO não fica guardado — e SÓ o pedido: apagar a conta
            # daquele CPF aqui deixaria qualquer anônimo apagar contas
            # durante uma queda do banco.
            contas.esquecer_pedido(ent.apelido, cpf)
            return _com_ensaio(resposta, None)
        _mandar_codigo(ent, email.strip().lower(), codigo, marca)
        return _com_ensaio(resposta, codigo)

    def _abrir_para_a_conta(ent, cpf: str, conta) -> dict:
        return {"token": portao.abrir_para(ent.apelido, cpf, conta.serie),
                "entidade": ent.apelido, "nome": ent.nome,
                "verificada": conta.verificada}

    @app.post("/api/conta/confirmar")
    def confirmar_conta(corpo: dict, pedido: Request) -> dict:
        """Segundo tempo: o código prova que o e-mail é de quem pediu. A
        conta passa a existir, e a pessoa já entra."""
        ent = _entidade(str(corpo.get("entidade", "")))
        cpf = str(corpo.get("cpf", ""))
        if not validacao.cpf_valido(cpf):
            raise _problema(401, contas_.CODIGO_NAO_VALE)
        # QUEM SAIU DA BASE — ou pediu para sair — ENTRE O PEDIDO E AQUI não
        # ganha conta: o pedido vale 15 minutos, e o apagamento cabe neles.
        if not _da_base(ent, cpf):
            contas.esquecer_pedido(ent.apelido, cpf)
            raise _problema(401, contas_.CODIGO_NAO_VALE)
        try:
            conta = contas.confirmar(ent.apelido, cpf,
                                     str(corpo.get("codigo", "")).strip(),
                                     origem=_origem(pedido, cfg))
        except contas_.Excesso as e:
            raise _problema(429, str(e)) from None
        except contas_.Recusa as e:
            raise _problema(401, str(e)) from None
        # O E-MAIL É O QUE O SINDICATO TEM? Então é a mesma prova do código
        # de acesso de sempre — a pessoa acabou de mostrar que controla o
        # e-mail que o sindicato cadastrou para ela — e a conta já nasce
        # verificada, sem fila e sem documento.
        do_sindicato = _email_do_sindicato(ent, cpf)
        if do_sindicato and conta.email == do_sindicato:
            # `se_o_email_for`: a prova é DAQUELE e-mail, e é conferida no
            # mesmo comando que grava — uma conta trocada entre o confirmar
            # e este ponto não sai verificada no lugar da certa.
            contas.verificar(ent.apelido, cpf, como="email_do_sindicato",
                             se_o_email_for=do_sindicato)
            conta = contas.de(ent.apelido, cpf)
            if conta is None:
                raise _problema(401, contas_.CODIGO_NAO_VALE)
        _auditar(ent, "criar_conta", quem_hash=portao.marcar_cpf(cpf))
        _liberar_o_que_esperava(ent, cpf, conta)
        return _sem_lembranca(pedido, _abrir_para_a_conta(ent, cpf, conta))

    @app.post("/api/conta/entrar")
    def entrar_na_conta(corpo: dict, pedido: Request) -> dict:
        ent = _entidade(str(corpo.get("entidade", "")))
        cpf = str(corpo.get("cpf", ""))
        if not validacao.cpf_valido(cpf):
            raise _problema(401, contas_.NAO_CONFERE)
        try:
            conta = contas.entrar(ent.apelido, cpf,
                                  str(corpo.get("senha", "")),
                                  origem=_origem(pedido, cfg))
        except contas_.Excesso as e:
            raise _problema(429, str(e)) from None
        except contas_.Recusa as e:
            raise _problema(401, str(e)) from None
        # QUEM PEDIU PARA SAIR, OU SAIU DA BASE, NÃO ENTRA — nem com a senha
        # certa. A resposta é a de senha errada: não diz por quê.
        if not _da_base(ent, cpf):
            raise _problema(401, contas_.NAO_CONFERE)
        aberta = _abrir_para_a_conta(ent, cpf, conta)
        if corpo.get("lembrar") is not True:
            return _sem_lembranca(pedido, aberta)
        # Marcou a caixa: a lembrança de quem veio antes dá lugar à dela.
        portao.esquecer_lembranca(pedido.cookies.get("protocol_lembrar") or "")
        # "CONTINUAR CONECTADO NESTE APARELHO": só quando a pessoa MARCA, e
        # só aqui — na entrada com a senha. Gestor e escritório entram por
        # código e não passam por esta rota.
        resposta = JSONResponse(aberta)
        _por_a_lembranca(resposta, portao.lembrar(ent.apelido, cpf,
                                                  conta.serie))
        return resposta

    #: O cookie da lembrança. A PÁGINA NÃO O LÊ (HttpOnly): um script que
    #: rodasse nela não leva a credencial de um mês embora. E só viaja em
    #: pedido do próprio portal (SameSite=Strict), para as rotas de conta.
    COOKIE_DA_LEMBRANCA = "protocol_lembrar"

    def _por_a_lembranca(resposta, lembranca: str) -> None:
        resposta.set_cookie(
            COOKIE_DA_LEMBRANCA, lembranca, httponly=True, samesite="strict",
            # Em ensaio o portal roda em http no computador de quem testa.
            secure=not cfg.modo_ensaio, path="/api",
            max_age=acesso.DIAS_DA_LEMBRANCA * 24 * 3600)

    @app.post("/api/conta/retomar")
    def retomar_a_conta(pedido: Request,
                        corpo: dict = Body(default_factory=dict)
                        ) -> JSONResponse:
        """O aparelho em que a pessoa marcou "continuar conectado" abre uma
        sessão nova, sem senha — UMA por lembrança, que é trocada aqui.

        TUDO O QUE IMPEDE DE ENTRAR COM A SENHA IMPEDE AQUI: conta trocada
        ou com outra senha, quem pediu para sair, quem saiu da base. E a
        recusa é uma só, sem dizer por quê."""
        recusa = JSONResponse(
            {"detail": {"mensagem": "sessão inválida ou expirada"}},
            status_code=401)
        # A RECUSA NÃO MEXE NO COOKIE. Duas abas retomando juntas usam a
        # mesma lembrança: uma ganha, a outra é recusada — e se a recusa
        # apagasse o cookie, apagaria a lembrança nova que a primeira
        # acabou de receber. Lembrança velha no navegador só não vale.
        lembranca = pedido.cookies.get(COOKIE_DA_LEMBRANCA) or ""
        # PEDIDO DE OUTRO SITE não retoma nada. O SameSite já não mandaria
        # o cookie; isto é a segunda tranca, para navegador antigo.
        # O CPF VEM DO APARELHO, que o guardou quando a pessoa marcou a
        # caixa — a lembrança, como a sessão, só tem o marcador dele. Os
        # dois têm de bater: o cookie sozinho não diz de quem é.
        cpf = validacao.so_digitos(str(corpo.get("cpf") or ""))
        if (not lembranca or not validacao.cpf_valido(cpf)
                or pedido.headers.get("sec-fetch-site", "same-origin")
                not in ("same-origin", "none")):
            return recusa
        try:
            token, nova, sessao = portao.retomar(lembranca)
        except acesso.SessaoInvalida:
            return recusa
        try:
            ent = _entidade(sessao.entidade)
            estado = contas.estado_pelo_marcador(sessao.entidade,
                                                 sessao.cpf_hash)
            vale = (estado is not None and estado[0] == sessao.conta_serie
                    and portao.confere_com(sessao, cpf)
                    and _da_base(ent, cpf))
        except Exception:  # noqa: BLE001
            # QUALQUER falha fecha — banco fora, sindicato suspenso. A
            # lembrança já foi gasta: a pessoa entra com a senha.
            log.exception("retomada de conta falhou ent=%s", sessao.entidade)
            vale = False
        if not vale:
            # A sessão e a lembrança que acabaram de nascer morrem aqui.
            portao.encerrar_sessao(token)
            portao.esquecer_lembranca(nova)
            return recusa
        _auditar(ent, "retomar_conta", quem_hash=sessao.cpf_hash)
        resposta = JSONResponse({"token": token, "entidade": ent.apelido,
                                 "nome": ent.nome,
                                 "verificada": bool(estado[1])})
        _por_a_lembranca(resposta, nova)
        return resposta

    @app.get("/api/conta/estado")
    def estado_da_conta(pedido: Request) -> dict:
        """A tela pergunta: esta sessão é de conta, e está verificada? Não
        diz mais nada — nem o e-mail."""
        sessao = _sessao_de(pedido, aceita_nao_verificada=True)
        estado = {"conta": sessao.por_conta,
                  "verificada": _e_verificada(sessao)}
        # O QUE ELA MESMA ENVIOU e ainda espera: nomes e data, nada mais.
        if sessao.por_conta and not estado["verificada"]:
            envio = contas.envio_pelo_marcador(sessao.entidade, sessao.cpf_hash)
            if envio is not None:
                estado["enviado"] = {"quando": envio.quando,
                                     "arquivos": envio.arquivos}
            pedido_dela = contas.identidade_pelo_marcador(
                sessao.entidade, sessao.cpf_hash)
            if pedido_dela is not None:
                estado["identidade"] = {"situacao": pedido_dela.situacao}
                if pedido_dela.motivo:
                    estado["identidade"]["motivo"] = pedido_dela.motivo
        return estado

    # ------------------------------------- a verificação por documento
    #
    # A PESSOA MANDA O DOCUMENTO; A MÁQUINA LÊ E APONTA; UMA PESSOA DO
    # SINDICATO CONFERE. A máquina não verifica ninguém: um PDF com o CPF
    # certo escrito qualquer um faz. E "nada nominal sai sem homologação
    # humana" — dizer "esta conta é desta pessoa" é o ato mais nominal que
    # há aqui. Quem confere é o gestor, que já é quem conhece o filiado.

    #: Como cada motivo da recusa é dito à pessoa.
    _MOTIVO_DITO = {
        "ilegivel": "não deu para ler o documento.",
        "outra_pessoa": "o documento não é do titular deste CPF.",
        "nao_e_documento": "o arquivo não é um documento de identidade.",
    }

    def _nomes_da_base(ent: entidades.Entidade) -> dict[str, str]:
        """CPF (só dígitos) -> nome que o sindicato tem."""
        nomes: dict[str, str] = {}
        if cfg.tem_banco:
            for r in banco.base(cfg.banco_url, ent.apelido):
                linha = r.get("linha") or {}
                digitos = conta.so_digitos(linha.get("cpf") or "")
                if digitos:
                    nomes[digitos] = str(linha.get("nome_completo") or "")
        for digitos in ingestao.cpfs_da_base(
                "", ent.apelido, ent.pasta(cfg.raiz)):
            nomes.setdefault(digitos, "")
        return nomes

    @app.post("/api/conta/identidade")
    async def mandar_identidade(pedido: Request,
                                arquivo: UploadFile = File(...)) -> dict:
        sessao = _sessao_de(pedido, aceita_nao_verificada=True)
        if not sessao.por_conta or _e_verificada(sessao):
            raise _problema(409, "esta conta já está verificada")
        corpo = await _ler_limitado(arquivo, LIMITE_ARQUIVO_BYTES)
        return await run_in_threadpool(_guardar_identidade, pedido, corpo)

    def _guardar_identidade(pedido: Request, corpo: bytes) -> dict:
        sessao = _sessao_de(pedido, aceita_nao_verificada=True)
        ent = _entidade(sessao.entidade)
        if not corpo or not validacao.parece_pdf(corpo):
            raise _problema(422, "envie o documento em PDF, ou tire uma foto "
                                 "dele por esta página")
        aberto = pdf_isolado.abrir(corpo)
        if not aberto.abre:
            raise _problema(422, "não conseguimos abrir o arquivo. Ele pode "
                                 "estar corrompido ou protegido por senha.")
        # A SESSÃO SÓ TEM O MARCADOR DO CPF: o CPF é o de quem, na base,
        # tem este marcador. (Quem saiu da base não tem o que verificar.)
        nomes = _nomes_da_base(ent)
        dele = next((c for c in nomes
                     if portao.marcar_cpf(c) == sessao.cpf_hash), None)
        if dele is None:
            raise _problema(401, "sessão inválida ou expirada")
        leitura = identidade.ler(aberto.texto, dele, nomes[dele])
        with deposito.travada(ent.pasta(cfg.raiz),
                              deposito.TRAVA_DO_APAGAMENTO):
            # A SESSÃO DE NOVO, com o apagamento parado: quem pediu para
            # sair enquanto o arquivo subia não deixa documento para trás.
            _sessao_de(pedido, aceita_nao_verificada=True)
            # O ARQUIVO ANTES DA LINHA (revisão de 02/12/2026). Na ordem
            # inversa havia um instante — ou, se a gravação do arquivo
            # falhasse, um estado permanente — em que o pedido NOVO apontava
            # para o documento ANTIGO: quem tomasse a conta não verificada
            # de alguém era conferido contra o documento verdadeiro dela. O
            # gestor só abre o que tem linha; a linha só nasce com o arquivo
            # já trocado.
            ja = contas.de(ent.apelido, dele)
            if ja is None or ja.verificada:
                raise _problema(409, "esta conta já está verificada")
            guarda = cofres.padrao(cfg.raiz)
            guarda.guardar_identidade(ent, dele, corpo)
            try:
                contas.pedir_identidade(ent.apelido, dele, leitura)
            except contas_.Recusa:
                guarda.soltar_identidade(ent, dele)
                raise _problema(409, "esta conta já está verificada") from None
        _auditar(ent, "pedir_verificacao", quem_hash=sessao.cpf_hash)
        _avisar_os_gestores_da_fila(ent)
        return {"situacao": "esperando"}

    def _avisar_os_gestores_da_fila(ent: entidades.Entidade) -> None:
        """A fila só anda se o gestor souber dela. SEM NOME E SEM CPF: diz
        quantos esperam e onde conferir. Um aviso por dia
        (`contas.e_hora_de_avisar_o_gestor`); falha de envio vai para o log."""
        try:
            if not contas.e_hora_de_avisar_o_gestor(ent.apelido):
                return
            quantos = len(contas.identidades_esperando(ent.apelido))
            dito = ("1 pessoa espera" if quantos == 1
                    else f"{quantos} pessoas esperam")
            onde = (f"{cfg.portal}?entidade={ent.apelido}&tela=painel"
                    if cfg.portal else "o painel do sindicato")
            destinos = sorted(set(
                rol.carregar_gestores(ent.pasta(cfg.raiz)).por_cpf.values()))
            for destino in destinos:
                _despachar(lambda d=destino: correio.enviar_mensagem(
                    d, f"{ent.nome}: identidade a conferir",
                    f"{dito} a conferência do documento de identidade no "
                    f"portal do {ent.nome}.\n\nEnquanto ninguém confere, "
                    f"essa pessoa não vê as ações dela e os documentos que "
                    f"enviou não entram no cadastro.\n\nAbra {onde}: a fila "
                    f"aparece no topo.\n\n(Você recebe no máximo um aviso "
                    f"destes por dia.)"))
        except Exception as falha:  # noqa: BLE001
            log.error("aviso da fila de identidades não saiu ent=%s: %s",
                      ent.apelido, type(falha).__name__)

    def _pedido_de_identidade(ent: entidades.Entidade, marcador: str):
        """(CPF, pedido) do marcador — ou 404, igual para "não existe" e
        "não é deste sindicato"."""
        nao_ha = _problema(404, "este pedido não está mais na fila")
        if not re.fullmatch(r"[0-9a-f]{16,128}", marcador or ""):
            raise nao_ha
        pedido_dela = contas.identidade_pelo_marcador(ent.apelido, marcador)
        if pedido_dela is None or pedido_dela.situacao != "esperando":
            raise nao_ha
        dele = next((c for c in _nomes_da_base(ent)
                     if portao.marcar_cpf(c) == marcador), None)
        if dele is None:
            raise nao_ha
        return dele, pedido_dela

    @app.get("/api/entidade/{apelido}/identidades")
    def fila_de_identidades(apelido: str, pedido: Request) -> dict:
        """Quem mandou documento e espera a conferência. NOME, nunca CPF: o
        `id` é o marcador, que só serve para apontar a linha."""
        ent = _gestor_de(apelido, pedido)
        esperando = contas.identidades_esperando(ent.apelido)
        if not esperando:
            return {"esperando": []}
        _auditar(ent, "ver_fila_de_identidades",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        nomes = _nomes_da_base(ent)
        por_marcador = {portao.marcar_cpf(c): n for c, n in nomes.items()}
        return {"esperando": [
            {"id": p.cpf_hash, "nome": por_marcador[p.cpf_hash] or "(sem nome)",
             "quando": p.quando, "leitura": p.leitura,
             # QUAL pedido é este: volta na decisão, para o "confere" valer
             # só para o documento que o gestor abriu.
             "pedido": p.quando}
            for p in esperando if p.cpf_hash in por_marcador
        ]}

    #: (gestor, sindicato, marcador da pessoa) -> o pedido que ele abriu.
    _identidades_abertas: dict[tuple[str, str, str], str] = {}

    @app.post("/api/entidade/{apelido}/identidades/ver")
    def ver_identidade(apelido: str, pedido: Request,
                       corpo: dict = Body(default_factory=dict)) -> Response:
        ent = _gestor_de(apelido, pedido)
        visto = str(corpo.get("pedido") or "")
        if not visto:
            raise _problema(422, "diga qual pedido quer abrir")
        marcador = str(corpo.get("id") or "")
        nao_ha = _problema(404, "este pedido não está mais na fila")
        dele, pedido_dela = _pedido_de_identidade(ent, marcador)
        if pedido_dela.quando != visto:
            raise nao_ha
        documento = cofres.padrao(cfg.raiz).identidade(ent, dele)
        # DE NOVO, depois de ler: o pedido refeito ENTRE a conferência e a
        # leitura entregaria o documento novo com a marca do antigo.
        _, pedido_dela = _pedido_de_identidade(ent, marcador)
        if documento is None or pedido_dela.quando != visto:
            raise nao_ha
        # SÓ DECIDE QUEM ABRIU, E ABRIU ESTE PEDIDO (revisão de 01/12/2026).
        # A marca do pedido chega ao navegador pela fila, e a fila recarrega
        # sozinha: sem esta anotação, o gestor que abriu o documento da dona
        # decidia, um clique depois, o pedido que um intruso pôs no lugar.
        # Guardado NESTE processo, de propósito: se ele reiniciar, o gestor
        # abre o documento de novo — falha fechada.
        _identidades_abertas[
            (_sessao_de(pedido).cpf_hash, ent.apelido, marcador)] = visto
        _auditar(ent, "ver_identidade",
                 quem_hash=_sessao_de(pedido).cpf_hash,
                 alvo_hash=portao.marcar_cpf(dele))
        return Response(
            content=documento, media_type="application/pdf",
            headers={
                "Content-Disposition": 'inline; filename="documento.pdf"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            })

    @app.post("/api/entidade/{apelido}/identidades/decidir")
    def decidir_identidade(apelido: str, pedido: Request,
                           corpo: dict = Body(default_factory=dict)) -> dict:
        ent = _gestor_de(apelido, pedido)
        decisao = str(corpo.get("decisao") or "")
        motivo = str(corpo.get("motivo") or "")
        if decisao not in ("confere", "nao_confere") or (
                decisao == "nao_confere"
                and motivo not in contas_.MOTIVOS_DA_RECUSA):
            raise _problema(422, "decisão fora da lista")
        visto = str(corpo.get("pedido") or "")
        if not visto:
            raise _problema(422, "diga qual pedido foi conferido")
        dele, pedido_dela = _pedido_de_identidade(
            ent, str(corpo.get("id") or ""))
        quem = _sessao_de(pedido).cpf_hash
        if _identidades_abertas.get(
                (quem, ent.apelido, pedido_dela.cpf_hash)) != visto:
            raise _problema(
                409, "abra o documento deste pedido antes de decidir. Se "
                     "ele mudou depois que você abriu, abra de novo.")
        guarda = cofres.padrao(cfg.raiz)
        with deposito.travada(ent.pasta(cfg.raiz),
                              deposito.TRAVA_DO_APAGAMENTO):
            if decisao == "confere":
                feito = contas.aceitar_identidade(
                    ent.apelido, pedido_dela.cpf_hash, visto)
            else:
                feito = contas.recusar_identidade(
                    ent.apelido, pedido_dela.cpf_hash, motivo, visto)
            # DECIDIDO, O DOCUMENTO SAI: não se guarda RG de quem já foi
            # conferido, nem de quem foi recusado. SÓ SE DECIDIU: o pedido
            # que mudou depois de aberto fica na fila, com o documento
            # novo, para ser aberto e decidido.
            if feito:
                guarda.soltar_identidade(ent, dele)
                _identidades_abertas.pop(
                    (quem, ent.apelido, pedido_dela.cpf_hash), None)
        if not feito:
            raise _problema(
                404, "este pedido mudou ou saiu da fila depois que você o "
                     "abriu. Atualize a tela e abra o documento de novo.")
        _auditar(ent, "conferir_identidade" if decisao == "confere"
                 else "recusar_identidade",
                 quem_hash=quem, alvo_hash=portao.marcar_cpf(dele))
        verificada = decisao == "confere"
        if verificada:
            da_conta = contas.de(ent.apelido, dele)
            if da_conta is not None:
                _liberar_o_que_esperava(ent, dele, da_conta)
        # A PESSOA É AVISADA no e-mail da conta — o do pedido, que é o de
        # quem mandou o documento. Falha de envio não desfaz a decisão.
        try:
            correio.enviar_mensagem(
                pedido_dela.email,
                f"{ent.nome}: sua identidade foi "
                + ("verificada" if verificada else "conferida"),
                ("Sua identidade foi verificada. Você já pode ver as suas "
                 "ações e os seus processos no portal."
                 if verificada else
                 "Não foi possível verificar a sua identidade com o "
                 "documento enviado: "
                 + _MOTIVO_DITO[motivo]
                 + " Entre no portal e envie o documento de novo."))
        except Exception as falha:  # noqa: BLE001
            log.error("aviso da verificação não saiu ent=%s: %s",
                      ent.apelido, type(falha).__name__)
        return {"verificada": verificada}

    @app.post("/api/conta/esqueci")
    def esqueci_a_senha(corpo: dict, pedido: Request) -> JSONResponse:
        """Manda o código de troca para o e-mail DA CONTA. A resposta é a
        mesma haja conta ou não."""
        ent = _entidade(str(corpo.get("entidade", "")))
        cpf = str(corpo.get("cpf", ""))
        if not validacao.cpf_valido(cpf):
            raise _problema(400, "CPF inválido")
        resposta = {"enviado": True, "minutos": contas_.MINUTOS_DO_CODIGO,
                    "aviso": ("Se houver uma conta para este CPF, o código "
                              "chega no e-mail dela.")}
        try:
            achado = contas.pedir_troca_de_senha(
                ent.apelido, cpf, origem=_origem(pedido, cfg))
        except contas_.Excesso as e:
            raise _problema(429, str(e)) from None
        if achado is None:
            return _com_ensaio(resposta, None)
        _mandar_codigo(ent, achado[0], achado[1], portao.marcar_cpf(cpf)[:12])
        return _com_ensaio(resposta, achado[1])

    @app.post("/api/conta/trocar-senha")
    def trocar_a_senha(corpo: dict, pedido: Request) -> dict:
        ent = _entidade(str(corpo.get("entidade", "")))
        cpf = str(corpo.get("cpf", ""))
        if not validacao.cpf_valido(cpf):
            raise _problema(401, contas_.CODIGO_NAO_VALE)
        try:
            contas.trocar_senha(ent.apelido, cpf,
                                str(corpo.get("codigo", "")).strip(),
                                str(corpo.get("senha", "")),
                                origem=_origem(pedido, cfg))
        except contas_.SenhaFraca as e:
            raise _problema(400, str(e)) from None
        except contas_.Excesso as e:
            raise _problema(429, str(e)) from None
        except contas_.Recusa as e:
            raise _problema(401, str(e)) from None
        return {"trocada": True}

    # ---------------------------------------------------------------- cadastro



    # ------------------------------------------------------------- consulta

    def _nome_de_documento_valido(nome: str) -> bool:
        """O nome vindo do cliente NUNCA vira caminho.

        Ou é um dos tipos do contrato — com índice, quando o tipo aceita
        vários, porque três anos de contracheque são três arquivos —, ou o
        pedido morre aqui.
        """
        return bool(_NOME_DE_DOCUMENTO.match(nome)) and (
            nome.split("-")[0].removesuffix(".pdf") in conta.DOCUMENTOS
            or nome.removesuffix(".pdf") in conta.DOCUMENTOS
        )

    def _e_verificada(sessao: acesso.Sessao) -> bool:
        """Quem abriu esta sessão PROVOU ser a pessoa?

        A sessão do código prova: o código foi para o e-mail que o
        sindicato cadastrou. A sessão de conta só prova se a conta foi
        verificada — e isso é perguntado AGORA, a cada pedido, para a
        verificação valer na hora em que acontece (e deixar de valer se a
        conta sumir)."""
        if not sessao.por_conta:
            return True
        estado = contas.estado_pelo_marcador(sessao.entidade, sessao.cpf_hash)
        # A SÉRIE TEM DE SER A MESMA: a sessão é da CONTA com que nasceu, e
        # não do CPF. Sem isto, a sessão de quem abriu uma conta com o CPF
        # de outra pessoa virava "verificada" quando a dona se verificava.
        return (estado is not None and estado[0] == sessao.conta_serie
                and estado[1])

    def _abrir_sessao(token: str, *, para_enviar: bool = False) -> acesso.Sessao:
        """A sessão deste token — e, se ela é de CONTA, só enquanto a conta
        for a mesma. Conta trocada, apagada ou com a senha trocada: a sessão
        morre, em TODA rota, inclusive nas que aceitam conta não verificada.
        É por aqui que todo token entra; `portao.abrir_sessao` direto não
        faria esta conferência."""
        sessao = portao.abrir_sessao(token, para_enviar=para_enviar)
        if sessao.por_conta:
            estado = contas.estado_pelo_marcador(
                sessao.entidade, sessao.cpf_hash)
            if estado is None or estado[0] != sessao.conta_serie:
                raise acesso.SessaoInvalida("sessão inválida ou expirada")
        return sessao

    def _recusa_de_nao_verificada() -> HTTPException:
        return _problema(
            403, "Para ver isto, verifique a sua identidade.",
            codigo="conta_nao_verificada")

    def _sessao_de(pedido: Request, *,
                   aceita_nao_verificada: bool = False) -> acesso.Sessao:
        """A sessão do cabeçalho Authorization, ou 401.

        A resposta é a MESMA para token ausente, inválido e expirado: dizer
        qual dos três é dar a quem tenta uma pista sobre o que tentar.

        A TRAVA DA CONTA NÃO VERIFICADA MORA AQUI, e é por isso que ela é
        o PADRÃO: toda rota que pede sessão recusa a conta não verificada,
        a não ser que diga, por escrito, que a aceita. O CPF não é segredo
        — quem só o sabe abre uma conta, mas não lê nada que o sindicato
        sabe sobre a pessoa. Rota nova nasce trancada; a varredura em
        `tests/testes_contas_http.py` confere.
        """
        bruto = pedido.headers.get("authorization") or ""
        token = bruto[7:] if bruto.lower().startswith("bearer ") else bruto
        try:
            sessao = _abrir_sessao(token)
        except acesso.SessaoInvalida:
            raise _problema(401, "sessão inválida ou expirada") from None
        if not aceita_nao_verificada and not _e_verificada(sessao):
            raise _recusa_de_nao_verificada()
        return sessao

    def _linhas_do_cpf_da_sessao(
        ent: entidades.Entidade, sessao: acesso.Sessao
    ) -> list[dict]:
        """Os cadastros de quem abriu a sessão.

        O casamento é por MARCADOR HMAC do CPF, não pelo CPF: a sessão nunca
        guardou o CPF em claro, e não há razão para esta rota pedi-lo de
        volta. Quem abriu a sessão já provou quem é, no portão.
        """
        # QUEM ESTÁ NO ROL (quase todo mundo): acha-se o CPF pelo marcador e
        # leem-se só as linhas dele. Varrer o diário inteiro calculando um
        # marcador por linha custava meio segundo por tela com 40 mil.
        dele = _cpf_da_sessao(ent, sessao)
        if dele:
            return deposito.linhas_de(ent.pasta(cfg.raiz), dele)
        achadas: list[dict] = []
        for registro in deposito.ler_diario(ent.pasta(cfg.raiz)):
            linha = registro.get("linha")
            if not isinstance(linha, dict):
                continue
            # `cpf` e não `id_externo`: o contrato do B identifica pelo
            # próprio CPF. `id_externo` era do manifesto do Produto A, e com
            # ele aqui a consulta do filiado devolvia lista vazia — sem erro.
            cpf = conta.so_digitos(linha.get("cpf") or "")
            if cpf and portao.marcar_cpf(cpf) == sessao.cpf_hash:
                achadas.append(linha)
        return achadas

    def _cpf_da_sessao(ent: entidades.Entidade, sessao) -> str:
        """O CPF de quem abriu a sessão, descoberto pelo MARCADOR.

        A sessão nunca guardou o CPF em claro — de propósito. Para consultar
        o banco por CPF é preciso achar de quem é o marcador, e o único lugar
        onde o par existe é o rol que o sindicato mandou.
        """
        # OS DOIS ROLS. A sessão pode ter sido aberta por quem está em
        # `filiados.csv` OU em `gestores.csv` — o gerente do sindicato não é
        # necessariamente filiado, e quando é, ele tem cadastro como todo
        # mundo. Procurar só no primeiro deixava o gestor sem os próprios
        # dados, sem erro nenhum para explicar.
        for carregar in (rol.carregar, rol.carregar_gestores):
            try:
                lista = carregar(ent.pasta(cfg.raiz))
            except (rol.RolAusente, ValueError):
                continue
            # OS MARCADORES DESTE ROL, calculados uma vez por arquivo lido:
            # eram 40 mil HMACs a cada tela. `rol.carregar` devolve o MESMO
            # objeto enquanto o arquivo não muda, e é ele a chave.
            with trava_dos_marcadores:
                guardado = marcadores_do_rol.get(id(lista))
                if guardado is None or guardado[0] is not lista:
                    guardado = (lista, {portao.marcar_cpf(c): c
                                        for c in lista.por_cpf})
                    marcadores_do_rol[id(lista)] = guardado
                    while len(marcadores_do_rol) > 8:
                        marcadores_do_rol.pop(next(iter(marcadores_do_rol)))
            achado = guardado[1].get(sessao.cpf_hash)
            if achado:
                return conta.so_digitos(achado)
        return ""

    @app.get("/api/meus-processos")
    def meus_processos(pedido: Request) -> dict:
        """Os processos de quem está logado, e o que andou neles.

        ESTA ROTA NÃO ACEITA CPF. Nem por parâmetro, nem no corpo: ela filtra
        pelo CPF que abriu a sessão. Aceitar um CPF de fora transformaria a
        consulta na pesquisa de filiação que o portão se recusa a ser — e o
        portão foi desenhado justamente para que pedir código não revele se
        alguém está no rol.

        Também não consulta o DataJud: a consulta leva 22 a 43 s, medidos.
        Quem fala com o tribunal é o coletor, em segundo plano; esta rota lê
        o que ele já trouxe.
        """
        sessao = _sessao_de(pedido)
        ent = _entidade(sessao.entidade)
        linhas = _linhas_do_cpf_da_sessao(ent, sessao)

        numeros: list[str] = []
        for linha in linhas:
            for numero in conta.numeros_de_processo(
                linha.get("numeros_de_processo", "")
            ):
                if numero not in numeros:
                    numeros.append(numero)

        # E OS QUE O SINDICATO MANDOU. A planilha dele costuma ter o número,
        # e até aqui a pessoa precisava achar 20 dígitos numa papelada e
        # digitar no celular para que a gente acompanhasse o processo dela.
        if cfg.tem_banco:
            try:
                for numero in banco.processos_do_cpf(
                    cfg.banco_url, ent.apelido, _cpf_da_sessao(ent, sessao)
                ):
                    if numero not in numeros:
                        numeros.append(numero)
            except Exception:  # noqa: BLE001
                log.exception("PROCESSOS do banco falharam ent=%s", ent.apelido)

        ultimos = acompanhamento.ultimo_por_processo(
            acompanhamento.ler_diario_de_movimentos(
                ent.pasta(cfg.raiz) / "movimentos.jsonl"
            )
        )
        processos = []
        for numero in numeros:
            ultimo = ultimos.get(numero)
            try:
                alias = acompanhamento.alias_do_numero(numero)
            except acompanhamento.TribunalDesconhecido:
                alias = ""
            processos.append({
                "numero": numero,
                "tribunal": alias.replace("api_publica_", "").upper(),
                "ultimo_movimento": (
                    {"data": ultimo.data, "nome": ultimo.nome,
                     "grau": ultimo.grau}
                    if ultimo else None
                ),
            })
        # QUANDO FOI A ÚLTIMA CONFERÊNCIA. Sem isto a tela sabia a data do
        # último MOVIMENTO e não a da última COLETA — e "nada novo" só é
        # verdade em relação à segunda. É a frase que mata o telefonema:
        # quem liga, liga para ouvir "conferimos hoje de manhã e não mudou
        # nada". Sem a data da coleta, a tela não podia dizer isso.
        conferido_em = ""
        if cfg.tem_banco:
            try:
                quando = agenda.ultima_boa(cfg.banco_url, ent.apelido,
                                           "coletar")
                conferido_em = quando.isoformat() if quando else ""
            except Exception:  # noqa: BLE001
                log.exception("última coleta falhou ent=%s", ent.apelido)

        return {
            "entidade": ent.apelido,
            "nome": ent.nome,
            "processos": processos,
            "conferido_em": conferido_em,
            # Dito na resposta, não só na tela: quem consumir esta API por
            # fora tem de receber o limite junto com o dado.
            "limite": (
                "Movimentação registrada pelo tribunal, com cerca de um dia "
                "de atraso. NÃO é intimação e não serve para contar prazo."
            ),
        }

    def _fatos_lidos_do_cpf(ent: entidades.Entidade, cpf: str) -> dict:
        """Os fatos que os documentos da pessoa dizem.

        DO BANCO QUANDO HÁ BANCO. Os achados são extraídos UMA VEZ, na
        chegada do cadastro, e ficam gravados com o trecho de onde saíram.
        Antes isto reabria todos os PDFs da pessoa a cada carregamento de
        tela — e era o que impedia o painel do sindicato de olhar os
        documentos da base inteira.

        Sem banco, relê os arquivos: é o modo de demonstração, e ali a base
        tem uma pessoa.

        DOCUMENTO ILEGÍVEL NÃO VIRA ERRO: vira ausência de fato, e o motor
        devolve FALTA. Quebrar a consulta inteira por causa de um arquivo
        manda a pessoa ligar para o sindicato por algo que ela já resolveu
        enviando.
        """
        achados: list[leitura.Achado] = []
        if cfg.tem_banco:
            try:
                return leitura.fatos_confiaveis(
                    banco.achados_do_cpf(cfg.banco_url, ent.apelido, cpf)
                )
            except Exception:  # noqa: BLE001
                log.exception("ACHADOS do banco falharam; relendo os arquivos")
        guarda, digitos = cofres.padrao(cfg.raiz), conta.so_digitos(cpf)
        for nome in guarda.nomes(ent, digitos):
            try:
                achados += documentos.ler_pdf(guarda.ler(ent, digitos, nome))
            except Exception:  # noqa: BLE001
                log.warning("documento ilegível em %s", nome)
        return leitura.fatos_confiaveis(achados)

    def _entregues_do_cpf(ent: entidades.Entidade, cpf: str) -> tuple[str, ...]:
        """QUE TIPOS de documento a pessoa já entregou — não o que eles
        dizem. É o que faz a pendência mudar de dono: quem mandou a sentença
        está esperando leitura, não providência.

        DO BANCO QUANDO HÁ BANCO, pelo mesmo motivo dos achados: com banco,
        nenhuma leitura de tela toca os PDFs. Olhar o disco aqui também
        amarraria a resposta à presença do arquivo, e arquivo some — por
        backup restaurado pela metade, por migração de armazenamento — sem
        que a pessoa tenha deixado de entregar nada.
        """
        if cfg.tem_banco:
            try:
                return banco.documentos_do_cpf(cfg.banco_url, ent.apelido, cpf)
            except Exception:  # noqa: BLE001
                log.exception("DOCUMENTOS do banco falharam; olhando o disco")
        nomes = cofres.padrao(cfg.raiz).nomes(ent, conta.so_digitos(cpf))
        return panorama.tipos_entregues(nomes)

    @app.get("/api/meu-cadastro")
    def meu_cadastro(pedido: Request) -> dict:
        """O que já sabemos sobre quem está entrando.

        A PESSOA RECEBE O LINK NO GRUPO DO SINDICATO E ABRE. Até aqui ela
        encontrava 17 campos em branco — e **10 deles o sindicato já tinha
        mandado**. Cada campo desses é gente que abandona o cadastro no meio,
        e a abandonada é sempre a mesma: a aposentada, no celular.

        Agora ela CONFERE em vez de digitar. E o que ela corrigir não
        sobrescreve o sindicato: vira afirmação dela, e a divergência aparece
        no painel. Quem decide qual versão vale é o sindicato — a ordem de
        chegada não decide isso.

        ESTA ROTA NÃO ACEITA CPF, pela mesma razão das outras, e aqui com mais
        força: o que ela devolve é o cadastro inteiro de uma pessoa.

        QUEM NÃO ESTÁ NA BASE RECEBE VAZIO, não erro. É o filiado novo, que
        entrou depois da última exportação do sindicato: ele existe, e a tela
        dele é a de sempre.
        """
        sessao = _sessao_de(pedido)
        ent = _entidade(sessao.entidade)
        _auditar(ent, "meu-cadastro", quem_hash=sessao.cpf_hash,
                 alvo_hash=sessao.cpf_hash)

        vazio = {
            "entidade": ent.apelido,
            "nome": ent.nome,
            "conhecido": False,
            "campos": {},
            "documentos": [],
            "aviso": (
                "Não encontramos você na base que o seu sindicato enviou. "
                "Isso é normal para quem se filiou há pouco — basta preencher "
                "os seus dados."
            ),
        }

        cpf = _cpf_da_sessao(ent, sessao)
        if not cpf or not cfg.tem_banco:
            return vazio
        try:
            # FILTRA NO BANCO, não em Python. Esta linha era
            # `next(... for r in banco.base(...))`: lia a base nominal
            # INTEIRA da entidade e descartava tudo menos uma linha. O
            # pedido de uma pessoa pelos dados dela transportava a base
            # completa do sindicato para a memória do processo, a cada
            # carregamento de tela — medido, 21 MB de pico para 4.000
            # pessoas, para responder uma linha. As rotas irmãs já filtravam
            # no banco; esta era a única que não.
            registro = banco.registro_do_cpf(cfg.banco_url, ent.apelido, cpf)
        except Exception:  # noqa: BLE001
            log.exception("MEU-CADASTRO falhou ent=%s", ent.apelido)
            return vazio
        if registro is None:
            return vazio

        # SÓ OS CAMPOS DO CONTRATO, e só os preenchidos. Devolver campo vazio
        # faria a tela marcar como "conferido" o que ninguém informou.
        campos = {
            campo: str(registro["linha"].get(campo) or "").strip()
            for campo in conta.CAMPOS
            if str(registro["linha"].get(campo) or "").strip()
        }
        return {
            **vazio,
            "conhecido": True,
            "campos": campos,
            "documentos": sorted(registro["arquivos"]),
            "aviso": (
                "O seu sindicato já enviou parte dos seus dados. Confira, "
                "corrija o que estiver errado e complete o que faltar — a "
                "correção não apaga o que ele enviou: ele confere a diferença."
            ),
        }

    def _encaminhamentos_do_filiado(ent: entidades.Entidade,
                                    cpf: str) -> list[dict]:
        """Com qual escritório está cada caso DESTA pessoa, em que situação,
        e o que falta — nas palavras dela, não nos códigos do sistema."""
        pasta = ent.pasta(cfg.raiz)
        # COM AS INSCRIÇÕES: quem se inscreveu para um TEMA vira caso por
        # ele, e o rótulo do tema não está entre as ações coletivas.
        rotulos = _rotulos_das_acoes(ent)
        saida = []
        for caso in escritorios.de_cpf(pasta, cpf):
            dono = escritorios.por_id(pasta, caso.escritorio)
            if dono is None:
                # O escritório saiu do cadastro: não se mostra à pessoa um
                # nome que o sindicato já não reconhece.
                continue
            saida.append({
                "acao": caso.acao,
                "rotulo": rotulos.get(caso.acao, caso.acao),
                "escritorio": dono.nome,
                "contato": dono.contato,
                "situacao": caso.situacao,
                "faltam": [escritorios.ROTULOS.get(f, f)
                           for f in caso.faltam],
                "encaminhado_em": caso.encaminhado_em,
                # HÁ MODELO DE PROCURAÇÃO LIBERADO para este caso? Só o
                # sim ou não: o arquivo sai por `/api/minha-procuracao`.
                "procuracao": procuracoes.vigente(
                    pasta, caso.escritorio, caso.acao) is not None,
            })
        return saida

    @app.get("/api/minhas-acoes")
    def minhas_acoes(pedido: Request) -> dict:
        """De quais ações o filiado participa, e o que pode ser feito em cada.

        É O QUE O CADASTRO PROMETE no último passo: "a gente lê os seus
        documentos e mostra de quais ações você faz parte e o que pode ser
        feito em cada uma". Até agora o motor calculava e ninguém via.

        ESTA ROTA NÃO ACEITA CPF, pela mesma razão de `/api/meus-processos`:
        aceitar um CPF de fora transformaria a consulta na pesquisa de
        filiação que o portão se recusa a ser.

        E SÓ O CATÁLOGO DAS CATEGORIAS QUE ESTA ENTIDADE CONTRATOU. Entidade
        sem declaração recebe lista VAZIA, nunca o catálogo das outras —
        `entendimentos.carregar_categorias` trata tupla vazia como "nenhuma",
        e é a diferença entre atender um sindicato e entregar a ele o acervo
        de outro.

        TRÊS VAZIOS QUE NÃO SÃO ERRO, e todos os três respondem com `aviso`
        em vez de status 4xx ou 5xx: quem não cadastrou ainda, a entidade sem
        categoria declarada, e o catálogo sem nada homologado. Erro aqui
        manda a pessoa ligar justamente para ouvir o que a tela já poderia
        ter dito.
        """
        sessao = _sessao_de(pedido)
        ent = _entidade(sessao.entidade)
        _auditar(ent, "minhas-acoes", quem_hash=sessao.cpf_hash,
                 alvo_hash=sessao.cpf_hash)
        linhas = _linhas_do_cpf_da_sessao(ent, sessao)

        # Recarrega a cada pedido de propósito: homologar é ato de advogado
        # que acontece no arquivo, e catálogo guardado em memória continuaria
        # recusando depois de alguém assinar.
        catalogo = conferidas.do_sindicato(
            ent, cfg.raiz, cfg.ambiente_do_catalogo)

        comum = {
            "entidade": ent.apelido,
            "nome": ent.nome,
            "categorias": list(catalogo.categorias),
            "catalogo": catalogo.assinatura,
            "filiado": "",
            "acoes": [],
            "oportunidades": [],
            "pendencias": _pendencias_vazias(),
            # OS CONVITES: inscrição aberta pelo sindicato para uma tese ou
            # ação que alcança esta pessoa — tenha ela se cadastrado ou não.
            "inscricoes": _convites_do_filiado(ent, sessao, bool(linhas)),
            # SE ELA RECEBE por e-mail os convites e lembretes de inscrição.
            # A escolha é dela (`/api/avisos-de-inscricao`).
            "avisos_de_inscricao": (_cpf_da_sessao(ent, sessao) or "?")
            not in chamadas.nao_querem(ent.pasta(cfg.raiz)),
            # COM QUEM O CASO ESTÁ — também para quem ainda não enviou o
            # cadastro: quem se inscreve numa inscrição aberta vira caso de
            # um escritório antes de mandar documento.
            "encaminhamentos": _encaminhamentos_do_filiado(
                ent, _cpf_da_sessao(ent, sessao)),
        }

        if not linhas:
            return {**comum, "aviso": (
                "Você ainda não enviou o seu cadastro, então não há o que "
                "analisar. Faça o cadastro e volte aqui — nada é apresentado "
                "em juízo com base nele, e isto não é parecer."
            )}
        if not catalogo.categorias:
            return {**comum, "aviso": (
                "O seu sindicato ainda não tem categoria declarada no "
                "sistema, então não há ação a cruzar com os seus dados. "
                "Isto não é parecer: nada foi analisado."
            )}

        # O último envio vence: é o que a pessoa corrigiu por último, e o
        # anterior está no histórico, não perdido.
        linha = conta.normalizar(linhas[-1])
        # O QUE A PESSOA RESPONDEU NO CADASTRO É LIDO, e não era: a tela
        # devolvia "saber se já existe ação própria" como tarefa dela depois
        # de ela ter respondido exatamente isso três telas antes. Perguntar
        # de novo o que ela acabou de responder é o telefonema que esta tela
        # existe para evitar.
        #
        # `ja_executou_conferido=False` porque a resposta é DELA, não da base
        # de execuções: o motor conta com ela e deixa nota dizendo de onde
        # veio. Quando a base existir, ela entra aqui e a nota desaparece.
        #
        # O MESMO CONSTRUTOR DO PAINEL E DO VEREDICTO GUARDADO. Eram dois, e
        # a diferença entre eles fazia o sindicato ver uma resposta e o
        # filiado outra sobre a mesma pessoa.
        fatos = panorama.fatos_do_cadastro(
            linha,
            _entregues_do_cpf(ent, linha["cpf"]),
            _fatos_lidos_do_cpf(ent, linha["cpf"]),
            rol=substituidos.de_cpf(ent.pasta(cfg.raiz), linha["cpf"]),
            ficha=fichas.de_cpf(ent.pasta(cfg.raiz), linha["cpf"]),
        )
        quem = participacao.Filiado(
            cpf=fatos.cpf,
            cargo=fatos.cargo,
            situacao=fatos.situacao,
            filiado_desde=fatos.filiado_desde,
            filiado_ate=fatos.filiado_ate,
            no_rol=fatos.no_rol,
            rol_das_acoes=fatos.rol_das_acoes,
        )
        acoes = participacao.participacoes(quem, catalogo)
        oportunidades = motor.avaliar(fatos, catalogo)
        grupos = pendencia.agrupar(
            [f for p in acoes for f in p.falta]
            + [f for o in oportunidades for f in o.falta]
            + [f for o in oportunidades for f in o.falta_para_valor]
        )

        return {
            **comum,
            "filiado": linha["nome_completo"],
            "acoes": [
                {
                    "id": p.acao,
                    "rotulo": p.rotulo,
                    "estado": p.estado,
                    "inicio": p.inicio,
                    "fim": p.fim,
                    "meses": p.meses,
                    # A FRASE DO FILIADO, não a do veredicto guardado: aqui
                    # quem lê é a própria pessoa, e "esta pessoa consta do
                    # rol" lê como dossiê sobre outra (`nucleo/dito.py`).
                    "motivos": [dito.para_voce(m) for m in p.motivos],
                }
                for p in acoes
            ],
            "oportunidades": [
                {
                    "trilha": o.trilha,
                    "referencia": o.referencia,
                    "rotulo": o.rotulo,
                    "categoria": o.categoria,
                    "veredicto": o.veredicto,
                    "periodo_inicio": o.periodo_inicio,
                    "periodo_fim": o.periodo_fim,
                    "meses": o.meses,
                    "motivos": [dito.para_voce(m) for m in o.motivos],
                    "notas": [dito.para_voce(n) for n in o.notas],
                    "fonte": o.fonte,
                    "falta": [
                        {"quem": f.quem, "o_que": f.o_que} for f in o.falta
                    ],
                    # SEPARADO de `falta`: uma responde "posso?", a outra
                    # "quanto?". Juntá-las faria "falta a sua ficha
                    # financeira" parecer impedimento para executar.
                    "falta_para_valor": [
                        {"quem": f.quem, "o_que": f.o_que}
                        for f in o.falta_para_valor
                    ],
                    "valor": (
                        {
                            "apurado": str(o.apuracao.total)
                            if o.apuracao.total is not None else None,
                            "aviso": o.apuracao.aviso,
                            "memoria": [
                                {"o_que": p.o_que, "resultado": p.resultado,
                                 "fonte": p.fonte}
                                for p in o.apuracao.memoria
                            ],
                        }
                        if o.apuracao is not None else None
                    ),
                }
                for o in oportunidades
            ],
            "pendencias": [
                {
                    "quem": dono,
                    "titulo": pendencia.TITULOS[dono],
                    "explicacao": pendencia.EXPLICACOES[dono],
                    "itens": list(grupos[dono]),
                }
                for dono in pendencia.DONOS
            ],
            # COM QUEM O CASO ESTÁ. Era o que o filiado perguntava por
            # telefone: o sindicato encaminhou, e ele não sabia a quem.
            "encaminhamentos": _encaminhamentos_do_filiado(ent, linha["cpf"]),
            # DITO NA RESPOSTA, não só na tela: quem consumir esta API por
            # fora tem de receber o limite junto com o dado.
            "aviso": (
                "Isto NÃO é parecer. É o que os seus documentos e o seu "
                "cadastro permitem apurar hoje, e nada é apresentado em "
                "juízo sem um advogado conferir e assinar."
            ),
        }

    def _auditar(ent: entidades.Entidade, o_que: str, *, quem_hash: str,
                 alvo_hash: str = "") -> None:
        """Registra a leitura de dado nominal.

        FALHA DE REGISTRO NÃO DERRUBA A CONSULTA, e esta é uma escolha com
        um custo: um banco fora do ar deixa a leitura sem rastro em vez de
        negar a leitura. A alternativa — recusar — tiraria do ar a consulta
        de milhares de pessoas por causa de uma indisponibilidade de
        infraestrutura, e o registro perdido aparece no log do servidor.
        A trava que importa é outra, e é anterior: entidade REAL não é
        atendida sem banco nenhum.
        """
        if not cfg.tem_banco:
            return
        try:
            banco.registrar_leitura(cfg.banco_url, ent.apelido,
                                    quem_hash=quem_hash, o_que=o_que,
                                    alvo_hash=alvo_hash)
        except Exception:  # noqa: BLE001
            log.exception("AUDITORIA falhou ent=%s o_que=%s",
                          ent.apelido, o_que)

    # -------------------------------------------------------- painel do gestor

    def _gestor_de(apelido: str, pedido: Request) -> entidades.Entidade:
        """A entidade, se quem abriu a sessão é gestor DELA.

        DUAS CONFERÊNCIAS, NESTA ORDEM, E A ORDEM É O QUE IMPORTA: primeiro
        que a sessão é da entidade pedida, depois que quem abriu é gestor
        dela. A ordem inversa diria a um gestor de outra entidade se o CPF
        dele consta como gestor aqui.

        Está num ajudante porque passou a ter dois usos, e as duas
        conferências copiadas à mão divergem — a segunda cópia é sempre a que
        esquece a ordem.
        """
        sessao = _sessao_de(pedido)
        if sessao.entidade != apelido:
            raise _problema(403, "esta sessão não é desta entidade")
        if sessao.por_conta:
            # A CONTA COM SENHA NÃO ABRE O PAINEL, nem a do próprio gestor.
            # Quem vê a base inteira entra pelo código no e-mail que o
            # sindicato cadastrou para ele.
            raise _problema(403, "esta sessão não é de um gestor desta entidade")
        ent = _entidade(apelido)

        try:
            gestores = rol.carregar_gestores(ent.pasta(cfg.raiz))
        except (rol.RolAusente, ValueError) as e:
            # `gestores.csv` ilegível é o mesmo que não haver gestor: ninguém
            # abre o painel. 500 aqui transformaria erro de planilha em erro
            # de servidor, e esconderia a causa de quem pode consertá-la.
            log.error("GESTORES INVÁLIDO em %s: %s", ent.apelido, e)
            raise _problema(
                403,
                "o arquivo de gestores desta entidade não pôde ser lido; "
                "avise quem administra o cadastro",
            ) from None
        if not any(
            portao.marcar_cpf(cpf) == sessao.cpf_hash
            for cpf in gestores.por_cpf
        ):
            raise _problema(403, "esta sessão não é de um gestor desta entidade")
        return ent

    @app.get("/api/entidade/{apelido}/panorama")
    def ver_panorama(apelido: str, pedido: Request) -> dict:
        """O que o sindicato faz primeiro.

        `completude` conta o estado da BASE — quem não se alcança, que campo
        falta —, que é o retrato da primeira semana. Este responde a pergunta
        da terceira: **o que eu resolvo primeiro?** A resposta útil não é uma
        lista de 4.812 pessoas, é uma frase: "homologar a GIFA destrava 1.204
        pessoas". Uma decisão, mil pessoas.

        NÃO LÊ DOCUMENTO, e o diz na resposta. Rodar a leitura de PDF da base
        inteira a cada carregamento de painel é consulta de minutos para
        responder uma tela — e o que decide participação (cargo e período de
        filiação) está no cadastro. Para as pendências basta saber QUAIS
        arquivos chegaram, que o diário já guarda.
        """
        ent = _gestor_de(apelido, pedido)
        _auditar(ent, "panorama",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        catalogo = conferidas.do_sindicato(
            ent, cfg.raiz, cfg.ambiente_do_catalogo)
        # DO BANCO QUANDO HÁ BANCO, do diário quando não há. Não são duas
        # verdades: o banco é projeção do diário, e um teste monta o panorama
        # das duas pontas e exige que sejam idênticos.
        # A BASE INTEIRA quando há banco: a planilha do sindicato mais os
        # cadastros. `cadastros()` continua existindo e continua sendo só o
        # cadastro — é ele que o teste de concordância compara com o diário.
        # OS DOCUMENTOS JÁ LIDOS ENTRAM. Os achados são gravados na chegada
        # do cadastro justamente para o painel poder olhar a base inteira —
        # e o painel continuou sem olhar, cobrando do sindicato "a leitura
        # da sentença já entregue" de sentença já lida. Sem banco não há
        # achado gravado: o panorama sai sem documento, e DIZ isso.
        # `?agora=1` é o botão "atualizar agora" do painel.
        da_base = _retrato_da_base(
            ent, exato=pedido.query_params.get("agora") == "1")
        visao = da_base["panorama"]
        return {
            "entidade": ent.apelido,
            "nome": ent.nome,
            "mudancas": da_base["mudancas"],
            "aguardando_leitura": _aguardando_leitura(ent),
            "manchete": visao.manchete(),
            "pessoas": visao.pessoas,
            "cadastrados": visao.cadastrados,
            "aptos": visao.aptos,
            # DE QUANDO SÃO ESTES NÚMEROS. Num sindicato grande podem ser
            # de alguns minutos atrás, e a tela diz a hora.
            "atualizado_em": da_base["calculado_em"],
            "categorias": list(visao.categorias),
            "catalogo": visao.catalogo,
            "leu_documentos": visao.leu_documentos,
            "por_acao": [
                {
                    "acao": a.acao,
                    "rotulo": a.rotulo,
                    "participam": a.participam,
                    "indeterminados": a.indeterminados,
                    "nao_participam": a.nao_participam,
                    "meses_somados": a.meses_somados,
                }
                for a in visao.por_acao
            ],
            "gargalos": [
                {
                    "quem": g.quem,
                    # Quem lê o painel é o GESTOR: o título do filiado
                    # ("O que depende de você") diria que a tarefa é dele.
                    "titulo": pendencia.TITULOS_DO_SINDICATO[g.quem],
                    "explicacao": pendencia.EXPLICACOES_DO_SINDICATO[g.quem],
                    "o_que": g.o_que,
                    "pessoas": g.pessoas,
                    "exemplos": list(g.exemplos),
                    # Onde, no painel, o gestor resolve isto — ou vazio.
                    "onde": g.onde,
                }
                for g in visao.gargalos
            ],
            # Dito na resposta, não só na tela: quem consumir esta API por
            # fora recebe o limite junto com o número.
            # DOIS TEXTOS, porque são dois estados e afirmar o errado nos
            # dois sentidos é defeito: dizer "nenhum documento foi lido" de
            # um panorama que leu esconde do sindicato que a resposta já
            # considera as sentenças; dizer que leu sem ter lido faria o
            # contrário.
            "limite": (
                "Apurado a partir do CADASTRO e do que os documentos "
                "entregues disseram quando foram lidos, na chegada. A leitura "
                "é automática e só usa o que deu para afirmar com certeza — "
                "nada aqui é parecer."
                if visao.leu_documentos else
                "Apurado a partir do CADASTRO e da lista de arquivos "
                "entregues. Nenhum documento foi lido para montar este "
                "panorama, e nada aqui é parecer."
            ),
        }

    #: Quantos nomes acompanham cada grupo de mudança. Mais que isto vira
    #: parede de texto no painel; menos não dá para o gestor reconhecer de
    #: quem se trata.
    def _aguardando_leitura(ent: entidades.Entidade) -> dict:
        """Quantos documentos esperam que uma PESSOA leia, e de quanta gente.

        Aceitar o documento escaneado e não mostrar a fila criaria uma fila
        invisível: o filiado acha que entregou, o sindicato não sabe que há
        o que ler. CONTAGEM, não lista — quem são aparece nas pendências.

        SEM BANCO, DIZ QUE NÃO SABE, pela mesma razão das mudanças: zero
        afirmaria que não há nada esperando.
        """
        vazio = {"documentos": 0, "pessoas": 0, "ilegiveis": 0,
                 "sem_banco": not cfg.tem_banco}
        if not cfg.tem_banco:
            return vazio
        try:
            documentos_, pessoas = banco.aguardando_leitura(cfg.banco_url,
                                                            ent.apelido)
            ilegiveis = banco.nem_pessoa_leu(cfg.banco_url, ent.apelido)
        except Exception:  # noqa: BLE001
            log.exception("não deu para contar a fila de leitura ent=%s",
                          ent.apelido)
            return {**vazio, "sem_banco": True}
        return {"documentos": documentos_, "pessoas": pessoas,
                "ilegiveis": ilegiveis, "sem_banco": False}

    def _apagados_na_planilha(ent: entidades.Entidade, pessoas) -> int:
        """Quantos CPFs da planilha do sindicato têm tombstone.

        Zero quando não há banco: sem ele não há tombstone para consultar, e
        inventar um número seria pior que não ter.
        """
        if not cfg.tem_banco:
            return 0
        try:
            marcados = banco.tombstones(cfg.banco_url, ent.apelido)
        except Exception:  # noqa: BLE001
            log.exception("não deu para contar os apagados ent=%s",
                          ent.apelido)
            return 0
        if not marcados:
            return 0
        return sum(1 for cpf in {p.cpf for p in pessoas if p.cpf}
                   if portao.marcar_cpf(cpf) in marcados)

    @app.post("/api/entidade/{apelido}/apagar")
    def apagar_filiado(apelido: str, corpo: dict, pedido: Request) -> dict:
        """Apaga um filiado a pedido (LGPD art. 18, VI).

        QUEM ACIONA É O SINDICATO. Ele tem a relação com o filiado e foi ele
        que nos confiou o dado; sob a LGPD ele tende a ser o CONTROLADOR e
        nós o operador, e é o controlador que responde ao titular.

        NÃO DEVOLVE 404 PARA CPF DE FORA DA BASE, e isto é deliberado: um
        404 aqui diria a quem tem sessão de gestor se um CPF está na base
        desta entidade — oráculo, e sobre dado sensível. A resposta é a
        mesma, e o que varia é só a contagem do que saiu.

        `vestigios` NÃO VAZIO NÃO É ERRO: é a resposta honesta de que sobrou
        coisa. Dizer 200 e esconder o resto seria afirmar um apagamento que
        não aconteceu.
        """
        ent = _gestor_de(apelido, pedido)
        sessao = _sessao_de(pedido)
        cpf = conta.so_digitos(str(corpo.get("cpf", "")))
        if not validacao.cpf_valido(cpf):
            raise _problema(400, "CPF inválido")
        # ANTES DE QUALQUER EFEITO. `apagamento.apagar` também trava, como
        # retaguarda, mas lá a falha já viraria 500 — e 500 não diz ao
        # gestor que ele só precisa encurtar o texto.
        for rotulo in ("motivo", "pedido_por"):
            texto = str(corpo.get(rotulo, ""))
            if len(texto) > apagamento.TETO_DO_TEXTO:
                raise _problema(
                    400,
                    f"{rotulo} tem {len(texto)} caracteres e o limite é "
                    f"{apagamento.TETO_DO_TEXTO}. Recusamos em vez de "
                    f"cortar: o registro de um apagamento precisa guardar "
                    f"exatamente o que você escreveu.",
                )
        if not cfg.tem_banco:
            raise _problema(
                503,
                "este servidor está sem banco de dados, e o apagamento "
                "precisa registrar o tombstone para ser retomável e para "
                "impedir que a próxima planilha recrie a pessoa",
            )

        marcador = portao.marcar_cpf(cpf)
        # AQUI NÃO SERVE `_auditar`, E A DIFERENÇA É O QUE ESTÁ EM JOGO.
        #
        # `_auditar` engole exceção, e essa decisão foi tomada para LEITURA:
        # lá, registro perdido deixa a consulta sem rastro, mas nenhum dado
        # se perde e a pessoa continua atendida. Aqui o ato é destrutivo e
        # irreversível — o mesmo engolir significaria pessoa apagada sem
        # nenhum registro de qual gestor mandou, que é precisamente o que o
        # item 9 da spec existe para impedir.
        #
        # Então falha fechado: registra PRIMEIRO, e se o registro não entra,
        # nada é apagado. O custo é um apagamento adiado enquanto o banco
        # estiver fora; o custo do contrário é um apagamento sem autor.
        try:
            banco.registrar_leitura(cfg.banco_url, ent.apelido,
                                    quem_hash=sessao.cpf_hash,
                                    o_que="apagar", alvo_hash=marcador)
        except Exception:  # noqa: BLE001
            log.exception("AUDITORIA DO APAGAMENTO falhou ent=%s",
                          ent.apelido)
            raise _problema(
                503,
                "não conseguimos registrar quem pediu este apagamento, e "
                "sem esse registro não apagamos nada. Nada foi alterado: "
                "tente de novo.",
            ) from None
        try:
            saida = apagamento.apagar(
                cfg.banco_url, ent, cfg.raiz, cpf,
                motivo=str(corpo.get("motivo", "")),
                pedido_por=str(corpo.get("pedido_por", "")),
                portao=portao,
            )
        except Exception:  # noqa: BLE001
            # O MARCADOR COM SEGREDO, nunca o resumo sem chave: o CPF tem um
            # bilhão de valores, e um SHA-256 puro dele se desfaz em minutos
            # (auditoria de 01/12/2026) — no log de quem pediu para sumir.
            log.exception("APAGAR falhou ent=%s cpf=%s", ent.apelido,
                          marcador[:12])
            raise _problema(
                500,
                "não conseguimos concluir o apagamento. Nada foi apagado "
                "sem registro: confira com a ferramenta de linha de comando "
                "e repita",
            ) from None
        log.info("apagado a pedido ent=%s cpf=%s vestigios=%d",
                 ent.apelido, marcador[:12], len(saida["vestigios"]))
        return saida

    # ------------------------------------ a porta de entrada do sindicato

    #: Teto da planilha. A de 100 mil filiados não chega a um décimo disto;
    #: o que passa daqui é exportação que levou a folha inteira do Excel.
    LIMITE_DA_PLANILHA = 20 * 1024 * 1024
    #: Quantas sobras voltam na resposta. O total vai junto.
    SOBRAS_NA_RESPOSTA = 50

    def _exigir_banco_para_ingerir() -> None:
        if not cfg.tem_banco:
            raise _problema(
                503,
                "este servidor está sem banco de dados. A base do sindicato "
                "mora nele, e é nele que se confere quem pediu para sair",
            )

    def _conferir_confirmacao(confirmar: str, soma: str) -> bool:
        """`True` se é para GRAVAR. Levanta 409 se o arquivo é outro.

        A CONFIRMAÇÃO VALE PARA O ARQUIVO CONFERIDO. A prévia devolve a
        impressão digital do que foi lido, e é ela que volta na segunda
        etapa: se o que chega agora é outro arquivo, o gestor confirmaria
        uma base que não viu.
        """
        if not confirmar:
            return False
        if confirmar != soma:
            raise _problema(
                409,
                "o arquivo enviado agora não é o que foi conferido. Nada "
                "foi gravado: confira este arquivo antes de confirmar.",
            )
        return True

    def _processar_planilha(ent: entidades.Entidade, quem: str, nome: str,
                            corpo: bytes, confirmar: str) -> dict:
        soma = hashlib.sha256(corpo).hexdigest()
        pessoas, problemas = acervo.ler_bytes(corpo, nome)
        if problemas:
            # A mesma regra da ferramenta: problema DE ARQUIVO recusa, com o
            # motivo. Problema de linha não recusa nada — vira achado.
            raise _problema(422, "a planilha não pôde ser usada",
                            problemas=problemas)
        try:
            ficam, apagadas = ingestao.sem_apagados(
                pessoas, banco_url=cfg.banco_url, apelido=ent.apelido,
                marcador_de=portao.marcar_cpf)
        except ingestao.IngestaoRecusada as e:
            log.error("PLANILHA recusada ent=%s: %s", ent.apelido, e)
            raise _problema(
                503,
                "não conseguimos conferir quem pediu apagamento, e sem isso "
                "a planilha poderia recriar quem pediu para sair. Nada foi "
                "gravado: tente de novo.",
            ) from None

        try:
            plano = ingestao.plano_do_portao(
                ent.pasta(cfg.raiz), ficam,
                conta_de=ingestao.contas_verificadas(
                    cfg.raiz, ent.apelido, portao.marcar_cpf))
        except ingestao.IngestaoRecusada as e:
            log.error("PLANILHA recusada ent=%s: %s", ent.apelido, e)
            raise _problema(
                409,
                "o cadastro de acesso desta entidade não pôde ser lido, e "
                "sem ele não dá para saber quem já entra no portal. Nada "
                "foi gravado: avise quem administra o cadastro.",
            ) from None

        retrato = completude.retratar(ficam)
        resposta = {
            "sha256": soma,
            "arquivo": nome,
            "manchete": retrato.manchete(),
            "linhas": retrato.linhas,
            "pessoas": retrato.total,
            "alcancaveis": retrato.alcancaveis,
            "inalcancaveis": retrato.inalcancaveis,
            "divergentes": retrato.divergentes,
            "colunas_ausentes": list(retrato.colunas_ausentes),
            # QUANTOS, nunca quem: a pessoa pediu para sair. O número existe
            # para o sindicato corrigir a FONTE — enquanto ela estiver na
            # planilha dele, toda ingestão vai pulá-la de novo.
            "apagados_a_pedido": apagadas,
            # O QUE MUDA EM QUEM CONSEGUE ENTRAR. Só contagens: quem é novo
            # entra, e troca de e-mail de quem já entra NÃO vale por aqui —
            # fica pedida, esperando quem opera o servidor.
            "acesso": plano.para_json(),
            "gravado": False,
        }
        if not _conferir_confirmacao(confirmar, soma):
            return resposta
        try:
            feito = ingestao.gravar_planilha(
                ent, cfg.raiz, ficam, origem=nome, banco_url=cfg.banco_url,
                marcador_de=portao.marcar_cpf, quem=quem)
        except ingestao.IngestaoRecusada as e:
            log.error("PLANILHA recusada ent=%s: %s", ent.apelido, e)
            raise _problema(
                409,
                "o cadastro de acesso desta entidade mudou enquanto a "
                "planilha era conferida. Nada foi gravado: envie de novo.",
            ) from None
        feito_no_portao = feito["portao"]
        log.info("planilha ingerida ent=%s pessoas=%d novos_no_acesso=%d",
                 ent.apelido, retrato.total, len(feito_no_portao.novos))
        if feito_no_portao.trocas or feito_no_portao.seguradas:
            log.warning(
                "TROCA DE E-MAIL pedida ent=%s quantas=%d entradas=%d — "
                "conferir com ferramentas/trocas_de_email.py",
                ent.apelido, len(feito_no_portao.trocas),
                len(feito_no_portao.seguradas))
        if feito["pedidos_novos"]:
            _avisar_os_donos(ent)
            _avisar_quem_opera(ent, feito["pedidos_novos"])
        return {**resposta, "acesso": feito_no_portao.para_json(),
                # Quem pediu para sair ENTRE a conferência e a gravação
                # também não entrou, e a conta tem de dizer isso.
                "apagados_a_pedido": apagadas + feito["apagadas"],
                "pessoas": feito["retrato"].total,
                "gravado": True, "projetadas": feito["projetadas"]}

    def _avisar_os_donos(ent: entidades.Entidade) -> None:
        """Quem hoje recebe o código fica sabendo que pediram a troca.

        É a única pessoa que SABE se pediu. NUNCA DERRUBA A PLANILHA, pelo
        mesmo motivo do aviso a quem opera — e o que falhar aqui o lembrete
        diário tenta de novo, porque só o que saiu fica registrado.
        """
        try:
            sairam, falharam = trocas.avisar_donos(
                ent.pasta(cfg.raiz), nome=ent.nome, correio=correio)
        except Exception:  # noqa: BLE001
            log.exception("AVISO ao dono do e-mail falhou ent=%s",
                          ent.apelido)
            return
        if falharam:
            # QUANTOS, sem endereço: a exceção do correio costuma trazê-lo.
            log.error("AVISO ao dono do e-mail: %d não saíram ent=%s — o "
                      "lembrete diário tenta de novo", falharam, ent.apelido)
        if sairam:
            log.info("aviso ao dono do e-mail ent=%s enviados=%d",
                     ent.apelido, sairam)

    def _avisar_quem_opera(ent: entidades.Entidade, novos: int) -> None:
        """O pedido que a planilha deixou chega a quem decide.

        A linha de log acima era o ÚNICO jeito de alguém ficar sabendo, e
        log é lugar que se olha depois que algo quebrou.

        NUNCA DERRUBA A PLANILHA. O aviso é para nós; o sindicato não tem
        de reenviar a base porque o nosso correio caiu. O pedido já está
        gravado, e a tarefa `pedidos` do agendador lembra todo dia enquanto
        ele esperar.
        """
        if not cfg.email_de_quem_opera:
            log.warning("PEDIDO sem a quem avisar ent=%s — defina "
                        "PROTOCOL_EMAIL_DE_QUEM_OPERA", ent.apelido)
            return
        try:
            trocas.avisar_quem_opera(
                ent.pasta(cfg.raiz), apelido=ent.apelido, nome=ent.nome,
                raiz=cfg.raiz, correio=correio,
                destino=cfg.email_de_quem_opera, novos=novos)
        except Exception:  # noqa: BLE001
            log.exception("AVISO a quem opera falhou ent=%s — o pedido "
                          "está gravado; o lembrete diário repete",
                          ent.apelido)

    def _nome_de_envio(arquivo: UploadFile) -> str:
        """O nome que o gestor deu, SÓ COMO RÓTULO. Nunca vira caminho: é
        cortado no último separador e no tamanho."""
        return pathlib.PurePath(
            (arquivo.filename or "arquivo").replace("\\", "/")).name[:120]

    @app.post("/api/entidade/{apelido}/planilha")
    async def enviar_planilha(
        apelido: str,
        pedido: Request,
        # Com padrão, para a SESSÃO ser conferida antes do formato: sem ele
        # o FastAPI recusa o pedido sem arquivo antes de esta função rodar.
        arquivo: UploadFile | None = File(None),
        confirmar: str = Form(""),
    ) -> dict:
        """O sindicato manda a lista de filiados — CSV ou .xlsx.

        EM DUAS ETAPAS, E A PRIMEIRA NÃO GRAVA NADA. Sem `confirmar`, volta
        o que o arquivo traz: quantas pessoas, quantas o sindicato não
        alcança, quantas pediram para sair. Com `confirmar` igual à
        impressão digital devolvida, grava.

        O miolo é `servidor/ingestao.py`, o MESMO da ferramenta de linha de
        comando: as travas dela — quem pediu para sair não volta, falha
        fechada sem os tombstones — valem aqui sem terem sido reescritas.

        A PLANILHA CONFIRMADA TAMBÉM LIGA O ACESSO: quem é novo passa a
        receber código. O que ela NÃO faz é trocar o e-mail de quem já
        entra — com isso, esta sessão valeria todas as contas do sindicato.
        A troca fica pedida (`servidor/trocas.py`), e esta rota só conta.
        """
        ent = _gestor_de(apelido, pedido)
        sessao = _sessao_de(pedido)
        _exigir_banco_para_ingerir()
        if arquivo is None:
            raise _problema(422, "envie o arquivo da planilha")
        corpo = await _ler_limitado(arquivo, LIMITE_DA_PLANILHA)
        if not corpo:
            raise _problema(422, "a planilha chegou vazia")
        _auditar(ent, "enviar_planilha", quem_hash=sessao.cpf_hash)
        # Ler dez mil linhas e projetá-las no banco leva segundos. Fora do
        # laço de eventos, para o portal do filiado não parar enquanto isso.
        return await run_in_threadpool(
            _processar_planilha, ent, sessao.cpf_hash,
            _nome_de_envio(arquivo), corpo, confirmar)

    def _processar_documentos(ent: entidades.Entidade,
                              arquivos: list[tuple[str, bytes]],
                              confirmar: str) -> dict:
        cpfs = ingestao.cpfs_da_base(cfg.banco_url, ent.apelido,
                                     ent.pasta(cfg.raiz))
        if not cpfs:
            # Sem base, nenhum arquivo casa com ninguém. Aceitar e devolver
            # "0 casaram" faria o gestor achar que os arquivos estão errados.
            raise _problema(
                409,
                "a base desta entidade está vazia. Envie primeiro a "
                "planilha de filiados: é por ela que cada documento "
                "encontra o dono.",
            )
        r = lote.casar(arquivos, cpfs)
        soma = hashlib.sha256("\n".join(sorted(
            hashlib.sha256(corpo).hexdigest() for _, corpo in arquivos
        )).encode()).hexdigest()
        resposta = {
            "sha256": soma,
            "arquivos": len(arquivos),
            "casaram": sum(len(v) for v in r.casados.values()),
            "pessoas": len(r.casados),
            # A PILHA DO QUE NÃO CASOU, com o motivo de cada um. "3.812 de
            # 4.000" esconde 188 sentenças de gente que ficaria sem resposta.
            "sobraram": [{"arquivo": x.arquivo, "motivo": x.motivo}
                         for x in r.sobraram[:SOBRAS_NA_RESPOSTA]],
            "sobraram_total": len(r.sobraram),
            "avisos": list(r.avisos[:SOBRAS_NA_RESPOSTA]),
            "gravado": False,
        }
        if not _conferir_confirmacao(confirmar, soma):
            return resposta
        try:
            feito = ingestao.gravar_documentos(
                ent, cfg.raiz, r, cfg.banco_url,
                marcador_de=portao.marcar_cpf)
        except ingestao.IngestaoRecusada as e:
            log.error("DOCUMENTOS recusados ent=%s: %s", ent.apelido, e)
            raise _problema(
                503,
                "não conseguimos conferir quem pediu apagamento, e sem isso "
                "os documentos poderiam recriar quem pediu para sair. Nada "
                "foi gravado: tente de novo.",
            ) from None
        log.info("documentos do sindicato ent=%s gravados=%d sobraram=%d",
                 ent.apelido, feito["gravados"], len(r.sobraram))
        # O QUE FOI GRAVADO, não o que a prévia casou: quem pediu para sair
        # entre uma coisa e outra não entra, nem na conta.
        return {**resposta, "casaram": feito["gravados"],
                "pessoas": feito["pessoas"], "gravado": True}

    @app.post("/api/entidade/{apelido}/documentos-do-sindicato")
    async def enviar_documentos_do_sindicato(
        apelido: str,
        pedido: Request,
        arquivos: list[UploadFile] = File(default=[]),
        confirmar: str = Form(""),
    ) -> dict:
        """As sentenças e certidões que o SINDICATO já guarda — PDFs, ou um
        .zip deles.

        Cada arquivo casa com alguém da base pelo CPF, no nome do arquivo ou
        no texto. Em duas etapas, como a planilha: a primeira mostra o que
        casou e o que SOBROU, com o motivo; a segunda grava.

        O NOME QUE O SINDICATO DEU AO ARQUIVO NUNCA VIRA CAMINHO: no disco
        ele ganha o nome do tipo (`ingestao.gravar_documentos`). E o .zip é
        aberto por `lote.abrir_zip`, que conta os bytes enquanto lê — a
        trava contra zip que declara um tamanho e entrega outro.
        """
        ent = _gestor_de(apelido, pedido)
        sessao = _sessao_de(pedido)
        _exigir_banco_para_ingerir()
        if not arquivos:
            raise _problema(422, "envie os documentos, ou um .zip com eles")

        brutos: list[tuple[str, bytes]] = []
        total = 0
        for arquivo in arquivos:
            nome = _nome_de_envio(arquivo)
            corpo = await _ler_limitado(arquivo, LIMITE_ARQUIVO_BYTES)
            total += len(corpo)
            if total > cfg.teto_do_pacote:
                raise _problema(
                    413,
                    "o envio passa do limite. Mande os documentos em "
                    "partes menores.",
                )
            brutos.append((nome, corpo))
        # Abrir o .zip descomprime até centenas de MB: fora da linha que
        # atende todo mundo, junto com o resto do trabalho pesado.
        return await run_in_threadpool(
            _abrir_e_processar, ent, sessao.cpf_hash, brutos, confirmar)

    def _abrir_e_processar(ent, quem_hash: str,
                           brutos: list[tuple[str, bytes]],
                           confirmar: str) -> dict:
        recebidos: list[tuple[str, bytes]] = []
        for nome, corpo in brutos:
            if nome.lower().endswith(".zip"):
                try:
                    recebidos += lote.abrir_zip(corpo)
                except lote.ZipRecusado as e:
                    raise _problema(
                        422, f"o arquivo {nome} não pôde ser aberto: {e}"
                    ) from None
            else:
                recebidos.append((nome, corpo))
        if not recebidos:
            raise _problema(422, "não havia nenhum PDF no envio")
        _auditar(ent, "enviar_documentos", quem_hash=quem_hash)
        return _processar_documentos(ent, recebidos, confirmar)

    # --------------------------------------------- o rol de substituídos

    def _acao_do_catalogo(ent: entidades.Entidade, acao: str):
        """A ação coletiva, se é do catálogo que ESTA entidade contratou.

        O rol de uma ação de outra carreira não é assunto deste sindicato,
        e um id qualquer gravado aqui ficaria respondendo por ação nenhuma.
        """
        catalogo = entendimentos.do_ambiente(
            tuple(ent.categorias), cfg.ambiente_do_catalogo
        )
        for a in catalogo.acoes:
            if a.id == acao:
                return a
        raise _problema(
            422,
            "esta ação não está entre as ações coletivas do seu sindicato "
            "no sistema",
        )

    def _base_sem_apagados(ent: entidades.Entidade) -> set[str]:
        """Quem a entidade atende HOJE, sem quem pediu para sair.

        O segundo filtro é redundante de propósito: quem foi apagado já
        saiu da base. Mas um tombstone ilegível tem de RECUSAR, e não
        deixar passar — é a regra de toda porta que grava dado de pessoa.
        """
        import types

        pasta = ent.pasta(cfg.raiz)
        cpfs = ingestao.cpfs_da_base(cfg.banco_url, ent.apelido, pasta)
        ficam, _ = ingestao.sem_apagados(
            [types.SimpleNamespace(cpf=c) for c in sorted(cpfs)],
            banco_url=cfg.banco_url, apelido=ent.apelido,
            marcador_de=portao.marcar_cpf)
        return {p.cpf for p in ficam}

    def _processar_rol(ent: entidades.Entidade, quem: str, nome: str,
                       corpo: bytes, acao, completo: bool,
                       confirmar: str) -> dict:
        try:
            lido = substituidos.ler_arquivo(corpo, nome)
        except substituidos.RolIlegivel as e:
            raise _problema(422, str(e)) from None
        # A IMPRESSÃO DIGITAL COBRE A AÇÃO E A DECLARAÇÃO, não só o arquivo:
        # "lista completa" é o que põe gente FORA do rol, e confirmar com
        # ela trocada seria gravar o que o gestor não viu.
        soma = hashlib.sha256(
            hashlib.sha256(corpo).hexdigest().encode()
            + f"|{acao.id}|{'completo' if completo else 'parcial'}".encode()
        ).hexdigest()

        def resposta(plano: substituidos.Plano, gravado: bool) -> dict:
            return {
                "acao": acao.id,
                "rotulo": acao.rotulo,
                "sha256": soma,
                "completo": plano.completo,
                # O que o gestor declarou. Difere de `completo` quando há
                # linha ilegível, e aí a declaração não valeu.
                "declarado_completo": plano.declarado_completo,
                # SÓ CONTAGENS. Os CPFs de quem consta ficam no arquivo da
                # entidade; a tela não precisa deles para decidir.
                "constam": len(plano.constam),
                "nao_constam": len(plano.nao_constam),
                "sem_resposta": plano.sem_resposta,
                "fora_da_base": plano.fora_da_base,
                "invalidas": plano.invalidas,
                "gravado": gravado,
            }

        try:
            if not _conferir_confirmacao(confirmar, soma):
                return resposta(substituidos.planejar(
                    lido, _base_sem_apagados(ent), acao=acao.id,
                    completo=completo), False)
            # O PLANO QUE VALE É O DA HORA DE GRAVAR, cruzado com a base
            # com o apagamento parado — não o da prévia.
            plano = substituidos.enviar(
                ent.pasta(cfg.raiz), lido, acao=acao.id, completo=completo,
                base_de=lambda: _base_sem_apagados(ent), quem=quem,
                arquivo=nome, sha256=hashlib.sha256(corpo).hexdigest())
        except ingestao.IngestaoRecusada as e:
            log.error("ROL recusado ent=%s: %s", ent.apelido, e)
            raise _problema(
                503,
                "não conseguimos conferir quem pediu apagamento, e sem isso "
                "o rol poderia guardar de novo quem pediu para sair. Nada "
                "foi gravado: tente de novo.",
            ) from None
        log.info("rol de substituídos ent=%s acao=%s constam=%d "
                 "nao_constam=%d completo=%s", ent.apelido, acao.id,
                 len(plano.constam), len(plano.nao_constam), plano.completo)
        return resposta(plano, True)

    @app.post("/api/entidade/{apelido}/rol-de-substituidos")
    async def enviar_rol_de_substituidos(
        apelido: str,
        pedido: Request,
        arquivo: UploadFile | None = File(None),
        acao: str = Form(""),
        completo: str = Form(""),
        confirmar: str = Form(""),
    ) -> dict:
        """O sindicato envia o rol de substituídos de UMA ação coletiva.

        Era o que faltava para o produto responder: o motor pergunta se a
        pessoa consta do rol, e nenhum caminho gravava a resposta.

        EM DUAS ETAPAS, como a planilha: sem `confirmar`, conta e não grava.
        `completo` é a declaração de que a lista é o rol INTEIRO — só com
        ela quem não aparece passa a constar como fora. As regras estão em
        `servidor/substituidos.py`.

        NÃO EXIGE BANCO: a autoridade é o arquivo da entidade, e a base sai
        do banco quando há e do cadastro de acesso quando não há.
        """
        ent = _gestor_de(apelido, pedido)
        sessao = _sessao_de(pedido)
        alvo = _acao_do_catalogo(ent, acao.strip())
        if arquivo is None:
            raise _problema(422, "envie o arquivo do rol")
        corpo = await _ler_limitado(arquivo, LIMITE_DA_PLANILHA)
        if not corpo:
            raise _problema(422, "o arquivo do rol chegou vazio")
        _auditar(ent, "enviar_rol_de_substituidos",
                 quem_hash=sessao.cpf_hash)
        return await run_in_threadpool(
            _processar_rol, ent, sessao.cpf_hash, _nome_de_envio(arquivo),
            corpo, alvo, bool(completo.strip()), confirmar)

    @app.get("/api/entidade/{apelido}/rol-de-substituidos")
    def ver_rol_de_substituidos(apelido: str, pedido: Request) -> dict:
        """As ações coletivas do sindicato, e o rol de cada uma — em
        contagens. Nenhum CPF sai daqui."""
        ent = _gestor_de(apelido, pedido)
        _auditar(ent, "ver_rol_de_substituidos",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        catalogo = entendimentos.do_ambiente(
            tuple(ent.categorias), cfg.ambiente_do_catalogo
        )
        pasta = ent.pasta(cfg.raiz)
        resumo = substituidos.resumo(
            pasta, ingestao.cpfs_da_base(cfg.banco_url, ent.apelido, pasta))
        return {
            "entidade": ent.apelido,
            "acoes": [
                {"acao": a.id, "rotulo": a.rotulo,
                 "rol": resumo.get(a.id)}
                for a in catalogo.acoes
            ],
        }

    @app.post("/api/entidade/{apelido}/rol-de-substituidos/retirar")
    def retirar_rol_de_substituidos(apelido: str, corpo: dict,
                                    pedido: Request) -> dict:
        """Desfaz o rol de uma ação: arquivo errado, ou ação errada."""
        ent = _gestor_de(apelido, pedido)
        sessao = _sessao_de(pedido)
        alvo = _acao_do_catalogo(ent, str(corpo.get("acao") or "").strip())
        _auditar(ent, "retirar_rol_de_substituidos",
                 quem_hash=sessao.cpf_hash)
        retirado = substituidos.retirar(ent.pasta(cfg.raiz), alvo.id,
                                        quem=sessao.cpf_hash)
        if retirado:
            log.info("rol de substituídos RETIRADO ent=%s acao=%s",
                     ent.apelido, alvo.id)
        return {"acao": alvo.id, "retirado": retirado}

    # --------------------------------------------- a ficha financeira

    def _processar_ficha(ent: entidades.Entidade, quem: str, nome: str,
                         corpo: bytes, confirmar: str) -> dict:
        try:
            lido = fichas.ler_arquivo(corpo, nome)
        except fichas.FichaIlegivel as e:
            raise _problema(422, str(e)) from None
        soma = hashlib.sha256(corpo).hexdigest()

        def resposta(plano: fichas.Plano, gravado: bool) -> dict:
            # SÓ CONTAGENS. É remuneração: nem valor, nem CPF, voltam na
            # resposta — a tela não precisa deles para o gestor decidir.
            return {
                "sha256": soma,
                "pessoas": plano.pessoas,
                "competencias": plano.competencias,
                "fora_da_base": plano.fora_da_base,
                "invalidas": plano.invalidas,
                "divergentes": plano.divergentes,
                "gravado": gravado,
            }

        try:
            if not _conferir_confirmacao(confirmar, soma):
                return resposta(
                    fichas.planejar(lido, _base_sem_apagados(ent)), False)
            plano = fichas.enviar(
                ent.pasta(cfg.raiz), lido,
                base_de=lambda: _base_sem_apagados(ent), quem=quem,
                arquivo=nome, sha256=soma)
        except ingestao.IngestaoRecusada as e:
            log.error("FICHA recusada ent=%s: %s", ent.apelido, e)
            raise _problema(
                503,
                "não conseguimos conferir quem pediu apagamento, e sem isso "
                "a ficha poderia guardar de novo quem pediu para sair. Nada "
                "foi gravado: tente de novo.",
            ) from None
        log.info("ficha financeira ent=%s pessoas=%d competencias=%d",
                 ent.apelido, plano.pessoas, plano.competencias)
        return resposta(plano, True)

    @app.post("/api/entidade/{apelido}/ficha-financeira")
    async def enviar_ficha_financeira(
        apelido: str,
        pedido: Request,
        arquivo: UploadFile | None = File(None),
        confirmar: str = Form(""),
    ) -> dict:
        """O sindicato envia a ficha financeira: a base de cálculo de cada
        filiado, mês a mês. É o que faltava para a conta existir.

        EM DUAS ETAPAS, como a planilha e o rol: sem `confirmar`, conta e
        não grava. As regras estão em `servidor/fichas.py`.
        """
        ent = _gestor_de(apelido, pedido)
        sessao = _sessao_de(pedido)
        if arquivo is None:
            raise _problema(422, "envie o arquivo da ficha financeira")
        corpo = await _ler_limitado(arquivo, LIMITE_DA_PLANILHA)
        if not corpo:
            raise _problema(422, "o arquivo da ficha financeira chegou vazio")
        _auditar(ent, "enviar_ficha_financeira", quem_hash=sessao.cpf_hash)
        return await run_in_threadpool(
            _processar_ficha, ent, sessao.cpf_hash, _nome_de_envio(arquivo),
            corpo, confirmar)

    @app.get("/api/entidade/{apelido}/ficha-financeira")
    def ver_ficha_financeira(apelido: str, pedido: Request) -> dict:
        """De quantas pessoas a ficha já chegou. Valor nenhum sai daqui."""
        ent = _gestor_de(apelido, pedido)
        _auditar(ent, "ver_ficha_financeira",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        pasta = ent.pasta(cfg.raiz)
        return {
            "entidade": ent.apelido,
            **fichas.resumo(
                pasta,
                ingestao.cpfs_da_base(cfg.banco_url, ent.apelido, pasta)),
        }

    # --------------------------------- o encaminhamento ao escritório

    def _codigo_foi_para(sessao: acesso.Sessao, email: str | None) -> bool:
        """O código que abriu esta sessão foi para ESTE e-mail?"""
        return bool(email) and hmac.compare_digest(
            sessao.destino_hash, portao.marcar_destino(email or ""))

    def _escritorio_da_sessao(pasta: pathlib.Path, sessao: acesso.Sessao):
        """O escritório de quem abriu a sessão, ou `None`. Pelo MARCADOR do
        CPF, como o resto: a sessão nunca guardou o CPF em claro."""
        if sessao.por_conta:
            return None       # conta com senha nunca é de escritório
        for cpf, ident in escritorios.cpfs_das_pessoas(pasta).items():
            if portao.marcar_cpf(cpf) == sessao.cpf_hash:
                # E O CÓDIGO FOI PARA A CAIXA DO ESCRITÓRIO? É isso que a
                # sessão prova. O CPF constar no cadastro do escritório não
                # basta: o código pode ter ido para outro endereço.
                if not _codigo_foi_para(sessao, escritorios.email_de(pasta, cpf)):
                    return None
                return escritorios.por_id(pasta, ident)
        return None

    def _pessoa_do_escritorio(sessao: acesso.Sessao) -> tuple[str, str] | None:
        """(cpf, e-mail) de quem abriu a sessão, se ela entrou como pessoa
        de um escritório — segundo o cadastro do sindicato EM QUE ENTROU.

        O e-mail é o que importa: foi para ele que o código foi, e é o
        controle dele que o login provou."""
        if sessao.por_conta:
            return None       # conta com senha nunca é de escritório
        try:
            pasta = _entidade(sessao.entidade).pasta(cfg.raiz)
        except HTTPException:
            return None
        for e in escritorios.cadastrados(pasta):
            for cpf, email in e.pessoas.items():
                if portao.marcar_cpf(cpf) == sessao.cpf_hash:
                    if not _codigo_foi_para(sessao, email):
                        return None
                    return cpf, email.strip().casefold()
        return None

    def _do_escritorio(apelido: str, pedido: Request):
        """(entidade, escritório), se quem abriu a sessão é de um escritório
        contratado POR ELA.

        A SESSÃO PODE TER SIDO ABERTA EM OUTRO SINDICATO. Um escritório
        atende vários, e um login por sindicato é o que o faria voltar ao
        e-mail. O que autoriza é o cadastro DESTE sindicato: o mesmo CPF,
        com o MESMO E-MAIL que recebeu o código. Mesmo CPF com outro e-mail
        não entra — seria abrir os filiados daqui com a prova feita na
        caixa postal que outro sindicato informou.

        403 TAMBÉM PARA SINDICATO QUE NÃO EXISTE: a diferença diria a um
        escritório quem mais é cliente.
        """
        sessao = _sessao_de(pedido)
        recusa = _problema(
            403, "esta sessão não é de um escritório deste sindicato")
        quem = _pessoa_do_escritorio(sessao)
        if quem is None:
            raise recusa
        cpf, email = quem
        try:
            ent = _entidade(apelido)
        except HTTPException:
            raise recusa from None
        for e in escritorios.cadastrados(ent.pasta(cfg.raiz)):
            if e.pessoas.get(cpf, "").strip().casefold() == email:
                return ent, e
        raise recusa

    def _arquivos_entregues(ent: entidades.Entidade, cpf: str) -> list[str]:
        return cofres.padrao(cfg.raiz).nomes(ent, conta.so_digitos(cpf))

    def _caso_para_a_tela(caso: escritorios.Caso, rotulos: dict) -> dict:
        return {
            "acao": caso.acao,
            "rotulo": rotulos.get(caso.acao, caso.acao),
            "situacao": caso.situacao,
            "faltam": list(caso.faltam),
            "encaminhado_em": caso.encaminhado_em,
            "atualizado_em": caso.atualizado_em,
        }

    def _rotulos_das_acoes(ent: entidades.Entidade) -> dict[str, str]:
        catalogo = conferidas.base_do_sindicato(
            ent, cfg.raiz, cfg.ambiente_do_catalogo)
        # E AS INSCRIÇÕES: quem se inscreve para um TEMA vira caso do
        # escritório por aquele tema, que não é ação coletiva do catálogo.
        return {**{c.referencia: c.rotulo
                   for c in chamadas.todas(ent.pasta(cfg.raiz))},
                **{a.id: a.rotulo for a in catalogo.acoes}}

    # --------------------------------------- a inscrição com data limite
    #
    # O SINDICATO ABRE, O FILIADO ESCOLHE (`servidor/chamadas.py`). O convite
    # só aparece para quem a tese ou ação ALCANÇA — quem o motor não põe
    # fora dela —, e diz "você se enquadra" SÓ quando o veredicto da pessoa
    # é PODE. Na dúvida diz "pode ser o seu caso": a dúvida não vira
    # promessa só porque há um prazo correndo.

    def _opcoes_de_inscricao(ent: entidades.Entidade) -> dict[str, dict]:
        """referência -> {trilha, rotulo}: para o quê se pode abrir. Do
        catálogo que ESTE sindicato contratou, nunca do que a tela mandar."""
        catalogo = conferidas.base_do_sindicato(
            ent, cfg.raiz, cfg.ambiente_do_catalogo)
        return {t.id: {"referencia": t.id, "rotulo": t.rotulo,
                       "trilha": "executar" if t.tipo == "acao" else "ajuizar"}
                for t in teses.do_catalogo(catalogo)}

    def _oportunidades_de(ent: entidades.Entidade, cpf: str) -> list:
        """O que o motor diz DESTA pessoa, pela base — cadastrada ou não.
        É a mesma avaliação do painel, para uma pessoa só."""
        raiz_, url, ambiente = _onde_esta_a_base()
        registros = (banco.base(url, ent.apelido, cpfs=[cpf]) if url
                     else [r for r in deposito.ler_diario(ent.pasta(raiz_))
                           if isinstance(r.get("linha"), dict)
                           and conta.so_digitos(r["linha"].get("cpf") or "")
                           == cpf])
        lidos = ({cpf: _fatos_lidos_do_cpf(ent, cpf)} if url else None)
        pessoas = retrato_da_base.avaliar(raiz_, ambiente, ent, registros,
                                          lidos)
        return list(pessoas[0].oportunidades) if pessoas else []

    def _convites_do_filiado(ent: entidades.Entidade, sessao,
                             tem_cadastro: bool = True) -> list[dict]:
        pasta = ent.pasta(cfg.raiz)
        todas_ = chamadas.todas(pasta)
        if not todas_:
            return []
        cpf = _cpf_da_sessao(ent, sessao)
        if not cpf:
            return []
        dele = chamadas.de_cpf(pasta, cpf)
        hoje = chamadas._hoje()
        # Só avalia a pessoa se há convite que possa interessar.
        vivas = [c for c in todas_ if c.aberta_em(hoje) or c.id in dele]
        if not vivas:
            return []
        por_ref = {(o.trilha, o.referencia): o
                   for o in _oportunidades_de(ent, cpf)}
        nomes = {e.id: e.nome for e in escritorios.cadastrados(pasta)}
        convites = []
        for c in vivas:
            o = por_ref.get((c.trilha, c.referencia))
            inscrito = c.id in dele
            # QUEM O MOTOR PÕE FORA não é convidado. (Quem já se inscreveu
            # continua vendo, para poder sair.)
            if not inscrito and (o is None or o.veredicto == motor.NAO_PODE):
                continue
            convites.append({
                "id": c.id, "rotulo": c.rotulo, "trilha": c.trilha,
                "escritorio": nomes.get(c.escritorio, "um escritório parceiro"),
                "ate": c.ate, "aberta": c.aberta_em(hoje),
                "inscrito": inscrito,
                "enquadra": bool(o is not None and o.veredicto == motor.PODE),
                # QUEM AINDA NÃO ENVIOU O CADASTRO precisa saber que a
                # inscrição não basta: faltam os documentos, até o prazo.
                "sem_cadastro": not tem_cadastro,
                # O QUE DEPENDE DELA para a resposta sair — é o que mandar
                # até o prazo.
                "falta": ([f.o_que for f in o.falta
                           if f.quem == pendencia.VOCE] if o else []),
            })
        return convites

    @app.post("/api/inscricao")
    def inscrever_se(pedido: Request,
                     corpo: dict = Body(default_factory=dict)) -> dict:
        """O filiado entra numa inscrição aberta — ou sai dela.

        NÃO ACEITA CPF: inscreve quem abriu a sessão. E é AQUI que a pessoa
        autoriza o escritório a ver os documentos dela: quem se inscreve
        vira caso daquele escritório, por aquela tese.
        """
        sessao = _sessao_de(pedido)
        ent = _entidade(sessao.entidade)
        pasta = ent.pasta(cfg.raiz)
        cpf = _cpf_da_sessao(ent, sessao)
        ident = str(corpo.get("chamada") or "")
        c = chamadas.por_id(pasta, ident) if cpf else None
        if c is None:
            raise _problema(422, "esta inscrição não existe")
        _auditar(ent, "inscricao", quem_hash=sessao.cpf_hash,
                 alvo_hash=sessao.cpf_hash)
        base_de = lambda: ingestao.cpfs_da_base(  # noqa: E731
            cfg.banco_url if cfg.tem_banco else "", ent.apelido, pasta)
        try:
            if corpo.get("sair") is True:
                if chamadas.sair(pasta, ident, cpf):
                    escritorios.desfazer(pasta, cpf, c.referencia,
                                         quem=sessao.cpf_hash)
                return {"inscrito": False}
            o = next((x for x in _oportunidades_de(ent, cpf)
                      if (x.trilha, x.referencia) == (c.trilha, c.referencia)),
                     None)
            if o is None or o.veredicto == motor.NAO_PODE:
                raise _problema(422, "esta inscrição não é para o seu caso")
            chamadas.inscrever(pasta, ident, cpf, base_de=base_de)
            escritorios.encaminhar(pasta, {cpf}, acao=c.referencia,
                                   escritorio=c.escritorio, base_de=base_de,
                                   quem=sessao.cpf_hash)
        except (chamadas.Recusada, escritorios.Recusado) as e:
            raise _problema(422, str(e)) from None
        return {"inscrito": True}

    @app.post("/api/avisos-de-inscricao")
    def preferir_avisos(pedido: Request,
                        corpo: dict = Body(default_factory=dict)) -> dict:
        """O filiado diz se quer receber por e-mail os convites e lembretes
        de inscrição. NÃO ACEITA CPF: vale para quem abriu a sessão."""
        sessao = _sessao_de(pedido)
        ent = _entidade(sessao.entidade)
        pasta = ent.pasta(cfg.raiz)
        receber = corpo.get("receber")
        cpf = _cpf_da_sessao(ent, sessao)
        if not isinstance(receber, bool) or not cpf:
            raise _problema(422, "diga se quer ou não receber os avisos")
        _auditar(ent, "avisos_de_inscricao", quem_hash=sessao.cpf_hash,
                 alvo_hash=sessao.cpf_hash)
        try:
            chamadas.preferir(pasta, cpf, receber=receber, base_de=lambda: (
                ingestao.cpfs_da_base(cfg.banco_url if cfg.tem_banco else "",
                                      ent.apelido, pasta)))
        except chamadas.Recusada as e:
            raise _problema(422, str(e)) from None
        return {"receber": receber}

    @app.get("/api/entidade/{apelido}/chamadas")
    def ver_inscricoes(apelido: str, pedido: Request) -> dict:
        """Para o SINDICATO: as inscrições abertas e encerradas, quantos se
        inscreveram e quantos cada uma alcança. Só contagens."""
        ent = _gestor_de(apelido, pedido)
        _auditar(ent, "ver_inscricoes", quem_hash=_sessao_de(pedido).cpf_hash)
        pasta = ent.pasta(cfg.raiz)
        todas_ = chamadas.todas(pasta)
        alcance = _retrato_da_base(ent)["alcance"]
        hoje = chamadas._hoje()
        cadastro_deles = escritorios.cadastrados(pasta)
        nomes = {e.id: e.nome for e in cadastro_deles}
        return {
            "chamadas": [{
                "id": c.id, "referencia": c.referencia, "rotulo": c.rotulo,
                "trilha": c.trilha, "ate": c.ate,
                "escritorio": {"id": c.escritorio,
                               "nome": nomes.get(c.escritorio, "(retirado)")},
                "aberta": c.aberta_em(hoje), "encerrada": c.encerrada,
                "situacao": c.situacao,
                "inscritos": len(chamadas.inscritos(pasta, c.id)),
                "podem": alcance.get(c.referencia, 0),
                # QUANTOS CONVITES SAÍRAM POR E-MAIL, e quantos alcançados
                # o sindicato não tem como avisar (nulo até a primeira
                # rodada contar). Contagens.
                **chamadas.envio(pasta, c.id),
            } for c in reversed(todas_)],
            # CADA OPÇÃO DIZ QUANTOS ALCANÇA: abrir manda e-mail a essa
            # gente toda, e o gestor vê o número antes de clicar.
            "opcoes": [{**o, "podem": alcance.get(o["referencia"], 0)}
                       for o in _opcoes_de_inscricao(ent).values()],
            "escritorios": [{"id": e.id, "nome": e.nome}
                            for e in cadastro_deles],
        }

    @app.post("/api/entidade/{apelido}/chamadas")
    def manter_inscricoes(apelido: str, pedido: Request,
                          corpo: dict = Body(default_factory=dict)) -> dict:
        ent = _gestor_de(apelido, pedido)
        quem = _sessao_de(pedido).cpf_hash
        pasta = ent.pasta(cfg.raiz)
        ato = str(corpo.get("ato") or "")
        ident = str(corpo.get("id") or "")
        _auditar(ent, f"inscricoes_{ato}"[:40], quem_hash=quem)
        try:
            if ato == "abrir":
                # TRILHA E RÓTULO SAEM DO CATÁLOGO, pela referência — a tela
                # não escolhe o texto que o filiado vai ler.
                opcao = _opcoes_de_inscricao(ent).get(
                    str(corpo.get("referencia") or ""))
                if opcao is None:
                    raise _problema(422, "isto não está entre as teses e "
                                         "ações deste sindicato")
                c = chamadas.abrir(
                    pasta, referencia=opcao["referencia"],
                    trilha=opcao["trilha"], rotulo=opcao["rotulo"],
                    escritorio=str(corpo.get("escritorio") or ""),
                    ate=str(corpo.get("ate") or ""), quem=quem)
                log.info("inscrição aberta ent=%s ref=%s ate=%s",
                         ent.apelido, c.referencia, c.ate)
                _convocar(ent)
            elif ato == "prorrogar":
                c = chamadas.prorrogar(pasta, ident,
                                       str(corpo.get("ate") or ""))
            elif ato == "encerrar":
                c = chamadas.encerrar(pasta, ident)
            elif ato == "liberar":
                # É AQUI que a proposta do escritório passa a aparecer para
                # os filiados: quem fala com eles é o sindicato.
                c = chamadas.liberar(pasta, ident, quem=quem)
                log.info("proposta de inscrição liberada ent=%s ref=%s",
                         ent.apelido, c.referencia)
                _avisar_o_escritorio_da_proposta(ent, c, liberada=True)
                _convocar(ent)
            elif ato == "nao_liberar":
                c = chamadas.nao_liberar(pasta, ident)
                _avisar_o_escritorio_da_proposta(ent, c, liberada=False)
            else:
                raise _problema(422, "pedido que não existe")
        except chamadas.Recusada as e:
            raise _problema(422, str(e)) from None
        return {"id": c.id, "ate": c.ate, "encerrada": c.encerrada,
                "situacao": c.situacao}

    def _convocar(ent: entidades.Entidade) -> None:
        """O CONVITE NÃO ESPERA A RODADA DO DIA: aberta a inscrição, os
        avisos começam a sair em fundo (`agenda.convocar`). Só onde o
        agendador está ligado — é ele que continua o que este começar."""
        if not cfg.agendar:
            return
        try:
            agenda.convocar(cfg, ent.apelido)
        except Exception:  # noqa: BLE001
            # A inscrição já está aberta; a rodada do dia manda os avisos.
            log.exception("não deu para começar os avisos da inscrição "
                          "ent=%s", ent.apelido)

    def _avisar_o_escritorio_da_proposta(ent: entidades.Entidade, c, *,
                                         liberada: bool) -> None:
        """Sem nome de filiado: diz o que o sindicato decidiu."""
        dele = escritorios.por_id(ent.pasta(cfg.raiz), c.escritorio)
        for destino in sorted(set((dele.pessoas if dele else {}).values())):
            _despachar(lambda d=destino: correio.enviar_mensagem(
                d, f"{ent.nome}: inscrição "
                   + ("liberada" if liberada else "não liberada"),
                f"O {ent.nome} "
                + (f"liberou a inscrição que o seu escritório propôs para "
                   f"{c.rotulo}, aberta até {c.ate[8:]}/{c.ate[5:7]}/{c.ate[:4]}. "
                   f"Os filiados alcançados já veem o convite, e quem se "
                   f"inscrever aparece entre os seus casos."
                   if liberada else
                   f"não liberou a inscrição que o seu escritório propôs "
                   f"para {c.rotulo}. Fale com o sindicato.")))

    @app.get("/api/entidade/{apelido}/escritorio/chamadas")
    def ver_propostas_do_escritorio(apelido: str, pedido: Request) -> dict:
        """Para o ESCRITÓRIO: as inscrições que ELE propôs neste sindicato,
        em que pé está cada uma e quantos se inscreveram — e para o quê ele
        pode propor. Não vê as dos outros escritórios."""
        ent, dele = _do_escritorio(apelido, pedido)
        _auditar(ent, "ver_propostas_do_escritorio",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        pasta = ent.pasta(cfg.raiz)
        hoje = chamadas._hoje()
        return {
            "chamadas": [{
                "id": c.id, "referencia": c.referencia, "rotulo": c.rotulo,
                "ate": c.ate, "situacao": c.situacao,
                "aberta": c.aberta_em(hoje), "encerrada": c.encerrada,
                "inscritos": len(chamadas.inscritos(pasta, c.id)),
            } for c in reversed(chamadas.do_escritorio(pasta, dele.id))],
            "opcoes": list(_opcoes_de_inscricao(ent).values()),
        }

    @app.post("/api/entidade/{apelido}/escritorio/chamadas")
    def propor_inscricao(apelido: str, pedido: Request,
                         corpo: dict = Body(default_factory=dict)) -> dict:
        """O ESCRITÓRIO PROPÕE; QUEM LIBERA É O SINDICATO. A proposta não
        aparece para filiado nenhum até o gestor liberar. O escritório é o
        DA SESSÃO — ele não propõe em nome de outro —, e a tese sai do
        catálogo deste sindicato."""
        ent, dele = _do_escritorio(apelido, pedido)
        quem = _sessao_de(pedido).cpf_hash
        pasta = ent.pasta(cfg.raiz)
        ato = str(corpo.get("ato") or "")
        _auditar(ent, f"proposta_{ato}"[:40], quem_hash=quem)
        try:
            if ato == "propor":
                opcao = _opcoes_de_inscricao(ent).get(
                    str(corpo.get("referencia") or ""))
                if opcao is None:
                    raise _problema(422, "isto não está entre as teses e "
                                         "ações deste sindicato")
                c = chamadas.propor(
                    pasta, referencia=opcao["referencia"],
                    trilha=opcao["trilha"], rotulo=opcao["rotulo"],
                    escritorio=dele.id, ate=str(corpo.get("ate") or ""),
                    quem=quem)
                # O GESTOR É AVISADO: a proposta só anda se ele souber.
                destinos = sorted(set(
                    rol.carregar_gestores(pasta).por_cpf.values()))
                onde = (f"{cfg.portal}?entidade={ent.apelido}&tela=parceiros"
                        if cfg.portal else "o portal, em Escritórios parceiros")
                # UM AVISO POR DIA, por escritório e tese: a segunda proposta
                # do mesmo dia aparece na tela do gestor sem novo e-mail.
                if chamadas.propostas_no_dia(pasta, dele.id, c.referencia,
                                             chamadas._hoje()) > 1:
                    destinos = []
                for destino in destinos:
                    _despachar(lambda d=destino: correio.enviar_mensagem(
                        d, f"{ent.nome}: proposta de inscrição a liberar",
                        f"O escritório {dele.nome} propôs abrir inscrição "
                        f"para {c.rotulo}, até "
                        f"{c.ate[8:]}/{c.ate[5:7]}/{c.ate[:4]}.\n\n"
                        f"Nenhum filiado vê o convite enquanto o sindicato "
                        f"não liberar. Para liberar ou não, abra {onde}."))
            elif ato == "desistir":
                c = next((x for x in chamadas.do_escritorio(pasta, dele.id)
                          if x.id == str(corpo.get("id") or "")), None)
                if c is None:
                    raise _problema(404, "esta proposta não é deste "
                                         "escritório")
                c = chamadas.nao_liberar(pasta, c.id)
            else:
                raise _problema(422, "pedido que não existe")
        except chamadas.Recusada as e:
            raise _problema(422, str(e)) from None
        return {"id": c.id, "ate": c.ate, "situacao": c.situacao}

    # ------------------------------------------- o modelo de procuração
    #
    # O ESCRITÓRIO ENVIA, O SINDICATO LIBERA, O FILIADO BAIXA
    # (`servidor/procuracoes.py`). O arquivo é do escritório; o produto não
    # redige nada. É A TERCEIRA PORTA por onde um PDF sai do servidor, e a
    # única em que o arquivo é de um terceiro e vai para o aparelho do
    # filiado — por isso é conferido na entrada e sai como anexo.

    _MOTIVO_DO_ATIVO = {
        "script": "o arquivo tem script ou ação automática dentro",
        "abrir": "o arquivo executa uma ação ao ser aberto",
        "embutido": "o arquivo tem outro arquivo embutido",
        "link": "o arquivo tem link para um site ou para outro arquivo",
        "ilegivel": "não deu para conferir o que o arquivo tem dentro",
    }

    def _pdf_do_modelo(corpo: bytes, *, anexo: bool) -> Response:
        return Response(
            content=corpo, media_type="application/pdf",
            headers={
                "Content-Disposition":
                    ('attachment' if anexo else 'inline')
                    + '; filename="procuracao-modelo.pdf"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                # Arquivo de terceiro: se um navegador o abrir na página,
                # que seja sem script e sem origem.
                "Content-Security-Policy": "sandbox; default-src 'none'",
            })

    def _modelo_em_json(m) -> dict | None:
        return {"sha": m.sha, "quando": m.quando} if m else None

    def _acoes_do_escritorio(ent: entidades.Entidade, dele) -> list[dict]:
        rotulos = _rotulos_das_acoes(ent)
        return ([{"acao": "", "rotulo": "Todas as ações deste escritório"}]
                + [{"acao": a, "rotulo": rotulos.get(a, a)}
                   for a in dele.acoes])

    @app.get("/api/entidade/{apelido}/escritorio/procuracao")
    def ver_modelos_do_escritorio(apelido: str, pedido: Request) -> dict:
        """Para o ESCRITÓRIO: os modelos DELE neste sindicato — o que espera
        o sindicato e o que os filiados já baixam. Não vê os dos outros."""
        ent, dele = _do_escritorio(apelido, pedido)
        _auditar(ent, "ver_modelos_do_escritorio",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        por_acao = {l.acao: l for l in procuracoes.linhas(
            ent.pasta(cfg.raiz), dele.id)}
        return {"modelos": [{
            **a,
            "proposta": _modelo_em_json(
                por_acao[a["acao"]].proposta if a["acao"] in por_acao else None),
            "vigente": _modelo_em_json(
                por_acao[a["acao"]].vigente if a["acao"] in por_acao else None),
        } for a in _acoes_do_escritorio(ent, dele)]}

    @app.post("/api/entidade/{apelido}/escritorio/procuracao")
    async def enviar_modelo_de_procuracao(
            apelido: str, pedido: Request, acao: str = Form(""),
            arquivo: UploadFile = File(...)) -> dict:
        # A sessão ANTES de ler o corpo: quem não é do escritório não faz o
        # servidor carregar arquivo.
        ent, _ = _do_escritorio(apelido, pedido)
        _auditar(ent, "enviar_modelo_de_procuracao",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        corpo = await _ler_limitado(arquivo, procuracoes.TETO_EM_BYTES)
        return await run_in_threadpool(
            _guardar_modelo, apelido, pedido, acao, corpo)

    def _guardar_modelo(apelido: str, pedido: Request, acao: str,
                        corpo: bytes) -> dict:
        ent, dele = _do_escritorio(apelido, pedido)
        quem = _sessao_de(pedido).cpf_hash
        pasta = ent.pasta(cfg.raiz)
        if not corpo or not validacao.parece_pdf(corpo):
            raise _problema(422, "envie o modelo em PDF")
        # A COTA DO DIA ANTES DE ABRIR O ARQUIVO: abrir custa um processo e
        # até vinte segundos, e são dois ao mesmo tempo para o servidor
        # inteiro — os mesmos que leem o documento do filiado.
        if procuracoes.enviados_no_dia(pasta, dele.id, procuracoes._hoje()) \
                >= procuracoes.ENVIOS_POR_DIA:
            raise _problema(422, "este escritório já enviou modelos demais "
                                 "hoje; tente amanhã")
        aberto = pdf_isolado.abrir(corpo)
        if not aberto.abre or aberto.sem_pypdf:
            # SEM CONSEGUIR ABRIR NÃO HÁ COMO CONFERIR — e este arquivo vai
            # para o filiado. Aqui a dúvida recusa.
            raise _problema(422, "não conseguimos abrir o arquivo. Ele pode "
                                 "estar corrompido ou protegido por senha.")
        if aberto.paginas > procuracoes.PAGINAS_NO_MAXIMO:
            raise _problema(
                422, f"um modelo de procuração tem até "
                     f"{procuracoes.PAGINAS_NO_MAXIMO} páginas; este tem "
                     f"{aberto.paginas}")
        if aberto.ativo:
            raise _problema(
                422, "este PDF não pode ser usado como modelo: "
                     + _MOTIVO_DO_ATIVO.get(aberto.ativo,
                                            _MOTIVO_DO_ATIVO["ilegivel"])
                     + ". Exporte de novo, só com o texto da procuração.")
        try:
            m = procuracoes.enviar(pasta, escritorio=dele.id,
                                   acao=str(acao or ""), corpo=corpo)
        except procuracoes.Recusada as e:
            raise _problema(422, str(e)) from None
        # O GESTOR É AVISADO, uma vez por dia por escritório: o modelo só
        # chega ao filiado se ele souber que há o que liberar.
        if procuracoes.enviados_no_dia(pasta, dele.id,
                                       procuracoes._hoje()) == 1:
            onde = (f"{cfg.portal}?entidade={ent.apelido}&tela=parceiros"
                    if cfg.portal else "o portal, em Escritórios parceiros")
            for destino in sorted(set(
                    rol.carregar_gestores(pasta).por_cpf.values())):
                _despachar(lambda d=destino: correio.enviar_mensagem(
                    d, f"{ent.nome}: modelo de procuração a liberar",
                    f"O escritório {dele.nome} enviou um modelo de "
                    f"procuração para os filiados encaminhados a ele.\n\n"
                    f"Nenhum filiado vê o modelo enquanto o sindicato não "
                    f"liberar. Para abrir e liberar ou não, abra {onde}."))
        return {"acao": m.acao, "sha": m.sha, "situacao": m.situacao}

    @app.post("/api/entidade/{apelido}/escritorio/procuracao/ver")
    def abrir_modelo_pelo_escritorio(
            apelido: str, pedido: Request,
            corpo: dict = Body(default_factory=dict)) -> Response:
        ent, dele = _do_escritorio(apelido, pedido)
        pasta = ent.pasta(cfg.raiz)
        _auditar(ent, "ver_modelo_pelo_escritorio",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        m = procuracoes.de(pasta, dele.id, str(corpo.get("acao") or ""),
                           str(corpo.get("sha") or ""))
        try:
            if m is None:
                raise procuracoes.Recusada("")
            return _pdf_do_modelo(procuracoes.ler(pasta, m), anexo=False)
        except procuracoes.Recusada:
            raise _problema(404, "este modelo não está entre os deste "
                                 "escritório") from None

    @app.post("/api/entidade/{apelido}/escritorio/procuracao/retirar")
    def retirar_modelo_pelo_escritorio(
            apelido: str, pedido: Request,
            corpo: dict = Body(default_factory=dict)) -> dict:
        ent, dele = _do_escritorio(apelido, pedido)
        _auditar(ent, "retirar_modelo_de_procuracao",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        return {"retirado": procuracoes.retirar(
            ent.pasta(cfg.raiz), dele.id, str(corpo.get("acao") or ""))}

    @app.get("/api/entidade/{apelido}/procuracoes")
    def ver_modelos_de_procuracao(apelido: str, pedido: Request) -> dict:
        """Para o SINDICATO: os modelos de cada escritório — o que espera
        liberação e o que os filiados já baixam."""
        ent = _gestor_de(apelido, pedido)
        _auditar(ent, "ver_modelos_de_procuracao",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        pasta = ent.pasta(cfg.raiz)
        rotulos = _rotulos_das_acoes(ent)
        nomes = {e.id: e.nome for e in escritorios.cadastrados(pasta)}
        return {"modelos": [{
            "escritorio": l.escritorio, "nome": nomes.get(l.escritorio, ""),
            "acao": l.acao,
            "rotulo": (rotulos.get(l.acao, l.acao) if l.acao
                       else "Todas as ações deste escritório"),
            "proposta": _modelo_em_json(l.proposta),
            "vigente": _modelo_em_json(l.vigente),
        } for l in procuracoes.linhas(pasta)]}

    @app.post("/api/entidade/{apelido}/procuracoes/ver")
    def abrir_modelo_pelo_gestor(
            apelido: str, pedido: Request,
            corpo: dict = Body(default_factory=dict)) -> Response:
        ent = _gestor_de(apelido, pedido)
        pasta = ent.pasta(cfg.raiz)
        _auditar(ent, "ver_modelo_de_procuracao",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        m = procuracoes.de(pasta, str(corpo.get("escritorio") or ""),
                           str(corpo.get("acao") or ""),
                           str(corpo.get("sha") or ""))
        try:
            if m is None:
                raise procuracoes.Recusada("")
            return _pdf_do_modelo(procuracoes.ler(pasta, m), anexo=False)
        except procuracoes.Recusada:
            raise _problema(404, "este modelo não está mais aqui. Atualize "
                                 "a tela.") from None

    @app.post("/api/entidade/{apelido}/procuracoes")
    def decidir_modelo_de_procuracao(
            apelido: str, pedido: Request,
            corpo: dict = Body(default_factory=dict)) -> dict:
        """SÓ O GESTOR LIBERA, e libera o arquivo que abriu: o pedido leva a
        impressão digital, e se o escritório trocou o arquivo não vale."""
        ent = _gestor_de(apelido, pedido)
        quem = _sessao_de(pedido).cpf_hash
        pasta = ent.pasta(cfg.raiz)
        ato = str(corpo.get("ato") or "")
        de_quem = str(corpo.get("escritorio") or "")
        acao = str(corpo.get("acao") or "")
        sha = str(corpo.get("sha") or "")
        if ato not in ("liberar", "nao_liberar", "retirar"):
            raise _problema(422, "pedido que não existe")
        _auditar(ent, f"modelo_de_procuracao_{ato}"[:40], quem_hash=quem)
        try:
            if ato == "retirar":
                return {"situacao": "retirada", "retirado":
                        procuracoes.retirar(pasta, de_quem, acao)}
            m = (procuracoes.liberar if ato == "liberar"
                 else procuracoes.nao_liberar)(pasta, de_quem, acao, sha)
        except procuracoes.Recusada as e:
            raise _problema(422, str(e)) from None
        dele = escritorios.por_id(pasta, de_quem)
        for destino in sorted(set((dele.pessoas if dele else {}).values())):
            _despachar(lambda d=destino: correio.enviar_mensagem(
                d, f"{ent.nome}: modelo de procuração "
                   + ("liberado" if ato == "liberar" else "não liberado"),
                f"O {ent.nome} "
                + ("liberou o modelo de procuração que o seu escritório "
                   "enviou. Os filiados encaminhados a vocês já podem "
                   "baixá-lo, assinar e enviar."
                   if ato == "liberar" else
                   "não liberou o modelo de procuração que o seu "
                   "escritório enviou. Fale com o sindicato.")))
        return {"situacao": m.situacao, "sha": m.sha}

    @app.post("/api/minha-procuracao")
    def baixar_minha_procuracao(
            pedido: Request,
            corpo: dict = Body(default_factory=dict)) -> Response:
        """O modelo para o FILIADO assinar: o do escritório a quem ELE foi
        encaminhado naquela ação, e só o que o sindicato liberou.

        SEM CPF NO PEDIDO, como `/api/minhas-acoes`: o filiado é o da
        sessão. 404 igual para "não tem caso", "não há modelo" e "não foi
        liberado" — a diferença diria a quem pergunta quem está com quem.
        """
        sessao = _sessao_de(pedido)
        ent = _entidade(sessao.entidade)
        nao_ha = _problema(404, "não há modelo de procuração para este caso")
        cpf = _cpf_da_sessao(ent, sessao)
        acao = str(corpo.get("acao") or "")
        if not cpf or not acao:
            raise nao_ha
        pasta = ent.pasta(cfg.raiz)
        caso = next((c for c in escritorios.de_cpf(pasta, cpf)
                     if c.acao == acao), None)
        m = caso and procuracoes.vigente(pasta, caso.escritorio, caso.acao)
        if not m:
            raise nao_ha
        _auditar(ent, "baixar_modelo_de_procuracao",
                 quem_hash=sessao.cpf_hash, alvo_hash=sessao.cpf_hash)
        try:
            return _pdf_do_modelo(procuracoes.ler(pasta, m), anexo=True)
        except procuracoes.Recusada:
            log.error("MODELO DE PROCURAÇÃO não confere com o guardado "
                      "ent=%s", ent.apelido)
            raise nao_ha from None

    @app.get("/api/entidade/{apelido}/escritorios")
    def ver_escritorios(apelido: str, pedido: Request) -> dict:
        """A visão do SINDICATO: cada escritório contratado, quantos casos
        tem e em que situação — e, por ação, quantos filiados ainda não
        foram encaminhados. Só contagens."""
        ent = _gestor_de(apelido, pedido)
        _auditar(ent, "ver_escritorios",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        pasta = ent.pasta(cfg.raiz)
        com_caso = {(c.cpf, c.acao) for c in escritorios.todos(pasta)}
        encaminhaveis = _retrato_da_base(ent)["a_encaminhar"]
        acoes = []
        for ident, rotulo in _rotulos_das_acoes(ent).items():
            responsavel = escritorios.responsavel_por(pasta, ident)
            participam = encaminhaveis.get(ident, [])
            acoes.append({
                "acao": ident, "rotulo": rotulo,
                "escritorio": responsavel.id if responsavel else None,
                "participam": len(participam),
                "a_encaminhar": sum(1 for c in participam
                                    if (c, ident) not in com_caso),
            })
        # QUEM ENTRA POR CADA UM, para o gestor conferir e tirar. O CPF vai
        # mascarado; o `id` aponta a pessoa sem carregar o CPF.
        cadastro_deles = {e.id: e for e in escritorios.cadastrados(pasta)}
        lista = []
        for linha in escritorios.resumo(pasta):
            dele = cadastro_deles[linha["id"]]
            lista.append({**linha, "pessoas": [
                {"id": portao.marcar_cpf(c), "cpf": _cpf_mascarado(c),
                 "email": m} for c, m in dele.pessoas.items()]})
        return {"entidade": ent.apelido, "escritorios": lista, "acoes": acoes}

    @app.post("/api/entidade/{apelido}/escritorios")
    def manter_escritorios(apelido: str, pedido: Request,
                           corpo: dict = Body(default_factory=dict)) -> dict:
        """O SINDICATO MANTÉM OS ESCRITÓRIOS PARCEIROS: inclui, põe e tira
        pessoa, diz de que ações cada um cuida, e retira.

        É O GESTOR QUEM DÁ ESTA ENTRADA — a pessoa do escritório vai ver
        documentos de filiados. Por isso: só gestor; o CPF não pode ser de
        filiado nem de gestor (`escritorios._pessoa`); a ação tem de ser do
        catálogo do sindicato; e cada mudança fica registrada com quem fez.
        """
        ent = _gestor_de(apelido, pedido)
        quem = _sessao_de(pedido).cpf_hash
        pasta = ent.pasta(cfg.raiz)
        ato = str(corpo.get("ato") or "")
        ident = str(corpo.get("id") or "")

        def nao_pode() -> set[str]:
            gestores = {validacao.so_digitos(c)
                        for c in rol.carregar_gestores(pasta).por_cpf}
            return gestores | ingestao.cpfs_da_base(
                cfg.banco_url if cfg.tem_banco else "", ent.apelido, pasta)

        def acoes_pedidas() -> list[str]:
            pedidas = corpo.get("acoes") or []
            validas = _rotulos_das_acoes(ent)
            if not isinstance(pedidas, list) or any(
                    str(a) not in validas for a in pedidas):
                raise _problema(422, "ação que não é do catálogo deste "
                                     "sindicato")
            return [str(a) for a in pedidas]

        _auditar(ent, f"escritorios_{ato}"[:40], quem_hash=quem)
        try:
            if ato == "incluir":
                novo = escritorios.incluir(
                    pasta, nome=str(corpo.get("nome") or ""),
                    contato=str(corpo.get("contato") or ""),
                    acoes=acoes_pedidas(), cpf=str(corpo.get("cpf") or ""),
                    email=str(corpo.get("email") or ""), nao_pode=nao_pode())
                _convidar(ent, novo, novo.pessoas.values())
                log.info("escritório incluído ent=%s id=%s", ent.apelido, novo.id)
                return {"id": novo.id, "nome": novo.nome}
            if ato == "por_pessoa":
                email = str(corpo.get("email") or "")
                dele = escritorios.por_pessoa(
                    pasta, ident, cpf=str(corpo.get("cpf") or ""),
                    email=email, nao_pode=nao_pode())
                _convidar(ent, dele, [email.strip().lower()])
                return {"id": dele.id, "pessoas": len(dele.pessoas)}
            if ato == "tirar_pessoa":
                dele = escritorios.por_id(pasta, ident)
                alvo = next((c for c in (dele.pessoas if dele else {})
                             if portao.marcar_cpf(c)
                             == str(corpo.get("pessoa") or "")), None)
                if alvo is None:
                    raise _problema(404, "esta pessoa não entra por este "
                                         "escritório")
                escritorios.tirar_pessoa(pasta, ident, alvo)
                # QUEM SAIU NÃO CONTINUA DENTRO com a sessão que já tinha.
                portao.esquecer(ent.apelido, alvo)
                return {"id": ident}
            if ato == "acoes":
                dele = escritorios.mudar_acoes(pasta, ident, acoes_pedidas())
                return {"id": dele.id, "acoes": list(dele.acoes)}
            if ato == "retirar":
                dele = escritorios.por_id(pasta, ident)
                saiu = escritorios.retirar(pasta, ident, quem=quem)
                for cpf_dele in (dele.pessoas if dele else {}):
                    portao.esquecer(ent.apelido, cpf_dele)
                log.info("escritório retirado ent=%s id=%s devolvidos=%d",
                         ent.apelido, ident, saiu["devolvidos"])
                return saiu
        except escritorios.Recusado as e:
            raise _problema(422, str(e)) from None
        raise _problema(422, "pedido que não existe")

    def _convidar(ent: entidades.Entidade, dele, emails) -> None:
        """Avisa a pessoa do escritório de que já pode entrar. Favor, não
        condição: o cadastro vale mesmo se o e-mail não sair."""
        for destino in emails:
            try:
                correio.enviar_mensagem(
                    destino,
                    f"{ent.nome}: seu escritório foi cadastrado no portal",
                    f"O {ent.nome} cadastrou o escritório {dele.nome} como "
                    f"parceiro, e você como uma das pessoas que entram por "
                    f"ele.\n\nPara entrar, abra {cfg.portal or 'o portal'} "
                    f"e peça o código de acesso com o seu CPF: ele chega "
                    f"neste e-mail.\n\nVocê verá apenas os casos que o "
                    f"sindicato encaminhar ao seu escritório.")
            except Exception as falha:  # noqa: BLE001
                log.error("convite ao escritório não saiu ent=%s: %s",
                          ent.apelido, type(falha).__name__)

    @app.post("/api/entidade/{apelido}/encaminhamentos")
    def encaminhar_ao_escritorio(apelido: str, corpo: dict,
                                 pedido: Request) -> dict:
        """A TRIAGEM: o sindicato encaminha a um escritório os filiados que
        fazem parte de uma ação. Quem já estava com ele fica como estava."""
        ent = _gestor_de(apelido, pedido)
        sessao = _sessao_de(pedido)
        alvo = _acao_do_catalogo(ent, str(corpo.get("acao") or "").strip())
        _auditar(ent, "encaminhar_ao_escritorio", quem_hash=sessao.cpf_hash)
        participam = set(_retrato_da_base(ent, exato=True)
                         ["a_encaminhar"].get(alvo.id, []))
        try:
            plano = escritorios.encaminhar(
                ent.pasta(cfg.raiz), participam, acao=alvo.id,
                escritorio=str(corpo.get("escritorio") or ""),
                base_de=lambda: _base_sem_apagados(ent),
                quem=sessao.cpf_hash)
        except escritorios.Recusado as e:
            raise _problema(422, str(e)) from None
        except ingestao.IngestaoRecusada as e:
            log.error("ENCAMINHAMENTO recusado ent=%s: %s", ent.apelido, e)
            raise _problema(
                503, "não conseguimos conferir quem pediu apagamento. Nada "
                     "foi gravado: tente de novo.") from None
        log.info("encaminhamento ent=%s acao=%s novos=%d", ent.apelido,
                 alvo.id, plano.encaminhados)
        avisados = _avisar_o_escritorio(ent, plano, alvo)
        return {"acao": alvo.id, "rotulo": alvo.rotulo,
                "encaminhados": plano.encaminhados,
                "ja_estavam": plano.ja_estavam,
                "avisados": avisados}

    def _avisar_o_escritorio(ent: entidades.Entidade,
                             plano: escritorios.Plano, acao) -> int:
        """Avisa por e-mail quem é do escritório de que chegaram casos, e
        anota no histórico de cada caso se o aviso saiu. Devolve a quantas
        pessoas o aviso chegou.

        NUNCA DERRUBA O ENCAMINHAMENTO. O aviso é um favor; o caso já está
        gravado e aparece no painel do escritório de qualquer jeito. O que
        o correio fora não pode é passar calado: o histórico guarda.
        """
        if not plano.novos:
            return 0
        pasta = ent.pasta(cfg.raiz)
        dono = escritorios.por_id(
            pasta, escritorios.de_cpf(pasta, plano.novos[0])[0].escritorio
        ) if escritorios.de_cpf(pasta, plano.novos[0]) else None
        if dono is None:
            return 0
        assunto, corpo = escritorios.mensagem_ao_escritorio(
            sindicato=ent.nome, acao=acao.rotulo, novos=len(plano.novos))
        chegou = 0
        for destino in sorted(set(dono.pessoas.values())):
            try:
                correio.enviar_mensagem(destino, assunto, corpo)
                chegou += 1
            except Exception:  # noqa: BLE001
                log.exception("AVISO ao escritório falhou ent=%s", ent.apelido)
        for cpf in plano.novos:
            escritorios.registrar(pasta, "aviso", cpf=cpf, acao=acao.id,
                                  escritorio=dono.id, para="escritorio",
                                  saiu=chegou > 0)
        return chegou

    def _avisar_o_filiado(ent: entidades.Entidade, dono,
                          caso: escritorios.Caso, rotulo: str) -> bool:
        """Avisa o filiado de que falta documento — NO E-MAIL QUE O
        SINDICATO TEM, nunca num digitado por alguém. Sem e-mail no rol, ou
        com o correio fora, não avisa, e o histórico diz."""
        pasta = ent.pasta(cfg.raiz)
        # NO TETO DO DIA, NÃO SAI — e nada é anotado: a situação do caso já
        # está gravada, e a pessoa a vê no portal. (`escritorios.py`)
        if (escritorios.avisos_ao_filiado_hoje(pasta, caso.cpf)
                >= escritorios.AVISOS_AO_FILIADO_POR_DIA):
            return False
        saiu = False
        try:
            destino = rol.carregar(pasta).email_de(caso.cpf)
            if destino:
                correio.enviar_mensagem(destino, *escritorios.mensagem_ao_filiado(
                    sindicato=ent.nome, escritorio=dono.nome, acao=rotulo,
                    faltam=caso.faltam))
                saiu = True
        except Exception:  # noqa: BLE001
            log.exception("AVISO ao filiado falhou ent=%s", ent.apelido)
        escritorios.registrar(pasta, "aviso", cpf=caso.cpf, acao=caso.acao,
                              escritorio=dono.id, para="filiado", saiu=saiu)
        return saiu

    @app.get("/api/entidade/{apelido}/escritorios/casos")
    def ver_casos_dos_escritorios(apelido: str, pedido: Request) -> dict:
        """A CUSTÓDIA, para o SINDICATO: cada caso que ele encaminhou, com
        quem está, em que situação, e o histórico inteiro — quem recebeu,
        o que foi pedido, que documento foi aberto e quando.

        Com o NOME e o CPF mascarado, como a lista "nome por nome".
        """
        ent = _gestor_de(apelido, pedido)
        _auditar(ent, "ver_casos_dos_escritorios",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        pasta = ent.pasta(cfg.raiz)
        todos_os_casos = escritorios.todos(pasta)
        nomes: dict[str, str] = {}
        if todos_os_casos:
            nomes = _retrato_da_base(ent)["nomes"]
        rotulos = _rotulos_das_acoes(ent)
        dos = {e.id: e.nome for e in escritorios.cadastrados(pasta)}
        saida = []
        for caso in sorted(todos_os_casos,
                           key=lambda c: (c.encaminhado_em, c.cpf)):
            saida.append({
                "nome": nomes.get(caso.cpf) or "(sem nome)",
                "cpf": _cpf_mascarado(caso.cpf),
                "escritorio_id": caso.escritorio,
                "escritorio": dos.get(caso.escritorio, ""),
                "faltam_em_palavras": [escritorios.ROTULOS.get(f, f)
                                       for f in caso.faltam],
                "historico": escritorios.historico(pasta, caso.cpf, caso.acao),
                **_caso_para_a_tela(caso, rotulos),
            })
        return {"entidade": ent.apelido, "casos": saida}

    @app.get("/api/entidade/{apelido}/escritorio/casos")
    def casos_do_escritorio(apelido: str, pedido: Request) -> dict:
        """O que o ESCRITÓRIO vê: só quem lhe foi encaminhado, com o que ele
        precisa para trabalhar — o nome, o CPF, o contato e os documentos.

        O CPF VAI INTEIRO, e é a única tela do portal em que isso acontece
        fora da planilha do gestor: quem vai propor a ação em nome da
        pessoa precisa dele. Por isso fica registrado quem abriu.
        """
        ent, dele = _do_escritorio(apelido, pedido)
        _auditar(ent, "ver_casos_do_escritorio",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        pasta = ent.pasta(cfg.raiz)
        casos = escritorios.casos_de(pasta, dele.id)
        linhas: dict[str, dict] = {}
        if casos:
            # SÓ OS CASOS DELE, e não a base inteira do sindicato.
            registros = (banco.base(cfg.banco_url, ent.apelido,
                                    cpfs=[c.cpf for c in casos])
                         if cfg.tem_banco else deposito.ler_diario(pasta))
            linhas = {cpf: envio["linha"] for cpf, envio in
                      panorama.ultimo_envio_por_cpf(registros).items()}
        rotulos = _rotulos_das_acoes(ent)
        saida = []
        for caso in casos:
            linha = linhas.get(caso.cpf, {})
            saida.append({
                "cpf": caso.cpf,
                "nome": str(linha.get("nome_completo") or "(sem nome)"),
                "email": str(linha.get("email") or ""),
                "telefone": str(linha.get("telefone") or ""),
                "documentos": [
                    {"arquivo": nome,
                     # O RÓTULO DO ESCRITÓRIO, não o do filiado: o do
                     # cadastro diz "Sentença, se você tiver", que é
                     # conversa com a pessoa.
                     "rotulo": escritorios.ROTULOS.get(
                         panorama.tipo_do_arquivo(nome) or "", nome)}
                    for nome in _arquivos_entregues(ent, caso.cpf)],
                # SÓ O QUE ACONTECEU ENQUANTO O CASO É DELE.
                "historico": escritorios.historico(
                    pasta, caso.cpf, caso.acao, so_do=dele.id),
                **_caso_para_a_tela(caso, rotulos),
            })
        return {
            "escritorio": {"id": dele.id, "nome": dele.nome},
            "casos": saida,
            "documentos_possiveis": [
                {"tipo": t, "rotulo": escritorios.ROTULOS.get(t, t)}
                for t in escritorios.DOCUMENTOS],
        }

    @app.post("/api/entidade/{apelido}/escritorio/casos")
    def situar_caso_do_escritorio(apelido: str, corpo: dict,
                                  pedido: Request) -> dict:
        """O escritório diz em que pé está o caso: recebido, falta documento
        (e qual), ou documentação completa."""
        ent, dele = _do_escritorio(apelido, pedido)
        sessao = _sessao_de(pedido)
        cpf = conta.so_digitos(str(corpo.get("cpf") or ""))
        faltam = corpo.get("faltam") or []
        if not isinstance(faltam, list):
            raise _problema(422, "a lista do que falta não veio como lista")
        _auditar(ent, "situar_caso_do_escritorio", quem_hash=sessao.cpf_hash,
                 alvo_hash=portao.marcar_cpf(cpf) if cpf else "")
        try:
            caso = escritorios.situar(
                ent.pasta(cfg.raiz), cpf, str(corpo.get("acao") or ""),
                escritorio=dele.id,
                situacao=str(corpo.get("situacao") or ""),
                faltam=[str(f) for f in faltam], quem=sessao.cpf_hash)
        except escritorios.Recusado as e:
            # "NÃO É SEU" É 404, e não 403: dizer que o caso existe com
            # outro escritório é contar a um o que é do concorrente.
            nao_e_dele = "não foi encaminhado" in str(e)
            raise _problema(404 if nao_e_dele else 422, str(e)) from None
        rotulos = _rotulos_das_acoes(ent)
        resposta = _caso_para_a_tela(caso, rotulos)
        if caso.situacao == escritorios.PENDENTE:
            resposta["avisado"] = _avisar_o_filiado(
                ent, dele, caso, rotulos.get(caso.acao, caso.acao))
        return resposta

    @app.post("/api/entidade/{apelido}/escritorio/atendimento")
    def atender_o_escritorio(apelido: str, pedido: Request,
                             corpo: dict = Body(default_factory=dict)) -> dict:
        """O Proto do escritório. CHAMA `casos_do_escritorio`, que recusa
        quem não é de um escritório deste sindicato e devolve só os casos
        dele: não há um segundo portão, nem uma segunda fila.

        A pergunta não é guardada nem logada — só o assunto reconhecido.
        """
        casos = casos_do_escritorio(apelido, pedido)["casos"]
        pergunta = str(corpo.get("pergunta") or "")[:500]
        assunto = atendimento_do_escritorio.entender(pergunta)
        log.info("proto do escritório ent=%s assunto=%s", apelido, assunto)
        return {
            "assunto": assunto,
            "resposta": atendimento_do_escritorio.responder(
                assunto, casos, pergunta),
            "sugestoes": list(atendimento_do_escritorio.SUGESTOES),
        }

    def _teses_da_entidade(ent: entidades.Entidade) -> dict:
        """As teses deste sindicato, com o alcance na base dele. A conta é
        de `servidor/vigia.py`, a mesma do e-mail da manhã."""
        # CÓPIA RASA na saída: quem recebe acrescenta chaves, e o guardado
        # é o mesmo para todos.
        return dict(_retrato_da_base(ent)["teses"])

    def _teses_para(ent: entidades.Entidade, dele) -> dict:
        """As teses, com QUEM CONFERIU e se quem está olhando pode conferir
        (`dele` é o escritório da sessão; `None` é o gestor). Calculado por
        pedido, e não guardado no retrato: a resposta depende de QUEM vê."""
        visao = _teses_da_entidade(ent)
        pasta = ent.pasta(cfg.raiz)
        catalogo = conferidas.base_do_sindicato(
            ent, cfg.raiz, cfg.ambiente_do_catalogo)
        feitas = conferidas.vigentes(pasta, catalogo)
        postos = temas_incluidos.incluidos(pasta, cfg.raiz)
        nomes = {e.id: e.nome for e in escritorios.cadastrados(pasta)}
        teses_ = []
        for t in visao.get("teses", []):
            feita = feitas.get(t["id"])
            motivo = (conferidas.pode_conferir(pasta, catalogo, t["id"],
                                               dele.id)
                      if dele is not None else "só o escritório confere")
            teses_.append({
                **t,
                "conferida_por": nomes.get(feita["escritorio"], "")
                if feita else "",
                "conferida_em": feita["quando"] if feita else "",
                # O que veio conferido do catálogo não se confere de novo
                # nem se desfaz por aqui.
                "pode_conferir": not t["conferida"] and not motivo,
                "pode_desfazer": bool(feita) and (
                    dele is None or feita["escritorio"] == dele.id),
                "por_que_nao": "" if t["conferida"] else motivo,
                # TEMA INCLUÍDO PELO PORTAL: por quem, e se quem olha retira.
                "incluida_por": nomes.get(postos[t["id"]]["escritorio"], "")
                if t["id"] in postos else "",
                "pode_retirar": t["id"] in postos and (
                    dele is None or postos[t["id"]]["escritorio"] == dele.id),
            })
        return {**visao, "teses": teses_,
                # AS CARREIRAS deste sindicato, para quem vai incluir um tema
                # do radar dizer a qual delas ele serve.
                "categorias": list(catalogo.categorias)}

    @app.get("/api/entidade/{apelido}/teses")
    def ver_teses(apelido: str, pedido: Request) -> dict:
        """As teses acompanhadas para este sindicato — para a DIRETORIA e
        para o ESCRITÓRIO que ele contratou. O filiado não vê: a contagem
        da base não é dele, e "N poderiam" lido por um leigo vira promessa.
        """
        dele = None
        try:
            ent = _gestor_de(apelido, pedido)
        except HTTPException:
            ent, dele = _do_escritorio(apelido, pedido)
        _auditar(ent, "ver_teses", quem_hash=_sessao_de(pedido).cpf_hash)
        return {"entidade": ent.apelido, "sindicato": ent.nome,
                **_teses_para(ent, dele)}

    def _manter_tema(ent: entidades.Entidade, dele, corpo: dict,
                     quem: str) -> dict:
        """Incluir (só o escritório) ou retirar um tema do radar na lista de
        teses DESTE sindicato (`servidor/temas_incluidos.py`)."""
        ato = str(corpo.get("ato") or "")
        tribunal = str(corpo.get("tribunal") or "")[:60]
        numero = str(corpo.get("numero") or "")[:5]
        pasta = ent.pasta(cfg.raiz)
        try:
            if ato == "retirar":
                return {"id": temas_incluidos.ident(tribunal, numero),
                        "retirado": temas_incluidos.retirar(
                            pasta, tribunal, numero,
                            escritorio=dele.id if dele else None)}
            if ato != "incluir" or dele is None:
                raise _problema(422, "pedido que não existe")
            temas_incluidos.incluir(
                pasta, cfg.raiz,
                entendimentos.do_ambiente(tuple(ent.categorias),
                                          cfg.ambiente_do_catalogo),
                tribunal=tribunal, numero=numero,
                categoria=str(corpo.get("categoria") or ""),
                criterios=corpo.get("criterios"), escritorio=dele.id,
                condicoes=corpo.get("condicoes"))
        except temas_incluidos.Recusado as e:
            raise _problema(422, str(e)) from None
        log.info("tema incluído ent=%s tema=%s-%s escritorio=%s",
                 ent.apelido, tribunal, numero, dele.id)
        # O GESTOR É AVISADO: a lista de teses do sindicato dele cresceu.
        onde = (f"{cfg.portal}?entidade={ent.apelido}&tela=teses"
                if cfg.portal else "o portal")
        for destino in sorted(set(
                rol.carregar_gestores(pasta).por_cpf.values())):
            _despachar(lambda d=destino: correio.enviar_mensagem(
                d, f"{ent.nome}: tema novo acompanhado pelo escritório",
                f"O escritório {dele.nome} passou a acompanhar o {tribunal}, "
                f"Tema {numero}, para os filiados do {ent.nome}.\n\n"
                f"Por enquanto é simulação: o sindicato e o escritório veem "
                f"quem a tese alcançaria, e nenhum filiado vê permissão até "
                f"o advogado conferir. Para ver ou retirar, abra {onde}."))
        return {"id": temas_incluidos.ident(tribunal, numero),
                "incluido": True}

    @app.post("/api/entidade/{apelido}/escritorio/temas")
    def manter_tema_pelo_escritorio(
            apelido: str, pedido: Request,
            corpo: dict = Body(default_factory=dict)) -> dict:
        """O ADVOGADO inclui um tema do tribunal na lista deste sindicato,
        com os critérios que ele escreve — ou retira o que incluiu."""
        ent, dele = _do_escritorio(apelido, pedido)
        quem = _sessao_de(pedido).cpf_hash
        _auditar(ent, f"tema_{str(corpo.get('ato') or '')}"[:40],
                 quem_hash=quem)
        return _manter_tema(ent, dele, corpo, quem)

    @app.post("/api/entidade/{apelido}/temas")
    def retirar_tema_pelo_sindicato(
            apelido: str, pedido: Request,
            corpo: dict = Body(default_factory=dict)) -> dict:
        """O SINDICATO só RETIRA: incluir é ler a tese e escrever os
        critérios, e isso é do advogado."""
        ent = _gestor_de(apelido, pedido)
        if str(corpo.get("ato") or "") != "retirar":
            raise _problema(422, "pedido que não existe")
        quem = _sessao_de(pedido).cpf_hash
        _auditar(ent, "tema_retirar_pelo_sindicato", quem_hash=quem)
        return _manter_tema(ent, None, corpo, quem)

    @app.post("/api/entidade/{apelido}/teses/conferir")
    def conferir_tese(apelido: str, pedido: Request,
                      corpo: dict = Body(default_factory=dict)) -> dict:
        """O ADVOGADO DO ESCRITÓRIO marca a tese como conferida — e é isso
        que faz o filiado alcançado passar a ler "você pode"
        (`servidor/conferidas.py`). Desfazer, ele ou o sindicato.

        O GESTOR NÃO CONFERE: 403. Conferir é ler a tese e responder por
        ela, e quem faz isso é o advogado.
        """
        # A SESSÃO ANTES DE TUDO: sem ela a resposta é 401, e não uma
        # crítica ao pedido de quem nem entrou.
        _sessao_de(pedido)
        ato = str(corpo.get("ato") or "")
        ident = str(corpo.get("id") or "")[:80]
        # O PAPEL ANTES DA CRÍTICA AO PEDIDO: quem não é gestor nem do
        # escritório recebe 403, e não um comentário sobre o que mandou.
        dele = None
        try:
            ent, dele = _do_escritorio(apelido, pedido)
        except HTTPException:
            ent = _gestor_de(apelido, pedido)
        if ato not in ("conferir", "desfazer"):
            raise _problema(422, "pedido que não existe")
        if ato == "conferir" and dele is None:
            raise _problema(403, "quem confere a tese é o advogado do "
                                 "escritório")
        quem = _sessao_de(pedido).cpf_hash
        _auditar(ent, f"tese_{ato}"[:40], quem_hash=quem)
        pasta = ent.pasta(cfg.raiz)
        catalogo = conferidas.base_do_sindicato(
            ent, cfg.raiz, cfg.ambiente_do_catalogo)
        try:
            if ato == "desfazer":
                conferidas.desfazer(pasta, ident,
                                    escritorio=dele.id if dele else None)
                return {"id": ident, "conferida": False}
            feito = conferidas.conferir(pasta, catalogo, ident,
                                        escritorio=dele.id)
        except conferidas.Recusada as e:
            raise _problema(422, str(e)) from None
        if feito.get("ja_estava"):
            return {"id": ident, "conferida": True}
        log.info("tese conferida ent=%s id=%s escritorio=%s",
                 ent.apelido, ident, dele.id)
        # O GESTOR É AVISADO: a partir de agora os filiados alcançados leem
        # outra resposta, e quem fala com eles é o sindicato.
        rotulo = next((t.rotulo for t in teses.do_catalogo(catalogo)
                       if t.id == ident), ident)
        onde = (f"{cfg.portal}?entidade={ent.apelido}&tela=teses"
                if cfg.portal else "o portal")
        for destino in sorted(set(
                rol.carregar_gestores(pasta).por_cpf.values())):
            _despachar(lambda d=destino: correio.enviar_mensagem(
                d, f"{ent.nome}: tese conferida pelo escritório",
                f"O escritório {dele.nome} marcou como conferida: "
                f"{rotulo}.\n\nA partir de agora, os filiados que ela "
                f"alcança passam a ver na tela deles o que podem fazer. "
                f"Se isso não devia ter acontecido, o sindicato pode "
                f"desfazer em {onde}."))
        return {"id": ident, "conferida": True}

    @app.get("/api/entidade/{apelido}/teses/{tese_id}/pessoas")
    def ver_pessoas_da_tese(apelido: str, tese_id: str,
                            pedido: Request) -> dict:
        """Da contagem aos nomes: quem esta tese alcança neste sindicato.

        A DIRETORIA vê todos, com o CPF mascarado, como na lista "nome por
        nome". O ESCRITÓRIO vê pelo nome SÓ QUEM JÁ É CASO DELE; dos outros
        alcançados recebe a contagem. A regra não muda por causa da tese:
        quem decide encaminhar um filiado a um escritório é o sindicato.
        """
        escritorio = None
        try:
            ent = _gestor_de(apelido, pedido)
        except HTTPException:
            ent, escritorio = _do_escritorio(apelido, pedido)
        todas = vigia.pessoas_da_tese(
            ent, cfg.raiz, tese_id[:80],
            banco_url=cfg.banco_url if cfg.tem_banco else "",
            ambiente=cfg.ambiente_do_catalogo)
        if todas is None:
            raise _problema(404, "esta tese não é acompanhada para este "
                                 "sindicato")
        _auditar(ent, "ver_pessoas_da_tese",
                 quem_hash=_sessao_de(pedido).cpf_hash)
        if escritorio is None:
            return {"pessoas": [{"nome": p["nome"] or "(sem nome)",
                                 "cpf": _cpf_mascarado(p["cpf"]),
                                 "como": p["como"]} for p in todas],
                    "nao_encaminhadas": 0}
        dele = {c.cpf for c in escritorios.casos_de(ent.pasta(cfg.raiz),
                                                    escritorio.id)}
        return {"pessoas": [{"nome": p["nome"] or "(sem nome)",
                             "cpf": p["cpf"], "como": p["como"]}
                            for p in todas if p["cpf"] in dele],
                "nao_encaminhadas": sum(1 for p in todas
                                        if p["cpf"] not in dele)}

    def _visao_unica(pedido: Request) -> dict:
        """Os casos do escritório em TODOS os sindicatos que o cadastraram.

        Não há uma segunda regra de acesso aqui: pergunta, sindicato por
        sindicato, à MESMA porta de cada um (`casos_do_escritorio`), e fica
        com os que abriram. O que um sindicato não lhe mostraria sozinho,
        a visão única também não mostra.
        """
        if _pessoa_do_escritorio(_sessao_de(pedido)) is None:
            raise _problema(
                403, "esta sessão não é de um escritório")
        sindicatos, casos, possiveis, novas = [], [], [], []
        radar: dict[tuple[str, str], dict] = {}
        triado: dict[tuple[str, str], str] = {}
        for ent in sorted(cadastro.todas(), key=lambda e: e.apelido):
            try:
                dele = casos_do_escritorio(ent.apelido, pedido)
            except HTTPException:
                continue
            possiveis = dele["documentos_possiveis"]
            conta_por = lambda s: sum(  # noqa: E731
                1 for c in dele["casos"] if c["situacao"] == s)
            sindicatos.append({
                "entidade": ent.apelido, "nome": ent.nome,
                "escritorio": dele["escritorio"]["nome"],
                "escritorio_id": dele["escritorio"]["id"],
                "casos": len(dele["casos"]),
                "aguardando": conta_por(escritorios.ENCAMINHADO),
                "pendentes": conta_por(escritorios.PENDENTE),
            })
            casos += [{**c, "entidade": ent.apelido, "sindicato": ent.nome}
                      for c in dele["casos"]]
            # AS TESES DE CADA SINDICATO, e as novidades de todos juntas: é
            # o "bom dia" do escritório — o que os tribunais decidiram, e
            # quantas pessoas de cada cliente isso alcança.
            do_sindicato = _teses_para(
                ent, escritorios.por_id(ent.pasta(cfg.raiz),
                                        dele["escritorio"]["id"]))
            sindicatos[-1]["teses"] = do_sindicato["teses"]
            sindicatos[-1]["categorias"] = do_sindicato["categorias"]
            sindicatos[-1]["carreiras"] = _retrato_da_base(ent).get(
                "carreiras", [])
            for r in do_sindicato.get("radar", []):
                radar.setdefault((r["tribunal"], r["numero"]), r)
            # O QUE ESTE ESCRITÓRIO JÁ DISSE de cada tema do radar.
            triado.update(triagem.de(ent.pasta(cfg.raiz),
                                     dele["escritorio"]["id"]))
            novas += [{**n, "entidade": ent.apelido, "sindicato": ent.nome}
                      for n in do_sindicato["novidades"]]
        return {"sindicatos": sindicatos, "casos": casos,
                "documentos_possiveis": possiveis,
                "novidades": sorted(novas, key=lambda n: n["data"],
                                    reverse=True),
                # O RADAR é do tribunal, não de um sindicato: o mesmo tema
                # aparece uma vez só, mesmo com vários clientes.
                "radar": sorted(
                    ({**r, "marca": triado.get((r["tribunal"], r["numero"]),
                                               "")}
                     for r in radar.values()),
                    key=lambda r: r["data"], reverse=True)}

    @app.post("/api/escritorio/radar")
    def triar_o_radar(pedido: Request,
                      corpo: dict = Body(default_factory=dict)) -> dict:
        """O escritório diz se um tema do radar interessa (`triagem.py`).

        "Interessa" NÃO INCLUI O TEMA NO CATÁLOGO: avisa quem cuida dele.
        Só se tria o que está no radar deste escritório agora — a rota não
        serve para gravar tribunal e número quaisquer."""
        sessao = _sessao_de(pedido)
        visao = _visao_unica(pedido)
        tribunal = str(corpo.get("tribunal") or "")
        numero = str(corpo.get("numero") or "")
        marca = str(corpo.get("marca") or "")
        tema = next((r for r in visao["radar"]
                     if (r["tribunal"], r["numero"]) == (tribunal, numero)),
                    None)
        if marca not in triagem.MARCAS or tema is None:
            raise _problema(422, "este tema não está no seu radar")
        mudou, nomes, inedito = False, [], False
        for x in visao["sindicatos"]:
            ent = _entidade(x["entidade"])
            _auditar(ent, "triar_radar", quem_hash=sessao.cpf_hash)
            # O AVISO A QUEM OPERA SAI UMA VEZ por escritório e tema: ligar
            # e desligar a marca não vira uma enxurrada de e-mails.
            if not triagem.ja_interessou(ent.pasta(cfg.raiz),
                                         x["escritorio_id"], tribunal, numero):
                inedito = True
            if triagem.marcar(ent.pasta(cfg.raiz), x["escritorio_id"],
                              tribunal, numero, marca, quem=sessao.cpf_hash):
                mudou = True
            nomes.append(f"{x['escritorio']} ({ent.nome})")
        if (mudou and inedito and marca == "interessa"
                and cfg.email_de_quem_opera):
            # QUEM CUIDA DO CATÁLOGO FICA SABENDO. É o ponto da marca: o
            # tema só entra no catálogo por gente, e gente precisa saber.
            _despachar(lambda: correio.enviar_mensagem(
                cfg.email_de_quem_opera,
                f"Radar: {tribunal}, Tema {numero} interessa a um escritório",
                f"{'; '.join(sorted(set(nomes)))} marcou como de interesse "
                f"o {tribunal}, Tema {numero}, que não está no catálogo.\n\n"
                f"Questão: {tema['questao']}\n\n"
                f"Nada foi incluído: incluir um tema é decisão de quem "
                f"cuida do catálogo, conferida por advogado."))
        return {"marca": marca}

    @app.get("/api/escritorio/casos")
    def visao_unica_do_escritorio(pedido: Request) -> dict:
        """A fila do escritório, de todos os sindicatos que o contrataram,
        com UM login. Cada caso diz de qual sindicato é."""
        return _visao_unica(pedido)

    @app.post("/api/escritorio/atendimento")
    def atender_o_escritorio_em_todos(
            pedido: Request,
            corpo: dict = Body(default_factory=dict)) -> dict:
        """O Proto do escritório, sobre a fila inteira dele."""
        visao = _visao_unica(pedido)
        casos = visao["casos"]
        pergunta = str(corpo.get("pergunta") or "")[:500]
        assunto = atendimento_do_escritorio.entender(pergunta)
        log.info("proto do escritório (todos) assunto=%s", assunto)
        return {
            "assunto": assunto,
            "resposta": atendimento_do_escritorio.responder(
                assunto, casos, pergunta, novidades=visao["novidades"]),
            "sugestoes": list(atendimento_do_escritorio.SUGESTOES),
        }

    @app.post("/api/entidade/{apelido}/escritorio/documento")
    def abrir_documento_do_caso(apelido: str, corpo: dict,
                                pedido: Request) -> Response:
        """O PDF de um filiado, para o escritório a quem ele foi encaminhado.

        É A SEGUNDA PORTA por onde documento sai do servidor, e segue a
        primeira (`abrir_documento_da_fila`): só de caso que é DELE hoje, só
        arquivo que está na entrega da pessoa, registrado com quem abriu e
        de quem é, e `no-store`.

        POST, E O CPF NO CORPO: num GET ele iria para a linha de acesso do
        servidor, que é log.
        """
        ent, dele = _do_escritorio(apelido, pedido)
        cpf = conta.so_digitos(str(corpo.get("cpf") or ""))
        pedido_de = str(corpo.get("arquivo") or "")
        nao_ha = _problema(404, "este documento não está entre os casos "
                                "encaminhados a este escritório")
        if not cpf or not escritorios.tem_caso(ent.pasta(cfg.raiz),
                                               dele.id, cpf):
            raise nao_ha
        # COMPARA COM A LISTA, não monta caminho com o que veio do pedido.
        if pedido_de not in _arquivos_entregues(ent, cpf):
            raise nao_ha
        _auditar(ent, "ver_documento_pelo_escritorio",
                 quem_hash=_sessao_de(pedido).cpf_hash,
                 alvo_hash=portao.marcar_cpf(cpf))
        # E NO HISTÓRICO DO CASO, que é onde o sindicato lê quem abriu o quê.
        escritorios.registrar(ent.pasta(cfg.raiz), "documento", cpf=cpf,
                              escritorio=dele.id, arquivo=pedido_de)
        corpo_pdf = cofres.padrao(cfg.raiz).ler(ent, cpf, pedido_de)
        return Response(
            content=corpo_pdf, media_type="application/pdf",
            headers={
                "Content-Disposition": 'inline; filename="documento.pdf"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    # --------------------------------------------- nome por nome

    # ------------------------------------------------ o retrato da base
    #
    # O QUE CUSTA CARO (buscar a base inteira, avaliar todo mundo) é
    # guardado enquanto o CARIMBO da base for o mesmo — ver `retrato.py`.
    # SEM BANCO NÃO HÁ CARIMBO, e nada é guardado: o diário é lido a cada
    # pedido, como sempre foi.

    def _carimbo(ent: entidades.Entidade) -> str:
        """Tudo de que as telas da base dependem, resumido: o banco, os
        arquivos do sindicato que entram na avaliação, a leitura dos
        tribunais, o catálogo e o dia."""
        pasta = ent.pasta(cfg.raiz)
        partes = [banco.carimbo(cfg.banco_url, ent.apelido)]
        # COM AS CONFERÊNCIAS E O CADASTRO DE ESCRITÓRIOS: a tese que o
        # advogado acabou de conferir (ou o escritório que saiu) muda o que
        # cada pessoa pode, e o retrato guardado não pode sobreviver a isso.
        arquivos = [pasta / substituidos.ARQUIVO, pasta / fichas.ARQUIVO,
                    pasta / conferencia.ARQUIVO, pasta / conferidas.ARQUIVO,
                    pasta / temas_incluidos.ARQUIVO,
                    pasta / escritorios.CADASTRO]
        arquivos += sorted((cfg.raiz / "tribunais").glob("*.json"))
        for caminho in arquivos:
            try:
                e = caminho.stat()
                partes.append(f"{caminho.name}:{e.st_size}:{e.st_mtime_ns}")
            except OSError:
                partes.append(f"{caminho.name}:-")
        catalogo = entendimentos.do_ambiente(
            tuple(ent.categorias), cfg.ambiente_do_catalogo)
        partes += [catalogo.assinatura, catalogo.digest,
                   dt.datetime.now(dt.UTC).date().isoformat()]
        return "|".join(partes)

    #: UM CÁLCULO PESADO POR VEZ, no servidor inteiro. Buscar e avaliar 40
    #: mil pessoas ocupa centenas de MB enquanto dura; dois ao mesmo tempo
    #: numa máquina de 1 GB é o processo morto pelo sistema.
    um_pesado = threading.Lock()

    def _onde_esta_a_base() -> tuple:
        return (cfg.raiz, cfg.banco_url if cfg.tem_banco else "",
                cfg.ambiente_do_catalogo)

    def _base_avaliada(ent: entidades.Entidade) -> list:
        """Cada pessoa da base, avaliada — pelo MESMO laço do panorama. Só
        a exportação chama isto direto; as telas leem `_retrato_da_base`."""
        raiz_, url, ambiente = _onde_esta_a_base()
        with um_pesado:
            return retrato_da_base.avaliar(
                raiz_, ambiente, ent,
                *retrato_da_base.base_e_lidos(raiz_, url, ent))

    #: Quanto o painel de um sindicato GRANDE pode estar atrás, em segundos.
    #: Só vale quando o cálculo é lento (`retrato.LENTO_A_PARTIR_DE`), e a
    #: tela diz a hora do número. Decidido em 30/11/2026.
    ATRASO_DO_PAINEL = 300.0

    def _retrato_da_base(ent: entidades.Entidade, *,
                         exato: bool = False) -> dict:
        """TUDO O QUE AS TELAS DO SINDICATO TIRAM DA BASE INTEIRA, de UMA
        busca e UMA avaliação — e guardado enquanto o carimbo for o mesmo.

        A conta é de `retrato_da_base.calcular`. Base grande, ela roda em
        OUTRO PROCESSO: a memória volta inteira quando ele termina, e quem
        só quer enviar um cadastro não disputa a vez com ela.
        """
        onde = _onde_esta_a_base()
        if not cfg.tem_banco:
            # SEM BANCO NÃO HÁ CARIMBO, e nada é guardado.
            return retrato_da_base.calcular(*onde, ent)
        carimbo = _carimbo(ent)

        def calcular() -> dict:
            with um_pesado:
                if retrato_da_base.e_grande(carimbo):
                    return retrato_da_base.calcular_em_outro_processo(
                        *onde, ent)
                return retrato_da_base.calcular(*onde, ent)
        # `exato` é para quem vai DECIDIR com o número (encaminhar gente a
        # um escritório) ou pediu "atualizar agora": esse nunca recebe o
        # guardado de minutos atrás.
        return retratos.de(ent.apelido, "base", carimbo, calcular,
                           atraso=0.0 if exato else ATRASO_DO_PAINEL)

    _cpf_mascarado = retrato_da_base.cpf_mascarado

    @app.get("/api/entidade/{apelido}/pessoas")
    def ver_pessoas(apelido: str, pedido: Request) -> Response:
        """A base, NOME POR NOME: o que cada pessoa pode fazer, o que falta
        e de quem depende.

        A frase do produto é "nós dizemos, nome por nome", e o sindicato
        recebia totais e até oito nomes de exemplo por pendência. Esta é a
        quarta superfície que responde sobre uma pessoa — e sai do mesmo
        laço do panorama, para não poder dizer outra coisa.
        """
        ent = _gestor_de(apelido, pedido)
        _auditar(ent, "pessoas", quem_hash=_sessao_de(pedido).cpf_hash)
        # MONTADA À MÃO, com as linhas que já estão em texto: é uma resposta
        # de dezenas de MB num sindicato grande, e convertê-la de novo a
        # cada pedido custava mais de um segundo.
        return Response(
            content=('{"entidade":' + json.dumps(ent.apelido)
                     + ',"pessoas":' + _retrato_da_base(ent)["pessoas_json"]
                     + "}").encode("utf-8"),
            media_type="application/json",
            headers={"Cache-Control": "no-store"})

    def _contatos(ent: entidades.Entidade) -> dict[str, tuple]:
        """Por CPF: (e-mail e telefone da planilha do sindicato, e-mail e
        telefone que a pessoa informou no portal).

        Lidos dos ARQUIVOS da entidade — a última planilha ingerida e o
        último envio de cada pessoa —, que existem com e sem banco. Só a
        exportação usa isto: é a saída pedida de propósito e registrada.
        A lista na tela continua sem contato e com o CPF mascarado.
        """
        pasta = ent.pasta(cfg.raiz)
        do_sindicato: dict[str, dict] = {}
        try:
            linhas = [l for l in (pasta / "acervo.jsonl")
                      .read_text("utf-8").splitlines() if l.strip()]
            ultima = json.loads(linhas[-1]) if linhas else {}
        except (OSError, ValueError):
            ultima = {}
        for bruto in ultima.get("pessoas") or []:
            campos = bruto.get("campos") or {}
            acumulado = do_sindicato.setdefault(bruto.get("cpf", ""), {})
            for coluna in ("email", "telefone"):
                # Preenchido ganha de vazio: duas linhas da mesma pessoa
                # podem se completar (a mesma regra do retrato).
                if campos.get(coluna) and not acumulado.get(coluna):
                    acumulado[coluna] = str(campos[coluna]).strip()
        do_portal = completude._ultimo_envio_por_cpf(
            deposito.ler_diario(pasta))
        return {
            cpf: (
                do_sindicato.get(cpf, {}).get("email", ""),
                do_sindicato.get(cpf, {}).get("telefone", ""),
                (do_portal.get(cpf, {}).get("email") or "").strip(),
                (do_portal.get(cpf, {}).get("telefone") or "").strip(),
            )
            for cpf in set(do_sindicato) | set(do_portal) if cpf
        }

    @app.get("/api/entidade/{apelido}/pessoas.csv")
    def exportar_pessoas(apelido: str, pedido: Request) -> Response:
        """A mesma lista, como planilha que o sindicato leva embora.

        COM O CPF INTEIRO, porque é por ele que o sindicato casa esta lista
        com os registros dele — uma exportação sem CPF não serve para o que
        se exporta. Por isso é a maior saída de dado do produto, e:

        - o registro de QUEM exportou é SÍNCRONO. `_auditar` engole falha,
          decisão tomada para a consulta de uma tela; aqui, sem registro,
          não sai arquivo — é esse registro que torna um vazamento
          investigável;
        - vem como anexo, sem cache.

        O DIALETO É O DO EXCEL EM PORTUGUÊS: `;` como separador e a marca de
        UTF-8 no começo. Com vírgula tudo cai numa coluna só; sem a marca,
        os acentos saem trocados. (Comportamento conhecido do Excel, não
        medido aqui — não há Excel nesta máquina.)

        CÉLULA QUE COMEÇA COM `=` É FÓRMULA, e o nome vem do filiado: tudo
        passa por `deposito._sem_formula`, a mesma trava do manifesto.
        """
        ent = _gestor_de(apelido, pedido)
        sessao = _sessao_de(pedido)
        if cfg.tem_banco:
            try:
                banco.registrar_leitura(cfg.banco_url, ent.apelido,
                                        quem_hash=sessao.cpf_hash,
                                        o_que="exportar")
            except Exception:  # noqa: BLE001
                log.exception("AUDITORIA DA EXPORTAÇÃO falhou ent=%s",
                              ent.apelido)
                raise _problema(
                    503,
                    "não conseguimos registrar quem pediu esta exportação, "
                    "e sem esse registro não exportamos. Tente de novo.",
                ) from None

        def faltas(a, dono: str) -> str:
            return " | ".join(sorted(
                o_que for quem, o_que in a.pendencias if quem == dono))

        buffer = io.StringIO(newline="")
        escritor = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
        contatos = _contatos(ent)
        escritor.writerow([
            "cpf", "nome",
            # OS CONTATOS, e as DUAS fontes lado a lado. O gestor baixa esta
            # planilha para ligar para as pessoas. Quando a planilha do
            # sindicato e o cadastro do filiado dizem coisas diferentes, as
            # duas saem — escolher uma seria resolver a divergência sozinho.
            "email_na_planilha_do_sindicato",
            "telefone_na_planilha_do_sindicato",
            "email_informado_no_portal",
            "telefone_informado_no_portal",
            "cadastrou_no_portal", "pode",
            # Os três donos com o nome que a casa já usa em
            # `pendencia.ROTULO_CURTO`: a mesma pendência com outro nome na
            # planilha faria o gestor achar que são coisas diferentes.
            "depende_do_filiado", "depende_do_sindicato",
            "depende_do_tribunal", "acoes_de_que_participa",
        ])
        for a in _base_avaliada(ent):
            escritor.writerow([deposito._sem_formula(str(c)) for c in (
                a.cpf,
                a.nome,
                *contatos.get(a.cpf, ("", "", "", "")),
                "sim" if a.cadastrou else "não",
                " | ".join(f"{o.trilha}: {o.referencia}"
                           for o in a.oportunidades
                           if o.veredicto == motor.PODE),
                faltas(a, pendencia.VOCE),
                faltas(a, pendencia.CONFERENCIA),
                faltas(a, pendencia.TRIBUNAL),
                " | ".join(p.acao for p in a.participacoes
                           if p.estado == participacao.PARTICIPA),
            )])
        log.info("exportação ent=%s", ent.apelido)
        return Response(
            content=("\ufeff" + buffer.getvalue()).encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition":
                    f'attachment; filename="base-{ent.apelido}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    # ------------------------------------------- a conferência humana

    #: `<sha256 do arquivo>.<16 do marcador do CPF>`. O sha256 sozinho não
    #: identifica: duas pessoas podem mandar o MESMO arquivo — a sentença de
    #: uma coletiva é igual para todos. E o CPF em claro não vai em URL.
    _ID_DE_DOCUMENTO = re.compile(r"^([0-9a-f]{64})\.([0-9a-f]{16})$")

    def _rotulo_do_tipo(tipo: str) -> str:
        return str((conta.DOCUMENTOS.get(tipo) or {}).get("rotulo") or tipo)

    def _id_do_documento(linha: dict) -> str:
        return f"{linha['sha256']}.{portao.marcar_cpf(linha['cpf'])[:16]}"

    def _para_a_tela(linha: dict) -> dict:
        """NOME, nunca CPF. O gestor precisa saber de quem é o documento, e
        o CPF em claro numa resposta de API é mais um lugar com ele."""
        return {
            "id": _id_do_documento(linha),
            "nome": linha["nome"] or "(sem nome na base)",
            "tipo": linha["tipo"],
            # O RÓTULO DE QUEM LÊ, não o do cadastro: aquele diz "Sentença,
            # se você tiver", que é conversa com o filiado.
            "rotulo": (escritorios.ROTULOS.get(linha["tipo"], "").capitalize()
                       or _rotulo_do_tipo(linha["tipo"])),
            "recebido_em": linha["recebido_em"].isoformat(timespec="seconds"),
        }

    def _documento_da_fila(ent: entidades.Entidade, doc_id: str) -> dict:
        """A linha do documento, ou 404.

        PROCURADO NA FILA DESTA ENTIDADE, e não aberto por caminho: o que o
        gestor pode abrir é exatamente o que espera a leitura dele (ou o que
        ele marcou como ilegível, para poder rever). Documento que a máquina
        leu não passa por aqui — não há motivo para o gestor baixá-lo, e o
        que não tem motivo não tem rota.
        """
        casou = _ID_DE_DOCUMENTO.match(doc_id or "")
        if not casou:
            raise _problema(404, "documento não encontrado")
        for situacao in ("", conferencia.ILEGIVEL):
            for linha in banco.fila_de_leitura(cfg.banco_url, ent.apelido,
                                               situacao):
                if _id_do_documento(linha) == doc_id:
                    return linha
        raise _problema(404, "documento não encontrado")

    def _exigir_banco_para_conferir() -> None:
        if not cfg.tem_banco:
            raise _problema(
                503,
                "este servidor está sem banco de dados, e a fila de leitura "
                "mora nele",
            )

    @app.get("/api/entidade/{apelido}/conferencia")
    def ver_fila_de_leitura(apelido: str, pedido: Request) -> dict:
        """O que espera a leitura de uma PESSOA, para o gestor da entidade.

        Scanner e foto entram no cadastro e a máquina não os lê. Quem lê é o
        sindicato, por aqui — decisão de 10/11/2026.
        """
        ent = _gestor_de(apelido, pedido)
        _exigir_banco_para_conferir()
        _auditar(ent, "conferencia", quem_hash=_sessao_de(pedido).cpf_hash)
        return {
            "pendentes": [
                _para_a_tela(l) for l in
                banco.fila_de_leitura(cfg.banco_url, ent.apelido)
            ],
            # A QUEM PEDIR DE NOVO: o que alguém abriu e não conseguiu ler.
            "ilegiveis": [
                _para_a_tela(l) for l in
                banco.fila_de_leitura(cfg.banco_url, ent.apelido,
                                      conferencia.ILEGIVEL)
            ],
            "dispositivos": list(conferencia.DISPOSITIVOS),
        }

    @app.get("/api/entidade/{apelido}/conferencia/{doc_id}/arquivo")
    def abrir_documento_da_fila(apelido: str, doc_id: str,
                                pedido: Request) -> Response:
        """O PDF, para o gestor LER. É a leitura mais sensível do produto: é
        aqui que o documento de um filiado sai do servidor.

        Por isso: só gestor da própria entidade; só documento que está na
        fila dela; registrado em `leitura` com o marcador de quem abriu e de
        quem é; e `no-store`, para o navegador do gestor não guardar cópia.
        """
        ent = _gestor_de(apelido, pedido)
        _exigir_banco_para_conferir()
        linha = _documento_da_fila(ent, doc_id)
        _auditar(ent, "ver_documento",
                 quem_hash=_sessao_de(pedido).cpf_hash,
                 alvo_hash=portao.marcar_cpf(linha["cpf"]))
        guarda = cofres.padrao(cfg.raiz)
        digitos = conta.so_digitos(linha["cpf"])
        for nome in guarda.nomes(ent, digitos):
            corpo = guarda.ler(ent, digitos, nome)
            if hashlib.sha256(corpo).hexdigest() == linha["sha256"]:
                return Response(
                    content=corpo,
                    media_type="application/pdf",
                    headers={
                        "Content-Disposition": 'inline; filename="documento.pdf"',
                        "Cache-Control": "no-store",
                        "X-Content-Type-Options": "nosniff",
                    },
                )
        raise _problema(
            404,
            "o arquivo deste documento não está mais na entrega — a pessoa "
            "pode ter enviado outro no lugar",
        )

    @app.get("/api/entidade/{apelido}/conferencia/{doc_id}/sugestao")
    def sugerir_a_leitura(apelido: str, doc_id: str,
                          pedido: Request) -> dict:
        """O QUE A MÁQUINA LEU da imagem, para o gestor CONFERIR em vez de
        digitar (`servidor/ocr.py`).

        É SUGESTÃO: nada daqui é gravado. O que vira fato é o que o gestor
        registrar, na rota de baixo, do mesmo jeito de sempre — com o
        documento aberto ao lado. Só quem pode abrir o documento pede a
        sugestão dele, e o pedido fica registrado como uma leitura.
        """
        ent = _gestor_de(apelido, pedido)
        _exigir_banco_para_conferir()
        linha = _documento_da_fila(ent, doc_id)
        _auditar(ent, "sugerir_leitura",
                 quem_hash=_sessao_de(pedido).cpf_hash,
                 alvo_hash=portao.marcar_cpf(linha["cpf"]))
        if not ocr.disponivel():
            return {"disponivel": False, "leu": False, "campos": {},
                    "divergentes": []}
        guarda = cofres.padrao(cfg.raiz)
        digitos = conta.so_digitos(linha["cpf"])
        corpo = next((c for c in (guarda.ler(ent, digitos, n)
                                  for n in guarda.nomes(ent, digitos))
                      if hashlib.sha256(c).hexdigest() == linha["sha256"]),
                     None)
        if corpo is None:
            raise _problema(404, "o arquivo deste documento não está mais "
                                 "na entrega")
        lido = ocr.ler(corpo)
        campos = ocr.sugerir(linha["tipo"], lido.texto)
        return {"disponivel": True, "leu": bool(lido.texto),
                "divergentes": campos.pop("_divergentes", []),
                "campos": campos}

    @app.post("/api/entidade/{apelido}/conferencia/{doc_id}")
    def registrar_leitura_humana(
        apelido: str, doc_id: str, pedido: Request,
        # COM PADRÃO, de propósito: sem ele o FastAPI recusa o pedido sem
        # corpo com 422 ANTES de esta função rodar — e quem não tem sessão
        # recebia um erro de formato em vez de 401. Primeiro quem é, depois
        # o que mandou.
        corpo: dict = Body(default_factory=dict),
    ) -> dict:
        """O gestor registra o que LEU — ou que não deu para ler.

        O QUE ELE REGISTRA VIRA FATO, e fato alimenta o motor. Então só
        entram valores que existem (`conferencia.validar`), e a ordem é a de
        sempre: o arquivo de leituras primeiro, com fsync, e o banco depois.
        Se o banco falhar, a leitura está gravada e a projeção se refaz.
        """
        ent = _gestor_de(apelido, pedido)
        _exigir_banco_para_conferir()
        sessao = _sessao_de(pedido)
        linha = _documento_da_fila(ent, doc_id)
        resultado = str(corpo.get("resultado", ""))
        observacao = str(corpo.get("observacao", "") or "")
        fatos, problemas = conferencia.validar(
            linha["tipo"], resultado, corpo.get("fatos") or {}, observacao)
        if problemas:
            raise _problema(422, "leitura não registrada",
                            problemas=problemas)

        # COM O APAGAMENTO PARADO, E O DOCUMENTO CONFERIDO DE NOVO. O gestor
        # abriu a fila, leu o PDF e digitou — minutos. Medido em 12/11/2026:
        # se a pessoa fosse apagada a pedido nesse intervalo, a leitura era
        # gravada assim mesmo, com o CPF dela e o que a sentença dela diz,
        # em `leituras.jsonl`. O documento apagado SAI da fila; então
        # procurá-lo de novo, dentro da trava, é a conferência — e devolve
        # o mesmo 404 de um documento que nunca existiu.
        with deposito.travada(ent.pasta(cfg.raiz),
                              deposito.TRAVA_DO_APAGAMENTO):
            linha = _documento_da_fila(ent, doc_id)
            registro = conferencia.registrar(
                ent.pasta(cfg.raiz), entidade=ent.apelido, cpf=linha["cpf"],
                documento=linha["sha256"], tipo=linha["tipo"],
                resultado=resultado, fatos=fatos, observacao=observacao,
                quem=sessao.cpf_hash,
            )
            _auditar(ent, "registrar_leitura", quem_hash=sessao.cpf_hash,
                     alvo_hash=portao.marcar_cpf(linha["cpf"]))
            try:
                banco.projetar_leituras(cfg.banco_url, ent.apelido, [registro])
            except Exception:  # noqa: BLE001
                log.exception(
                    "PROJEÇÃO da leitura falhou ent=%s — a leitura está em %s; "
                    "refaça com banco.projetar_leituras",
                    ent.apelido, conferencia.ARQUIVO,
                )
                raise _problema(
                    503,
                    "a leitura foi registrada, mas ainda não aparece no painel. "
                    "Não registre de novo: avise quem opera o servidor.",
                ) from None
        log.info("leitura humana ent=%s tipo=%s resultado=%s",
                 ent.apelido, linha["tipo"], resultado)
        return {"resultado": resultado, "tipo": linha["tipo"],
                "fatos": fatos}

    @app.get("/api/entidade/{apelido}/completude")
    def ver_completude(apelido: str, pedido: Request) -> dict:
        """O retrato da base, para o gestor da PRÓPRIA entidade.

        Duas conferências, nesta ordem, e a ordem importa: primeiro que a
        sessão é da entidade pedida, depois que quem abriu é gestor dela. A
        ordem inversa diria a um gestor de outra entidade se o CPF dele
        consta como gestor aqui.
        """
        ent = _gestor_de(apelido, pedido)
        pasta = ent.pasta(cfg.raiz)
        caminho_acervo = pasta / "acervo.jsonl"
        pessoas: list[acervo.Pessoa] = []
        if caminho_acervo.is_file():
            linhas = [
                l for l in caminho_acervo.read_text("utf-8").splitlines()
                if l.strip()
            ]
            if linhas:
                # A última ingestão vence: o diário guarda o histórico, o
                # retrato é do acervo vigente.
                try:
                    ultima = json.loads(linhas[-1])
                    for bruto in ultima.get("pessoas") or []:
                        pessoas.append(acervo.Pessoa(
                            cpf=bruto.get("cpf", ""),
                            linha_no_arquivo=bruto.get("linha_no_arquivo", 0),
                            campos=bruto.get("campos") or {},
                            achados=tuple(
                                acervo.Achado(**a)
                                for a in bruto.get("achados") or []
                            ),
                        ))
                except (ValueError, TypeError, AttributeError):
                    # ARQUIVO TRUNCADO OU DE OUTRA FORMA. Virava 500 "Internal
                    # Server Error", que não diz nada a quem pode consertar.
                    # Não se inventa um retrato: recusa, e diz o que fazer.
                    log.exception("acervo ilegível ent=%s", ent.apelido)
                    raise _problema(
                        503,
                        "a planilha gravada deste sindicato não pôde ser "
                        "lida. Envie a planilha de novo em Envios e pedidos; "
                        "se continuar, avise quem administra o portal",
                    ) from None

        retrato = completude.retratar(pessoas, deposito.ler_diario(pasta))

        # A lista NOMINAL. A spec pede "a lista nominal de quem precisa ser
        # procurado", e CPF é pouco melhor que contagem: o gestor não liga
        # para um número, liga para a Carla. O nome está no acervo — guardá-lo
        # e entregar só o CPF seria reter a informação útil.
        nome_de = {
            p.cpf or f"linha-{p.linha_no_arquivo}":
                p.campos.get("nome_completo") or ""
            for p in pessoas
        }
        # A CHAVE NÃO É O CPF. Ela só serve para a tela distinguir uma linha
        # da outra, e mandar o CPF inteiro para isso era entregar, numa
        # consulta, o que só a planilha — pedida à parte e registrada — leva.
        inalcancaveis = [
            {"chave": f"p{i}", "nome": nome_de.get(chave, ""),
             "motivo": motivo}
            for i, (chave, motivo) in enumerate(
                list(retrato.inalcancaveis_por_cpf.items())
                [:INALCANCAVEIS_NA_TELA])
        ]
        # O QUE SAI DO RETRATO SÃO AS CONTAGENS. Os três dicionários
        # indexados por CPF serviam ao cálculo, tela nenhuma os lia, e eram
        # a cópia da base dentro de uma resposta de painel.
        visivel = dataclasses.asdict(retrato)
        for nominal in ("inalcancaveis_por_cpf", "falta_nominal",
                        "divergencias"):
            visivel.pop(nominal, None)
        # É LISTA NOMINAL: fica registrado quem abriu, como o panorama.
        _auditar(ent, "completude", quem_hash=_sessao_de(pedido).cpf_hash)

        return {
            "entidade": ent.apelido,
            "nome": ent.nome,
            "manchete": retrato.manchete(),
            "retrato": visivel,
            "inalcancaveis": inalcancaveis,
            "inalcancaveis_total": retrato.inalcancaveis,
            # QUANTOS DA PLANILHA DELE FORAM APAGADOS A PEDIDO.
            #
            # CONTAGEM, e nunca lista nominal: a pessoa pediu para sair, e
            # devolver o nome dela numa tela seria exatamente o oposto. O
            # número existe para o sindicato corrigir a FONTE — enquanto o
            # CPF estiver na planilha dele, toda ingestão vai pulá-lo de
            # novo, e sem este aviso ele reenviaria para sempre sem saber.
            "apagados_a_pedido": _apagados_na_planilha(ent, pessoas),
            "tem_acervo": caminho_acervo.is_file(),
        }

    def _gravar_cadastro(ent: entidades.Entidade, limpa: dict,
                         recebidos: dict[str, bytes], aguardando: list[str]):
        """Grava o cadastro e o espelha no banco. QUEM CHAMA SEGURA A TRAVA
        DO APAGAMENTO — é o mesmo caminho para o envio de quem provou ser a
        pessoa e para o que esperava a verificação dela."""
        recibo = deposito.depositar(ent, cfg.raiz, limpa, recebidos,
                                    aguardando_leitura=tuple(aguardando))

        # ESPELHA NO BANCO, DEPOIS DO DIÁRIO. A ordem é a mesma do depósito e
        # pelo mesmo motivo: o diário é a autoridade. Se o banco falhar, o
        # envio já está gravado e `banco.reconstruir` o recupera — por isso
        # a falha aqui vira log e não 500: a pessoa não perde o cadastro por
        # causa de um banco fora do ar, e nada se perdeu de fato.
        #
        # E OS ACHADOS SÃO EXTRAÍDOS AQUI, UMA VEZ. Antes, a leitura do PDF
        # acontecia a cada carregamento da tela do filiado, e nunca para o
        # painel do sindicato — ler a base inteira a cada pedido é consulta
        # de minutos para responder uma página.
        if cfg.tem_banco:
            try:
                # SÓ O QUE CHEGOU, não o diário inteiro.
                #
                # Esta linha passava `deposito.ler_diario(...)` — TODOS os
                # registros. `reconstruir` é a função de RECUPERAÇÃO: ela
                # existe para refazer a projeção a partir do diário todo, e
                # estava sendo usada como escrita incremental de um envio.
                # Como o diário é append-only e nunca é podado, o pedido do
                # filiado número N custava O(N), e a campanha inteira O(N²).
                #
                # Medido: 279 comandos SQL num diário de 12 registros, 21 por
                # registro já existente. Na escala que a arquitetura nomeia,
                # 4.812 filiados, são ~101 mil comandos numa transação só —
                # contra um banco pela rede, minutos de transação aberta por
                # cadastro. A ironia é que o comentário logo abaixo já dizia
                # que ler a base inteira a cada pedido é consulta de minutos
                # para responder uma página.
                #
                # A recuperação pelo diário inteiro continua existindo, e
                # tem teste próprio — ela só deixou de rodar aqui.
                banco.reconstruir(cfg.banco_url, ent.apelido,
                                  [recibo.registro],
                                  consentimento_novo=True)
                for nome, corpo in recebidos.items():
                    banco.guardar_achados(
                        cfg.banco_url, ent.apelido, limpa["cpf"],
                        hashlib.sha256(corpo).hexdigest(),
                        documentos.ler_pdf(corpo),
                    )
            except Exception:  # noqa: BLE001
                log.exception(
                    "ESPELHO falhou para ent=%s protocolo=%s — o diário está "
                    "gravado; refaça com banco.reconstruir",
                    ent.apelido, recibo.protocolo,
                )
        return recibo

    def _guardar_a_espera(ent: entidades.Entidade, cpf: str, linha: str,
                          recebidos: dict[str, bytes],
                          aguardando: list[str]) -> dict:
        digitos = conta.so_digitos(cpf)
        # O FORMULÁRIO PRIMEIRO: se a gravação dos arquivos cair no meio,
        # sobra um envio sem arquivo (que a liberação recusa), e não
        # arquivos de ninguém.
        try:
            contas.guardar_envio(ent.apelido, cpf, linha, aguardando,
                                 arquivos=recebidos)
        except contas_.Recusa:
            raise _problema(401, "sessão inválida ou expirada") from None
        cofres.padrao(cfg.raiz).guardar_a_espera(ent, digitos, recebidos)
        return {
            "a_espera": True,
            "protocolo": "",
            "recebido_em": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "entidade": ent.apelido,
            "arquivos": {n: hashlib.sha256(c).hexdigest()
                         for n, c in sorted(recebidos.items())},
            "substituiu": "",
            "substituiu_protocolo": "",
            "aguardando_leitura": [],
        }

    def _liberar_o_que_esperava(ent: entidades.Entidade, cpf: str,
                                da_conta) -> None:
        """A conta acabou de ser criada ou verificada: o que esperava em
        nome deste CPF entra, some, ou continua esperando.

        ENTRA só se a conta está VERIFICADA e o envio é do MESMO e-mail —
        quem enviou é quem acabou de provar ser a pessoa. De outro e-mail
        `contas.confirmar` já o apagou, e aqui somem os arquivos. NUNCA
        derruba a criação da conta: se a liberação falhar, o envio continua
        esperando e a falha vai para o log.
        """
        digitos = conta.so_digitos(cpf)
        guarda = cofres.padrao(cfg.raiz)
        try:
            with deposito.travada(ent.pasta(cfg.raiz),
                                  deposito.TRAVA_DO_APAGAMENTO):
                envio = contas.envio_a_espera(ent.apelido, cpf)
                if envio is None:
                    guarda.soltar_a_espera(ent, digitos)
                    return
                if not da_conta.verificada or envio.email != da_conta.email:
                    return
                arquivos = guarda.a_espera(ent, digitos)
                bruta = json.loads(envio.linha)
                if (not arquivos or conta.conferir(bruta)
                        or not _da_base(ent, cpf)):
                    # Não dá para saber o que a pessoa quis enviar: não se
                    # adivinha. Ela envia de novo, agora verificada.
                    contas.soltar_envio(ent.apelido, cpf)
                    guarda.soltar_a_espera(ent, digitos)
                    return
                limpa = conta.normalizar(bruta)
                if conta.so_digitos(limpa["cpf"]) != digitos:
                    contas.soltar_envio(ent.apelido, cpf)
                    guarda.soltar_a_espera(ent, digitos)
                    return
                recibo = _gravar_cadastro(ent, limpa, arquivos,
                                          list(envio.aguardando))
                contas.soltar_envio(ent.apelido, cpf)
                guarda.soltar_a_espera(ent, digitos)
                log.info("cadastro que esperava LIBERADO ent=%s protocolo=%s",
                         ent.apelido, recibo.protocolo)
        except Exception:  # noqa: BLE001
            log.exception("a liberação do envio que esperava falhou ent=%s",
                          ent.apelido)

    @app.post("/api/cadastro")
    async def receber_cadastro(
        pedido: Request,
        token: Annotated[str, Form()],
        linha: Annotated[str, Form()],
        arquivos: Annotated[list[UploadFile], Form()],
    ) -> dict:
        """Recebe o cadastro — e ENTREGA O TRABALHO A OUTRA LINHA.

        Tudo o que demora (abrir PDF, esperar a tranca do sindicato, gravar
        no depósito, falar com o banco) rodava AQUI, na linha que atende
        todos os pedidos. Um lote grande do sindicato segurando a tranca, ou
        um PDF lento, e o servidor inteiro parava — a conferência de saúde
        inclusive (auditoria de 29/11/2026). Esta função só confere a sessão
        e lê os bytes, com teto; o resto vai para a fila de trabalho.
        """
        # A SESSÃO ANTES DE LER: quem não entrou não ocupa memória com
        # arquivo. (É conferida de novo lá dentro, com a tranca tomada.)
        try:
            _abrir_sessao(token, para_enviar=True)
        except acesso.SessaoInvalida as e:
            raise _problema(401, str(e)) from None
        lidos: list[tuple[str, bytes]] = []
        total = 0
        for arquivo in arquivos:
            corpo = await _ler_limitado(arquivo, LIMITE_ARQUIVO_BYTES)
            total += len(corpo)
            if total > cfg.teto_do_pacote:
                raise _problema(413, "o pacote de arquivos passa do limite")
            lidos.append((arquivo.filename or "", corpo))
        return await run_in_threadpool(_receber_cadastro, token, linha, lidos)

    def _receber_cadastro(token: str, linha: str,
                          lidos: list[tuple[str, bytes]]) -> dict:
        try:
            sessao = _abrir_sessao(token, para_enviar=True)
        except acesso.SessaoInvalida as e:
            raise _problema(401, str(e)) from None

        ent = _entidade(sessao.entidade)

        try:
            bruta = json.loads(linha)
        except json.JSONDecodeError:
            raise _problema(400, "o cadastro não veio em JSON válido") from None

        # O CONTRATO É O DO PRODUTO B (`nucleo.cadastro`), não o do A. O que
        # se pede aqui é contribuição, carreira e filiação — não procuração,
        # identidade e endereço, que são documentos para litigar.
        problemas = conta.conferir(bruta)
        if problemas:
            raise _problema(422, "cadastro incompleto", problemas=problemas)

        limpa = conta.normalizar(bruta)

        # O token diz quem é; o formulário diz de quem é o cadastro. Se não
        # baterem, alguém entrou com o próprio código e está cadastrando
        # outra pessoa — com os documentos dela.
        if not portao.confere_com(sessao, limpa["cpf"]):
            log.warning(
                "CPF do cadastro difere do que abriu a sessão ent=%s",
                ent.apelido,
            )
            raise _problema(
                403, "este cadastro é de um CPF diferente do que fez o acesso"
            )

        recebidos: dict[str, bytes] = {}
        #: Os arquivos que ABREM mas não têm texto que a máquina leia.
        aguardando: list[str] = []
        total = 0
        for nome_bruto, corpo in lidos:
            nome = nome_bruto.strip()
            if not _nome_de_documento_valido(nome):
                # O nome vindo do cliente NUNCA vira caminho: ou é um dos
                # nomes do contrato, ou o pedido morre aqui.
                raise _problema(422, f"arquivo fora do contrato: {nome!r}")
            if nome in recebidos:
                raise _problema(422, f"arquivo {nome} veio duas vezes")
            total += len(corpo)
            if total > cfg.teto_do_pacote:
                raise _problema(413, "o pacote de arquivos passa do limite")
            if not corpo:
                raise _problema(422, f"o arquivo {nome} chegou vazio")
            if not validacao.parece_pdf(corpo):
                raise _problema(
                    422,
                    f"o arquivo {nome} não é um PDF; converta antes de enviar",
                )
            abre, tem_texto, _caracteres = validacao.examinar_pdf(corpo)
            if not abre:
                # Este ninguém lê — nem a máquina, nem uma pessoa. Guardá-lo
                # como "aguardando leitura" criaria uma fila que não anda,
                # com a pessoa achando que entregou.
                raise _problema(
                    422,
                    f"não conseguimos abrir o arquivo {nome}. Ele pode estar "
                    f"corrompido ou protegido por senha. Envie o arquivo "
                    f"original, sem senha.",
                )
            if not tem_texto:
                # ACEITA E MARCA. Scanner e foto são o caso comum de quem tem
                # papel físico, e recusar aqui derrubava o cadastro inteiro —
                # inclusive por um anexo opcional. A máquina não lê; uma
                # pessoa lê. Ver `validacao.examinar_pdf`.
                aguardando.append(nome)
            recebidos[nome] = corpo

        # O que falta NÃO depende do que a pessoa declarou sobre processo:
        # ela pode saber o número e não ter o papel em mãos, e bloquear por
        # isso a deixaria sem resposta — justamente ela, que mais precisa.
        faltas = [
            f"falta o documento obrigatório: {tipo}"
            for tipo in conta.documentos_exigidos(limpa)
            if not any(n.startswith(tipo) for n in recebidos)
        ]
        if faltas:
            raise _problema(422, "pacote incompleto", problemas=faltas)

        # COM O APAGAMENTO PARADO, E A SESSÃO CONFERIDA DE NOVO.
        #
        # A sessão foi conferida lá em cima, e desde então os arquivos
        # subiram — segundos, num pacote grande. Medido em 12/11/2026: um
        # apagamento a pedido que caísse nesse intervalo era desfeito aqui,
        # e no pior lugar: o DIÁRIO, que é a autoridade. Sobravam 7
        # vestígios, e `banco.reconstruir` traria a pessoa de volta para
        # sempre.
        #
        # O apagamento REVOGA a sessão. Então conferi-la de novo, dentro da
        # trava que ele segura, basta — e não depende do banco estar no ar,
        # que é o que este caminho nunca pôde exigir (o cadastro tem de
        # entrar com o banco fora). A trava vai até o fim do ESPELHO: solta
        # antes dele, o apagamento caberia entre o diário e o banco.
        with deposito.travada(ent.pasta(cfg.raiz),
                              deposito.TRAVA_DO_APAGAMENTO):
            try:
                _abrir_sessao(token, para_enviar=True)
            except acesso.SessaoInvalida as e:
                raise _problema(401, str(e)) from None

            # A CONTA QUE AINDA NÃO PROVOU SER A PESSOA ENVIA — E O ENVIO
            # ESPERA. Ele não entra na pasta, no diário nem no banco: bastava
            # saber o CPF de alguém da base para criar uma conta e mandar o
            # primeiro cadastro em nome dela, e o sindicato o via como dela
            # (auditoria de 29/11/2026). O que espera só vira cadastro
            # quando a conta de quem enviou for verificada.
            if not _e_verificada(sessao):
                saida = _guardar_a_espera(ent, limpa["cpf"], linha,
                                          recebidos, aguardando)
                portao.gastar_sessao(token)
                log.info("cadastro À ESPERA de verificação ent=%s arquivos=%d",
                         ent.apelido, len(recebidos))
                return saida

            anterior = deposito.ja_cadastrado(ent, cfg.raiz, limpa["cpf"])
            recibo = _gravar_cadastro(ent, limpa, recebidos, aguardando)
            # Um token, um envio.
            portao.gastar_sessao(token)

        log.info(
            "cadastro gravado ent=%s protocolo=%s arquivos=%d substituiu=%s",
            ent.apelido,
            recibo.protocolo,
            len(recebidos),
            bool(anterior),
        )
        saida = recibo.para_json()
        saida["substituiu_protocolo"] = anterior
        return saida

    @app.post("/api/atendimento")
    def atender(pedido: Request,
                corpo: dict = Body(default_factory=dict)) -> dict:
        """As perguntas de sempre do filiado, respondidas na hora.

        NÃO ACEITA CPF, como as outras rotas dele: responde sobre quem abriu
        a sessão. E NÃO APURA NADA — pergunta às MESMAS funções que as telas
        usam, e `nucleo.atendimento` só escreve em frases. Um segundo jeito
        de apurar seria uma segunda resposta para a mesma pessoa.

        A PERGUNTA NÃO É GUARDADA NEM LOGADA. É texto livre: a pessoa pode
        escrever ali o que quiser, de si e dos outros. O log leva só o
        assunto reconhecido.

        NÃO HÁ MODELO DE LINGUAGEM AQUI, e não é falta de tempo: dado de
        filiado não vai para modelo de linguagem.
        """
        sessao = _sessao_de(pedido)
        pergunta = str(corpo.get("pergunta") or "")[:500]
        # "COM QUEM ESTÁ O MEU CASO?" é respondida ANTES do Proto do núcleo,
        # que não sabe de escritório (`atendimento_do_escritorio`).
        if atendimento_do_escritorio.e_sobre_o_encaminhamento(pergunta):
            dele = minhas_acoes(pedido).get("encaminhamentos") or []
            log.info("atendimento ent=%s assunto=encaminhamento",
                     sessao.entidade)
            return {
                "assunto": "encaminhamento",
                "resposta": atendimento_do_escritorio.responder_ao_filiado(dele),
                "sugestoes": [atendimento_do_escritorio.PERGUNTA_DO_FILIADO,
                              *atendimento.SUGESTOES],
            }
        assunto = atendimento.entender(pergunta)
        dados: dict = {}
        if assunto in (atendimento.PROCESSOS, atendimento.NOVIDADES):
            dados["processos"] = meus_processos(pedido)
        if assunto in (atendimento.PROCESSOS, atendimento.DOCUMENTOS,
                       atendimento.FALTA, atendimento.DIREITOS):
            dados["acoes"] = minhas_acoes(pedido)
        if assunto in (atendimento.DOCUMENTOS, atendimento.DADOS):
            dados["cadastro"] = meu_cadastro(pedido)
        log.info("atendimento ent=%s assunto=%s", sessao.entidade, assunto)
        return {
            "assunto": assunto,
            "resposta": atendimento.responder(assunto, **dados),
            "sugestoes": list(atendimento.SUGESTOES),
        }

    @app.post("/api/entidade/{apelido}/atendimento")
    def atender_o_gestor(apelido: str, pedido: Request,
                         corpo: dict = Body(default_factory=dict)) -> dict:
        """O Proto do gestor: as perguntas da diretoria, respondidas com o
        que o painel já diz.

        SÓ GESTOR, e a conferência é a das rotas do painel: esta rota CHAMA
        `ver_completude` e `ver_panorama`, que recusam quem não é gestor
        daquele sindicato. Não há um segundo portão para esquecer de fechar,
        nem uma segunda apuração para dar outro número.

        COMO NO PROTO DO FILIADO: a pergunta não é guardada nem logada (só o
        assunto reconhecido), e não há modelo de linguagem.
        """
        ent = _gestor_de(apelido, pedido)
        assunto = atendimento_do_gestor.entender(
            str(corpo.get("pergunta") or "")[:500])
        dados: dict = {}
        if assunto in (atendimento_do_gestor.BASE,
                       atendimento_do_gestor.CONTATO,
                       atendimento_do_gestor.PORTAL):
            dados["completude"] = ver_completude(apelido, pedido)
        if assunto in (atendimento_do_gestor.LEITURA,
                       atendimento_do_gestor.PRIMEIRO,
                       atendimento_do_gestor.PENDENCIAS,
                       atendimento_do_gestor.PODEM):
            dados["panorama"] = ver_panorama(apelido, pedido)
        log.info("proto do gestor ent=%s assunto=%s", ent.apelido, assunto)
        return {
            "assunto": assunto,
            "resposta": atendimento_do_gestor.responder(assunto, **dados),
            "sugestoes": list(atendimento_do_gestor.SUGESTOES),
        }

    # AS PÁGINAS, POR ÚLTIMO — depois de TODAS as rotas. Montado antes, o
    # portal estático ficaria na frente de `/saude` e de `/api/...`.
    if cfg.portal_estatico:
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=cfg.portal_estatico, html=True),
                  name="portal")

    return app
