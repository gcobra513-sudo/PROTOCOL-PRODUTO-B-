"""
A camada de consulta em Postgres, com o isolamento no banco.

O DIÁRIO CONTINUA SENDO A VERDADE. Este banco é derivado e reconstruível:
`deposito.py` grava append-only com fsync e resolve queda no meio da
gravação, e trocar isso por "o banco é a verdade" jogaria fora uma
propriedade que já está testada.

O QUE O RLS COMPRA, se o servidor já filtra: proteção contra a NOSSA
distração. O erro provável num produto multi-entidade não é alguém burlar o
portão — é um `WHERE entidade = ...` esquecido numa tela nova, daqui a seis
meses. O portão protege a porta; a política protege o que vem depois dela.

COMO SE USA, e é só assim:

    with banco.sessao(url, "sindicato-x") as cur:
        cur.execute("SELECT cpf FROM pessoa")      # sem WHERE: já é da entidade

`cru` existe para UM propósito: o teste que prova que, sem declarar a
entidade, não se lê nada. Nenhum código de produção deve chamá-lo.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import pathlib

ESQUEMA = pathlib.Path(__file__).with_name("esquema.sql")

#: Regiões em que uma entidade REAL pode ser atendida.
#:
#: A LGPD não exige armazenamento no Brasil — o que ela exige é que a
#: transferência internacional tenha mecanismo, e desde 23/08/2025 isso
#: significa as cláusulas-padrão da ANPD (Res. CD/ANPD 19/2024). Manter o dado
#: numa região brasileira elimina a pergunta em vez de respondê-la.
REGIOES_BRASILEIRAS = frozenset({
    "sa-east-1",            # AWS São Paulo (e Supabase)
    "southamerica-east1",   # Google Cloud São Paulo
    "brazilsouth",          # Azure
    "gru",                  # Fly.io São Paulo
    "br",                   # provedor nacional, declarado assim
})


def regiao_e_brasileira(regiao: str) -> bool:
    return (regiao or "").strip().lower() in REGIOES_BRASILEIRAS


#: O papel sob o qual TODA consulta roda.
PAPEL = "protocol_app"

#: TODAS as tabelas do esquema, e esta lista é a de `recriar=True`.
#:
#: Ela esquecia `documento` e `achado` — as duas mais novas. `CREATE TABLE IF
#: NOT EXISTS` não altera tabela existente, então justamente as duas que mais
#: mudam de forma sobreviveriam com a forma velha, e o erro só apareceria na
#: primeira escrita. Um teste confere que nenhuma tabela do banco está fora
#: desta lista.
TABELAS = (
    "recebimento", "pessoa_afirmacao", "pessoa", "documento", "achado",
    "processo", "vinculo", "movimento", "oportunidade", "leitura",
    "aviso_enviado", "execucao", "tombstone",
)


class PapelNaoAssumido(RuntimeError):
    """O papel da aplicação não pegou. Nenhuma consulta roda sem ele."""


_LOCAIS = frozenset({"", "localhost", "127.0.0.1", "::1"})
_FRACOS = frozenset({"disable", "allow", "prefer"})


def parametros_de_conexao(url: str) -> dict:
    """O que se acrescenta à URL ao conectar.

    BANCO DE FORA DA MÁQUINA É CIFRADO, SEMPRE. O padrão da biblioteca é
    "cifra se der" — com alguém no caminho a conexão cai para texto puro sem
    avisar, levando o dado de todo mundo e a senha do banco. Quem não
    declarou nada ganha `require`; quem declarou um modo fraco não sobe; quem
    declarou um mais forte (`verify-full`) fica com ele.

    E TODA CONEXÃO TEM PRAZO: sem ele, um banco travado prende quem pediu —
    e, com pedidos bastantes, o servidor inteiro.
    """
    from psycopg.conninfo import conninfo_to_dict

    declarado = conninfo_to_dict(url)
    extra: dict = {}
    if "connect_timeout" not in declarado:
        extra["connect_timeout"] = 10
    maquina = str(declarado.get("host") or "")
    local = maquina in _LOCAIS or maquina.startswith("/")
    if not local:
        modo = str(declarado.get("sslmode") or "")
        if modo in _FRACOS:
            raise ValueError(
                f"sslmode={modo} não serve para um banco fora desta máquina: "
                "use require ou verify-full")
        if not modo:
            extra["sslmode"] = "require"
    return extra


def _conectar(url: str):
    import psycopg

    return psycopg.connect(url, autocommit=False,
                           **parametros_de_conexao(url))


def _assumir_papel(cur) -> None:
    """Troca para o papel da aplicação, sempre, antes de qualquer consulta.

    ISTO NÃO É ZELO. Superusuário IGNORA RLS por completo — inclusive com
    `FORCE ROW LEVEL SECURITY` —, e a URL que a Supabase entrega por padrão
    conecta como `postgres`, que é privilegiado. Sem esta linha, as políticas
    ficariam perfeitas no `pg_policy` e não protegeriam absolutamente nada.

    Descoberto por teste vermelho em 29/10/2026: com a conexão como
    `postgres`, a consulta sem `app.entidade` devolvia as três linhas das duas
    entidades.
    """
    cur.execute(f"SET LOCAL ROLE {PAPEL}")
    # E CONFERE QUE PEGOU. Fora de transação, `SET LOCAL` não faz nada e não
    # dá erro — só um aviso que ninguém lê —, e a consulta seguinte rodaria
    # como o usuário privilegiado da conexão, que ignora toda política. Hoje
    # toda conexão da casa abre transação; esta linha é para o dia em que
    # alguém ligar `autocommit` ou puser um pool no meio.
    cur.execute("SELECT current_user")
    quem = cur.fetchone()[0]
    if quem != PAPEL:
        raise PapelNaoAssumido(
            f"a conexão continuou como {quem!r} depois de pedir o papel "
            f"{PAPEL!r}: sem ele as políticas de isolamento não valem, e "
            "nenhuma consulta roda assim")


def criar_esquema(url: str, recriar: bool = False) -> None:
    """Aplica `esquema.sql`.

    `recriar=True` DERRUBA as tabelas antes, e existe porque
    `CREATE TABLE IF NOT EXISTS` não altera tabela que já existe com outra
    forma — a coluna nova simplesmente não aparece, e o erro só surge na
    primeira escrita. É para TESTE e desenvolvimento.

    EM PRODUÇÃO ISTO APAGA TUDO. Antes do primeiro sindicato real, o lugar
    da evolução do esquema é uma migração versionada, não este parâmetro.
    """
    with _conectar(url) as cx:
        with cx.cursor() as cur:
            if recriar:
                cur.execute(
                    "DROP TABLE IF EXISTS " + ", ".join(TABELAS) + " CASCADE"
                )
            cur.execute(ESQUEMA.read_text(encoding="utf-8"))
        cx.commit()


@contextlib.contextmanager
def sessao(url: str, entidade: str):
    """Uma transação com `app.entidade` declarado.

    `set_config(..., true)` e não `SET`: o terceiro argumento `true` é o
    "local", e faz o valor morrer com a transação. Com `SET`, uma conexão
    reaproveitada de um pool carregaria a entidade do pedido anterior — e o
    vazamento seria intermitente, que é o pior tipo.

    E `set_config` em vez de `SET LOCAL` por outro motivo: `SET LOCAL` não
    aceita parâmetro vinculado, o que obrigaria a interpolar o apelido da
    entidade no SQL à mão. Apelido vem de URL.
    """
    if not entidade:
        raise ValueError("sessão exige entidade — sem ela a política barra tudo")
    with _conectar(url) as cx:
        with cx.cursor() as cur:
            _assumir_papel(cur)
            cur.execute("SELECT set_config('app.entidade', %s, true)",
                        (entidade,))
            yield cur
        cx.commit()


@contextlib.contextmanager
def cru(url: str):
    """SEM `app.entidade`. Só para o teste que prova que o RLS está ligado.

    Assume o papel da aplicação do mesmo jeito: um teste que rodasse como
    superusuário provaria o contrário do que pretende.
    """
    with _conectar(url) as cx:
        with cx.cursor() as cur:
            _assumir_papel(cur)
            yield cur
        cx.rollback()


# =====================================================================
# A PROJEÇÃO: o diário é a autoridade, o banco é a vista consultável
#
# NÃO SÃO DUAS FONTES DE VERDADE. É uma fonte e uma projeção dela, e a
# diferença é tudo: duas fontes divergem em silêncio; uma projeção só diverge
# se ninguém conferir — e um teste confere, comparando o panorama montado das
# duas pontas.
#
# O diário dá durabilidade e responde "o que exatamente nos mandaram?". O
# banco dá poder de consulta e um isolamento que o Postgres impõe sozinho,
# contra o `WHERE` esquecido numa tela escrita daqui a seis meses.
# =====================================================================

#: Campos do cadastro projetados como afirmação. Vem do contrato, não de uma
#: lista à mão: lista à mão esquece o campo novo, e o campo esquecido some da
#: projeção sem ninguém ver.
def _campos_do_contrato() -> tuple[str, ...]:
    from nucleo import cadastro as conta

    return conta.CAMPOS


def _digitos(valor) -> str:
    """Só os dígitos. Era esta expressão, embutida em quatro lugares.

    Uma normalização só: a de `nucleo/cadastro.py`.
    """
    # A da casa (`nucleo/cadastro.py`), que só aceita os dez algarismos.
    from nucleo import cadastro as _conta

    return _conta.so_digitos(valor)


def _impressao(registro: dict) -> str:
    """A impressão digital do registro. É a chave de idempotência.

    `sort_keys` porque a ordem das chaves de um dicionário não é informação —
    sem ele, o mesmo envio relido daria hash diferente e `reconstruir`
    duplicaria tudo a cada execução.
    """
    return hashlib.sha256(
        json.dumps(registro, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _tipo_do_arquivo(nome: str) -> str:
    """UMA definição só, em `nucleo/panorama.py`. Duas cópias desta regra
    divergem — e divergiram: a de lá exigia `.pdf`, esta não, e o painel
    passou a cobrar a sentença de quem já a tinha entregue."""
    from nucleo import panorama

    return panorama.tipo_do_arquivo(nome)


def reconstruir(url: str, entidade: str, registros,
                marcar_cpf=None, *,
                consentimento_novo: bool = False) -> tuple[int, int]:
    """Projeta o diário no banco. Devolve (gravados, pulados por tombstone).

    **IDEMPOTENTE**, e tem de ser: esta é a operação de recuperação, e uma
    recuperação que duplica tudo a cada execução é pior que não ter nenhuma.
    A chave é a impressão digital do próprio registro.

    REGISTRO ILEGÍVEL É PULADO. `deposito.ler_diario` devolve
    `{"_ilegivel": n}` para a linha truncada por queda no meio da escrita, e
    derrubar a projeção inteira por causa dela trocaria um defeito pequeno
    por um grande.

    `marcar_cpf` LIGA O FILTRO DE TOMBSTONE, e a assimetria é deliberada.
    Sem ele nada é filtrado; com ele, registro de quem foi apagado a pedido
    é pulado.

    Quem precisa do filtro é a RECUPERAÇÃO: restaurado um snapshot do
    diário anterior ao pedido, sem o filtro esta função ressuscita a pessoa
    e ninguém percebe — o apagamento é desfeito pela função que existe para
    consertar as coisas, e é o cenário mais provável de todos.

    Quem NÃO deve filtrar é `/api/cadastro`: ali o registro é o envio que a
    própria pessoa acabou de fazer, e isso é consentimento NOVO. Barrá-lo
    por um tombstone antigo diria a alguém que voltou por vontade própria
    que ela não pode voltar.

    Passar `marcar_cpf` é, portanto, declarar "estou reprojetando
    histórico". Passar `consentimento_novo=True` é declarar o contrário.

    E NÃO PASSAR NENHUM DOS DOIS, numa entidade que tem apagamento
    registrado, é ERRO — a função recusa em vez de adivinhar. A forma
    anterior tratava o esquecimento como "não filtre", e o único caminho de
    recuperação é uma chamada à mão, que é justamente a que esquece.

    O QUE ESTA FUNÇÃO NÃO PROJETA, e é deliberado: `pessoa.alcancavel` e
    `pessoa.tem_divergencia`. As duas se calculam cruzando o ACERVO com o
    cadastro, e o acervo ainda não é projetado. Escrevê-las só com o cadastro
    daria um número diferente com o mesmo nome do que `completude` publica —
    e dois números com um nome só é o pior tipo de erro de relatório.
    """
    campos = _campos_do_contrato()
    gravados = 0
    pulados = 0

    # ESQUECER O FILTRO FALHA FECHADO, e esta é a correção de uma forma
    # invertida. Antes, `marcar_cpf=None` significava "não filtre", e o
    # único jeito de recuperar histórico é uma chamada à mão — que é
    # exatamente a chamada que esquece o parâmetro. Quem esquecesse
    # ressuscitava quem pediu para sair, em silêncio.
    #
    # Agora: se a entidade TEM tombstone e ninguém disse como tratar, a
    # função recusa. Quando não há tombstone não há o que filtrar, e nada
    # muda para quem semeia dados de teste.
    apagados: set[str] = set()
    if not consentimento_novo:
        marcados = tombstones(url, entidade)
        if marcados and marcar_cpf is None:
            raise ValueError(
                "esta entidade tem apagamento a pedido registrado. Passe "
                "`marcar_cpf=portao.marcar_cpf` para pular quem foi "
                "apagado, ou `consentimento_novo=True` para declarar que "
                "estes registros são envios novos das próprias pessoas"
            )
        if marcar_cpf is not None:
            apagados = marcados
    with sessao(url, entidade) as cur:
        for registro in registros or ():
            if not isinstance(registro, dict):
                continue
            linha = registro.get("linha")
            if not isinstance(linha, dict):
                continue
            cpf = _digitos(linha.get("cpf"))
            if apagados and marcar_cpf(cpf) in apagados:
                pulados += 1
                continue
            if not cpf:
                continue

            marca = _impressao(registro)
            quando = str(registro.get("recebido_em") or "") or None

            # GRAVA SE AINDA NÃO HÁ, numa instrução só. Era "olha e depois
            # grava": duas recuperações ao mesmo tempo viam as duas a tabela
            # vazia e gravavam as duas. O índice único é quem decide.
            cur.execute(
                "INSERT INTO recebimento (entidade, tipo, recebido_em, "
                "origem, payload, sha256) VALUES "
                "(%s, 'cadastro', COALESCE(%s::timestamptz, now()), %s, "
                "%s::jsonb, %s) "
                "ON CONFLICT (entidade, sha256) WHERE sha256 <> '' "
                "DO NOTHING RETURNING id",
                (entidade, quando, str(registro.get("protocolo") or ""),
                 json.dumps(registro, ensure_ascii=False), marca),
            )
            novo = cur.fetchone()
            if novo:
                recebimento_id = novo[0]
                gravados += 1
            else:
                cur.execute(
                    "SELECT id FROM recebimento "
                    "WHERE entidade = %s AND sha256 = %s", (entidade, marca))
                recebimento_id = cur.fetchone()[0]

            # CAMADA 2 — toda afirmação sobrevive. Gravar por cima apagaria a
            # anterior, e a divergência sumiria junto com ela.
            for campo in campos:
                cur.execute(
                    "INSERT INTO pessoa_afirmacao (entidade, cpf, campo, "
                    "valor, fonte, recebimento_id, afirmado_em) VALUES "
                    "(%s, %s, %s, %s, 'cadastro', %s, "
                    "COALESCE(%s::timestamptz, now())) "
                    "ON CONFLICT DO NOTHING",
                    (entidade, cpf, campo, str(linha.get(campo) or ""),
                     recebimento_id, quando),
                )

            # O VIGENTE sai das DUAS fontes, com o acervo vencendo — não do
            # último que escreveu. Ver `_recalcular_pessoa`.
            _recalcular_pessoa(cur, entidade, cpf)

            # O DOCUMENTO: só o metadado. Os bytes ficam no disco — PDF em
            # coluna faz o banco inchar e não melhora resposta nenhuma.
            #
            # `tem_texto` SAI DO DIÁRIO, e é gravado SEMPRE. Esta inserção
            # não o escrevia: a coluna ficava no padrão `false` para TODO
            # documento, legível ou não — uma coluna que mentia por omissão
            # e que só não fazia estrago porque ninguém a lia. O `DO UPDATE`
            # existe para a reprojeção CONSERTAR as linhas antigas.
            sem_texto = set(registro.get("aguardando_leitura") or [])
            somas_deste_envio = [
                str(soma) for nome, soma
                in (registro.get("arquivos") or {}).items()
                if _tipo_do_arquivo(nome)
            ]
            # O REENVIO SUBSTITUI. Os arquivos do envio anterior saem da
            # entrega (vão para o histórico), e as linhas deles ficavam aqui
            # para sempre: a fila de leitura contava documento que não está
            # mais na entrega, e os fatos lidos de uma sentença substituída
            # continuavam alimentando o motor. Medido em 10/11/2026.
            #
            # SÓ O QUE VEIO DO CADASTRO. O que o sindicato entregou sobre a
            # mesma pessoa não é dela para substituir.
            #
            # Os achados saem ANTES dos documentos, e só os de documento que
            # está saindo — um mesmo arquivo reenviado igual mantém os dele,
            # inclusive a leitura que uma pessoa já fez.
            cur.execute(
                "DELETE FROM achado a WHERE a.cpf = %s AND a.documento IN ("
                "  SELECT d.sha256 FROM documento d WHERE d.cpf = %s "
                "  AND d.origem = 'cadastro' AND NOT (d.sha256 = ANY(%s))"
                ") AND NOT EXISTS ("
                "  SELECT 1 FROM documento s WHERE s.cpf = a.cpf "
                "  AND s.sha256 = a.documento AND s.origem = 'sindicato')",
                (cpf, cpf, somas_deste_envio),
            )
            cur.execute(
                "DELETE FROM documento WHERE cpf = %s AND origem = 'cadastro' "
                "AND NOT (sha256 = ANY(%s))",
                (cpf, somas_deste_envio),
            )
            for nome, soma in (registro.get("arquivos") or {}).items():
                tipo = _tipo_do_arquivo(nome)
                if not tipo:
                    continue
                cur.execute(
                    "INSERT INTO documento (entidade, cpf, tipo, sha256,"
                    " tem_texto, origem) VALUES (%s,%s,%s,%s,%s,'cadastro') "
                    "ON CONFLICT (entidade, cpf, tipo, sha256) "
                    "DO UPDATE SET tem_texto = EXCLUDED.tem_texto",
                    (entidade, cpf, tipo, str(soma), nome not in sem_texto),
                )

            # CAMADA 3 — o processo que a pessoa declarou acompanhar.
            from nucleo import cadastro as conta

            for numero in conta.numeros_de_processo(
                linha.get("numeros_de_processo") or ""
            ):
                cur.execute(
                    "INSERT INTO processo (entidade, numero) VALUES (%s,%s) "
                    "ON CONFLICT DO NOTHING", (entidade, numero),
                )
                cur.execute(
                    "INSERT INTO vinculo (entidade, cpf, numero) "
                    "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                    (entidade, cpf, numero),
                )
    return gravados, pulados


#: Campos que o acervo e o cadastro podem afirmar sobre a mesma pessoa. É
#: sobre eles que a divergência se mede — e só sobre eles: comparar um campo
#: que só uma das fontes tem marcaria divergência em toda linha.
CAMPOS_COMUNS = (
    "nome_completo", "email", "telefone", "cargo", "situacao", "unidade",
    "data_nascimento", "data_ingresso", "data_aposentadoria",
    "filiado_desde", "filiado_ate",
)


def _vigentes(cur, cpf: str) -> dict[str, dict[str, str]]:
    """campo -> {fonte: último valor afirmado}."""
    cur.execute(
        "SELECT DISTINCT ON (campo, fonte) campo, fonte, valor "
        "FROM pessoa_afirmacao WHERE cpf = %s "
        "ORDER BY campo, fonte, afirmado_em DESC, id DESC", (cpf,)
    )
    saida: dict[str, dict[str, str]] = {}
    for campo, fonte, valor in cur.fetchall():
        saida.setdefault(campo, {})[fonte] = valor
    return saida


def _recalcular_pessoa(cur, entidade: str, cpf: str) -> None:
    """O valor VIGENTE de uma pessoa, das duas fontes.

    **O ACERVO VENCE**, e isso estava escrito no esquema desde o começo sem
    ninguém implementar: o valor vigente é o do sindicato até ele homologar
    outra coisa. A ordem de chegada não decide qual versão da verdade entra
    na base — se decidisse, quem se cadastrasse depois reescreveria o
    cadastro do sindicato só por ter chegado por último.

    E A AFIRMAÇÃO DO FILIADO NÃO SOME: ela continua na camada 2, e é dela que
    a divergência existe. Divergência não se resolve sozinha: marca e mostra.
    """
    cur.execute(_SQL_DA_PESSOA, _linha_da_pessoa(entidade, cpf,
                                                 _vigentes(cur, cpf)))


def _linha_da_pessoa(entidade: str, cpf: str, por_campo: dict) -> tuple:
    """Os valores da linha de `pessoa`, do que as fontes afirmam. PURA, para
    servir a quem recalcula uma pessoa e a quem recalcula quarenta mil."""

    def valor(campo: str) -> str:
        fontes = por_campo.get(campo, {})
        # Preenchido vence vazio, e entre dois preenchidos o acervo vence.
        return (fontes.get("acervo") or fontes.get("cadastro") or "").strip()

    divergente = any(
        (por_campo.get(c, {}).get("acervo") or "").strip()
        and (por_campo.get(c, {}).get("cadastro") or "").strip()
        and (por_campo[c]["acervo"].strip()
             != por_campo[c]["cadastro"].strip())
        for c in CAMPOS_COMUNS
    )

    # ALCANÇÁVEL: CPF que fecha E e-mail que serve, de QUALQUER fonte — quem
    # se cadastrou com e-mail bom é alcançável ainda que a planilha do
    # sindicato não tenha o dela.
    #
    # NÃO É O MESMO NÚMERO que `completude.inalcancaveis` publica, e não deve
    # ser: aquele mede a QUALIDADE DA EXPORTAÇÃO do sindicato, e por isso
    # olha só a planilha. São duas perguntas, e juntá-las daria dois números
    # com um nome só.
    from nucleo import cadastro as conta

    emails = [v for fontes in [por_campo.get("email", {})]
              for v in fontes.values() if v and v.strip()]
    alcancavel = bool(conta.cpf_valido(cpf)) and any(
        conta.EMAIL.match(e.strip()) for e in emails
    )

    return (entidade, cpf, valor("nome_completo"), valor("email"),
            valor("cargo"), valor("situacao"), valor("data_nascimento"),
            alcancavel, divergente)


_SQL_DA_PESSOA = (
    "INSERT INTO pessoa (entidade, cpf, nome, email, cargo, situacao, "
    "data_nascimento, alcancavel, tem_divergencia, atualizado_em) "
    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s, now()) "
    "ON CONFLICT (entidade, cpf) DO UPDATE SET "
    "nome = EXCLUDED.nome, email = EXCLUDED.email, "
    "cargo = EXCLUDED.cargo, situacao = EXCLUDED.situacao, "
    "data_nascimento = EXCLUDED.data_nascimento, "
    "alcancavel = EXCLUDED.alcancavel, "
    "tem_divergencia = EXCLUDED.tem_divergencia, atualizado_em = now()"
)

#: De quantas em quantas pessoas a planilha é projetada. Uma a uma eram
#: quatrocentas mil idas ao banco numa base de 40 mil (27 s, medidos); tudo
#: de uma vez seguraria a planilha inteira em parâmetros de uma consulta só.
PESSOAS_POR_VEZ = 2000


def _recalcular_pessoas(cur, entidade: str, cpfs: list[str]) -> None:
    """`_recalcular_pessoa` para muitas: UMA leitura e uma gravação em bloco
    por pedaço, com a mesma regra (`_linha_da_pessoa`)."""
    for i in range(0, len(cpfs), PESSOAS_POR_VEZ):
        pedaco = cpfs[i:i + PESSOAS_POR_VEZ]
        cur.execute(
            "SELECT DISTINCT ON (cpf, campo, fonte) cpf, campo, fonte, valor "
            "FROM pessoa_afirmacao WHERE cpf = ANY(%s) "
            "ORDER BY cpf, campo, fonte, afirmado_em DESC, id DESC",
            (pedaco,))
        vigentes: dict[str, dict[str, dict[str, str]]] = {}
        for cpf, campo, fonte, valor in cur.fetchall():
            vigentes.setdefault(cpf, {}).setdefault(campo, {})[fonte] = valor
        cur.executemany(_SQL_DA_PESSOA, [
            _linha_da_pessoa(entidade, cpf, vigentes.get(cpf, {}))
            for cpf in pedaco])


def projetar_acervo(url: str, entidade: str, pessoas) -> int:
    """A planilha do sindicato vira base consultável.

    ERA O BURACO DO PRODUTO: `acervo.jsonl` alimentava UMA tela — o retrato
    da base — e parava ali. O motor nunca via a planilha, e tudo o que o
    produto afirmava sobre alguém saía do que a PESSOA digitara no portal.
    Um sindicato com 4.812 filiados e 200 cadastrados via um painel de 200.

    `pessoas` são as de `acervo.ler`: uma por LINHA, e a mesma pessoa pode
    aparecer em várias. Consolidamos por CPF com a regra do leitor —
    preenchido vence vazio —, porque a divergência DENTRO da planilha já foi
    marcada lá, como achado, e remarcá-la aqui não acrescenta nada.
    """
    linhas = [p for p in pessoas or () if getattr(p, "cpf", "")]
    if not linhas:
        return 0

    # Um recebimento por INGESTÃO, não por linha: o que chegou foi o arquivo.
    marca = hashlib.sha256(
        json.dumps([[p.cpf, p.linha_no_arquivo, p.campos] for p in linhas],
                   sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    consolidado: dict[str, dict[str, str]] = {}
    for p in linhas:
        alvo = consolidado.setdefault(p.cpf, {})
        for campo, valor in (p.campos or {}).items():
            if str(valor or "").strip() or campo not in alvo:
                alvo[campo] = str(valor or "").strip()

    with sessao(url, entidade) as cur:
        cur.execute(
            "INSERT INTO recebimento (entidade, tipo, origem, payload, "
            "sha256) VALUES (%s, 'acervo', %s, %s::jsonb, %s) "
            "ON CONFLICT (entidade, sha256) WHERE sha256 <> '' "
            "DO NOTHING RETURNING id",
            (entidade, f"{len(linhas)} linha(s)",
             json.dumps({"linhas": len(linhas)}), marca),
        )
        novo = cur.fetchone()
        if novo:
            recebimento_id = novo[0]
        else:
            cur.execute(
                "SELECT id FROM recebimento "
                "WHERE entidade = %s AND sha256 = %s", (entidade, marca))
            recebimento_id = cur.fetchone()[0]

        from nucleo import cadastro as conta

        # EM BLOCO. A regra é a mesma de antes, linha por linha; o que muda
        # é quantas vezes se vai ao banco.
        cur.executemany(
            "INSERT INTO pessoa_afirmacao (entidade, cpf, campo, "
            "valor, fonte, recebimento_id) "
            "VALUES (%s,%s,%s,%s,'acervo',%s) ON CONFLICT DO NOTHING",
            [(entidade, cpf, campo, valor, recebimento_id)
             for cpf, campos in consolidado.items()
             for campo, valor in campos.items()])
        _recalcular_pessoas(cur, entidade, list(consolidado))
        vinculos = [(cpf, numero)
                    for cpf, campos in consolidado.items()
                    for numero in conta.numeros_de_processo(
                        campos.get("numeros_de_processo") or "")]
        if vinculos:
            cur.executemany(
                "INSERT INTO processo (entidade, numero) VALUES (%s,%s) "
                "ON CONFLICT DO NOTHING",
                [(entidade, numero) for _, numero in vinculos])
            cur.executemany(
                "INSERT INTO vinculo (entidade, cpf, numero, fonte) "
                "VALUES (%s,%s,%s,'acervo') ON CONFLICT DO NOTHING",
                [(entidade, cpf, numero) for cpf, numero in vinculos])
    return len(consolidado)


def tem_gente(url: str, entidade: str) -> bool:
    """A base desta entidade tem ALGUÉM? Uma linha, e não a base inteira."""
    with sessao(url, entidade) as cur:
        cur.execute("SELECT 1 FROM pessoa LIMIT 1")
        return cur.fetchone() is not None


def base(url: str, entidade: str, cpfs=None) -> list[dict]:
    """TODA a base da entidade — a planilha do sindicato mais os cadastros.

    É o que o motor passa a responder. `cadastros()` continua existindo e
    continua sendo só o cadastro: é ele que o teste de concordância compara
    com o diário, e misturar as fontes ali apagaria essa garantia.

    Cada registro sai com `fonte_cadastro`, para que o panorama possa dizer
    quantos da base já mandaram documento — são dois números diferentes, e o
    gestor precisa dos dois.
    """
    linhas, fontes, arquivos = {}, {}, {}
    # `cpfs` É PARA QUEM QUER POUCA GENTE (a tela do escritório, com os
    # casos dele): os MESMOS registros da busca inteira, só os daqueles
    # CPFs. Buscar 40 mil pessoas para mostrar doze custava 400 MB.
    so, argumentos = "", ()
    if cpfs is not None:
        cpfs = sorted({_digitos(c) for c in cpfs})
        if not cpfs:
            return []
        so, argumentos = " WHERE cpf = ANY(%s)", (cpfs,)
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT DISTINCT ON (cpf, campo, fonte) cpf, campo, fonte, valor "
            "FROM pessoa_afirmacao" + so + " "
            "ORDER BY cpf, campo, fonte, afirmado_em DESC, id DESC",
            argumentos,
        )
        _consolidar(cur.fetchall(), linhas, fontes)
        cur.execute("SELECT cpf, tipo, sha256 FROM documento" + so,
                    argumentos)
        for cpf, tipo, soma in cur.fetchall():
            arquivos.setdefault(cpf, {})[tipo] = soma

    return [
        _registro(cpf, linha, arquivos, fontes)
        for cpf, linha in sorted(linhas.items())
    ]


def carimbo(url: str, entidade: str) -> str:
    """Um resumo BARATO de tudo que a base desta entidade tem agora — muda
    sempre que entra, sai ou muda algo de que as telas dependem.

    `pessoa_afirmacao` só recebe linha nova (planilha, cadastro, reenvio) ou
    perde linha (apagamento): contagem e maior `id` pegam os dois. Documento,
    achado e pedido de apagamento entram pela contagem; a leitura humana
    troca achados sem mudar a contagem, e por isso o tamanho do que foi
    achado entra junto. É UMA consulta, de contagem.
    """
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT (SELECT count(*) FROM pessoa_afirmacao), "
            "(SELECT coalesce(max(id), 0) FROM pessoa_afirmacao), "
            "(SELECT count(*) FROM documento), "
            "(SELECT count(*) FROM achado), "
            "(SELECT coalesce(sum(length(valor) + length(trecho)), 0) "
            " FROM achado), "
            "(SELECT count(*) FROM tombstone)")
        return ":".join(str(x) for x in cur.fetchone())


def _consolidar(filas, linhas: dict, fontes: dict) -> None:
    """A REGRA DE PRECEDÊNCIA, num lugar só.

    "O acervo vence, e o preenchido vence o vazio" é regra de PRODUTO, e
    estava escrita só aqui dentro. `registro_do_cpf` precisa exatamente
    dela, e reimplementá-la lá daria duas regras que divergem — foi
    justamente regra escrita em dois lugares que produziu metade dos
    achados da auditoria. Então sai de dentro de `base` e passa a ser
    chamada pelas duas.
    """
    for cpf, campo, fonte, valor in filas:
        fontes.setdefault(cpf, set()).add(fonte)
        alvo = linhas.setdefault(cpf, {"cpf": cpf})
        atual = alvo.get(campo, "")
        if fonte == "acervo":
            if str(valor or "").strip() or not atual:
                alvo[campo] = valor
        elif not str(atual or "").strip():
            alvo[campo] = valor


def _registro(cpf: str, linha: dict, arquivos: dict, fontes: dict) -> dict:
    """A forma em que a base sai. Uma função para as duas leituras darem a
    MESMA forma — forma divergente é divergência que nenhum teste pega."""
    return {
        "protocolo": "",
        "linha": linha,
        "arquivos": arquivos.get(cpf, {}),
        "fonte_cadastro": "cadastro" in fontes.get(cpf, set()),
    }


def registro_do_cpf(url: str, entidade: str, cpf: str) -> dict | None:
    """O registro de UMA pessoa, filtrado no banco. `None` se não está lá.

    `/api/meu-cadastro` chamava `base()` — a base nominal inteira da
    entidade — e descartava tudo menos uma linha com `next(...)`. O pedido
    de uma pessoa pelos dados DELA transportava a base completa do sindicato
    para a memória do processo, a cada carregamento de tela. Medido pela
    auditoria: 21 MB de pico para 4.000 pessoas, para responder uma linha.

    As rotas irmãs já faziam certo — `achados_do_cpf`, `documentos_do_cpf` e
    `processos_do_cpf` filtram `WHERE cpf = %s`. Esta era a única que
    filtrava em Python, depois do banco.

    A precedência é a de `_consolidar`, a mesma de `base`, de propósito.
    """
    digitos = _digitos(cpf)
    if len(digitos) != 11:
        return None
    linhas, fontes, arquivos = {}, {}, {}
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT DISTINCT ON (cpf, campo, fonte) cpf, campo, fonte, valor "
            "FROM pessoa_afirmacao WHERE cpf = %s "
            "ORDER BY cpf, campo, fonte, afirmado_em DESC, id DESC",
            (digitos,),
        )
        _consolidar(cur.fetchall(), linhas, fontes)
        if not linhas:
            return None
        cur.execute(
            "SELECT cpf, tipo, sha256 FROM documento WHERE cpf = %s",
            (digitos,),
        )
        for c, tipo, soma in cur.fetchall():
            arquivos.setdefault(c, {})[tipo] = soma
    return _registro(digitos, linhas[digitos], arquivos, fontes)


def cadastros(url: str, entidade: str) -> list[dict]:
    """Os cadastros desta entidade, na MESMA FORMA que o diário entrega.

    Mesma forma de propósito: `panorama.montar` não precisa saber de onde o
    dado veio, e é isso que permite ao teste comparar os dois caminhos sem
    adaptador no meio — adaptador no meio do teste é onde a divergência se
    esconde.

    Reconstrói da CAMADA 2, não do payload cru da camada 1. Ler o payload de
    volta seria ler o arquivo através do banco e não provaria projeção
    nenhuma; assim, um campo perdido na projeção faz o teste de concordância
    reprovar.
    """
    linhas: dict[str, dict] = {}
    arquivos: dict[str, dict] = {}
    with sessao(url, entidade) as cur:
        # DISTINCT ON com ORDER BY afirmado_em DESC: o vigente é o ÚLTIMO
        # afirmado, e as anteriores continuam na tabela.
        cur.execute(
            "SELECT DISTINCT ON (cpf, campo) cpf, campo, valor "
            "FROM pessoa_afirmacao WHERE fonte = 'cadastro' "
            "ORDER BY cpf, campo, afirmado_em DESC"
        )
        for cpf, campo, valor in cur.fetchall():
            linhas.setdefault(cpf, {})[campo] = valor
        cur.execute("SELECT cpf, tipo, sha256 FROM documento")
        for cpf, tipo, soma in cur.fetchall():
            arquivos.setdefault(cpf, {})[tipo] = soma

    return [
        {"protocolo": "", "linha": linha, "arquivos": arquivos.get(cpf, {})}
        for cpf, linha in sorted(linhas.items())
    ]


def guardar_achados(url: str, entidade: str, cpf: str, documento: str,
                    achados) -> int:
    """Os fatos extraídos de um documento, COM O TRECHO de onde saíram.

    O trecho é a razão de o produto poder afirmar o que afirma: um humano
    confere a extração lendo uma linha, sem abrir o PDF. Extração sem trecho
    é palpite com cara de dado — por isso ele é coluna, não comentário.

    Gravado UMA VEZ, no recebimento. Reler o PDF a cada carregamento de tela
    é consulta de minutos para responder uma página.
    """
    gravados = 0
    with sessao(url, entidade) as cur:
        for a in achados or ():
            cur.execute(
                "INSERT INTO achado (entidade, cpf, documento, tipo, valor, "
                "confianca, trecho, posicao, metodo) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (entidade, cpf, documento, a.tipo, a.valor, a.confianca,
                 a.trecho, a.posicao, a.metodo),
            )
            gravados += cur.rowcount
    return gravados


def achados_do_cpf(url: str, entidade: str, cpf: str) -> list:
    """Os achados gravados desta pessoa, na forma que `leitura` devolve.

    Mesma forma de propósito: quem consome não precisa saber se o fato veio
    de um PDF lido agora ou de uma linha gravada na chegada.
    """
    from nucleo import leitura as mod

    digitos = _digitos(cpf)
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT tipo, valor, confianca, trecho, posicao, metodo "
            "FROM achado WHERE cpf = %s ORDER BY posicao, tipo", (digitos,)
        )
        return [
            mod.Achado(tipo=t, valor=v, confianca=c, trecho=tr,
                       posicao=pos, metodo=m)
            for t, v, c, tr, pos, m in cur.fetchall()
        ]


def fatos_lidos_da_entidade(url: str, entidade: str) -> dict[str, dict]:
    """{cpf: fatos confiáveis} de TODA a entidade, numa consulta só.

    Existe para o painel e para a reavaliação, que olham a base inteira.
    `achados_do_cpf` responde por uma pessoa, e chamá-la em laço faria o
    painel custar uma ida ao banco por filiado — que foi a razão ORIGINAL de
    o painel não ler documento, e não pode voltar pela porta dos fundos. Há
    teste contando os comandos.

    Quem não tem achado nenhum NÃO aparece no dicionário: ausência aqui é
    "olhamos, e os documentos desta pessoa não disseram nada".
    """
    from nucleo import leitura as mod

    por_cpf: dict[str, list] = {}
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT cpf, tipo, valor, confianca, trecho, posicao, metodo "
            "FROM achado ORDER BY cpf, posicao, tipo"
        )
        for cpf, t, v, c, tr, pos, m in cur.fetchall():
            por_cpf.setdefault(cpf, []).append(
                mod.Achado(tipo=t, valor=v, confianca=c, trecho=tr,
                           posicao=pos, metodo=m))
    return {cpf: mod.fatos_confiaveis(achados)
            for cpf, achados in por_cpf.items()}


def aguardando_leitura(url: str, entidade: str) -> tuple[int, int]:
    """(documentos, pessoas) que esperam leitura HUMANA nesta entidade.

    São os documentos que abrem mas não têm texto que a máquina leia. Uma
    consulta, contagem pura — não cresce com a base.
    """
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT count(*), count(DISTINCT cpf) FROM documento "
            "WHERE NOT tem_texto AND leitura_humana = ''"
        )
        documentos, pessoas = cur.fetchone()
    return int(documentos), int(pessoas)


def nem_pessoa_leu(url: str, entidade: str) -> int:
    """Quantos documentos uma pessoa abriu e NÃO conseguiu ler. É a lista de
    a quem o sindicato tem de pedir de novo."""
    with sessao(url, entidade) as cur:
        cur.execute("SELECT count(*) FROM documento "
                    "WHERE leitura_humana = 'ilegivel'")
        return int(cur.fetchone()[0])


#: Teto da lista devolvida ao painel. A fila pode ser maior; a contagem do
#: painel diz o total, e ninguém confere mais que isto numa sentada.
TETO_DA_FILA = 200


def fila_de_leitura(url: str, entidade: str, situacao: str = "") -> list[dict]:
    """Os documentos que a máquina não leu, com o NOME de quem é.

    `situacao` é o valor de `leitura_humana`: `''` para o que ainda espera,
    `'ilegivel'` para o que nem uma pessoa conseguiu. Do mais antigo para o
    mais novo: quem mandou primeiro espera há mais tempo.
    """
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT d.cpf, coalesce(p.nome, '') AS nome, d.tipo, d.sha256,"
            " d.recebido_em "
            "FROM documento d LEFT JOIN pessoa p "
            "  ON p.entidade = d.entidade AND p.cpf = d.cpf "
            "WHERE NOT d.tem_texto AND d.leitura_humana = %s "
            "ORDER BY d.recebido_em, d.cpf, d.tipo LIMIT %s",
            (situacao, TETO_DA_FILA),
        )
        colunas = [d.name for d in cur.description]
        return [dict(zip(colunas, linha)) for linha in cur.fetchall()]


def projetar_leituras(url: str, entidade: str, registros) -> int:
    """Projeta as leituras humanas no banco. Devolve quantas valeram.

    IDEMPOTENTE, e serve aos dois caminhos: a rota passa a leitura que
    acabou de gravar, e a RECUPERAÇÃO passa o arquivo inteiro. A última
    leitura de cada documento vence — o gestor pode corrigir a própria
    leitura, e a história fica no arquivo.

    LEITURA DE DOCUMENTO QUE NÃO EXISTE MAIS É PULADA: a pessoa pode ter
    reenviado depois, e o fato lido de um documento substituído não é fato
    sobre o documento de agora.
    """
    from . import conferencia

    valeram = 0
    with sessao(url, entidade) as cur:
        for registro in registros or ():
            cpf = _digitos(str(registro.get("cpf", "")))
            soma = str(registro.get("documento", ""))
            resultado = registro.get("resultado")
            if not cpf or not soma or resultado not in conferencia.RESULTADOS:
                continue
            cur.execute(
                "UPDATE documento SET leitura_humana = %s "
                "WHERE cpf = %s AND sha256 = %s",
                (resultado, cpf, soma),
            )
            if not cur.rowcount:
                continue
            cur.execute(
                "DELETE FROM achado WHERE cpf = %s AND documento = %s "
                "AND metodo = 'pessoa'", (cpf, soma),
            )
            for a in conferencia.achados_de(registro):
                cur.execute(
                    "INSERT INTO achado (entidade, cpf, documento, tipo,"
                    " valor, confianca, trecho, posicao, metodo, conferido) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,true) "
                    "ON CONFLICT DO NOTHING",
                    (entidade, cpf, soma, a.tipo, a.valor, a.confianca,
                     a.trecho, a.posicao, a.metodo),
                )
            valeram += 1
    return valeram


def processos_para_acompanhar(url: str, entidade: str) -> list[str]:
    """Todos os processos desta entidade, de qualquer fonte.

    O COLETOR LIA SÓ O DIÁRIO DE CADASTRO, e por isso não enxergava os
    números que vieram da PLANILHA do sindicato — justamente os que a pessoa
    não precisou digitar. O ciclo ficava quebrado no meio: a planilha trazia
    o processo, o `vinculo` guardava, e a coleta não ia buscar.

    SÓ OS QUE ALGUÉM AINDA TEM. A consulta lia a tabela `processo`, que o
    apagamento a pedido não limpa — de propósito: numa coletiva o mesmo
    número é de centenas. Mas com isso o processo de quem pediu para sair
    continuava sendo consultado no tribunal todo dia, para sempre (medido em
    12/11/2026). O que liga uma pessoa a um processo é `vinculo`, e esse o
    apagamento tira: processo que ninguém mais tem, ninguém mais consulta. O
    coletivo continua enquanto sobrar um filiado nele.
    """
    with sessao(url, entidade) as cur:
        cur.execute("SELECT DISTINCT numero FROM vinculo ORDER BY numero")
        return [n for (n,) in cur.fetchall()]


def processos_do_cpf(url: str, entidade: str, cpf: str) -> list[str]:
    """Os processos ligados a esta pessoa, venham de onde vierem.

    É a promessa da tela dela — "controle sobre as ações que já correm no seu
    nome" —, e ela só se cumpre com os números que o SINDICATO mandou: pedir
    a uma aposentada que ache 20 dígitos numa papelada e digite no celular é
    pedir que ela desista.
    """
    digitos = _digitos(cpf)
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT numero FROM vinculo WHERE cpf = %s ORDER BY numero",
            (digitos,),
        )
        return [n for (n,) in cur.fetchall()]


def documentos_do_cpf(url: str, entidade: str, cpf: str) -> tuple[str, ...]:
    """Que TIPOS de documento esta pessoa entregou — não o que eles dizem.

    É o que faz a pendência mudar de dono: quem mandou a sentença está
    esperando leitura, não providência.
    """
    digitos = _digitos(cpf)
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT DISTINCT tipo FROM documento WHERE cpf = %s ORDER BY tipo",
            (digitos,),
        )
        return tuple(t for (t,) in cur.fetchall())


def guardar_movimentos(url: str, entidade: str, movimentos) -> int:
    """A movimentação coletada, no banco. Devolve quantas linhas são novas.

    `movimento` existia no esquema e ninguém escrevia nela — a coleta ficava
    só no diário em arquivo. Sem ela no banco não há como saber quais
    processos JÁ FORAM COLETADOS ANTES, e sem isso o aviso não consegue
    distinguir estreia de novidade.
    """
    novas = 0
    with sessao(url, entidade) as cur:
        for m in movimentos or ():
            cur.execute(
                "INSERT INTO movimento (entidade, numero, grau, data, nome) "
                "VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (entidade, m.numero, m.grau, m.data, m.nome),
            )
            novas += cur.rowcount
    return novas


def processos_coletados(url: str, entidade: str) -> set[str]:
    """Os processos de que já se viu movimentação alguma vez.

    É o que separa ESTREIA de novidade. Um processo que não está aqui está
    sendo coletado pela primeira vez, e o histórico dele — a GIFA tem 600
    movimentos — não pode virar e-mail para ninguém.
    """
    with sessao(url, entidade) as cur:
        cur.execute("SELECT DISTINCT numero FROM movimento")
        return {n for (n,) in cur.fetchall()}


def chaves_ja_avisadas(url: str, entidade: str, cpf: str = "") -> set[str]:
    with sessao(url, entidade) as cur:
        if cpf:
            cur.execute(
                "SELECT chave FROM aviso_enviado WHERE cpf = %s", (cpf,)
            )
        else:
            cur.execute("SELECT cpf, chave FROM aviso_enviado")
            return {f"{c}|{k}" for c, k in cur.fetchall()}
        return {k for (k,) in cur.fetchall()}


def marcar_avisado(url: str, entidade: str, cpf: str, chaves,
                   motivo: str = "enviado") -> None:
    """Marca DEPOIS de a mensagem sair.

    A ordem é uma escolha com custo, e a escolha é esta: marcar antes e
    falhar o envio deixa a pessoa sem saber da sentença dela para sempre;
    enviar antes e falhar a marcação a faz receber duas vezes amanhã. Entre
    nunca saber e saber duas vezes, saber duas vezes.

    `motivo='estreia'` marca o histórico de um processo visto pela primeira
    vez — que NÃO foi avisado e não deve ser. Sem essa marca, a proteção da
    estreia dura um dia: o processo fica "conhecido", o histórico continua
    não-avisado, e na rodada seguinte a pessoa recebe os 600 movimentos que
    a estreia tinha evitado. Medido no vivo.
    """
    with sessao(url, entidade) as cur:
        for k in chaves or ():
            cur.execute(
                "INSERT INTO aviso_enviado (entidade, cpf, chave, motivo) "
                "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (entidade, cpf, k, motivo),
            )


def destinatarios(url: str, entidade: str) -> list:
    """Quem pediu aviso, com o e-mail do SINDICATO e os processos dele.

    O e-mail sai do acervo — a planilha do sindicato —, nunca do que a pessoa
    digitou: se fosse o digitado, bastaria alguém cadastrar o CPF de outra
    pessoa com o próprio e-mail para passar a receber a movimentação do
    processo dela.
    """
    from nucleo import aviso as mod

    quer: dict[str, bool] = {}
    email: dict[str, str] = {}
    nome: dict[str, str] = {}
    processos: dict[str, list[str]] = {}
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT DISTINCT ON (cpf, campo, fonte) cpf, campo, fonte, valor "
            "FROM pessoa_afirmacao WHERE campo IN "
            "('quer_aviso', 'email', 'nome_completo') "
            "ORDER BY cpf, campo, fonte, afirmado_em DESC, id DESC"
        )
        for cpf, campo, fonte, valor in cur.fetchall():
            if campo == "quer_aviso":
                # O opt-in é DELA: o sindicato não marca por ela.
                if fonte == "cadastro":
                    quer[cpf] = str(valor or "").strip().lower() == "sim"
            elif campo == "email" and fonte == "acervo":
                email[cpf] = valor
            elif campo == "nome_completo" and not nome.get(cpf):
                nome[cpf] = valor
        cur.execute("SELECT cpf, numero FROM vinculo")
        for cpf, numero in cur.fetchall():
            processos.setdefault(cpf, []).append(numero)

    return [
        mod.Destinatario(
            cpf=cpf, nome=nome.get(cpf, ""),
            email_do_sindicato=email.get(cpf, ""),
            quer_aviso=True, processos=tuple(sorted(processos.get(cpf, []))),
        )
        for cpf, pediu in sorted(quer.items()) if pediu
    ]


def registrar_leitura(url: str, entidade: str, *, quem_hash: str,
                      o_que: str, alvo_hash: str = "") -> None:
    """Quem viu dado nominal de quem, e quando.

    NUM PRODUTO DE CONSULTA O VAZAMENTO É UM `read`, não um `write`. Sem este
    registro, "quem viu o dado de quem" é pergunta sem resposta — e é a
    primeira que alguém faz depois de um incidente.

    SÓ MARCADOR, NUNCA CPF EM CLARO: um log de auditoria cheio de CPF é um
    segundo banco de dado pessoal, com retenção mais longa e menos cuidado
    que o primeiro.
    """
    with sessao(url, entidade) as cur:
        cur.execute(
            "INSERT INTO leitura (entidade, quem_hash, o_que, alvo_hash) "
            "VALUES (%s,%s,%s,%s)",
            (entidade, quem_hash, o_que, alvo_hash),
        )


# =====================================================================
# O APAGAMENTO A PEDIDO (LGPD art. 18, VI)
# =====================================================================

def marcar_tombstone(url: str, entidade: str, cpf_hash: str,
                     motivo: str, pedido_por: str) -> None:
    """Registra que esta pessoa foi apagada a pedido.

    É GRAVADO PRIMEIRO, E SOZINHO, e é isso que torna o apagamento
    retomável: com o tombstone no banco, a reingestão já para de trazer a
    pessoa de volta e qualquer resto pode ser apagado numa segunda passada.
    Na mesma transação das exclusões, uma falha desfaria o tombstone junto
    — a pessoa teria pedido para sair, o processo teria caído, e não haveria
    registro de que alguém pediu nada.

    SÓ MARCADOR, NUNCA CPF EM CLARO. A tabela existe para provar que a
    remoção foi deliberada, não para guardar o que se removeu.

    `motivo` e `pedido_por` são texto livre porque servem ao sindicato
    responder ao titular depois: apagamos em tal data, a pedido de quem.
    """
    with sessao(url, entidade) as cur:
        cur.execute(
            "INSERT INTO tombstone (entidade, cpf_hash, motivo, pedido_por) "
            "VALUES (%s,%s,%s,%s)",
            (entidade, cpf_hash, motivo, pedido_por),
        )


def pessoa_esta_na_base(url: str, entidade: str, cpf: str) -> bool:
    """Esta pessoa ainda está na base da entidade?

    É a pergunta de quem leu a base no começo de uma rodada e vai gravar
    (ou mandar e-mail) por pessoa só depois: entre uma coisa e outra ela
    pode ter sido apagada a pedido. `pessoa` é a última tabela que o
    apagamento limpa, então "não está" quer dizer que ele terminou.
    """
    with sessao(url, entidade) as cur:
        cur.execute("SELECT 1 FROM pessoa WHERE cpf = %s LIMIT 1", (cpf,))
        return cur.fetchone() is not None


def tombstones(url: str, entidade: str) -> set[str]:
    """Os marcadores de quem foi apagado a pedido nesta entidade.

    `set` e não lista porque todo uso é pertinência dentro de laço — a
    ingestão da planilha e a projeção do diário perguntam, por pessoa, se
    aquele marcador está aqui.
    """
    with sessao(url, entidade) as cur:
        cur.execute("SELECT cpf_hash FROM tombstone")
        return {linha[0] for linha in cur.fetchall()}


#: As tabelas que o apagamento limpa, NA ORDEM. `pessoa_afirmacao` depois
#: das que a referenciam, e `recebimento` tratado à parte abaixo.
#:
#: `leitura`, `processo` e `movimento` NÃO estão aqui, e é deliberado:
#: `leitura` guarda marcador e nunca CPF, e log que o próprio sistema apaga
#: não é log de auditoria; `processo` e `movimento` são sobre o PROCESSO, e
#: numa ação coletiva o mesmo número é de centenas de filiados — o que liga
#: a pessoa a ele é `vinculo`, e esse sai.
_TABELAS_DO_APAGAMENTO = (
    "achado", "documento", "vinculo", "oportunidade", "aviso_enviado",
    "pessoa_afirmacao", "pessoa",
)


def apagar_pessoa(url: str, entidade: str, cpf: str) -> dict[str, int]:
    """Apaga do banco tudo o que é desta pessoa. Devolve o que saiu.

    NUMA TRANSAÇÃO SÓ: um apagamento parcial do banco é pior que nenhum,
    porque deixa a pessoa meio existente e nenhuma consulta diz isso.

    O `recebimento` É O CUIDADO DESTA FUNÇÃO, e o motivo é um caminho para
    estragar dado de terceiro. `reconstruir` grava um recebimento por
    ENVIO — que é de uma pessoa só —, mas `projetar_acervo` grava um por
    INGESTÃO, compartilhado por todas as pessoas da planilha. Apagar o
    recebimento junto com uma pessoa anularia o `recebimento_id` de todas as
    outras, porque a coluna é `ON DELETE SET NULL`: a procedência dos
    vizinhos desapareceria em silêncio.

    Então o recebimento só sai quando NINGUÉM MAIS o referencia.
    """
    digitos = _digitos(cpf)
    saiu: dict[str, int] = {}
    with sessao(url, entidade) as cur:
        # OS RECEBIMENTOS QUE ESTA PESSOA REFERENCIAVA, capturados ANTES de
        # apagar as afirmações dela. Depois não há como saber quais eram.
        cur.execute(
            "SELECT DISTINCT recebimento_id FROM pessoa_afirmacao "
            "WHERE cpf = %s AND recebimento_id IS NOT NULL",
            (digitos,),
        )
        candidatos = [linha[0] for linha in cur.fetchall()]

        for tabela in _TABELAS_DO_APAGAMENTO:
            cur.execute(f"DELETE FROM {tabela} WHERE cpf = %s", (digitos,))
            if cur.rowcount:
                saiu[tabela] = cur.rowcount

        # SÓ OS DELA, E SÓ SE FICARAM SEM NINGUÉM.
        #
        # A primeira versão apagava `WHERE NOT EXISTS (...)` sem predicado
        # nenhum — varria TODO recebimento órfão visível. Medido: uma
        # ingestão sem relação com a pessoa foi destruída, e a contagem
        # devolvida atribuiu as duas ao pedido dela. A camada 1 é o "o que
        # exatamente nos mandaram?" e é irreversível.
        #
        # `entidade` no WHERE é redundante com a política, e está aqui de
        # propósito: um DELETE sem predicado de entidade tem a política como
        # única barreira, e o cabeçalho do esquema registra que isso já
        # falhou uma vez por falta do SET ROLE.
        if candidatos:
            cur.execute(
                "DELETE FROM recebimento r "
                "WHERE r.entidade = %s AND r.id = ANY(%s) "
                "AND NOT EXISTS ("
                "  SELECT 1 FROM pessoa_afirmacao a "
                "  WHERE a.recebimento_id = r.id"
                ")",
                (entidade, candidatos),
            )
            if cur.rowcount:
                saiu["recebimento"] = cur.rowcount
        # E O ENVIO DELA QUE NINGUÉM REFERENCIA (auditoria de 29/11/2026).
        # O recebimento de um CADASTRO é de uma pessoa só, e guarda em
        # `payload` a linha inteira; sem afirmação apontando para ele, o
        # passo acima não o via e ele ficava para sempre.
        cur.execute(
            "DELETE FROM recebimento r WHERE r.entidade = %s AND "
            "r.tipo = 'cadastro' AND regexp_replace("
            "coalesce(r.payload->'linha'->>'cpf', ''), '\\D', '', 'g') = %s",
            (entidade, digitos),
        )
        if cur.rowcount:
            saiu["recebimento"] = saiu.get("recebimento", 0) + cur.rowcount
    return saiu


class CatalogoIncoerente(Exception):
    """O catálogo mudou de conteúdo sem mudar de versão.

    Não é erro de banco nem de rede: é a declaração de origem mentindo. Quem
    chama não deve tentar de novo — alguém tem de subir a `versao` do arquivo.
    """


def registrar_oportunidades(url: str, entidade: str, cpf: str, oportunidades,
                            *, assinatura: str, digest: str) -> int:
    """Guarda o veredicto do motor, com a prova de qual catálogo o produziu.

    APPEND-ONLY POR ASSINATURA: a chave primária inclui
    `catalogo_assinatura`, então reavaliar sob catálogo novo INSERE em vez de
    sobrescrever. É isso que faz a transição existir — e tem de ser assim
    porque o veredicto antigo NÃO é recalculável: o catálogo que o produziu
    pode já ter sido editado em disco.

    IDEMPOTENTE SOB A MESMA ASSINATURA: a reavaliação roda por agendador, e
    um agendador que duplica a cada rodada enche a tabela de linhas iguais.
    Sob a mesma assinatura, o fato novo da pessoa atualiza a linha — e a
    história das afirmações dela já é append-only em `pessoa_afirmacao`.

    RECUSA QUANDO A ORIGEM MENTE, e esta é a trava que importa. Se já existe
    linha com esta assinatura e OUTRO digest, alguém editou o catálogo sem
    subir a `versao`: a linha que sairia daqui citaria uma origem que não
    produziu este veredicto. Prova falsa é pior que prova nenhuma, porque
    ninguém desconfia dela. Levanta `CatalogoIncoerente` e NADA é gravado —
    a exceção sai antes do commit, então a transação inteira volta.
    """
    if not assinatura:
        raise ValueError(
            "guardar veredicto sem assinatura de catálogo é guardar um "
            "resultado sem dizer de onde saiu"
        )
    digitos = _digitos(cpf)
    gravadas = 0
    with sessao(url, entidade) as cur:
        # A CONFERÊNCIA É DA ENTIDADE INTEIRA, não só deste CPF: a mentira
        # da declaração não é sobre uma pessoa, é sobre o arquivo.
        cur.execute(
            "SELECT DISTINCT catalogo_digest FROM oportunidade "
            "WHERE catalogo_assinatura = %s AND catalogo_digest <> %s",
            (assinatura, digest),
        )
        divergentes = [linha[0] for linha in cur.fetchall()]
        if divergentes:
            raise CatalogoIncoerente(
                f"o catálogo {assinatura!r} já produziu veredicto com outro "
                f"conteúdo (impressão {divergentes[0][:12]}, agora "
                f"{digest[:12]}). Alguém editou o arquivo sem subir a "
                f"`versao` — suba a versão do arquivo e reavalie, para que o "
                f"veredicto guardado diga de qual catálogo ele saiu."
            )

        for o in oportunidades:
            cur.execute(
                "INSERT INTO oportunidade (entidade, cpf, trilha, referencia,"
                " veredicto, motivos, falta, catalogo_assinatura,"
                " catalogo_digest) "
                "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s) "
                "ON CONFLICT (entidade, cpf, trilha, referencia,"
                " catalogo_assinatura) DO UPDATE SET "
                " veredicto = EXCLUDED.veredicto,"
                " motivos = EXCLUDED.motivos,"
                " falta = EXCLUDED.falta,"
                " catalogo_digest = EXCLUDED.catalogo_digest,"
                " avaliado_em = now()",
                (entidade, digitos, o.trilha, o.referencia, o.veredicto,
                 json.dumps(list(o.motivos), ensure_ascii=False),
                 json.dumps([{"quem": f.quem, "o_que": f.o_que}
                             for f in o.falta], ensure_ascii=False),
                 assinatura, digest),
            )
            gravadas += 1
    return gravadas


def oportunidades_de(url: str, entidade: str, cpf: str) -> list[dict]:
    """Os veredictos guardados desta pessoa, do catálogo mais antigo ao mais
    novo. Lista vazia é resposta: ou nunca foi avaliada, ou é de outra
    entidade — e a política do banco não distingue as duas de propósito."""
    digitos = _digitos(cpf)
    with sessao(url, entidade) as cur:
        cur.execute(
            "SELECT trilha, referencia, veredicto, motivos, falta,"
            " catalogo_assinatura, catalogo_digest, avaliado_em "
            "FROM oportunidade WHERE cpf = %s "
            "ORDER BY avaliado_em, catalogo_assinatura, trilha, referencia",
            (digitos,),
        )
        colunas = [d.name for d in cur.description]
        return [dict(zip(colunas, linha)) for linha in cur.fetchall()]


def mudancas(url: str, entidade: str, *, assinatura: str = "") -> list[dict]:
    """As oportunidades que MUDARAM de veredicto de um catálogo para o outro.

    É a pergunta que o sindicato faz quando um tema é julgado: "o que mudou?"
    E é a razão de a tabela ser append-only — a resposta NÃO é derivável do
    catálogo de hoje, porque o de ontem pode já ter sido editado em disco.

    VEREDICTO IGUAL SOB CATÁLOGO NOVO NÃO É TRANSIÇÃO. Sem esta regra, subir
    a versão faria o painel anunciar a base inteira como "mudou", e um
    painel que grita tudo não aponta nada.

    A PRIMEIRA AVALIAÇÃO DE ALGUÉM TAMBÉM NÃO É TRANSIÇÃO: não havia antes.
    Contá-la como mudança diria ao sindicato que a situação de um filiado
    novo mudou, quando ela apenas passou a ser conhecida.

    `assinatura` recorta pelo catálogo de agora. Sem ela, a história inteira.
    """
    with sessao(url, entidade) as cur:
        cur.execute(
            """
            WITH ordenado AS (
                SELECT cpf, trilha, referencia, veredicto,
                       catalogo_assinatura, avaliado_em,
                       LAG(veredicto) OVER j AS de,
                       LAG(catalogo_assinatura) OVER j AS assinatura_anterior
                FROM oportunidade
                WINDOW j AS (
                    PARTITION BY cpf, trilha, referencia
                    ORDER BY avaliado_em, catalogo_assinatura
                )
            )
            SELECT cpf, trilha, referencia, de, veredicto AS para,
                   assinatura_anterior, catalogo_assinatura AS assinatura,
                   avaliado_em
            FROM ordenado
            WHERE de IS NOT NULL AND de <> veredicto
              AND (%s = '' OR catalogo_assinatura = %s)
            ORDER BY avaliado_em, cpf, trilha, referencia
            """,
            (assinatura, assinatura),
        )
        colunas = [d.name for d in cur.description]
        return [dict(zip(colunas, linha)) for linha in cur.fetchall()]
