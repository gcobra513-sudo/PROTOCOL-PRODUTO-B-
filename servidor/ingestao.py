"""O que o SINDICATO entrega: a planilha da base e os documentos que ele tem.

POR QUE ESTE MÓDULO EXISTE. A ingestão morava dentro de duas ferramentas de
linha de comando, e por isso só entrava no produto pelas mãos de quem tem
acesso ao servidor. Quando a planilha e os documentos passaram a entrar
também pela WEB, o caminho errado seria escrever a rota copiando o miolo das
ferramentas: dois caminhos para a mesma coisa divergem, e o que roda sozinho
é o que ninguém olha — a regra que `agenda.tarefas_padrao` já escreve.

Então o miolo desceu para cá, e a ferramenta e a rota chamam as MESMAS
funções. O que cada uma tem de seu é só a casca: uma imprime, a outra
responde em JSON.

AS TRAVAS QUE VIERAM JUNTO, e que a rota herda sem reescrever:

- quem pediu para sair NÃO volta pela planilha (LGPD art. 18, VI), e sem
  conseguir ler os tombstones NADA é gravado — falha fechada;
- o retrato é recalculado DEPOIS de tirar os apagados, porque ele é
  indexado por CPF;
- o documento do sindicato entra com `origem = 'sindicato'`, que é o que
  impede o reenvio de um filiado de apagá-lo, e com `tem_texto` MEDIDO;
- a planilha LIGA O ACESSO de quem é novo e NÃO troca o e-mail de quem já
  entra (`plano_do_portao`): a troca vira pedido em `trocas.py`.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import os
import pathlib
import types

from . import acervo, completude, deposito, rol, trocas, validacao
from . import cofre as cofres
from . import documentos_do_sindicato as lote
from .entidades import Entidade

ARQUIVO_DO_ACERVO = "acervo.jsonl"


class IngestaoRecusada(Exception):
    """Não deu para gravar com segurança. Nada foi gravado."""


def marcador_pelo_ambiente():
    """A função que marca um CPF, para as ferramentas de linha de comando.

    O SEGREDO VEM DO AMBIENTE, não de `config.carregar()`: aquela função
    exige SMTP configurado, e uma ferramenta de ingestão não tem nada a ver
    com entregar e-mail. Só reclama da falta dele quando for USADA — sem
    banco não há tombstone a conferir, e a ferramenta roda sem segredo.
    """
    segredo = os.environ.get("PROTOCOL_SEGREDO", "").strip()

    def marcador_de(cpf: str) -> str:
        if not segredo:
            raise RuntimeError(
                "PROTOCOL_SEGREDO não está definida, e sem ela não dá para "
                "reconhecer o marcador de quem foi apagado"
            )
        from . import acesso

        return acesso.marcador_de_cpf(segredo, cpf)

    return marcador_de


# ------------------------------------------------------------- a planilha

def sem_apagados(pessoas: list, *, banco_url: str, apelido: str,
                 marcador_de) -> tuple[list, int]:
    """(pessoas que podem entrar, quantas foram tiradas por tombstone).

    QUEM PEDIU PARA SAIR NÃO VOLTA PELA PLANILHA. O apagamento a pedido não
    se sustentaria se a próxima planilha do sindicato recriasse a pessoa — e
    ela VAI estar lá, porque a planilha é o cadastro dele e nós não mexemos
    nela.

    FALHA FECHADA: sem conseguir ler os tombstones não dá para saber quem
    pediu para sair, e gravar assim pode ressuscitar alguém. Levanta
    `IngestaoRecusada`.

    Sem banco não há tombstone para consultar, e a lista volta inteira — é o
    modo de arquivo, sem projeção.
    """
    if not banco_url:
        return list(pessoas), 0
    from . import banco

    try:
        marcados = banco.tombstones(banco_url, apelido)
        if not marcados:
            return list(pessoas), 0
        ficam = [p for p in pessoas if marcador_de(p.cpf) not in marcados]
    except Exception as e:  # noqa: BLE001
        raise IngestaoRecusada(
            f"não deu para conferir quem foi apagado a pedido ({e}). Sem "
            f"esta conferência a ingestão pode recriar quem pediu para sair"
        ) from None
    return ficam, len(pessoas) - len(ficam)


@dataclasses.dataclass
class PlanoDoPortao:
    """O que esta planilha muda em QUEM CONSEGUE ENTRAR — e o que não muda.

    Só contagens saem daqui para a resposta: os pares ficam para a gravação.
    """

    #: (cpf, e-mail) de quem não tinha destino no portão. Entra direto.
    novos: list[tuple[str, str]] = dataclasses.field(default_factory=list)
    #: (cpf, e-mail de hoje, e-mail da planilha). NÃO vale: vira pedido.
    trocas: list[tuple[str, str, str]] = dataclasses.field(
        default_factory=list)
    #: quem tinha troca pedida e a planilha voltou a concordar com o portão.
    retiradas: list[str] = dataclasses.field(default_factory=list)
    #: (cpf, e-mail, motivo) de quem é novo e NÃO entra direto: a caixa é
    #: de outra pessoa (`trocas.REPETIDO`), ou o domínio está concentrado
    #: (`trocas.DOMINIO`). Vira pedido, como a troca.
    seguradas: list[tuple[str, str, str]] = dataclasses.field(
        default_factory=list)
    #: novos sem e-mail que sirva: entram na base e não têm como entrar.
    sem_email: int = 0
    #: a mesma pessoa com dois e-mails na planilha: nenhum é escolhido.
    divergentes: int = 0
    #: trocas que quem opera já recusou, e a planilha continua pedindo.
    recusadas: int = 0
    #: no rol de filiados e fora desta planilha. CONTINUAM entrando.
    fora_da_planilha: int = 0

    def para_json(self) -> dict:
        return {
            "novos": len(self.novos),
            "novos_aguardando": sum(
                1 for s in self.seguradas if s[2] == trocas.REPETIDO),
            "novos_por_dominio": sum(
                1 for s in self.seguradas if s[2] == trocas.DOMINIO),
            "trocas_aguardando": len(self.trocas),
            "trocas_recusadas": self.recusadas,
            "sem_email": self.sem_email,
            "divergentes": self.divergentes,
            "fora_da_planilha": self.fora_da_planilha,
        }


def contas_verificadas(raiz: pathlib.Path, apelido: str, marcador_de):
    """A função `cpf -> e-mail da conta verificada` (ou `None`), para
    `plano_do_portao`. Uma leitura só do arquivo de contas; o marcador de
    cada CPF só é calculado para quem a planilha traz como novo."""
    from . import contas

    try:
        mapa = contas.emails_verificados(raiz, apelido)
    except Exception as e:  # noqa: BLE001 — arquivo estragado, trancado…
        raise IngestaoRecusada(
            f"as contas desta entidade não puderam ser lidas "
            f"({type(e).__name__}). Sem elas não dá para saber quem já entra"
        ) from None
    if not mapa:
        return lambda cpf: None

    def conta_de(cpf: str):
        try:
            return mapa.get(marcador_de(cpf))
        except RuntimeError as e:
            # A ferramenta de linha de comando sem o segredo: há contas
            # verificadas e não dá para saber de quem. Falha fechada.
            raise IngestaoRecusada(str(e)) from None

    return conta_de


def plano_do_portao(pasta: pathlib.Path, pessoas: list, *,
                    conta_de) -> PlanoDoPortao:
    """Lê a planilha contra o portão de HOJE. Não escreve nada.

    A REGRA INTEIRA: quem já tem destino no portão não muda de destino por
    causa de uma planilha.

    "Já tem destino" olha os DOIS róis, na ordem do portão. Olhar só
    `filiados.csv` deixaria o CPF de um gestor parecer novo — ele entraria
    no rol de filiados com o e-mail da planilha, e como o portão consulta
    esse rol primeiro, o código do gestor passaria a ir para lá.

    E A CONTA VERIFICADA É DESTINO TAMBÉM (auditoria de 01/12/2026). Quem
    criou a própria conta e a verificou pelo documento não tem linha em rol
    nenhum; olhando só os róis ele parecia novo, e o e-mail da planilha
    virava uma segunda porta para o CPF dele — por código, sem a senha.
    `conta_de(cpf)` devolve o e-mail da conta verificada, ou `None`; é
    exigido, sem padrão, para que nenhum caminho monte o plano sem olhar.
    E-mail diferente do da conta é TROCA, com o da conta como "de": espera
    quem opera, e a dona é avisada no endereço que ela escolheu. A conta
    NÃO verificada não entra nesta conta: ela não segura o CPF de ninguém.

    A PLANILHA NÃO TIRA NINGUÉM DO ACESSO. Se tirasse, a regra teria porta
    dos fundos: uma planilha sem a pessoa, outra com ela e o e-mail novo, e
    ela voltaria como "nova". Quem sai do acesso sai por quem opera o
    servidor, ou pelo apagamento a pedido.

    `pessoas` tem de ter passado por `sem_apagados`: quem pediu para sair
    não está no rol, e sem o filtro voltaria como novo.

    UM E-MAIL, UMA PESSOA — para quem é novo. "Gente nova entra direto"
    deixava uma conta de gestor comprometida pôr o MESMO endereço em quantas
    pessoas novas quisesse e receber o código de todas. Então quem é novo só
    entra direto se o e-mail for só dele: não pode ser o de outra pessoa no
    portão (filiado ou gestor), nem o de outra pessoa nova, nem o de uma
    entrada que ainda espera. Olhar só para dentro da planilha não bastaria
    — uma pessoa por envio, e cada uma seria a única do arquivo dela.

    Quando duas pessoas novas dividem o e-mail, NENHUMA entra: escolher qual
    é a dona seria resolver a divergência sozinho. Casal que divide endereço
    cai aqui também, e passa a depender de quem opera — custo aceito.

    "O MESMO E-MAIL" É A MESMA CAIXA, não o mesmo texto (`rol.caixa`):
    `joana+1@` e `joana+2@` caem no mesmo lugar.

    E UM DOMÍNIO FORA DOS PROVEDORES COMUNS TEM LIMITE. Quem controla um
    domínio escreve um endereço diferente por pessoa, todos na mesma caixa.
    Então, fora de `rol.PROVEDORES_COMUNS` e dos domínios que quem opera
    confiou para este sindicato, um domínio só recebe gente nova até
    `rol.LIMITE_POR_DOMINIO` — contando quem já entra e quem espera, e pelo
    domínio REGISTRÁVEL, para que nem uma pessoa por envio nem um
    subdomínio por pessoa contornem. Passou do limite, NENHUMA das novas
    daquele domínio entra.

    O QUE ISTO NÃO FECHA: muitos domínios, poucas pessoas em cada. Tomar N
    contas passa a custar N/limite domínios registrados — deixa de ser
    grátis, não deixa de ser possível.

    FALHA FECHADA: com um rol que não dá para ler não se sabe quem já entra,
    e tratar todos como novos seria a troca de e-mail em massa que a regra
    existe para impedir. Levanta `IngestaoRecusada`.
    """
    try:
        try:
            filiados = rol.carregar(pasta).por_cpf
        except rol.RolAusente:
            filiados = {}
        gestores = rol.carregar_gestores(pasta).por_cpf
    except ValueError as e:
        raise IngestaoRecusada(
            f"o cadastro de acesso desta entidade não pôde ser lido ({e}). "
            f"Sem ele não dá para saber quem já entra"
        ) from None
    pedidos = trocas.estado(pasta)

    # Por CPF, os e-mails USÁVEIS que a planilha traz — sem repetir o mesmo
    # endereço escrito com outra caixa.
    por_cpf: dict[str, dict[str, str]] = {}
    for p in pessoas:
        if not validacao.cpf_valido(p.cpf):
            continue
        usaveis = por_cpf.setdefault(p.cpf, {})
        email = (p.campos.get("email") or "").strip()
        if rol.email_serve(email):
            usaveis.setdefault(email.casefold(), email)

    # De quem é cada e-mail HOJE: os dois róis e as entradas que esperam.
    # (As TROCAS que esperam não contam: o e-mail pedido nelas ainda não é
    # de ninguém, e a troca só vale se quem opera aprovar.)
    #
    # E quem está em cada DOMÍNIO, pela mesma conta: é o que dá o limite.
    donos: dict[str, set[str]] = {}
    no_dominio: dict[str, set[str]] = {}

    def conhecer(cpf: str, email: str) -> None:
        donos.setdefault(rol.caixa(email), set()).add(cpf)
        no_dominio.setdefault(rol.dominio_registravel(email), set()).add(cpf)

    for lista in (filiados, gestores):
        for cpf, email in lista.items():
            conhecer(cpf, email)
    for cpf, pedido in pedidos.pendentes.items():
        if not pedido.get("de"):
            conhecer(cpf, str(pedido.get("para", "")))
    sem_limite = rol.PROVEDORES_COMUNS | trocas.dominios_confiados(pasta)

    plano = PlanoDoPortao()
    candidatos: list[tuple[str, str]] = []
    for cpf, usaveis in por_cpf.items():
        atual = filiados.get(cpf) or gestores.get(cpf)
        if len(usaveis) > 1:
            # Divergência não se resolve sozinha — e aqui escolher seria
            # decidir para onde vai a credencial da pessoa.
            plano.divergentes += 1
            continue
        if not usaveis:
            if atual is None:
                plano.sem_email += 1
            continue
        (email,) = usaveis.values()
        if atual is None:
            da_conta = conta_de(cpf)
            if not da_conta or rol.mesmo_email(da_conta, email):
                candidatos.append((cpf, email))
            elif pedidos.foi_recusada(cpf, email):
                plano.recusadas += 1
            else:
                plano.trocas.append((cpf, da_conta, email))
        elif rol.mesmo_email(atual, email):
            if cpf in pedidos.pendentes:
                plano.retiradas.append(cpf)
        elif pedidos.foi_recusada(cpf, email):
            plano.recusadas += 1
        else:
            plano.trocas.append((cpf, atual, email))
    # Os novos, depois de TODOS serem conhecidos: só assim dá para ver que
    # dois deles trazem o mesmo endereço.
    for cpf, email in candidatos:
        conhecer(cpf, email)
    for cpf, email in candidatos:
        dominio = rol.dominio_registravel(email)
        if donos[rol.caixa(email)] != {cpf}:
            motivo = trocas.REPETIDO
        elif (dominio not in sem_limite
              and len(no_dominio[dominio]) > rol.LIMITE_POR_DOMINIO):
            motivo = trocas.DOMINIO
        else:
            plano.novos.append((cpf, email))
            if cpf in pedidos.pendentes:
                # Esperava, e o que a segurava deixou de valer.
                plano.retiradas.append(cpf)
            continue
        if pedidos.foi_recusada(cpf, email):
            plano.recusadas += 1
        else:
            plano.seguradas.append((cpf, email, motivo))
    plano.fora_da_planilha = sum(1 for cpf in filiados if cpf not in por_cpf)
    return plano


def _aplicar_ao_portao(pasta: pathlib.Path, plano: PlanoDoPortao,
                       quem: str) -> int:
    """Aplica o plano. Devolve quantos pedidos NASCERAM — é o que decide se
    quem opera é avisado: reenviar a mesma planilha não é notícia."""
    nasceram = 0
    rol.acrescentar(pasta, plano.novos)
    pedidos = trocas.estado(pasta).pendentes
    # A entrada segurada é um pedido com `de` vazio: não há e-mail de antes.
    for cpf, de, para, motivo in (
            [(c, d, e, "") for c, d, e in plano.trocas]
            + [(c, "", e, m) for c, e, m in plano.seguradas]):
        ja = pedidos.get(cpf)
        # O mesmo pedido de novo não é pedido novo: a planilha é reenviada
        # toda vez que o sindicato atualiza a base.
        if ja and rol.mesmo_email(ja.get("para", ""), para):
            continue
        trocas.pedir(pasta, cpf=cpf, de=de, para=para, quem=quem,
                     motivo=motivo)
        nasceram += 1
    for cpf in plano.retiradas:
        trocas.retirar(pasta, cpf)
    return nasceram


def gravar_planilha(ent: Entidade, raiz: pathlib.Path, pessoas: list, *,
                    origem: str, banco_url: str, marcador_de,
                    quem: str = "") -> dict:
    """Grava a planilha: o arquivo primeiro, o banco depois, o acesso por fim.

    CONFERE DE NOVO QUEM PEDIU PARA SAIR, AQUI, e com o apagamento parado.
    Quem chama já filtrou — mas filtrou para mostrar a prévia, um instante
    (ou vários minutos, no caso da web) antes. Um apagamento que chegasse
    nesse intervalo era desfeito por esta função. `marcador_de` é exigido,
    sem padrão, para que nenhum caminho novo grave sem essa conferência.

    O retrato é calculado sobre o que VAI SER GRAVADO: a primeira versão
    gravava o retrato calculado antes do filtro, e como ele é indexado por
    CPF, cada planilha reenviada escrevia em disco o CPF de quem tinha
    pedido para sair.

    `quem` é o marcador de quem enviou, quando veio pela web. Pela linha de
    comando fica vazio: lá quem roda é o operador, e o registro dele é o do
    servidor.
    """
    pasta = ent.pasta(raiz)
    with deposito.travada(pasta, deposito.TRAVA_DO_APAGAMENTO):
        pessoas, apagadas = sem_apagados(
            pessoas, banco_url=banco_url, apelido=ent.apelido,
            marcador_de=marcador_de)
        feito = _gravar_planilha(
            ent, pasta, pessoas, origem=origem, banco_url=banco_url,
            quem=quem,
            conta_de=contas_verificadas(raiz, ent.apelido, marcador_de))
    return {**feito, "apagadas": apagadas}


def _gravar_planilha(ent: Entidade, pasta: pathlib.Path, pessoas: list, *,
                     origem: str, banco_url: str, quem: str,
                     conta_de) -> dict:
    retrato = completude.retratar(pessoas)
    # ANTES de gravar qualquer coisa: se o rol não dá para ler, isto levanta
    # e a planilha não entra pela metade — base nova com acesso velho é o
    # estado em que o sindicato vê a pessoa no painel e ela não entra.
    plano = plano_do_portao(pasta, pessoas, conta_de=conta_de)
    registro = {
        "ingerido_em": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "origem": pathlib.PurePath(origem).name,
        "retrato": dataclasses.asdict(retrato),
        "pessoas": [
            {
                "cpf": p.cpf,
                "linha_no_arquivo": p.linha_no_arquivo,
                "campos": p.campos,
                "achados": [
                    {"coluna": a.coluna, "estado": a.estado,
                     "detalhe": a.detalhe}
                    for a in p.achados
                ],
            }
            for p in pessoas
        ],
    }
    if quem:
        registro["enviado_por"] = quem
    deposito.anexar_com_fsync(
        pasta / ARQUIVO_DO_ACERVO,
        json.dumps(registro, ensure_ascii=False, sort_keys=True) + "\n",
    )
    projetadas = 0
    if banco_url:
        from . import banco

        projetadas = banco.projetar_acervo(banco_url, ent.apelido, pessoas)
    # O ACESSO POR ÚLTIMO. Se a base falhar acima, ninguém ganha código para
    # entrar num portal que não o conhece; e reenviar a planilha conserta,
    # porque quem já entrou no rol deixa de ser novo.
    nasceram = _aplicar_ao_portao(pasta, plano, quem)
    return {"retrato": retrato, "projetadas": projetadas,
            "arquivo": pasta / ARQUIVO_DO_ACERVO, "portao": plano,
            "pedidos_novos": nasceram}


# ----------------------------------------------------------- os documentos

def cpfs_da_base(banco_url: str, apelido: str,
                 pasta: pathlib.Path, so=None) -> set[str]:
    """Quem a entidade declarou atender. Do banco quando há banco; do rol em
    disco quando não há — e o rol é o mínimo, porque é por ele que alguém
    recebe código de acesso."""
    cpfs: set[str] = set()
    if banco_url:
        from . import banco

        # `so` é para quem pergunta por pouca gente: o banco devolve só
        # esses, em vez da base inteira.
        for r in banco.base(banco_url, apelido, cpfs=so):
            digitos = validacao.so_digitos(r["linha"].get("cpf", ""))
            if digitos:
                cpfs.add(digitos)
    # O ROL É A RESERVA DE QUANDO NÃO HÁ BASE NENHUMA, não de quando esta
    # pessoa não está nela: perguntando por poucos CPFs, "não achei" só vira
    # "olhe o rol" se a base inteira estiver vazia.
    if not cpfs and banco_url and so is not None:
        from . import banco

        if banco.tem_gente(banco_url, apelido):
            return set()
    if not cpfs:
        try:
            cpfs = {validacao.so_digitos(k)
                    for k in rol.carregar(pasta).por_cpf}
        except Exception:  # noqa: BLE001
            cpfs = set()
    return {c for c in cpfs if c}


def gravar_documentos(ent: Entidade, raiz: pathlib.Path,
                      resultado: lote.Resultado, banco_url: str, *,
                      marcador_de) -> dict:
    """Grava os documentos que CASARAM. Devolve `{"gravados", "pessoas",
    "apagadas"}`.

    CONFERE QUEM PEDIU PARA SAIR NA HORA DE GRAVAR, com o apagamento parado.
    O casamento foi feito contra a base de um instante antes — na web, do
    instante da PRÉVIA. Medido em 12/11/2026: um apagamento nesse intervalo
    era desfeito aqui, com a pasta de entrega da pessoa, 1 `documento` e 2
    `achado` de volta. `marcador_de` é exigido, sem padrão, pelo mesmo
    motivo de `gravar_planilha`.

    OS BYTES VÃO PARA A ENTREGA, com o nome do contrato: é a pasta que quem
    confere abre, e ela já tem uma convenção. O documento do sindicato entra
    do mesmo jeito que o do filiado — o que os distingue é `origem`, no
    banco.

    O NOME DO ARQUIVO NO DISCO É CALCULADO AQUI, do tipo: o nome que o
    sindicato deu ao arquivo nunca vira caminho.
    """
    with deposito.travada(ent.pasta(raiz), deposito.TRAVA_DO_APAGAMENTO):
        ficam, apagadas = sem_apagados(
            [types.SimpleNamespace(cpf=cpf) for cpf in resultado.casados],
            banco_url=banco_url, apelido=ent.apelido,
            marcador_de=marcador_de)
        casados = {p.cpf: resultado.casados[p.cpf] for p in ficam}
        gravados = _gravar_documentos(ent, raiz, casados, banco_url)
    return {"gravados": gravados, "pessoas": len(casados),
            "apagadas": apagadas}


def _nome_livre(guarda, ent: Entidade, cpf: str, ja: list[str], d) -> str:
    """O nome com que este documento entra na pasta da pessoa.

    NUNCA O DE UM ARQUIVO QUE JÁ ESTÁ LÁ COM OUTRO CONTEÚDO. O sindicato
    mandar a sentença de alguém não pode apagar a sentença que a própria
    pessoa enviou pelo portal — eram o mesmo `sentenca.pdf`, e o segundo
    passava por cima do primeiro. Se o MESMO arquivo já está lá, o nome é o
    dele: reenviar não multiplica.
    """
    # O NOME É O DO SINDICATO (`<tipo>-s<N>.pdf`), nunca o do contrato do
    # filiado: os dois não disputam nome, e o reenvio da pessoa sabe o que é
    # dela e o que não é (`cofre.e_do_sindicato`).
    indice = 1
    while True:
        nome = cofres.nome_do_sindicato(d.tipo, indice)
        if nome not in ja or guarda.ler(ent, cpf, nome) == d.corpo:
            return nome
        indice += 1


def _gravar_documentos(ent: Entidade, raiz: pathlib.Path, casados: dict,
                       banco_url: str) -> int:
    guarda = cofres.padrao(raiz)
    gravados = 0
    for cpf, docs in casados.items():
        # COM A TRAVA DO DEPÓSITO, a mesma do envio do filiado. Sem ela esta
        # gravação corria com um reenvio pelo portal, que MOVE a pasta da
        # pessoa para o histórico enquanto se escreve nela. (A ordem das
        # travas é a do apagamento: primeiro a dele, depois a do depósito.)
        with deposito._travada(ent.pasta(raiz)):
            ja = guarda.nomes(ent, cpf)
            for d in docs:
                nome = _nome_livre(guarda, ent, cpf, ja, d)
                guarda.acrescentar(ent, cpf, nome, d.corpo)
                if nome not in ja:
                    ja.append(nome)
                gravados += 1

        if banco_url:
            from . import banco

            for d in docs:
                soma = hashlib.sha256(d.corpo).hexdigest()
                # `tem_texto` É MEDIDO, documento por documento: o arquivo
                # casa também pelo CPF no NOME, e um de scanner casa assim
                # sem texto nenhum. Esse espera uma pessoa ler.
                _abre, tem_texto, _n = validacao.examinar_pdf(d.corpo)
                with banco.sessao(banco_url, ent.apelido) as cur:
                    cur.execute(
                        # `origem = 'sindicato'`: é o que impede o reenvio
                        # de um filiado de apagar o que o sindicato entregou.
                        "INSERT INTO documento (entidade, cpf, tipo, sha256,"
                        " tem_texto, origem) "
                        "VALUES (%s,%s,%s,%s,%s,'sindicato') "
                        "ON CONFLICT (entidade, cpf, tipo, sha256) "
                        "DO UPDATE SET tem_texto = EXCLUDED.tem_texto,"
                        " origem = 'sindicato'",
                        (ent.apelido, cpf, d.tipo, soma, tem_texto),
                    )
                banco.guardar_achados(banco_url, ent.apelido, cpf, soma,
                                      d.achados)
    return gravados
