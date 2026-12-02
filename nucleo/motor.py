"""
O motor do veredicto: dada uma pessoa, o que ela pode fazer.

É A CAIXA 3 DO MAPA, e é o produto. Entra o que se sabe da pessoa; sai a
lista do que ela pode **executar** e do que ela pode **ajuizar**, com o
motivo de cada "não" e o que falta em cada "não sei".

A REGRA QUE ORGANIZA TUDO, e dela decorre o desenho inteiro:

    EXECUTAR EXIGE TÍTULO. AJUIZAR NÃO.

Título é sentença transitada em nome da pessoa, ou ação coletiva em que ela
é substituída. Sem título não há o que executar, por melhor que seja a tese
— e dizer "você pode executar" para quem tem só a tese cria expectativa de
dinheiro em gente aposentada. Esse erro não se conserta com atualização de
software, e por isso ele é a primeira coisa testada.

TRÊS VEREDICTOS, E A ASSIMETRIA É DELIBERADA:

    PODE      vai para homologação de advogado, e só depois para a pessoa
    NAO_PODE  resposta: sabe-se que não cabe. Custa pouco se errado
    FALTA     lacuna: NÃO é "provavelmente pode". Custa caro se errado

`FALTA` nunca vira `PODE` por falta de informação. É a mesma assimetria de
`elegibilidade.py`, de onde este módulo herda a postura: a dúvida não
resolve a favor de litigar.

E a trava que vem de fora do código: entendimento com `homologado = "N"` não
produz permissão nenhuma. O motor prepara; quem assina é gente.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import entendimentos as ent
from . import pendencia
from . import valor as mod_valor
from . import participacao as part
from .dito import ambos, dito, exigir, nao_homologado

EXECUTAR = ent.EXECUTAR
AJUIZAR = ent.AJUIZAR

PODE = "PODE"
NAO_PODE = "NAO_PODE"
FALTA = "FALTA"


@dataclass(frozen=True)
class Fatos:
    """O que se sabe da pessoa.

    `None` é estado de primeira classe e significa **não se sabe** — não
    significa "não". A diferença é o que separa `FALTA` de `NAO_PODE`, e
    tratá-las igual faria o sistema afirmar coisas sobre quem não respondeu.
    """

    cpf: str = ""
    nome: str = ""
    cargo: str = ""
    situacao: str = ""
    data_ingresso: str = ""
    data_aposentadoria: str = ""

    #: O período de filiação, em AAAA-MM. Vem dos comprovantes de
    #: contribuição, e é ele que decide DE QUAIS AÇÕES a pessoa faz parte.
    #: `filiado_ate` vazio é resposta: ainda filiada.
    filiado_desde: str = ""
    filiado_ate: str = ""

    #: Tem sentença transitada em nome dela, ou é substituída em coletiva?
    tem_titulo: bool | None = None
    #: QUAIS DOCUMENTOS ELA JÁ ENTREGOU, por tipo (`sentenca`,
    #: `certidao_transito`, `contribuicao`). Não diz o que eles contêm — diz
    #: que chegaram.
    #:
    #: Existe porque a pendência muda de dono. Sem isto, "falta a sentença"
    #: aparecia para toda a base, inclusive para quem já tinha mandado a
    #: dela — e, no painel do sindicato, isso vira um número falso dito a um
    #: diretor. Quem já entregou está esperando leitura, não providência.
    documentos_entregues: tuple[str, ...] = ()
    #: Consta do rol de substituídos? É a resposta SEM AÇÃO, e só vale
    #: quando não há resposta para a ação em `rol_das_acoes`.
    no_rol: bool | None = None
    #: (id da ação, consta do rol DELA?) — o que saiu dos róis que o
    #: SINDICATO enviou (`servidor/substituidos.py`). O rol é documento de
    #: uma ação; `no_rol`, sozinho, respondia por todas.
    rol_das_acoes: tuple[tuple[str, bool], ...] = ()
    #: Já executou este título antes, por nós ou por terceiro?
    ja_executou: bool | None = None
    #: `ja_executou` veio de base conferida, ou da resposta da própria
    #: pessoa? Importa porque "não executei" dito por ela não é a base: se
    #: estiver errado, executar de novo cria dois processos para a mesma
    #: dívida. A resposta dela conta, e vai junto uma nota dizendo que foi
    #: declarada — aceitar calado transformaria autodeclaração em fato.
    ja_executou_conferido: bool = False
    #: Já tem ação própria sobre o mesmo objeto?
    tem_acao_propria: bool | None = None
    #: A FICHA FINANCEIRA: (competência AAAA-MM, base de cálculo), do que o
    #: SINDICATO enviou (`servidor/fichas.py`). Vazia é o estado normal, e
    #: quer dizer que não há do que tirar percentual — a conta recusa. Mês
    #: que não está aqui NÃO é zero: é mês sem base, e impede o total.
    bases: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Oportunidade:
    """Uma coisa que esta pessoa pode — ou não — fazer."""

    trilha: str
    referencia: str
    rotulo: str
    veredicto: str
    #: A categoria a que esta oportunidade pertence. A tela do filiado e o
    #: painel do sindicato precisam dela para não misturar carreiras quando a
    #: entidade representa mais de uma.
    categoria: str = ""
    motivos: tuple[str, ...] = ()
    #: O que falta, e DE QUEM é cada coisa — `nucleo/pendencia.py`. Sem o
    #: dono, a tela do filiado volta a ser um saco único de pendências, e um
    #: saco único é o que gera a ligação.
    falta: tuple[pendencia.Falta, ...] = ()
    #: A interseção entre a filiação e o período da ação. É dela que o valor
    #: sai depois — sem ela, quem for calcular refaz a conta do zero.
    periodo_inicio: str = ""
    periodo_fim: str = ""
    fonte: str = ""
    #: Observações que não decidem nada mas quem confere precisa ler.
    notas: tuple[str, ...] = ()
    #: QUANTO, quando dá para dizer — e, hoje, quase sempre a recusa de
    #: dizer. Só na trilha EXECUTAR: ajuizar não tem parcela a apurar antes
    #: de haver decisão.
    apuracao: "mod_valor.Apuracao | None" = None
    #: O que falta para saber QUANTO — e isto é SEPARADO de `falta`.
    #:
    #: A distinção custou um teste vermelho para aparecer, e é do produto, não
    #: do código: **"pode executar" não depende de saber quanto**. Pode
    #: executar é sobre título e legitimidade; o valor se apura depois, no
    #: próprio processo. Misturar as duas faria ninguém poder executar nada
    #: até a ficha financeira de cada pessoa estar em mãos — o que é errado
    #: em juízo e inútil como produto.
    falta_para_valor: tuple[pendencia.Falta, ...] = ()

    def __post_init__(self) -> None:
        # Nenhuma frase sai daqui com um leitor só: ver `nucleo/dito.py`.
        for frase in (*self.motivos, *self.notas):
            exigir(frase, "Oportunidade")

    def __bool__(self) -> bool:
        return self.veredicto == PODE

    @property
    def meses(self) -> int:
        """Meses de participação. A base do cálculo, quando ele existir."""
        if not (self.periodo_inicio and self.periodo_fim):
            return 0
        ai, mi = (int(x) for x in self.periodo_inicio.split("-"))
        af, mf = (int(x) for x in self.periodo_fim.split("-"))
        return (af - ai) * 12 + (mf - mi) + 1


@dataclass
class _Juizo:
    """Acumula motivos e decide pelo pior estado encontrado."""

    motivos: list[str] = field(default_factory=list)
    falta: list[pendencia.Falta] = field(default_factory=list)
    notas: list[str] = field(default_factory=list)
    impedido: bool = False

    # TODA FRASE ENTRA COM OS DOIS LEITORES (`nucleo/dito.py`), e é aqui que
    # isso é cobrado: texto cru levanta. Sem a cobrança, a frase nova escrita
    # só em terceira pessoa chegaria à tela do filiado como "esta pessoa…".

    def impede(self, motivo: str) -> None:
        self.impedido = True
        self.motivo(motivo)

    def motivo(self, texto: str) -> None:
        """NÃO REPETE. `participacao` e `_homologacao` conferem a mesma
        homologação, de propósito — cinto e suspensório. Mas a pessoa não tem
        de ler a mesma pendência duas vezes, e lista com item repetido parece
        defeito de quem escreveu, não zelo."""
        exigir(texto, "motivo")
        if texto not in self.motivos:
            self.motivos.append(texto)

    def falta_saber(self, quem: str, o_que: str, motivo: str,
                    onde: str = "") -> None:
        """`quem` não tem padrão de propósito: quem escreve a falta sabe de
        quem ela é, e um padrão silencioso poria tudo no mesmo dono."""
        nova = pendencia.Falta(quem, o_que, onde)
        if nova not in self.falta:
            self.falta.append(nova)
        self.motivo(motivo)

    def nota(self, texto: str) -> None:
        exigir(texto, "nota")
        if texto not in self.notas:
            self.notas.append(texto)

    @property
    def veredicto(self) -> str:
        # NAO_PODE vence FALTA: é resposta, não lacuna. Quem não pode por um
        # motivo conhecido não deve aparecer como "faltam documentos".
        if self.impedido:
            return NAO_PODE
        if self.falta:
            return FALTA
        return PODE


def _homologacao(item, juizo: _Juizo) -> None:
    if not item.esta_homologado:
        rotulo = getattr(item, "rotulo", item.id)
        juizo.falta_saber(
            pendencia.CONFERENCIA,
            f"a homologação de {rotulo} por advogado",
            nao_homologado(rotulo),
        )


def _avaliar_executar(
    fatos: Fatos, acao: ent.AcaoColetiva, catalogo: ent.Catalogo
) -> Oportunidade:
    """Pode executar esta ação coletiva?

    A PRIMEIRA PERGUNTA NÃO É "TEM TÍTULO?", É "FAZ PARTE DESTA AÇÃO?".
    Antes o motor perguntava pelo título a todo mundo, para toda ação do
    catálogo — e um Analista Tributário com sentença na mão apareceria como
    apto a executar uma ação de Auditores-Fiscais. Participação vem antes, e
    quem não participa não executa por mais título que tenha.
    """
    j = _Juizo()

    quem = part.Filiado(
        cpf=fatos.cpf,
        cargo=fatos.cargo,
        situacao=fatos.situacao,
        filiado_desde=fatos.filiado_desde,
        filiado_ate=fatos.filiado_ate,
        no_rol=fatos.no_rol,
        rol_das_acoes=fatos.rol_das_acoes,
    )
    faz_parte = part.cruzar(quem, acao, catalogo)
    no_rol = quem.consta_do_rol(acao.id)

    if faz_parte.estado == part.NAO_PARTICIPA:
        # Resposta, não lacuna: não adianta perguntar o resto.
        return Oportunidade(
            trilha=EXECUTAR,
            referencia=acao.id,
            rotulo=f"Executar: {acao.rotulo}",
            categoria=acao.categoria,
            veredicto=NAO_PODE,
            motivos=faz_parte.motivos,
            fonte=acao.fonte,
        )

    if faz_parte.estado == part.INDETERMINADO:
        for falta in faz_parte.falta:
            if falta not in j.falta:
                j.falta.append(falta)
        for motivo in faz_parte.motivos:
            j.motivo(motivo)

    _homologacao(acao, j)

    # 1. O TÍTULO, e ele vem antes de tudo. Sem título não há execução, e
    #    nenhuma das perguntas seguintes muda isso.
    if fatos.tem_titulo is False:
        j.impede(ambos(
            "não há título a executar: execução cobra o que uma decisão já "
            "determinou, e sem sentença transitada não há o que cobrar"
        ))
    elif fatos.tem_titulo is None:
        if "sentenca" in fatos.documentos_entregues:
            # Chegou e ainda não foi lida, ou foi lida e não deu para
            # concluir. Nos dois casos a pessoa já fez a parte dela.
            j.falta_saber(
                pendencia.CONFERENCIA,
                "a leitura da sentença já entregue",
                dito(
                    "a sentença foi entregue e ainda não se pôde concluir se "
                    "há título. Sem essa resposta não dá para dizer que pode "
                    "executar",
                    "a sua sentença foi entregue e ainda não deu para "
                    "concluir se há título. Sem essa resposta não dá para "
                    "dizer que você pode executar",
                ),
            )
        else:
            j.falta_saber(
                pendencia.VOCE,
                "a sentença e a certidão de trânsito em julgado",
                dito(
                    "não se sabe se há título. Sem essa resposta não dá para "
                    "dizer que pode executar",
                    "não sabemos se você tem título. Sem essa resposta não "
                    "dá para dizer que você pode executar",
                ),
            )

    if not acao.transitada:
        j.falta_saber(
            pendencia.CONFERENCIA,
            f"o trânsito em julgado de {acao.rotulo}",
            ambos(f"{acao.rotulo}: a ação coletiva não consta como "
                  f"transitada em julgado"),
        )

    # 2. O ROL. `participacao` já barrou quem está fora do rol de uma ação
    #    que o EXIGE. O que resta aqui é o Tema 1.302, que pende sobre a
    #    legitimidade de quem está fora do rol mesmo quando a ação não o
    #    exige expressamente.
    pendentes = [
        e for e in catalogo.por_efeito("legitimidade_fora_do_rol_indeterminada")
        if e.esta_homologado and e.pendente
    ]
    if no_rol is not None and any(a == acao.id for a, _ in fatos.rol_das_acoes):
        # DE ONDE VEIO A RESPOSTA. O rol entrou por um arquivo que o
        # sindicato enviou, e ninguém o conferiu contra os autos. A resposta
        # conta — e quem assina lê que ela é declarada, pela mesma razão do
        # "não executei" dito pela própria pessoa.
        j.nota(ambos(
            f"a resposta sobre o rol de {acao.rotulo} veio de um arquivo "
            f"ENVIADO pelo sindicato, não conferido contra os autos"
        ))
    if no_rol is False:
        if pendentes:
            tema = pendentes[0]
            suspensao = (
                " Há suspensão nacional de processos sobre a matéria."
                if tema.suspensao_nacional else ""
            )
            j.falta_saber(
                # Nem nós podemos nada: é o STJ que decide. Dizer isso é
                # resposta completa, e nenhum telefonema a melhora.
                pendencia.TRIBUNAL,
                f"o julgamento do {tema.rotulo}",
                dito(
                    f"esta pessoa está FORA do rol de substituídos, e o "
                    f"{tema.rotulo} — que decide exatamente se quem está "
                    f"fora do rol pode executar — ainda não foi julgado."
                    f"{suspensao} Protocolar agora é apostar com o processo "
                    f"dela",
                    f"o seu nome está FORA do rol de substituídos, e o "
                    f"{tema.rotulo} — que decide exatamente se quem está "
                    f"fora do rol pode executar — ainda não foi julgado."
                    f"{suspensao} Entrar com a execução agora seria apostar "
                    f"com o seu processo",
                ),
            )
        else:
            j.impede(dito(
                "esta pessoa não consta do rol de substituídos da ação "
                "coletiva, e há decisões extinguindo execução por "
                "ilegitimidade nesse caso",
                "o seu nome não consta do rol de substituídos da ação "
                "coletiva, e há decisões extinguindo execução por "
                "ilegitimidade nesse caso",
            ))
    elif no_rol is None:
        j.falta_saber(
            pendencia.CONFERENCIA,
            # O MESMO TEXTO de `participacao`, com o nome da ação: "da ação
            # coletiva" não diz qual, e com duas no catálogo o gestor não
            # sabe que lista procurar.
            f"o rol de substituídos de {acao.rotulo}",
            dito(
                f"{acao.rotulo}: não se sabe se esta pessoa consta do rol",
                f"{acao.rotulo}: ainda não sabemos se o seu nome consta do "
                f"rol",
            ),
            onde=pendencia.NO_ROL,
        )

    # 3. EXECUÇÃO PRÉVIA. Executar duas vezes cria dois processos para a
    #    mesma dívida, e o erro só aparece semanas depois.
    if fatos.ja_executou is True:
        j.impede(dito(
            "esta pessoa já executou este título — executar de novo criaria "
            "dois processos para a mesma dívida",
            "você já executou este título — executar de novo criaria dois "
            "processos para a mesma dívida",
        ))
    elif fatos.ja_executou is False and not fatos.ja_executou_conferido:
        # A resposta conta, e a nota diz de onde ela veio. Sem a nota, a
        # autodeclaração entra no lugar da base — e quem assina depois não
        # tem como saber que entrou.
        j.nota(dito(
            "a resposta de que não houve execução anterior foi DECLARADA "
            "pela pessoa, não conferida contra base de execuções",
            "a resposta de que não houve execução anterior foi DECLARADA "
            "por você, não conferida contra base de execuções",
        ))
    elif fatos.ja_executou is None:
        j.falta_saber(
            pendencia.CONFERENCIA,
            "a base de execuções já ajuizadas",
            dito(
                "não é possível afirmar que não há execução em curso para "
                "este CPF",
                "não é possível afirmar que não há execução em curso em seu "
                "nome",
            ),
        )

    # 4. QUANTO. A prescrição corta o período ANTES de qualquer soma: somar
    #    primeiro e cortar depois produziria, no caminho, um total que inclui
    #    parcela prescrita — e alguém leria esse número.
    #
    #    Hoje isto quase sempre RECUSA, e a recusa é o produto: ela nomeia a
    #    data de ajuizamento da coletiva e a ficha financeira, que são
    #    exatamente o que falta para o valor existir. Como a recusa vem com
    #    dono, ela aparece sozinha na tela do filiado e vira gargalo no
    #    painel do sindicato — e um gargalo que segura a base inteira é a
    #    informação mais útil que o painel pode dar.
    periodo = mod_valor.periodo_apuravel(
        faz_parte.inicio, faz_parte.fim, acao.ajuizada_em
    )
    # A VERBA VEM DO CATÁLOGO, onde o advogado a confere, e a FICHA vem dos
    # fatos da pessoa. Sem verba declarada para a ação, entra uma vazia e
    # não homologada: a recusa continua nomeando o que falta.
    apuracao = mod_valor.apurar(
        periodo,
        catalogo.verba_de(acao.id)
        or mod_valor.Verba(id=acao.id, fonte=acao.fonte),
        bases=dict(fatos.bases),
    )
    if periodo.meses_prescritos:
        j.nota(dito(
            f"{periodo.meses_prescritos} mês(es) do período de participação "
            f"já prescreveram e não entram na conta",
            f"{periodo.meses_prescritos} mês(es) do seu período de "
            f"participação já prescreveram e não entram na conta",
        ))

    # 5. LIQUIDAÇÃO. Não decide se pode; decide COMO se faz. Nota, não trava.
    for e in catalogo.por_efeito("dispensa_liquidacao_se_calculo_aritmetico"):
        if e.esta_homologado and not e.pendente:
            j.nota(dito(
                f"{e.rotulo}: dispensa a liquidação prévia quando a pessoa "
                f"comprova documentalmente o enquadramento e o crédito sai "
                f"por cálculo aritmético simples",
                f"{e.rotulo}: dispensa a liquidação prévia quando você "
                f"comprova com documentos o enquadramento e o crédito sai "
                f"por cálculo aritmético simples",
            ))

    return Oportunidade(
        trilha=EXECUTAR,
        referencia=acao.id,
        rotulo=f"Executar: {acao.rotulo}",
        categoria=acao.categoria,
        veredicto=j.veredicto,
        motivos=tuple(j.motivos),
        falta=tuple(j.falta),
        periodo_inicio=faz_parte.inicio,
        periodo_fim=faz_parte.fim,
        fonte=acao.fonte,
        notas=tuple(j.notas),
        apuracao=apuracao,
        falta_para_valor=apuracao.falta,
    )


def _condicoes(fatos: Fatos, e: ent.Entendimento, j: _Juizo) -> None:
    """As condições do tema que a máquina confere contra o cadastro.

    TRÊS RESPOSTAS, e a do meio é a que importa:

        cumpre              -> nada: segue
        o dado FALTA        -> FALTA, com dono. Não sabemos — e não saber
                               não é "pode" nem "não pode"
        não cumpre          -> NAO_PODE, com o motivo. É resposta

    PENSIONISTA E DATA DE APOSENTADORIA: a data que conta é a do instituidor
    da pensão, que o cadastro não traz. Não é a pessoa que responde sozinha:
    vai para conferência.
    """
    rotulo = e.rotulo
    for chave, valor in e.condicoes:
        if chave == "situacao":
            aceitas = [s.strip() for s in valor.split(",") if s.strip()]
            dela = fatos.situacao.strip()
            if not dela:
                j.falta_saber(
                    pendencia.VOCE,
                    "a situação (ativo, aposentado ou pensionista)",
                    dito(
                        f"{rotulo} vale para {' ou '.join(aceitas)}, e a "
                        f"situação da pessoa não está no cadastro",
                        f"{rotulo} vale para {' ou '.join(aceitas)}, e a "
                        f"sua situação não está no cadastro",
                    ))
            elif dela not in aceitas:
                j.impede(dito(
                    f"{rotulo} vale para {' ou '.join(aceitas)}, e a pessoa "
                    f"consta como {dela}",
                    f"{rotulo} vale para {' ou '.join(aceitas)}, e você "
                    f"consta como {dela}",
                ))
            continue
        o_que, limite = chave.rsplit("_", 1)
        dia = f"{valor[8:10]}/{valor[5:7]}/{valor[:4]}"
        if o_que == "aposentadoria":
            nome, dela = "a data da aposentadoria", fatos.data_aposentadoria
            if fatos.situacao.strip() == "ativo":
                j.impede(dito(
                    f"{rotulo} é para quem já se aposentou, e a pessoa "
                    f"consta como ativa",
                    f"{rotulo} é para quem já se aposentou, e você consta "
                    f"como ativo",
                ))
                continue
            if fatos.situacao.strip() == "pensionista":
                j.falta_saber(
                    pendencia.CONFERENCIA,
                    "a data da aposentadoria de quem instituiu a pensão",
                    dito(
                        f"{rotulo} depende da data da aposentadoria, e para "
                        f"pensionista a data é a de quem instituiu a pensão",
                        f"{rotulo} depende da data da aposentadoria, e no "
                        f"seu caso a data é a de quem instituiu a pensão",
                    ))
                continue
        else:
            nome, dela = "a data de ingresso no cargo", fatos.data_ingresso
        if not ent.data_valida(dela.strip()):
            j.falta_saber(
                pendencia.VOCE, nome,
                dito(
                    f"{rotulo} depende de {nome}, que não está no cadastro",
                    f"{rotulo} depende de {nome}, que não está no seu "
                    f"cadastro",
                ))
            continue
        fora = dela > valor if limite == "ate" else dela < valor
        if fora:
            quando = "até" if limite == "ate" else "a partir de"
            verbo = ("aposentou-se" if o_que == "aposentadoria"
                     else "ingressou")
            j.impede(dito(
                f"{rotulo} é para quem {verbo} {quando} {dia}, e a data da "
                f"pessoa é {dela[8:10]}/{dela[5:7]}/{dela[:4]}",
                f"{rotulo} é para quem {verbo} {quando} {dia}, e a sua data "
                f"é {dela[8:10]}/{dela[5:7]}/{dela[:4]}",
            ))


def _avaliar_ajuizar(
    fatos: Fatos, e: ent.Entendimento, catalogo: ent.Catalogo
) -> Oportunidade:
    """Pode entrar com ação nova, com base neste entendimento?

    A PRIMEIRA PERGUNTA É A CARREIRA, e não era — este era o buraco que a
    divisão do catálogo por categoria abriu à vista. Enquanto o catálogo
    tinha uma categoria só, a categoria era implícita e esta função podia
    ignorá-la. Com dois sindicatos de carreiras diferentes no mesmo catálogo,
    ignorá-la é oferecer a tese de uma carreira a quem é de outra — e, com os
    critérios preenchidos, oferecer como PODE.

    A mesma assimetria da trilha EXECUTAR, pelos mesmos dois motivos:

        carreira conhecida e DIFERENTE  ->  NAO_PODE. É resposta.
        carreira não reconhecida        ->  FALTA. Pode ser a mesma carreira
                                            escrita de outro jeito.
    """
    j = _Juizo()

    da_pessoa = catalogo.categoria_do_cargo(fatos.cargo)
    if da_pessoa is not None and e.categoria and da_pessoa != e.categoria:
        return Oportunidade(
            trilha=AJUIZAR,
            referencia=e.id,
            rotulo=f"Ajuizar: {e.rotulo}",
            categoria=e.categoria,
            veredicto=NAO_PODE,
            motivos=(
                dito(
                    f"{e.rotulo} é da categoria {e.categoria!r}, e o cargo "
                    f"informado é de outra carreira ({fatos.cargo})",
                    f"{e.rotulo} é da categoria {e.categoria!r}, e o cargo "
                    f"que você informou é de outra carreira ({fatos.cargo})",
                ),
            ),
            fonte=e.fonte,
        )
    if da_pessoa is None:
        # A mesma assimetria de `participacao`: cargo em branco é tarefa da
        # pessoa; cargo que a nossa tabela não conhece é tarefa nossa.
        if fatos.cargo.strip():
            j.falta_saber(
                pendencia.CONFERENCIA,
                "a conferência da carreira informada",
                dito(
                    f"o cargo {fatos.cargo!r} não foi reconhecido, e é ele "
                    f"que diz se este entendimento é da carreira dela",
                    f"o cargo que você informou ({fatos.cargo}) não foi "
                    f"reconhecido, e é ele que diz se este entendimento é "
                    f"da sua carreira",
                ),
            )
        else:
            j.falta_saber(
                pendencia.VOCE,
                "o cargo, que é o que define a categoria",
                dito(
                    "a pessoa não informou o cargo, e é ele que define a "
                    "categoria",
                    "você não informou o cargo, e é ele que define a "
                    "categoria",
                ),
            )

    _condicoes(fatos, e, j)
    _homologacao(e, j)

    if e.pendente:
        j.falta_saber(
            pendencia.TRIBUNAL,
            f"o julgamento do {e.rotulo}",
            ambos(f"{e.rotulo} ainda não tem tese fixada — não há "
                  f"entendimento firmado em que apoiar a ação"),
        )

    # Quem já tem ação própria sobre o mesmo objeto não entra de novo.
    if fatos.tem_acao_propria is True:
        j.impede(dito(
            "esta pessoa já tem ação própria sobre o mesmo objeto; ajuizar "
            "de novo é litispendência",
            "você já tem ação própria sobre o mesmo objeto; ajuizar de novo "
            "é litispendência",
        ))
    elif fatos.tem_acao_propria is None:
        j.falta_saber(
            pendencia.VOCE,
            "saber se já existe ação própria sobre o mesmo assunto",
            dito(
                "não se sabe se já existe ação própria",
                "não sabemos se você já tem ação própria sobre o mesmo "
                "assunto",
            ),
        )

    # Os critérios objetivos do entendimento. Enquanto o catálogo não os
    # traz, não há como afirmar enquadramento — e não afirmar é o certo.
    if not e.criterios:
        j.falta_saber(
            pendencia.CONFERENCIA,
            f"os critérios objetivos de enquadramento no {e.rotulo}",
            dito(
                f"{e.rotulo}: o catálogo não traz critério algum, então não "
                f"há como dizer que esta pessoa se enquadra",
                f"{e.rotulo}: o catálogo não traz critério algum, então não "
                f"há como dizer que você se enquadra",
            ),
        )
    else:
        j.nota(ambos(
            f"{e.rotulo}: enquadramento a conferir contra "
            + "; ".join(e.criterios)
        ))

    return Oportunidade(
        trilha=AJUIZAR,
        referencia=e.id,
        rotulo=f"Ajuizar: {e.rotulo}",
        categoria=e.categoria,
        veredicto=j.veredicto,
        motivos=tuple(j.motivos),
        falta=tuple(j.falta),
        fonte=e.fonte,
        notas=tuple(j.notas),
    )


def avaliar(fatos: Fatos, catalogo: ent.Catalogo) -> list[Oportunidade]:
    """Tudo o que esta pessoa pode — ou não — fazer, nas duas trilhas.

    Devolve SEMPRE a lista inteira, inclusive os "não pode": o SINDICATO
    precisa saber por que alguém ficou de fora tanto quanto precisa saber
    quem entrou. Lista só com os "pode" esconde o trabalho de corrigir
    cadastro, que é metade do produto.

    A ordem é a da leitura: primeiro quem pode, depois quem falta algo,
    depois quem não pode.
    """
    achadas: list[Oportunidade] = []

    for acao in catalogo.acoes:
        achadas.append(_avaliar_executar(fatos, acao, catalogo))

    for e in catalogo.entendimentos:
        if e.trilha in (AJUIZAR, ent.AMBAS):
            achadas.append(_avaliar_ajuizar(fatos, e, catalogo))

    ordem = {PODE: 0, FALTA: 1, NAO_PODE: 2}
    return sorted(achadas, key=lambda o: (ordem[o.veredicto], o.referencia))
