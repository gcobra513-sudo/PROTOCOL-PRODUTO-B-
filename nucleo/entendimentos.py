"""
O catálogo de entendimentos — as regras que o motor lê.

NÃO É UM FICHÁRIO. Cada entrada declara um `efeito`, e é o efeito que o motor
aplica. Uma lista de temas para leitura humana não seria software; seria um
documento com sintaxe de configuração.

A TRAVA: `homologado = "N"` em tudo que não passou por advogado, e entrada
não homologada **não produz permissão**. O motor prepara; quem assina é
gente. É a mesma disciplina de `titulos.py`, pelo mesmo motivo: uma
afirmação sobre o direito de alguém, feita por software sem revisão, é uma
afirmação que ninguém assinou.

A AUTÓPSIA recusa entrada que diria algo sem ter de onde: homologada sem
fonte, efeito que o motor não conhece, trilha inventada. Fail-closed — uma
entrada defeituosa não entra no catálogo em silêncio.

UM ARQUIVO POR CATEGORIA, e é a divisão que faz o produto atender mais de um
sindicato. Era um arquivo único com `categoria` no topo: funciona para um
contrato, e com dois sindicatos de categorias diferentes passa a avaliar o
filiado de um contra as ações do outro. Agora cada arquivo de
`config/categorias/` é o catálogo DE UMA categoria, o nome do arquivo é o
slug, e a entidade declara quais categorias contratou.

A TABELA DE GRAFIAS DE CARGO MORA AQUI, no `cargos` de cada arquivo, e não em
Python. Enquanto morasse no código, acrescentar categoria era mexer no
código — e é assim que a tabela para de crescer e todo mundo de uma carreira
nova vira INDETERMINADO para sempre.
"""
from __future__ import annotations

import hashlib
import re
import os
import tomllib
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import valor as mod_valor

#: As duas trilhas. "ambas" existe para entendimento que vale nas duas —
#: prescrição, por exemplo, corre tanto para quem executa quanto para quem
#: ajuíza.
EXECUTAR = "executar"
AJUIZAR = "ajuizar"
AMBAS = "ambas"
TRILHAS = (EXECUTAR, AJUIZAR, AMBAS)

#: Efeitos que o motor sabe aplicar. Efeito fora desta lista é erro de
#: catálogo, não comportamento silencioso: alguém escreveu uma regra que
#: ninguém lê, e descobrir isso quando o veredicto sair errado é tarde.
EFEITOS = (
    "dispensa_liquidacao_se_calculo_aritmetico",
    "legitimidade_fora_do_rol_indeterminada",
    "coisa_julgada_alcanca_a_categoria",
    "prazo_prescricional",
    "limite_a_rescisoria_contra_titulo",
)

#: AS CONDIÇÕES QUE O MOTOR SABE APLICAR A UMA PESSOA. Lista fechada: cada
#: chave é um dado do cadastro, e condição que o motor não lê seria regra
#: que ninguém aplica. Decidido em 02/12/2026.
SITUACOES_DA_PESSOA = ("ativo", "aposentado", "pensionista")
CONDICOES_DE_DATA = {
    "ingresso_desde": "ingressou a partir de {dia}",
    "ingresso_ate": "ingressou até {dia}",
    "aposentadoria_desde": "aposentou-se a partir de {dia}",
    "aposentadoria_ate": "aposentou-se até {dia}",
}
CONDICOES = ("situacao", *CONDICOES_DE_DATA)
_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def data_valida(valor: str) -> bool:
    if not _DATA.match(valor or ""):
        return False
    try:
        date.fromisoformat(valor)
    except ValueError:
        return False
    return True


def _dia_dito(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}"


def condicoes_ditas(e: "Entendimento") -> tuple[str, ...]:
    """As condições, como uma pessoa lê."""
    ditas = []
    for chave, valor in e.condicoes:
        if chave == "situacao":
            quem = [s.strip() for s in valor.split(",") if s.strip()]
            ditas.append("vale para: " + " ou ".join(quem))
        elif chave in CONDICOES_DE_DATA:
            ditas.append(CONDICOES_DE_DATA[chave].format(dia=_dia_dito(valor)))
    return tuple(ditas)


def _conferir_condicoes(e: "Entendimento") -> list[str]:
    erros: list[str] = []
    vistas: dict[str, str] = {}
    for par in e.condicoes:
        if not (isinstance(par, tuple) and len(par) == 2):
            erros.append(f"{e.id}: condição fora da forma")
            continue
        chave, valor = par
        if chave not in CONDICOES or chave in vistas:
            erros.append(f"{e.id}: condição {chave!r} não é aplicada pelo "
                         f"motor, ou veio repetida")
            continue
        vistas[chave] = valor
        if chave == "situacao":
            quem = [s.strip() for s in str(valor).split(",")]
            if not valor or any(s not in SITUACOES_DA_PESSOA for s in quem) \
                    or len(set(quem)) != len(quem):
                erros.append(f"{e.id}: situação {valor!r} não é uma de "
                             f"{' / '.join(SITUACOES_DA_PESSOA)}")
        elif not data_valida(str(valor)):
            erros.append(f"{e.id}: {chave} não é uma data (AAAA-MM-DD)")
    for o_que in ("ingresso", "aposentadoria"):
        desde, ate = vistas.get(f"{o_que}_desde"), vistas.get(f"{o_que}_ate")
        if desde and ate and data_valida(desde) and data_valida(ate) \
                and desde > ate:
            erros.append(f"{e.id}: o intervalo de {o_que} termina antes de "
                         f"começar")
    return erros


#: Situações em que um entendimento pode estar.
SITUACOES = ("afetado", "julgado", "transitado", "a_conferir")


#: Onde os catálogos de categoria moram. Mesma postura de
#: `cadastro.CONTRATO`: o caminho é do repositório, não de configuração —
#: catálogo é código revisado, não ajuste de ambiente.
PASTA_PADRAO = Path(__file__).resolve().parent.parent / "config" / "categorias"


class ErroDeCatalogo(ValueError):
    """Defeito no catálogo. Nominal, para virar motivo legível."""


@dataclass(frozen=True)
class Entendimento:
    id: str
    #: De quem este entendimento fala. Preenchido pelo arquivo que o contém,
    #: não entrada por entrada. É o que permite ao motor recusar uma tese de
    #: outra carreira em vez de oferecê-la a quem passar.
    categoria: str = ""
    tribunal: str = ""
    tema: str = ""
    recursos: tuple[str, ...] = ()
    #: Número CNJ do recurso representativo. VAZIO = não monitorável, e o
    #: motor diz isso em vez de fingir que acompanha. O STJ publica
    #: "REsp 2.146.834/AP", que é número de registro; o DataJud só aceita
    #: número CNJ, e o registro do STJ no DataJud não traz o do REsp.
    numero_cnj: str = ""
    relator: str = ""
    orgao: str = ""
    situacao: str = "a_conferir"
    julgado_em: str = ""
    afetado_em: str = ""
    suspensao_nacional: bool = False
    questao: str = ""
    tese: str = ""
    trilha: str = AMBAS
    efeito: str = ""
    criterios: tuple[str, ...] = ()
    #: AS CONDIÇÕES QUE A MÁQUINA APLICA, pessoa por pessoa — pares
    #: (chave, valor) de `CONDICOES`. Os `criterios` acima são texto para
    #: gente ler; estas são conferidas contra o cadastro: quem não cumpre
    #: recebe a resposta, e quem não tem o dado recebe o pedido dele.
    condicoes: tuple[tuple[str, str], ...] = ()
    fonte: str = ""
    observacoes: str = ""
    homologado: str = "N"

    @property
    def esta_homologado(self) -> bool:
        return self.homologado.strip().upper() == "S"

    @property
    def pendente(self) -> bool:
        """Ainda não há tese. Enquanto pender, a dúvida não é nossa."""
        return self.situacao in ("afetado", "a_conferir") or not self.tese.strip()

    @property
    def monitoravel(self) -> bool:
        return bool(self.numero_cnj.strip())

    @property
    def rotulo(self) -> str:
        """Como a pessoa vê. "STJ, Tema 1.302" e não "STJ-T1302"."""
        numero = self.tema
        if numero and len(numero) == 4 and numero.isdigit():
            numero = f"{numero[0]}.{numero[1:]}"
        return f"{self.tribunal}, Tema {numero}" if numero else self.id


@dataclass(frozen=True)
class AcaoColetiva:
    """Uma ação coletiva, e **quem ela cobre**.

    Não é só um número. Ela alcança UMA CATEGORIA, num PERÍODO — e é disso
    que sai a resposta para "em quais ações esta pessoa participa". Sem
    categoria e período declarados, a pergunta não tem como ser respondida, e
    por isso a autópsia recusa ação homologada sem eles: homologar seria
    afirmar que sabemos quem ela alcança.
    """

    id: str
    descricao: str = ""
    numero_cnj: str = ""
    numeracao_antiga: str = ""
    jurisdicao: str = ""
    autor: str = ""
    situacao: str = ""

    #: A categoria alcançada. Quem não é dela não participa, por mais tempo
    #: de filiação que tenha.
    categoria: str = ""
    #: O período coberto, em AAAA-MM. É contra ele que o período de filiação
    #: da pessoa é cruzado.
    periodo_inicio: str = ""
    periodo_fim: str = ""
    #: Há rol de substituídos? Muda tudo: com rol, quem está fora depende do
    #: STJ Tema 1.302, que está pendente com suspensão nacional. Sem rol, a
    #: coisa julgada alcança a categoria.
    exige_rol: bool = False
    #: AAAA-MM do ajuizamento DA COLETIVA. É a data que interrompe a
    #: prescrição para quem executa — e não é a da execução individual.
    #: Confundir as duas muda o resultado em anos, e por isso ela é declarada
    #: nos autos, nunca inferida do número do processo: o ano do número é o
    #: da autuação, que pode não ser o do ajuizamento.
    ajuizada_em: str = ""
    juizo: str = ""

    fonte: str = ""
    observacoes: str = ""
    homologado: str = "N"

    @property
    def esta_homologado(self) -> bool:
        return self.homologado.strip().upper() == "S"

    @property
    def transitada(self) -> bool:
        return self.situacao == "transitado_em_julgado"

    @property
    def rotulo(self) -> str:
        return self.descricao or self.id


@dataclass(frozen=True)
class Catalogo:
    """O catálogo que o motor lê: as categorias de UMA entidade.

    Em disco é um arquivo por categoria. Em memória é este objeto, que pode
    carregar uma categoria (o caso de hoje) ou várias (o sindicato que
    representa mais de uma carreira). `categorias` é SEMPRE tupla, nunca
    string: era string, e a string era a hipótese de que existe um cliente só.

    `cargos` é a tabela de grafias, vinda dos arquivos. É ela que reconhece
    "AFRFB" e "Auditor Fiscal da Receita Federal" como a mesma carreira — e,
    tão importante, que permite RECONHECER uma carreira diferente, porque só
    aí dá para dizer "não participa" com segurança.
    """

    #: As categorias que esta entidade CONTRATOU. Só delas há ação e
    #: entendimento aqui dentro.
    categorias: tuple[str, ...]
    #: categoria canônica -> grafias que aparecem por aí, já normalizadas.
    #:
    #: MAIS LARGO QUE `categorias`, DE PROPÓSITO: traz toda carreira que o
    #: acervo conhece, inclusive as que esta entidade não contratou. Saber que
    #: "Analista Tributário" é outra carreira é conhecimento do mundo, não do
    #: contrato — e é o que permite responder "esta não é a sua carreira" em
    #: vez de "preciso conferir a sua carreira". Reconhecer dependeria de quem
    #: está perguntando, e isso não faz sentido.
    cargos: dict[str, tuple[str, ...]]
    #: categoria canônica -> slug (o nome do arquivo em disco).
    slugs: dict[str, str]
    #: slug -> versão do arquivo. Por arquivo, e não uma só para o conjunto:
    #: é com isso que um veredicto guardado diz de qual catálogo ele saiu.
    versoes: dict[str, int]
    entendimentos: tuple[Entendimento, ...]
    acoes: tuple[AcaoColetiva, ...]
    #: slug -> impressão digital MEDIDA do conteúdo do arquivo.
    #:
    #: `versoes` é o que o catálogo DIZ de si; isto é o que ele É. Enquanto
    #: os dois concordam, a versão basta. O comentário da própria `versao`
    #: no TOML registra o dia em que não concordaram: "ninguém conferia, e
    #: nada casava". Um veredicto guardado que cita uma versão que o
    #: conteúdo não tem é prova FALSA, e prova falsa é pior que prova
    #: nenhuma — por isso quem grava compara os dois e recusa na divergência.
    digestos: dict[str, str] = field(default_factory=dict)
    #: O que cada ação manda pagar, e sobre o quê (`[[verbas]]`). É daqui
    #: que a conta tira o percentual — e só de verba homologada.
    verbas: tuple[mod_valor.Verba, ...] = ()

    def verba_de(self, acao_id: str) -> mod_valor.Verba | None:
        for v in self.verbas:
            if v.acao == acao_id:
                return v
        return None

    #: Derivado de `cargos`: grafia normalizada -> categoria. Montado no
    #: __post_init__ para não poder divergir, e porque a busca roda uma vez
    #: por ação por pessoa.
    _por_cargo: dict[str, str] = field(default_factory=dict, repr=False,
                                       compare=False)

    def __post_init__(self) -> None:
        tabela = {
            plano(grafia): categoria
            for categoria, grafias in self.cargos.items()
            for grafia in (*grafias, categoria)
            if plano(grafia)
        }
        object.__setattr__(self, "_por_cargo", tabela)

    # ------------------------------------------------------------- consultas

    def de(self, identificador: str):
        for e in self.entendimentos:
            if e.id == identificador:
                return e
        for a in self.acoes:
            if a.id == identificador:
                return a
        raise KeyError(identificador)

    def por_efeito(self, efeito: str) -> tuple[Entendimento, ...]:
        return tuple(e for e in self.entendimentos if e.efeito == efeito)

    def categoria_do_cargo(self, cargo: str) -> str | None:
        """A categoria canônica deste cargo, ou None se não for reconhecido.

        `None` NÃO significa "outra categoria": significa que não sabemos. A
        diferença é o que impede o sistema de recusar alguém por causa de uma
        grafia que a tabela ainda não conhece — e, do outro lado, o que
        impede de afirmar direito de carreira alheia.
        """
        return self._por_cargo.get(plano(cargo))

    def slug_de(self, categoria: str) -> str:
        return self.slugs.get(categoria, "")

    def versao_de(self, slug: str) -> int:
        return self.versoes.get(slug, 0)

    @property
    def assinatura(self) -> str:
        """Quais catálogos, em que versão, produziram um veredicto.

        Vai junto do veredicto guardado. Quando o Tema 1.302 for julgado, a
        reavaliação muda o resultado — e isto é o que prova por quê.
        """
        return " ".join(
            f"{slug}@{self.versoes[slug]}" for slug in sorted(self.versoes)
        )

    @property
    def digest(self) -> str:
        """A impressão do conteúdo que produziu um veredicto.

        RECORTADA PELO CONTRATO, igual à assinatura, e isso é o que permite
        comparar as duas. Se esta cobrisse a pasta inteira e aquela só o
        contratado, editar o catálogo de uma carreira que o sindicato não
        contratou faria as duas divergirem — e a trava de "conteúdo mudou
        sem subir versão" recusaria gravar para quem não tem nada a ver com
        aquilo.
        """
        if not self.digestos:
            return ""
        junto = " ".join(
            f"{slug}:{self.digestos[slug]}" for slug in sorted(self.digestos)
        )
        return hashlib.sha256(junto.encode("utf-8")).hexdigest()

    def restrito_a(self, categorias) -> "Catalogo":
        """Só as categorias contratadas — mas com a tabela de cargos inteira.

        Filtrar os cargos junto faria uma carreira vizinha deixar de ser
        reconhecida, e quem é dela sairia como "confirmar a carreira" em vez
        de "esta não é a sua carreira".
        """
        manter = set(categorias)
        slugs = {c: s for c, s in self.slugs.items() if c in manter}
        return replace(
            self,
            categorias=tuple(c for c in self.categorias if c in manter),
            slugs=slugs,
            versoes={s: v for s, v in self.versoes.items()
                     if s in set(slugs.values())},
            digestos={s: d for s, d in self.digestos.items()
                      if s in set(slugs.values())},
            entendimentos=tuple(e for e in self.entendimentos
                                if e.categoria in manter),
            acoes=tuple(a for a in self.acoes if a.categoria in manter),
            verbas=tuple(
                v for v in self.verbas
                if v.acao in {a.id for a in self.acoes
                              if a.categoria in manter}
            ),
        )

    def com_conferidas(self, ids) -> "Catalogo":
        """Uma cópia em que estas entradas valem como conferidas.

        O arquivo do catálogo diz o que se acompanha e com que critérios;
        QUEM conferiu, e onde isso fica guardado, não é assunto do núcleo
        (decisão de 01/12/2026: confere o advogado, pelo portal). Aqui só
        chega a lista — e entrada que não passaria na autópsia como
        conferida (sem fonte, sem tese, ação sem período) NÃO entra: fica
        como está, por mais que a lista a traga.
        """
        alvo = set(ids)
        return replace(
            self,
            entendimentos=tuple(
                replace(e, homologado="S")
                if e.id in alvo and not impedimentos_de(e) else e
                for e in self.entendimentos
            ),
            acoes=tuple(
                replace(a, homologado="S")
                if a.id in alvo and not impedimentos_de(a) else a
                for a in self.acoes
            ),
        )

    def homologando(self, ids: tuple[str, ...]) -> "Catalogo":
        """Uma cópia com estas entradas homologadas.

        Existe para TESTE. Homologar no arquivo é ato de advogado; homologar
        aqui deixa a suíte exercitar o motor sem que alguém precise assinar
        um catálogo de mentira.
        """
        alvo = set(ids)
        return replace(
            self,
            entendimentos=tuple(
                replace(e, homologado="S") if e.id in alvo else e
                for e in self.entendimentos
            ),
            acoes=tuple(
                replace(a, homologado="S") if a.id in alvo else a
                for a in self.acoes
            ),
        )


VAZIO = Catalogo(
    categorias=(), cargos={}, slugs={}, versoes={}, entendimentos=(), acoes=()
)


def plano(texto: str) -> str:
    """Minúsculo, sem acento, sem pontuação, espaços colapsados.

    A normalização que faz "Auditor-Fiscal" e "auditor fiscal" casarem. Mora
    aqui, e não em `participacao`, porque é o catálogo que guarda as grafias.
    """
    sem = "".join(
        c for c in unicodedata.normalize("NFD", str(texto or ""))
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(re.sub(r"[^\w\s]", " ", sem).lower().split())


def _tupla(valor) -> tuple[str, ...]:
    if not valor:
        return ()
    if isinstance(valor, str):
        return (valor,)
    return tuple(str(v) for v in valor)


def _conferir(e: Entendimento) -> list[str]:
    """A autópsia. Uma entrada defeituosa não entra em silêncio."""
    erros: list[str] = []
    if not e.id.strip():
        erros.append("entendimento sem id")
    if e.trilha not in TRILHAS:
        erros.append(
            f"{e.id}: trilha {e.trilha!r} não existe "
            f"(use {' / '.join(TRILHAS)})"
        )
    if e.situacao not in SITUACOES:
        erros.append(f"{e.id}: situação {e.situacao!r} desconhecida")
    if e.efeito and e.efeito not in EFEITOS:
        erros.append(
            f"{e.id}: efeito {e.efeito!r} não é aplicado por nenhum motor — "
            f"uma regra que ninguém lê é pior que regra nenhuma"
        )
    erros += _conferir_condicoes(e)
    if e.esta_homologado:
        # Homologar sem fonte é assinar sem ler.
        if not e.fonte.strip() or e.fonte.strip().startswith("PREENCHER"):
            erros.append(f"{e.id}: homologado sem fonte citada")
        if not e.tese.strip() or e.tese.strip().startswith("PREENCHER"):
            erros.append(f"{e.id}: homologado sem a tese transcrita")
    return erros


def impedimentos_de(item) -> list[str]:
    """O que impede ESTA entrada de ser conferida — a mesma autópsia do
    carregamento, feita sobre a entrada como ficaria. Vazio: pode."""
    como_ficaria = replace(item, homologado="S")
    if isinstance(item, AcaoColetiva):
        return _conferir_acao(como_ficaria)
    return _conferir(como_ficaria)


def _conferir_acao(a: AcaoColetiva) -> list[str]:
    """A autópsia da ação coletiva.

    Homologar sem período coberto seria afirmar que sabemos quem a ação
    alcança quando não sabemos — e é desse período que sai "em quais ações
    esta pessoa participa".
    """
    erros: list[str] = []
    if not a.id.strip():
        erros.append("ação coletiva sem id")
    if a.periodo_inicio and a.periodo_fim and a.periodo_inicio > a.periodo_fim:
        erros.append(
            f"{a.id}: período coberto invertido "
            f"({a.periodo_inicio} a {a.periodo_fim})"
        )
    if a.esta_homologado:
        if not (a.periodo_inicio.strip() and a.periodo_fim.strip()):
            erros.append(
                f"{a.id}: homologada sem o período coberto — sem ele não há "
                f"como dizer quem participa"
            )
        if not a.categoria.strip():
            erros.append(f"{a.id}: homologada sem a categoria alcançada")
        if not a.fonte.strip() or a.fonte.strip().startswith("PREENCHER"):
            erros.append(f"{a.id}: homologada sem fonte citada")
    return erros


def carregar(caminho: Path | str) -> Catalogo:
    """O catálogo de UMA categoria. O nome do arquivo é o slug."""
    caminho = Path(caminho)
    try:
        # LIDO EM BYTES para a impressão digital sair dos bytes do arquivo,
        # e decodificado depois. Medir o digest do texto já decodificado
        # perderia a diferença entre dois arquivos que decodificam igual.
        bruto_em_bytes = caminho.read_bytes()
        dados = tomllib.loads(bruto_em_bytes.decode("utf-8"))
    except FileNotFoundError:
        raise ErroDeCatalogo(f"catálogo não encontrado em {caminho}") from None
    except tomllib.TOMLDecodeError as e:
        raise ErroDeCatalogo(f"{caminho} não é TOML válido: {e}") from None

    cabeca = dados.get("catalogo") or {}
    slug = caminho.stem
    categoria = str(cabeca.get("categoria", "")).strip()
    erros: list[str] = []

    # Catálogo sem categoria é catálogo de ninguém — e, na prática, de todos:
    # qualquer cargo casaria, porque não haveria com o que não casar.
    if not categoria:
        erros.append(
            f"{caminho.name}: o catálogo não declara a categoria que ele "
            f"alcança, e sem ela não há a quem ele se aplique"
        )
    grafias = tuple(
        g for g in (plano(x) for x in _tupla(cabeca.get("cargos"))) if g
    )
    if categoria and not grafias:
        erros.append(
            f"{caminho.name}: nenhuma grafia de cargo declarada em `cargos`. "
            f"Sem elas ninguém desta carreira é reconhecido, e todo filiado "
            f"fica INDETERMINADO para sempre"
        )

    entradas: list[Entendimento] = []
    for bruto in dados.get("entendimentos") or []:
        dele = str(bruto.get("categoria", "")).strip() or categoria
        if dele != categoria:
            erros.append(
                f"{caminho.name}: o entendimento {bruto.get('id')!r} declara "
                f"a categoria {dele!r}, e o arquivo é de {categoria!r}"
            )
        entradas.append(Entendimento(
            id=str(bruto.get("id", "")),
            categoria=categoria,
            tribunal=str(bruto.get("tribunal", "")),
            tema=str(bruto.get("tema", "")),
            recursos=_tupla(bruto.get("recursos")),
            numero_cnj=str(bruto.get("numero_cnj", "")),
            relator=str(bruto.get("relator", "")),
            orgao=str(bruto.get("orgao", "")),
            situacao=str(bruto.get("situacao", "a_conferir")),
            julgado_em=str(bruto.get("julgado_em", "")),
            afetado_em=str(bruto.get("afetado_em", "")),
            suspensao_nacional=bool(bruto.get("suspensao_nacional", False)),
            questao=str(bruto.get("questao", "")),
            tese=str(bruto.get("tese", "")),
            trilha=str(bruto.get("trilha", AMBAS)),
            efeito=str(bruto.get("efeito", "")),
            condicoes=tuple(sorted(
                (str(k), str(v))
                for k, v in (bruto.get("condicoes") or {}).items())),
            criterios=_tupla(bruto.get("criterios")),
            fonte=str(bruto.get("fonte", "")),
            observacoes=str(bruto.get("observacoes", "")),
            homologado=str(bruto.get("homologado", "N")),
        ))

    acoes: list[AcaoColetiva] = []
    for bruto in dados.get("acoes_coletivas") or []:
        dela = str(bruto.get("categoria", "")).strip() or categoria
        if dela != categoria:
            # Contaminação cruzada escrita à mão. Ninguém perceberia: a ação
            # entraria no catálogo de uma carreira falando de outra.
            erros.append(
                f"{caminho.name}: a ação {bruto.get('id')!r} declara a "
                f"categoria {dela!r}, e o arquivo é de {categoria!r}"
            )
        acoes.append(AcaoColetiva(
            id=str(bruto.get("id", "")),
            descricao=str(bruto.get("descricao", "")),
            numero_cnj=str(bruto.get("numero_cnj", "")),
            numeracao_antiga=str(bruto.get("numeracao_antiga", "")),
            jurisdicao=str(bruto.get("jurisdicao", "")),
            autor=str(bruto.get("autor", "")),
            situacao=str(bruto.get("situacao", "")),
            categoria=categoria,
            periodo_inicio=str(bruto.get("periodo_inicio", "")),
            periodo_fim=str(bruto.get("periodo_fim", "")),
            exige_rol=bool(bruto.get("exige_rol", False)),
            ajuizada_em=str(bruto.get("ajuizada_em", "")),
            juizo=str(bruto.get("juizo", "")),
            fonte=str(bruto.get("fonte", "")),
            observacoes=str(bruto.get("observacoes", "")),
            homologado=str(bruto.get("homologado", "N")),
        ))

    verbas: list[mod_valor.Verba] = []
    for bruto in dados.get("verbas") or []:
        try:
            percentual = Decimal(str(bruto.get("percentual", "0")))
        except InvalidOperation:
            erros.append(
                f"{caminho.name}: a verba {bruto.get('id')!r} tem percentual "
                f"que não é número: {bruto.get('percentual')!r}"
            )
            percentual = Decimal("0")
        verbas.append(mod_valor.Verba(
            id=str(bruto.get("id", "")),
            acao=str(bruto.get("acao", "")),
            descricao=str(bruto.get("descricao", "")),
            percentual=percentual,
            incide_sobre=str(bruto.get("incide_sobre", "")),
            fonte=str(bruto.get("fonte", "")),
            homologado=str(bruto.get("homologado", "N")),
        ))

    erros += [p for e in entradas for p in _conferir(e)]
    erros += [p for a in acoes for p in _conferir_acao(a)]
    erros += [p for v in verbas
              for p in _conferir_verba(v, {a.id for a in acoes})]
    vistos = [e.id for e in entradas] + [a.id for a in acoes]
    repetidos = sorted({i for i in vistos if vistos.count(i) > 1})
    if repetidos:
        erros.append(
            f"{caminho.name}: ids repetidos: {', '.join(repetidos)}"
        )
    if erros:
        raise ErroDeCatalogo("; ".join(erros))

    return Catalogo(
        categorias=(categoria,),
        cargos={categoria: grafias},
        slugs={categoria: slug},
        versoes={slug: int(cabeca.get("versao", 0))},
        # MEDIDO DOS BYTES DO ARQUIVO, não do que o parser entendeu: um
        # comentário trocado também é conteúdo trocado, e é em comentário
        # que mora metade do argumento jurídico destes arquivos.
        digestos={slug: hashlib.sha256(bruto_em_bytes).hexdigest()},
        entendimentos=tuple(entradas),
        acoes=tuple(acoes),
        verbas=tuple(verbas),
    )


def _conferir_verba(v: mod_valor.Verba, acoes: set[str]) -> list[str]:
    """Verba homologada é uma conta assinada: tem de dizer quanto, sobre o
    quê, de onde saiu e de qual ação deste arquivo. Sem homologação pode
    estar pela metade — é rascunho, e rascunho não calcula nada."""
    if not v.esta_homologada:
        return []
    erros = []
    faltando = lambda t: not t.strip() or t.strip().startswith("PREENCHER")  # noqa: E731
    if v.acao not in acoes:
        erros.append(f"verba {v.id}: homologada para uma ação que este "
                     f"catálogo não tem ({v.acao!r})")
    if v.percentual <= 0:
        erros.append(f"verba {v.id}: homologada sem percentual")
    if faltando(v.incide_sobre):
        erros.append(f"verba {v.id}: homologada sem dizer sobre o que incide")
    if faltando(v.fonte):
        erros.append(f"verba {v.id}: homologada sem fonte citada")
    return erros


def juntar(catalogos: list[Catalogo]) -> Catalogo:
    """Vários catálogos de categoria num só, com as travas do cruzamento.

    AS TRÊS COISAS QUE SÓ DÁ PARA CONFERIR AQUI, e as três são silenciosas se
    ninguém conferir:

    1. **id repetido entre arquivos.** Dois "GIFA-2006" diferentes e o motor
       pega um deles — qual, depende da ordem de leitura do diretório;
    2. **a mesma grafia de cargo em duas categorias.** O pior caso: a pessoa
       é posta na carreira errada, e nada reclama;
    3. **duas categorias com o mesmo nome.** Uma apagaria a outra ao juntar.
    """
    erros: list[str] = []
    categorias: list[str] = []
    cargos: dict[str, tuple[str, ...]] = {}
    slugs: dict[str, str] = {}
    versoes: dict[str, int] = {}
    digestos: dict[str, str] = {}
    entendimentos: list[Entendimento] = []
    verbas: list[mod_valor.Verba] = []
    acoes: list[AcaoColetiva] = []
    dono_do_cargo: dict[str, str] = {}

    for cat in catalogos:
        for categoria in cat.categorias:
            if categoria in cargos:
                erros.append(
                    f"a categoria {categoria!r} aparece em dois catálogos "
                    f"({slugs[categoria]} e {cat.slug_de(categoria)})"
                )
                continue
            categorias.append(categoria)
            cargos[categoria] = cat.cargos.get(categoria, ())
            slugs[categoria] = cat.slug_de(categoria)
            for grafia in (*cargos[categoria], plano(categoria)):
                anterior = dono_do_cargo.get(grafia)
                if anterior and anterior != categoria:
                    erros.append(
                        f"o cargo {grafia!r} é reivindicado por {anterior!r} "
                        f"e por {categoria!r} — uma das duas venceria por "
                        f"ordem de leitura do diretório, e a pessoa iria "
                        f"para a carreira errada"
                    )
                dono_do_cargo[grafia] = categoria
        versoes.update(cat.versoes)
        digestos.update(cat.digestos)
        entendimentos += list(cat.entendimentos)
        acoes += list(cat.acoes)
        verbas += list(cat.verbas)

    vistos = [e.id for e in entendimentos] + [a.id for a in acoes]
    repetidos = sorted({i for i in vistos if vistos.count(i) > 1})
    if repetidos:
        erros.append(
            f"id em mais de um catálogo de categoria: {', '.join(repetidos)}"
        )
    if erros:
        raise ErroDeCatalogo("; ".join(erros))

    return Catalogo(
        categorias=tuple(categorias),
        cargos=cargos,
        slugs=slugs,
        versoes=versoes,
        digestos=digestos,
        entendimentos=tuple(entendimentos),
        acoes=tuple(acoes),
        verbas=tuple(verbas),
    )


#: A pasta do catálogo FICTÍCIO da demonstração, quando houver. Só é lida em
#: modo ensaio (`do_ambiente`).
VARIAVEL_DA_DEMONSTRACAO = "PROTOCOL_CATEGORIAS_DA_DEMONSTRACAO"


def _e_ficticio(caminho: Path) -> bool:
    try:
        cabeca = tomllib.loads(caminho.read_text(encoding="utf-8")).get(
            "catalogo") or {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        # Arquivo torto é assunto de `carregar`, que diz o que há de errado.
        return False
    return cabeca.get("ficticio") is True


def _conferir_ficticios(arquivos: list[Path], demonstracao: bool) -> None:
    """Catálogo fictício só em demonstração, e demonstração só com fictício.

    A demonstração precisa mostrar alguém que PODE, e para isso existe um
    catálogo inventado, com ação homologada "de mentira". As duas direções
    são travadas porque as duas enganam:

      - fictício servido a um sindicato de verdade diria PODE, no nome de
        uma pessoa, por uma ação que não existe;
      - catálogo de verdade servido pela pasta da demonstração seria um
        jeito de trocar a homologação de uma ação real sem ninguém assinar.

    A PASTA INTEIRA, pela mesma razão do resto do carregamento: o defeito
    não pode ficar esperando o contrato que o revele.
    """
    for a in arquivos:
        ficticio = _e_ficticio(a)
        if ficticio and not demonstracao:
            raise ErroDeCatalogo(
                f"{a.name} é um catálogo FICTÍCIO (`ficticio = true`) e só "
                f"pode ser lido pela demonstração. Ele não entra no "
                f"catálogo de um sindicato de verdade."
            )
        if demonstracao and not ficticio:
            raise ErroDeCatalogo(
                f"{a.name} não é um catálogo fictício, e a demonstração só "
                f"lê catálogo declaradamente fictício (`ficticio = true`)."
            )


def do_ambiente(
    slugs: tuple[str, ...] | None, ambiente: dict[str, str] | None = None
) -> Catalogo:
    """O catálogo que ESTE processo serve: o de verdade, ou o da demonstração.

    Um lugar só decide, para o servidor e para as ferramentas que a agenda
    roda: se cada um resolvesse a pasta por conta própria, o painel diria
    uma coisa e o veredicto guardado diria outra.

    A pasta da demonstração SÓ VALE EM MODO ENSAIO. Fora dele a variável não
    é ignorada: é recusada. Ignorar em silêncio deixaria alguém achar que
    está mostrando a demonstração quando está servindo o catálogo real — e
    o contrário, que é pior.
    """
    amb = os.environ if ambiente is None else ambiente
    pasta = (amb.get(VARIAVEL_DA_DEMONSTRACAO) or "").strip()
    if not pasta:
        return carregar_categorias(PASTA_PADRAO, slugs)
    if amb.get("PROTOCOL_MODO_ENSAIO", "") != "1":
        raise ErroDeCatalogo(
            f"{VARIAVEL_DA_DEMONSTRACAO} aponta um catálogo fictício, e ele "
            f"só pode ser servido com PROTOCOL_MODO_ENSAIO=1. Num servidor "
            f"de verdade, tire a variável."
        )
    return carregar_categorias(pasta, slugs, demonstracao=True)


def carregar_categorias(
    pasta: Path | str, slugs: tuple[str, ...] | None = None, *,
    demonstracao: bool = False,
) -> Catalogo:
    """O catálogo de uma entidade: só as categorias que ela contratou.

    A PASTA INTEIRA É CONFERIDA, mesmo que a entidade tenha contratado uma
    categoria só. As travas do cruzamento — mesmo cargo em duas categorias,
    mesmo id em dois arquivos — são defeitos que põem pessoa na carreira
    errada, e um defeito desses não pode ficar esperando o contrato que o
    revele. Se o acervo está torto, ninguém é atendido.

    Da conferência sobra a tabela de cargos INTEIRA, e só as ações e os
    entendimentos das categorias contratadas.

    `slugs=None` serve a pasta inteira, e é para conferir o acervo. **Tupla
    vazia devolve catálogo VAZIO, nunca a pasta inteira**: ausência de
    declaração é "nenhuma categoria", e tratá-la como "todas" entregaria a um
    sindicato o catálogo do outro.
    """
    pasta = Path(pasta)
    if slugs is not None and not slugs:
        return VAZIO

    arquivos = sorted(pasta.glob("*.toml"))
    _conferir_ficticios(arquivos, demonstracao)
    todos = juntar([carregar(a) for a in arquivos])
    if slugs is None:
        return todos

    faltando = sorted(s for s in slugs if not (pasta / f"{s}.toml").is_file())
    if faltando:
        # Erro de digitação no cadastro deixaria o sindicato sem catálogo e
        # ninguém entenderia por quê. Falha alto.
        raise ErroDeCatalogo(
            "categoria declarada sem catálogo em disco: "
            + ", ".join(faltando)
            + f" (procurado em {pasta})"
        )
    pedidos = set(slugs)
    return todos.restrito_a(
        c for c, slug in todos.slugs.items() if slug in pedidos
    )
