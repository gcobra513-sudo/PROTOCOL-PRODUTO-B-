"""
Configuração do servidor, lida do ambiente.

PREFIXO: as variáveis deste servidor começam com `PROTOCOL_`; as do motor de
lote começam com `SINDILOTE_`. Dois prefixos num mesmo repositório é um jeito
conhecido de alguém exportar o nome errado e o servidor seguir com o padrão
sem avisar. Por isso `conferir()` reclama em voz alta se encontrar a versão
`SINDILOTE_` de uma variável que é daqui: errar e ser avisado é barato, errar
em silêncio é que custa.

NADA DE SEGREDO COM PADRÃO ÚTIL. Se `PROTOCOL_SEGREDO` não vier do ambiente, o
servidor não inventa um: ele se recusa a subir. Um segredo padrão é o mesmo que
nenhum, com a desvantagem de parecer que existe.
"""

from __future__ import annotations

import os
import pathlib
import secrets
from dataclasses import dataclass, field

# 25 MiB por arquivo. Uma sentença digitalizada grande fica em 5–10 MiB; o
# limite dá folga e ainda barra o envio de vídeo por engano ou de propósito.
LIMITE_ARQUIVO_BYTES = 25 * 1024 * 1024
# Seis arquivos no contrato. O limite do pacote não é 6 × 25 porque ninguém
# manda seis arquivos no máximo do limite; 60 MiB cobre o caso real e corta
# o abuso.
LIMITE_PACOTE_BYTES = 60 * 1024 * 1024

MINUTOS_DO_CODIGO = 15
TENTATIVAS_DO_CODIGO = 5
EMISSOES_POR_CPF_HORA = 3
EMISSOES_POR_ORIGEM_HORA = 20


@dataclass(frozen=True)
class Config:
    raiz: pathlib.Path
    segredo: str
    modo_ensaio: bool
    origens: tuple[str, ...]
    smtp_host: str
    smtp_porta: int
    smtp_usuario: str
    smtp_senha: str
    smtp_remetente: str
    # Quantos códigos a mesma pessoa, e a mesma conexão, podem pedir por hora.
    # Configuráveis porque um sindicato com atendimento presencial — vários
    # filiados atendidos do mesmo computador da sede — bate no limite por
    # origem em meia hora, e aí o portão fecha para quem está na fila.
    emissoes_por_cpf_hora: int = EMISSOES_POR_CPF_HORA
    emissoes_por_origem_hora: int = EMISSOES_POR_ORIGEM_HORA
    #: O passo do convite em massa da inscrição com prazo, em e-mails por
    #: segundo (`servidor/convocacao.py`). Inteiro: o serviço de e-mail
    #: limita por segundo, e fração aqui só esconderia o número.
    emails_por_segundo: int = 2
    #: Recriar a entidade de demonstração ao subir. Necessário onde o disco
    #: não é persistente (plano gratuito), e só funciona em MODO ENSAIO.
    semente_demo: bool = False
    #: Com ela no cabeçalho `Authorization: Bearer`, `/saude` mostra também
    #: se as ENTREGAS de e-mail estão saindo. Vazia: ninguém vê. Ver
    #: `remetente.Vigiado` — a entrega não pode ser pública.
    chave_do_monitor: str = ""
    #: A pasta do catálogo FICTÍCIO, para a demonstração ter quem "pode".
    #: Só existe em modo ensaio — `carregar` recusa a subida fora dele.
    categorias_da_demonstracao: str = ""

    @property
    def ambiente_do_catalogo(self) -> dict[str, str]:
        """O que `nucleo.entendimentos.do_ambiente` precisa saber, vindo
        DESTA configuração e não do ambiente do processo: uma `Config`
        montada em código tem de valer igual."""
        amb = {"PROTOCOL_MODO_ENSAIO": "1"} if self.modo_ensaio else {}
        if self.categorias_da_demonstracao:
            amb["PROTOCOL_CATEGORIAS_DA_DEMONSTRACAO"] = (
                self.categorias_da_demonstracao)
        return amb
    #: O maior corpo de pedido aceito, em bytes. O padrão é o que a casa
    #: mediu; por configuração só se BAIXA (a demonstração hospedada roda em
    #: 512 MB, com o banco junto).
    teto_do_pacote: int = LIMITE_PACOTE_BYTES
    #: Onde este servidor está rodando. Com valor padrão porque `Config` tem
    #: campos obrigatórios posicionais e um campo novo sem padrão quebraria
    #: toda construção existente.
    #:
    #: Entidade REAL só é atendida em região brasileira. Não porque a LGPD
    #: exija armazenamento no Brasil — ela não exige —, mas porque nuvem
    #: estrangeira é transferência internacional, e desde 23/08/2025 isso só
    #: vale com as cláusulas-padrão da ANPD (Res. CD/ANPD 19/2024). Região
    #: brasileira elimina a pergunta em vez de respondê-la.
    regiao: str = ""
    #: Onde o banco está. VAZIO é modo sem banco: a aplicação roda, grava no
    #: diário em disco e **não tem onde registrar quem leu o dado de quem**.
    #: Por isso entidade real é recusada sem ele — ver `app._entidade`.
    banco_url: str = ""
    avisos: tuple[str, ...] = field(default=())

    #: Subir o trabalho de fundo junto com o servidor. Desligável porque
    #: quem roda várias instâncias pode preferir um processo dedicado — e
    #: porque o teste não quer um laço rodando por baixo.
    agendar: bool = True
    #: Endereço do portal, para o aviso dizer onde ver o resto. Vazio, o
    #: e-mail não inventa link — link errado num e-mail sobre processo
    #: judicial é o melhor jeito de ensinar a pessoa a clicar em link falso.
    portal: str = ""
    #: Endereços dos proxies de quem este servidor aceita
    #: `X-Forwarded-For`. VAZIO é o padrão, e o padrão é não acreditar no
    #: cabeçalho.
    #:
    #: O limite de emissões por origem era contado sobre o primeiro valor
    #: desse cabeçalho, que quem pede escolhe: girando o valor, cada pedido
    #: caía num balde novo e o limite nunca fechava. Medido: com o limite em
    #: 3, oito pedidos com o cabeçalho variando deram oito 202.
    #:
    #: Declarar aqui é dizer "confio no que ESTE endereço acrescenta ao
    #: cabeçalho" — e é uma afirmação sobre a implantação, que só quem a
    #: monta pode fazer. Por isso não tem padrão útil.
    proxies_confiaveis: tuple[str, ...] = ()
    #: O cabeçalho em que a HOSPEDAGEM escreve o endereço do cliente, quando
    #: ela tem um próprio (no Fly, `Fly-Client-IP`). Declará-lo é afirmar
    #: duas coisas sobre a implantação: que o proxy da hospedagem SOBRESCREVE
    #: esse cabeçalho, e que este servidor só é alcançável através dele. Fora
    #: disso, quem pede escolheria a própria origem. Vazio por padrão.
    cabecalho_do_cliente: str = ""
    #: Para onde vai o aviso de que a planilha de um sindicato deixou um
    #: PEDIDO esperando — troca de e-mail de quem já entra, ou entrada nova
    #: com e-mail repetido. Esses pedidos só valem depois de conferidos por
    #: quem opera o servidor, e um pedido que ninguém vê é um filiado
    #: esperando sem prazo.
    #:
    #: VAZIO não impede subir: os pedidos continuam indo para o log, e a
    #: tarefa `pedidos` do agendador passa a falhar enquanto houver algum —
    #: que é o jeito de isso aparecer em `/saude`.
    email_de_quem_opera: str = ""
    #: A pasta do portal compilado, para o servidor entregar as páginas no
    #: MESMO endereço da API — um webapp num serviço só. Vazio é o padrão:
    #: aí quem entrega as páginas é o proxy da frente (`implantacao/Caddyfile`).
    portal_estatico: str = ""

    @property
    def tem_banco(self) -> bool:
        return bool(self.banco_url.strip())

    @property
    def tem_remetente(self) -> bool:
        return bool(self.smtp_host and self.smtp_remetente)


#: Tamanho mínimo do segredo do portão e da chave do monitor.
SEGREDO_MINIMO = 24


class ConfiguracaoInvalida(RuntimeError):
    """Falta algo sem o que o servidor não deve subir."""


# Variáveis daqui que alguém pode exportar com o prefixo do motor por hábito.
_PREFIXO_ERRADO = (
    "SINDILOTE_SEGREDO",
    "SINDILOTE_RAIZ",
    "SINDILOTE_SMTP_HOST",
    "SINDILOTE_ORIGENS",
)


def carregar(ambiente: dict[str, str] | None = None) -> Config:
    amb = dict(os.environ if ambiente is None else ambiente)
    avisos: list[str] = []

    for errada in _PREFIXO_ERRADO:
        if errada in amb:
            certa = errada.replace("SINDILOTE_", "PROTOCOL_", 1)
            avisos.append(
                f"{errada} está no ambiente e NÃO é lida por este servidor. "
                f"O nome certo é {certa}."
            )

    modo_ensaio = amb.get("PROTOCOL_MODO_ENSAIO", "") == "1"

    segredo = amb.get("PROTOCOL_SEGREDO", "").strip()
    # UM SEGREDO CURTO É UM SEGREDO QUE SE ADIVINHA, e dele derivam os
    # marcadores do portão. Um caractere passava (item em aberto da
    # auditoria de segurança). O comando que a mensagem ensina gera 43.
    if segredo and len(segredo) < SEGREDO_MINIMO:
        raise ConfiguracaoInvalida(
            f"PROTOCOL_SEGREDO tem {len(segredo)} caractere(s), e o mínimo "
            f"é {SEGREDO_MINIMO}. Gere um com "
            "`python3 -c \"import secrets;print(secrets.token_urlsafe(32))\"`."
        )
    chave_do_monitor = amb.get("PROTOCOL_CHAVE_DO_MONITOR", "").strip()
    if chave_do_monitor and len(chave_do_monitor) < SEGREDO_MINIMO:
        raise ConfiguracaoInvalida(
            f"PROTOCOL_CHAVE_DO_MONITOR tem {len(chave_do_monitor)} "
            f"caractere(s), e o mínimo é {SEGREDO_MINIMO}: com ela se lê se "
            "as entregas de e-mail estão saindo, e uma chave adivinhável "
            "devolve essa leitura a qualquer um."
        )
    if not segredo:
        if not modo_ensaio:
            raise ConfiguracaoInvalida(
                "PROTOCOL_SEGREDO não está definida. Ela assina os códigos de "
                "acesso; sem ela qualquer pessoa forja um. Gere com "
                "`python3 -c \"import secrets;print(secrets.token_urlsafe(32))\"` "
                "e exporte. Para desenvolver sem segredo, exporte "
                "PROTOCOL_MODO_ENSAIO=1 — e aí os códigos aparecem na resposta, "
                "o que não serve para gente de verdade."
            )
        segredo = secrets.token_urlsafe(32)
        avisos.append(
            "MODO ENSAIO: segredo gerado na hora e códigos de acesso "
            "devolvidos na resposta HTTP. Não use com dados de pessoas. "
            "O segredo é DESTE processo: rode um processo só — com dois, o "
            "código que um emite o outro não reconhece."
        )

    # NÃO é "dados": essa pasta já existe no repositório com os catálogos
    # públicos do PJe, e parte dela é versionada. Um servidor que grava
    # identidade e procuração de filiado dentro de uma pasta versionada é um
    # `git add .` distraído de distância de virar vazamento. Pasta separada,
    # e `.gitignore` cobrindo ela inteira.
    raiz = pathlib.Path(amb.get("PROTOCOL_RAIZ", "dados_portal")).expanduser()

    regiao = amb.get("PROTOCOL_REGIAO", "").strip()

    proxies_cru = amb.get("PROTOCOL_PROXIES_CONFIAVEIS", "").strip()
    proxies_confiaveis = tuple(
        p.strip() for p in proxies_cru.split(",") if p.strip()
    )

    cabecalho_do_cliente = amb.get("PROTOCOL_CABECALHO_DO_CLIENTE", "").strip()
    if cabecalho_do_cliente and not all(
            c.isalnum() or c == "-" for c in cabecalho_do_cliente):
        raise ConfiguracaoInvalida(
            f"PROTOCOL_CABECALHO_DO_CLIENTE={cabecalho_do_cliente!r} não é "
            "nome de cabeçalho (letras, dígitos e hífen).")

    origens_cru = amb.get("PROTOCOL_ORIGENS", "").strip()
    if origens_cru:
        origens = tuple(o.strip() for o in origens_cru.split(",") if o.strip())
    elif modo_ensaio:
        origens = ("http://localhost:5173", "http://127.0.0.1:5173")
    else:
        origens = ()
        avisos.append(
            "PROTOCOL_ORIGENS está vazia: nenhum navegador de outra origem "
            "vai conseguir enviar. Defina o endereço do portal."
        )

    smtp_porta_cru = amb.get("PROTOCOL_SMTP_PORTA", "587").strip()
    try:
        smtp_porta = int(smtp_porta_cru)
    except ValueError:
        raise ConfiguracaoInvalida(
            f"PROTOCOL_SMTP_PORTA={smtp_porta_cru!r} não é um número."
        ) from None

    def _inteiro(nome: str, padrao: int) -> int:
        bruto = amb.get(nome, "").strip()
        if not bruto:
            return padrao
        try:
            valor = int(bruto)
        except ValueError:
            raise ConfiguracaoInvalida(f"{nome}={bruto!r} não é um número") from None
        if valor < 1:
            raise ConfiguracaoInvalida(f"{nome} tem que ser pelo menos 1")
        return valor

    maximo_mb = LIMITE_PACOTE_BYTES // (1024 * 1024)
    teto_mb = _inteiro("PROTOCOL_TETO_DO_PACOTE_MB", maximo_mb)
    if teto_mb > maximo_mb:
        raise ConfiguracaoInvalida(
            f"PROTOCOL_TETO_DO_PACOTE_MB={teto_mb} passa de {maximo_mb}, que "
            "é o que foi medido. Esta variável só serve para BAIXAR o teto.")
    teto_do_pacote = teto_mb * 1024 * 1024

    # O DEPÓSITO DE DOCUMENTOS NA NUVEM, se houver. Conferido AQUI, na
    # subida: região fora do Brasil, endereço sem cifra ou configuração pela
    # metade não podem ser descobertos no primeiro envio de um filiado.
    # São cinco, lidas em `cofre.py`: PROTOCOL_COFRE_ENDERECO,
    # PROTOCOL_COFRE_REGIAO, PROTOCOL_COFRE_BALDE, PROTOCOL_COFRE_CHAVE_ID e
    # PROTOCOL_COFRE_SEGREDO.
    #
    # E A CÓPIA DE SEGURANÇA deles, num SEGUNDO depósito, com as mesmas
    # exigências: PROTOCOL_COPIA_ENDERECO, PROTOCOL_COPIA_REGIAO,
    # PROTOCOL_COPIA_BALDE, PROTOCOL_COPIA_CHAVE_ID e PROTOCOL_COPIA_SEGREDO.
    from . import cofre as cofres
    try:
        do_cofre = cofres.ajuste_do_ambiente(amb)
        da_copia = cofres.ajuste_da_copia(amb)
        cofres.conferir_que_sao_dois(do_cofre, da_copia)
    except cofres.AjusteRecusado as e:
        raise ConfiguracaoInvalida(str(e)) from None
    if do_cofre is not None and da_copia is None and not modo_ensaio:
        avisos.append(
            "SEM CÓPIA DOS DOCUMENTOS: o depósito na nuvem está configurado "
            "e a cópia de segurança (PROTOCOL_COPIA_ENDERECO e as outras quatro) não. A cópia diária "
            "do banco não inclui os PDFs — se o depósito se perder, eles se "
            "perdem.")

    banco_url = amb.get("PROTOCOL_DATABASE_URL", "").strip()
    if not banco_url:
        avisos.append(
            "SEM BANCO: PROTOCOL_DATABASE_URL não está definida. As leituras "
            "de dado nominal NÃO são registradas, e entidade real é recusada "
            "por isso — só demonstração é atendida."
        )

    email_de_quem_opera = amb.get("PROTOCOL_EMAIL_DE_QUEM_OPERA", "").strip()
    if email_de_quem_opera:
        from .validacao import EMAIL

        if not EMAIL.match(email_de_quem_opera):
            # NA SUBIDA, e não no dia em que o primeiro pedido não chegar.
            raise ConfiguracaoInvalida(
                f"PROTOCOL_EMAIL_DE_QUEM_OPERA={email_de_quem_opera!r} não "
                f"é um endereço de e-mail."
            )
    else:
        avisos.append(
            "PROTOCOL_EMAIL_DE_QUEM_OPERA está vazia: os pedidos de troca "
            "de e-mail que a planilha de um sindicato deixar NÃO avisam "
            "ninguém — ficam só no log, esperando alguém olhar."
        )

    portal_estatico = amb.get("PROTOCOL_PORTAL_ESTATICO", "").strip()
    if portal_estatico and not (
            pathlib.Path(portal_estatico) / "index.html").is_file():
        raise ConfiguracaoInvalida(
            f"PROTOCOL_PORTAL_ESTATICO={portal_estatico!r} não tem um "
            f"index.html. É a pasta do portal COMPILADO (`vite build`)."
        )

    cfg = Config(
        portal_estatico=portal_estatico,
        email_de_quem_opera=email_de_quem_opera,
        agendar=amb.get("PROTOCOL_AGENDAR", "1") != "0",
        portal=amb.get("PROTOCOL_PORTAL", "").strip(),
        banco_url=banco_url,
        regiao=regiao,
        raiz=raiz,
        segredo=segredo,
        modo_ensaio=modo_ensaio,
        origens=origens,
        proxies_confiaveis=proxies_confiaveis,
        cabecalho_do_cliente=cabecalho_do_cliente.lower(),
        smtp_host=amb.get("PROTOCOL_SMTP_HOST", "").strip(),
        smtp_porta=smtp_porta,
        smtp_usuario=amb.get("PROTOCOL_SMTP_USUARIO", "").strip(),
        smtp_senha=amb.get("PROTOCOL_SMTP_SENHA", ""),
        smtp_remetente=amb.get("PROTOCOL_SMTP_REMETENTE", "").strip(),
        chave_do_monitor=chave_do_monitor,
        teto_do_pacote=teto_do_pacote,
        emissoes_por_cpf_hora=_inteiro(
            "PROTOCOL_EMISSOES_POR_CPF_HORA", EMISSOES_POR_CPF_HORA
        ),
        emissoes_por_origem_hora=_inteiro(
            "PROTOCOL_EMISSOES_POR_ORIGEM_HORA", EMISSOES_POR_ORIGEM_HORA
        ),
        emails_por_segundo=_inteiro("PROTOCOL_EMAILS_POR_SEGUNDO", 2),
        semente_demo=amb.get("PROTOCOL_SEMENTE_DEMO", "") == "1",
        categorias_da_demonstracao=amb.get(
            "PROTOCOL_CATEGORIAS_DA_DEMONSTRACAO", "").strip(),
        avisos=tuple(avisos),
    )

    if cfg.categorias_da_demonstracao:
        # FALHA NA SUBIDA, e não no primeiro pedido: um servidor de verdade
        # com o catálogo fictício apontado diria PODE por uma ação inventada.
        from nucleo import entendimentos
        try:
            entendimentos.do_ambiente(None, cfg.ambiente_do_catalogo)
        except entendimentos.ErroDeCatalogo as e:
            raise ConfiguracaoInvalida(
                f"PROTOCOL_CATEGORIAS_DA_DEMONSTRACAO não pode ser usada "
                f"assim: {e}"
            ) from None

    if not cfg.tem_remetente and not modo_ensaio:
        raise ConfiguracaoInvalida(
            "Sem PROTOCOL_SMTP_HOST e PROTOCOL_SMTP_REMETENTE o servidor não "
            "tem como entregar o código de acesso, e um portão que não entrega "
            "código é um portão fechado para todo mundo. Configure o envio, ou "
            "suba em PROTOCOL_MODO_ENSAIO=1 para testar sem gente de verdade."
        )

    return cfg
