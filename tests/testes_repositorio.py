"""O repositório não pode aceitar um commit com dado de filiado.

POR QUE ISTO É UM TESTE, E NÃO UMA LINHA DE DOCUMENTAÇÃO

O `.gitignore` dizia, em comentário, "Dados: NUNCA versionar cadastro de
gente", e cobria `dados/`. Só que a raiz PADRÃO da aplicação é
`dados_portal` — `servidor/config.py` a declara assim. A regra guardava uma
pasta que o padrão não usa, e deixava rastreável a pasta que ele usa: PDF de
sentença, `filiados.csv`, `gestores.csv`, `entidades.json`, o manifesto, o
log de códigos de acesso em claro e o log de e-mails enviados com nome e
número de processo.

Achado por auditoria independente, que mediu com `git check-ignore` em vez de
ler o comentário.

Este estrago é diferente dos outros: um dado que entra num commit e é
empurrado não sai mais com um conserto. Sai reescrevendo história, num
repositório que pode já estar clonado em outro lugar. Por isso a regra passa
a ser conferida por programa, e conferida CONTRA O PADRÃO DO CÓDIGO: se
alguém mudar `PROTOCOL_RAIZ` de padrão e esquecer o `.gitignore`, é aqui que
aparece.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

falhas: list[str] = []


def checa(cond: bool, msg: str) -> None:
    if not cond:
        falhas.append(msg)


#: Os arquivos que a aplicação escreve na raiz de dados, e o que cada um
#: carrega. A lista é o que precisa estar coberto — não uma amostra.
ESCRITOS = {
    "demo-a/filiados.csv": "CPF, nome e e-mail de cada filiado",
    "demo-a/gestores.csv": "CPF e e-mail de quem abre o painel",
    "demo-a/acervo.jsonl": "a planilha inteira do sindicato",
    "demo-a/leituras.jsonl": "o que a sentença de cada pessoa diz",
    "demo-a/trocas_de_email.jsonl": "CPF e e-mails de troca pedida",
    "demo-a/dominios_confiados.txt": "os domínios de e-mail do sindicato",
    "demo-a/entrega/manifesto.csv": "quem entregou o quê",
    "demo-a/entrega/recebidos.jsonl": "o diário de cadastros",
    "demo-a/entrega/00000000000/sentenca.pdf": "a sentença de uma pessoa",
    "demo-a/movimentos.jsonl": "movimentação processual coletada",
    "entidades.json": "quais sindicatos este servidor atende",
    "codigos_enviados.log": "CÓDIGO DE ACESSO EM CLARO",
    "mensagens_enviadas.log": "corpo do e-mail: nome e processos",
}


def _ignorado(caminho: str) -> bool:
    r = subprocess.run(
        ["git", "check-ignore", "-q", caminho],
        cwd=RAIZ, capture_output=True,
    )
    # 0 = ignorado, 1 = não ignorado, 128 = erro (fora de repositório).
    if r.returncode not in (0, 1):
        raise RuntimeError(
            f"git check-ignore falhou ({r.returncode}): "
            f"{r.stderr.decode(errors='replace')}"
        )
    return r.returncode == 0


def _raiz_padrao() -> str:
    """A raiz que a aplicação usa quando ninguém declara nada.

    Lida do código, não escrita aqui à mão: é justamente a divergência entre
    o padrão e o `.gitignore` que este arquivo existe para pegar.
    """
    from servidor.config import carregar

    cfg = carregar({"PROTOCOL_MODO_ENSAIO": "1"})
    return cfg.raiz.as_posix().rstrip("/")


def t_a_raiz_padrao_esta_ignorada():
    raiz = _raiz_padrao()
    checa(_ignorado(f"{raiz}/qualquer-coisa"),
          f"a raiz de dados PADRÃO ({raiz!r}) não está no .gitignore — "
          f"um commit distraído versiona dado de filiado")


def t_cada_arquivo_que_a_aplicacao_escreve_esta_ignorado():
    raiz = _raiz_padrao()
    for relativo, oquee in ESCRITOS.items():
        caminho = f"{raiz}/{relativo}"
        checa(_ignorado(caminho),
              f"{caminho} está rastreável, e carrega {oquee}")


def t_nada_sensivel_ja_entrou_no_indice():
    """Ignorar depois não desfaz o que já está versionado.

    `git check-ignore` responde sobre a regra, não sobre o índice: arquivo
    já rastreado continua rastreado mesmo depois de entrar no `.gitignore`.
    Então vale perguntar ao índice também.
    """
    r = subprocess.run(["git", "ls-files"], cwd=RAIZ,
                       capture_output=True, text=True, check=True)
    rastreados = r.stdout.splitlines()
    suspeitos = [
        c for c in rastreados
        if c.startswith(("dados/", "dados_portal/"))
        or c.endswith((".pdf", "filiados.csv", "gestores.csv",
                       "entidades.json", "codigos_enviados.log",
                       "mensagens_enviadas.log"))
    ]
    checa(not suspeitos,
          f"arquivos de dado já estão versionados, e ignorar agora não os "
          f"tira do histórico: {suspeitos}")


def t_a_pasta_antiga_continua_ignorada():
    """`dados/` não era a raiz padrão, mas é usada à mão e por ferramenta.

    Consertar o padrão não é motivo para destravar a outra.
    """
    checa(_ignorado("dados/qualquer-coisa"),
          "dados/ deixou de estar ignorada")


def t_escritorio_nao_e_arquitetura():
    """ONDE O ESCRITÓRIO PODE EXISTIR NO CÓDIGO, conferido por programa.

    A regra mudou em 26/11/2026, por decisão de quem é dono do produto: o
    sindicato terceiriza o jurídico, e a ponte entre ele e o escritório
    contratado passou a ser parte do Produto B (`servidor/escritorios.py`).
    O escritório deixou de ser "só contrato".

    O QUE CONTINUA VALENDO, e é o que este teste guarda:

    1. **O NÚCLEO não sabe de escritório.** O que uma pessoa pode ou não
       pode fazer não depende de quem vai propor a ação. Se o motor passar
       a perguntar pelo escritório, o veredicto vira coisa do Produto A.
    2. **A ENTIDADE não tem um campo `escritorio`.** Um sindicato contrata
       vários, por ação; um campo na entidade é a hipótese antiga — um
       escritório dono do sindicato — voltando pela estrutura.

    A conferência é sobre IDENTIFICADOR, não sobre a palavra: `escritorio`
    sem acento é o jeito de a palavra virar código.
    """
    import re

    alvo = re.compile(r"\bescritorio\b")
    achados = []
    onde = [*sorted((RAIZ / "nucleo").rglob("*")),
            RAIZ / "servidor" / "entidades.py"]
    for _ in (0,):
        for caminho in onde:
            if caminho.suffix not in (".py", ".ts", ".tsx"):
                continue
            if ".test." in caminho.name:
                continue
            for n, linha in enumerate(
                caminho.read_text(encoding="utf-8").splitlines(), 1
            ):
                # Comentário é texto, não estrutura. A regra fala de
                # arquitetura, e um comentário que EXPLICA a regra tem de
                # poder nomeá-la.
                nua = linha.strip()
                if nua.startswith(("#", "//", "*", "/*")):
                    continue
                if alvo.search(linha):
                    achados.append(
                        f"{caminho.relative_to(RAIZ)}:{n}: {nua[:70]}")
    checa(not achados,
          "o escritório entrou no núcleo ou virou campo da entidade — a ponte "
          "com ele mora em servidor/escritorios.py:\n  "
          + "\n  ".join(achados))


def t_ha_um_so_lugar_que_monta_os_fatos_de_uma_pessoa():
    """`motor.Fatos(` é construído em UM lugar do código de produção.

    Eram dois construtores — um para a tela do filiado, que lia os
    documentos, e um para o painel e para o veredicto guardado, que fixava
    `tem_titulo=None`. Medido em 10/11/2026: a mesma pessoa recebia
    respostas diferentes conforme quem perguntava, e a prova guardada era a
    mais fraca das três.

    Um teste de concordância entre as três superfícies pega a divergência
    DEPOIS que ela existe. Este pega antes: um segundo `motor.Fatos(` em
    código de produção é um segundo jeito de montar os fatos, e é assim que
    a divergência nasce.
    """
    achados = []
    for pasta in ("nucleo", "servidor", "ferramentas"):
        for caminho in sorted((RAIZ / pasta).rglob("*.py")):
            for n, linha in enumerate(
                caminho.read_text(encoding="utf-8").splitlines(), 1
            ):
                if "motor.Fatos(" in linha and not linha.strip().startswith("#"):
                    achados.append(f"{caminho.relative_to(RAIZ)}:{n}")
    checa(len(achados) == 1 and achados[0].startswith("nucleo/panorama.py:"),
          f"os fatos de uma pessoa são montados em mais de um lugar (ou em "
          f"nenhum): {achados}")


def t_so_quem_opera_troca_o_email_de_quem_ja_entra():
    """Nenhuma ROTA alcança a troca de e-mail de quem já está no portão.

    A trava de T26 é esta: a planilha do gestor põe gente nova no acesso e
    PEDE a troca de quem já entra; quem faz a troca valer é a ferramenta de
    quem opera o servidor. Os testes de comportamento provam que a rota da
    planilha não troca. Este prova que não apareceu OUTRA rota que troque —
    que é como a trava se perde: alguém acha razoável um botão de "aprovar"
    no painel, e uma sessão de gestor volta a valer todas as contas.

    Conta as chamadas no código de produção. `trocar_email` tem um chamador
    (`trocas.aprovar`), e `aprovar` tem um (a ferramenta).
    """
    onde: dict[str, list[str]] = {"rol.trocar_email(": [],
                                  "trocas.aprovar(": [],
                                  "trocas.confiar_dominio(": []}
    for pasta in ("nucleo", "servidor", "ferramentas"):
        for caminho in sorted((RAIZ / pasta).rglob("*.py")):
            for n, linha in enumerate(
                caminho.read_text(encoding="utf-8").splitlines(), 1
            ):
                if linha.strip().startswith("#"):
                    continue
                for chamada in onde:
                    if chamada in linha:
                        onde[chamada].append(
                            str(caminho.relative_to(RAIZ)))
    checa(onde["rol.trocar_email("] == ["servidor/trocas.py"],
          f"`rol.trocar_email` tem de ter UM chamador, `trocas.aprovar`: "
          f"{onde['rol.trocar_email(']}")
    # CONFIAR NUM DOMÍNIO libera, de uma vez, todo mundo que esperava por
    # causa dele. Numa rota, seria a mesma sessão de gestor que mandou a
    # planilha se autorizando.
    # DUAS ferramentas de quem opera, e nenhuma rota: a de trocas, e a que
    # CRIA o sindicato (30/11/2026) — quem cria já sabe o domínio do órgão.
    # O que a trava proíbe é o servidor (uma sessão) chamar isto.
    checa(onde["trocas.confiar_dominio("]
          == ["ferramentas/sindicatos.py", "ferramentas/trocas_de_email.py"],
          f"`trocas.confiar_dominio` só pode ser chamada pelas ferramentas "
          f"de quem opera: {onde['trocas.confiar_dominio(']}")
    checa(onde["trocas.aprovar("] == ["ferramentas/trocas_de_email.py"],
          f"`trocas.aprovar` só pode ser chamada pela ferramenta de quem "
          f"opera, nunca por rota: {onde['trocas.aprovar(']}")


def t_gestor_nao_nomeia_gestor():
    """Nenhuma ROTA nomeia nem tira gestor, e nenhuma cria sindicato.

    A sessão de gestor vê a base inteira do sindicato. Se ela pudesse nomear
    outro gestor, uma conta comprometida se multiplicaria sozinha — e é o
    tipo de botão que parece razoável no painel ("convidar um colega"). Quem
    nomeia é quem opera o servidor, pela ferramenta, e criar o sindicato é o
    contrato.

    Conta os chamadores no código de produção, como o teste da troca de
    e-mail: os testes de comportamento provam o que a ferramenta faz, este
    prova que não apareceu OUTRO caminho.
    """
    onde: dict[str, list[str]] = {"rol.nomear_gestor(": [],
                                  "rol.destituir_gestor(": [],
                                  ".criar(": []}
    for pasta in ("nucleo", "servidor", "ferramentas"):
        for caminho in sorted((RAIZ / pasta).rglob("*.py")):
            for linha in caminho.read_text(encoding="utf-8").splitlines():
                if linha.strip().startswith("#"):
                    continue
                for chamada in onde:
                    if chamada in linha and "def criar(" not in linha:
                        onde[chamada].append(str(caminho.relative_to(RAIZ)))
    so_a_ferramenta = ["ferramentas/sindicatos.py"]
    checa(sorted(set(onde["rol.nomear_gestor("])) == so_a_ferramenta,
          f"`rol.nomear_gestor` só pode ser chamada pela ferramenta de quem "
          f"opera: {onde['rol.nomear_gestor(']}")
    checa(sorted(set(onde["rol.destituir_gestor("])) == so_a_ferramenta,
          f"`rol.destituir_gestor` só pode ser chamada pela ferramenta de "
          f"quem opera: {onde['rol.destituir_gestor(']}")
    # Quem cria entidade: a ferramenta, a semente da demonstração e o
    # ensaio de navegador. NUNCA o servidor que atende pedidos.
    checa("servidor/app.py" not in onde[".criar("],
          "apareceu uma chamada de `.criar(` em servidor/app.py: criar "
          "sindicato é ato de quem opera, não de rota")
    checa(sorted(set(onde[".criar("])) == [
              # demo.py: só o sindicato `demo-...`, numa pasta dela, em modo
              # ensaio — nunca na raiz de dados de um servidor de verdade.
              "ferramentas/demo.py",
              "ferramentas/ensaio_portal.py", "ferramentas/sindicatos.py",
              "servidor/semente.py"],
          f"quem cria entidade mudou — confira se é de propósito: "
          f"{sorted(set(onde['.criar(']))}")


#: módulo que o código importa -> pacote que o `pip` instala, quando os
#: nomes diferem.
_PACOTE_DO_MODULO = {
    "multipart": "python-multipart",
    # O starlette é a base do fastapi e vem com ele, na versão que ele
    # exige: declará-lo à parte seria fixar uma versão contra a outra.
    "starlette": "fastapi",
}


def t_o_servidor_instala_tudo_o_que_importa():
    """`servidor/requirements.txt` é o que uma implantação instala. Tudo o
    que o servidor, o núcleo e as ferramentas que o agendador roda importam
    de fora da biblioteca padrão tem de estar lá.

    MEDIDO em 12/11/2026, num ambiente limpo: instalado só por esse arquivo,
    o servidor subia e respondia — e não tinha `psycopg`. O import do banco
    é tardio (dentro de função), então nada quebrava na subida: quebrava na
    primeira consulta. Com o banco fora o portão falha fechado, e ninguém
    recebe código. A suíte nunca viu isso porque roda no ambiente de quem
    desenvolve, onde tudo já está instalado.
    """
    import ast
    import sys

    declarados = set()
    for linha in (RAIZ / "servidor" / "requirements.txt").read_text(
            encoding="utf-8").splitlines():
        nome = linha.split("#")[0].strip()
        for corte in ("[", ">", "<", "=", "~", "!", " "):
            nome = nome.split(corte)[0]
        if nome:
            declarados.add(nome.lower())

    arquivos = sorted((RAIZ / "servidor").glob("*.py")) \
        + sorted((RAIZ / "nucleo").glob("*.py")) \
        + [RAIZ / "ferramentas" / f"{n}.py" for n in (
            "coletar_movimentacao", "avisar_movimentacao",
            "reavaliar_oportunidades", "avisar_pedidos", "trocas_de_email",
            "ingerir_acervo", "ingerir_documentos", "apagar_filiado")]
    locais = {"servidor", "nucleo", "ferramentas"}
    faltam: dict[str, str] = {}
    for caminho in arquivos:
        arvore = ast.parse(caminho.read_text(encoding="utf-8"))
        for no in ast.walk(arvore):
            if isinstance(no, ast.Import):
                modulos = [a.name for a in no.names]
            elif isinstance(no, ast.ImportFrom) and no.level == 0:
                modulos = [no.module or ""]
            else:
                continue
            for modulo in modulos:
                topo = modulo.split(".")[0]
                if (not topo or topo in locais
                        or topo in sys.stdlib_module_names):
                    continue
                pacote = _PACOTE_DO_MODULO.get(topo, topo).lower()
                if pacote not in declarados:
                    faltam.setdefault(pacote, str(caminho.relative_to(RAIZ)))
    checa(not faltam,
          f"importado e FORA de servidor/requirements.txt (uma implantação "
          f"não teria): {faltam}")


def _ambiente_de_exemplo() -> tuple[dict[str, str], set[str]]:
    """(variáveis definidas no exemplo, TODOS os nomes PROTOCOL_ que ele
    cita — inclusive os comentados em "nunca em produção")."""
    import re

    texto = (RAIZ / "implantacao" / "protocol.env.exemplo").read_text(
        encoding="utf-8")
    definidas: dict[str, str] = {}
    for linha in texto.splitlines():
        if linha.startswith("PROTOCOL_") and "=" in linha:
            nome, _, valor = linha.partition("=")
            definidas[nome] = valor
    return definidas, set(re.findall(r"PROTOCOL_[A-Z_]+[A-Z]", texto))


def t_o_ambiente_de_exemplo_e_o_que_o_servidor_le():
    """`implantacao/protocol.env.exemplo` é por onde alguém configura a
    produção. Variável que o servidor lê e o exemplo não cita é variável
    que ninguém vai definir; nome que o exemplo cita e o servidor não lê é
    configuração que parece valer e não vale — o mesmo engano que
    `config._PREFIXO_ERRADO` existe para denunciar.

    E PREENCHIDO, O EXEMPLO TEM DE BASTAR: o servidor sobe fora do modo
    ensaio, sem nenhum aviso de configuração faltando.
    """
    import re

    sys.path.insert(0, str(RAIZ))
    from servidor import config

    lidas = set(re.findall(
        r"PROTOCOL_[A-Z_]+[A-Z]",
        (RAIZ / "servidor" / "config.py").read_text(encoding="utf-8")))
    definidas, citadas = _ambiente_de_exemplo()
    checa(lidas - citadas == set(),
          f"o servidor lê e o exemplo de implantação não cita: "
          f"{sorted(lidas - citadas)}")
    checa(citadas - lidas == set(),
          f"o exemplo cita nome que o servidor NÃO lê: "
          f"{sorted(citadas - lidas)}")
    checa("PROTOCOL_MODO_ENSAIO" not in definidas
          and "PROTOCOL_SEMENTE_DEMO" not in definidas,
          "o exemplo de PRODUÇÃO liga o modo ensaio ou a semente de "
          "demonstração")
    for nome in ("PROTOCOL_SEGREDO", "PROTOCOL_DATABASE_URL",
                 "PROTOCOL_SMTP_SENHA", "PROTOCOL_CHAVE_DO_MONITOR"):
        checa(definidas.get(nome) == "",
              f"o exemplo traz valor em {nome}: segredo não mora no "
              f"repositório")

    # Mais de 24 caracteres: é o mínimo do segredo e da chave do monitor.
    preenchido = {k: v or "preenchido-na-maquina-de-quem-opera" for k, v in
                  definidas.items()}
    preenchido["PROTOCOL_EMAIL_DE_QUEM_OPERA"] = "nos@exemplo.invalid"
    # Vazio DE PROPÓSITO no exemplo: com o Caddy, quem entrega as páginas é
    # ele. Preenchido, teria de ser uma pasta de verdade.
    preenchido["PROTOCOL_PORTAL_ESTATICO"] = ""
    preenchido["PROTOCOL_DATABASE_URL"] = "postgresql://exemplo.invalid/x"
    try:
        cfg = config.carregar(preenchido)
    except config.ConfiguracaoInvalida as e:
        checa(False, f"o exemplo, preenchido, não sobe: {e}")
        return
    checa(not cfg.modo_ensaio and cfg.tem_banco and cfg.tem_remetente
          and cfg.avisos == (),
          f"o exemplo, preenchido, sobe com aviso de coisa faltando: "
          f"{cfg.avisos}")


def t_os_caminhos_da_implantacao_concordam():
    """O serviço, o Caddy, a cópia e o passo a passo falam dos MESMOS
    lugares. Um caminho diferente num dos quatro só aparece na máquina, no
    dia de subir."""
    pasta = RAIZ / "implantacao"
    servico = (pasta / "protocol.service").read_text(encoding="utf-8")
    caddy = (pasta / "Caddyfile").read_text(encoding="utf-8")
    copia = (pasta / "protocol-copia.service").read_text(encoding="utf-8")
    passo = (pasta / "LEIAME.md").read_text(encoding="utf-8")
    definidas, _ = _ambiente_de_exemplo()
    raiz_de_dados = definidas["PROTOCOL_RAIZ"]
    checa(f"ReadWritePaths={raiz_de_dados}" in servico,
          "o serviço não deixa o servidor escrever na raiz de dados do "
          "exemplo de ambiente")
    checa(f" {raiz_de_dados} " in copia,
          "a cópia diária não copia a raiz de dados do exemplo de ambiente")
    checa("--porta 8000" in servico and "127.0.0.1:8000" in caddy,
          "o Caddy e o serviço discordam da porta")
    checa("--host 127.0.0.1" in servico
          and definidas["PROTOCOL_PROXIES_CONFIAVEIS"] == "127.0.0.1",
          "o servidor tem de escutar só em 127.0.0.1 e confiar só no Caddy "
          "local")
    for caminho in ("/srv/protocol/app", "/srv/protocol/venv",
                    "/srv/protocol/portal", "/etc/protocol/protocol.env",
                    raiz_de_dados, "/var/backups/protocol"):
        checa(caminho in passo,
              f"o passo a passo não cria nem cita {caminho}")
    # `source` no arquivo de ambiente parte a URL do banco no `&` — visto
    # ao ensaiar esta pasta. O passo a passo não pode ensinar isso.
    checa("com-ambiente.sh" in passo
          and "\nsource " not in passo and "\n. /etc/protocol" not in passo,
          "o passo a passo carrega o ambiente com `source`, ou não usa "
          "`com-ambiente.sh`")
    # Só as DATADAS são migração. `conferir_*.sql` mora na mesma pasta e é
    # consulta de conferência — não muda nada, e não é para "aplicar".
    migracoes = sorted(p.name for p in
                       (RAIZ / "servidor" / "migracoes").glob("[0-9]*.sql"))
    checa(len(migracoes) >= 2, f"não achei as migrações datadas: {migracoes}")
    checa("conferir_forma.sql" in passo,
          "o passo a passo não manda CONFERIR a forma do banco depois de "
          "migrar")
    checa(all(m in passo for m in migracoes),
          f"o passo a passo não manda aplicar todas as migrações: "
          f"{migracoes}")


def _modos_do_passo_a_passo() -> dict[str, int]:
    """O modo que o passo a passo dá a cada pasta que cria com `install -d`."""
    passo = (RAIZ / "implantacao" / "LEIAME.md").read_text(encoding="utf-8")
    modos: dict[str, int] = {}
    for linha in passo.splitlines():
        m = re.search(r"install -d .*?-m (\d{3,4}) (.+)$", linha)
        if m:
            for caminho in m.group(2).split():
                modos[caminho] = int(m.group(1), 8)
    return modos


def t_quem_le_cada_pasta_da_implantacao():
    """O Caddy roda como o usuário `caddy`, que NÃO é do grupo `protocol`.

    Visto ao ensaiar a implantação (13/11/2026): com `/srv/protocol` e
    `/srv/protocol/portal` em 750, toda página do portal respondia 403 — a
    API funcionava, e o portal não abria. E o contrário também se fixa: os
    dados, o ambiente e a cópia NÃO podem abrir para os outros."""
    modos = _modos_do_passo_a_passo()
    caddy = (RAIZ / "implantacao" / "Caddyfile").read_text(encoding="utf-8")
    checa("root * /srv/protocol/portal" in caddy,
          "o Caddy não entrega mais /srv/protocol/portal — reveja este teste")
    checa(modos.get("/srv/protocol/portal", 0) & 0o005 == 0o005,
          "o passo a passo cria /srv/protocol/portal sem leitura para o "
          "Caddy: toda página responde 403")
    checa(modos.get("/srv/protocol", 0) & 0o001 == 0o001,
          "o passo a passo cria /srv/protocol sem passagem para o Caddy "
          "chegar ao portal: toda página responde 403")
    checa(modos.get("/srv/protocol", 0o007) & 0o006 == 0,
          "/srv/protocol só precisa dar PASSAGEM aos outros, não listagem")
    for fechado in ("/var/lib/protocol", "/var/backups/protocol",
                    "/etc/protocol"):
        checa(fechado in modos and modos[fechado] & 0o007 == 0,
              f"o passo a passo abre {fechado} para outros usuários da "
              f"máquina (ou não o cria)")
    # O arquivo de ambiente tem três segredos. O exemplo e o passo a passo
    # têm de mandar instalá-lo DO MESMO JEITO — eram dois jeitos.
    jeitos = set()
    for nome in ("LEIAME.md", "protocol.env.exemplo"):
        texto = (RAIZ / "implantacao" / nome).read_text(encoding="utf-8")
        for m in re.finditer(
                r"install (-m \d+ -o \w+ -g \w+) \S*protocol\.env\.exemplo",
                texto):
            jeitos.add(m.group(1))
    checa(len(jeitos) == 1,
          f"o arquivo de ambiente é instalado de jeitos diferentes: {jeitos}")
    for jeito in jeitos:
        modo = int(re.search(r"-m (\d+)", jeito).group(1), 8)
        checa(modo & 0o007 == 0,
              "o arquivo de ambiente, com os segredos, abre para os outros")


def t_o_ensaio_conhece_cada_comando_do_passo_a_passo():
    """`implantacao/ensaio/ensaiar.py` roda os blocos do LEIAME. Se o passo
    a passo ganhar um comando que o ensaio não conhece, o ensaio deixa de
    ensaiar o que a pessoa vai digitar — e isto avisa sem precisar de
    máquina."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "ensaiar", RAIZ / "implantacao" / "ensaio" / "ensaiar.py")
    ensaiar = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ensaiar)
    blocos = ensaiar.blocos_do_leiame()
    checa(len(blocos) >= 25, f"achei só {len(blocos)} blocos no LEIAME")
    usados = set()
    for bloco in blocos:
        c = ensaiar.classificar(bloco)
        checa(c is not None,
              f"o ensaio não conhece (ou reconhece duas vezes) o bloco: "
              f"{bloco[:80]}")
        if c:
            usados.add(c[0])
    sobras = [b[0] for b in ensaiar.BLOCOS if b[0] not in usados]
    checa(not sobras,
          f"o ensaio espera blocos que o passo a passo não tem mais: {sobras}")
    for marca, como, motivo in ensaiar.BLOCOS:
        checa(como in ("igual", "trocado", "pulado"), f"{marca}: {como}?")
        checa(como == "igual" or motivo,
              f"{marca}: trocado ou pulado sem dizer o motivo")


def t_a_demo_hospedada_so_roda_a_demonstracao():
    """A imagem de `implantacao/demo/` vai para um endereço PÚBLICO, fora do
    Brasil, num plano gratuito. O que a deixa aceitável é ela só saber rodar
    `ferramentas/demo.py` — modo ensaio, cadastro fictício, banco que nasce
    e morre com o contêiner. No dia em que ela ganhar um banco de fora ou um
    segredo, deixou de ser demonstração e virou implantação no lugar errado.
    """
    texto = (RAIZ / "implantacao" / "demo" / "Dockerfile").read_text("utf-8")
    instrucoes = [l for l in texto.splitlines()
                  if l.strip() and not l.lstrip().startswith("#")]
    cmd = [l for l in instrucoes if l.startswith(("CMD", "ENTRYPOINT"))]
    checa(len(cmd) == 1 and "ferramentas/demo.py" in cmd[0],
          f"a imagem da demo não roda (só) a demonstração: {cmd}")
    checa("--banco" not in " ".join(instrucoes),
          "a imagem da demo aponta para um banco de fora")
    for proibido in ("PROTOCOL_DATABASE_URL", "PROTOCOL_SEGREDO",
                     "PROTOCOL_SMTP", "PROTOCOL_MODO_ENSAIO"):
        checa(proibido not in " ".join(instrucoes),
              f"a imagem da demo fixa {proibido}: o que ela é quem decide é "
              "`demo.py`, não uma variável")
    usuarios = [l.split()[1] for l in instrucoes if l.startswith("USER")]
    checa(usuarios and usuarios[-1] not in ("root", "0"),
          f"a imagem da demo roda como root: {usuarios}")
    # O QUE A IMAGEM NÃO PODE LEVAR JUNTO: um `docker build` na máquina de
    # quem tem dados de verdade copiaria tudo com `COPY . .`.
    ignorados = (RAIZ / ".dockerignore").read_text("utf-8").split()
    for padrao in ("dados", "dados_portal", "**/*.jsonl", ".env*",
                   "**/*.sqlite3*"):
        checa(padrao in ignorados,
              f".dockerignore não protege {padrao}: {ignorados}")
    fonte_demo = (RAIZ / "ferramentas" / "demo.py").read_text("utf-8")
    # BANCO DA DEMO COM SENHA: sem ela, numa máquina compartilhada, qualquer
    # usuário local entrava como administrador do banco de quem rodava.
    checa('"trust"' not in fonte_demo and "--pwfile" in fonte_demo,
          "o banco próprio da demo sobe sem senha (`trust`)")
    # E O SERVIDOR DA DEMO NÃO HERDA `PROTOCOL_*` de quem a chamou: com
    # `PROTOCOL_SMTP_HOST` no ambiente, a demo mandaria e-mail de verdade.
    checa("startswith(\"PROTOCOL_\")" in fonte_demo,
          "a demo passa adiante as variáveis PROTOCOL_* de quem a chamou")
    # E a demonstração liga o modo ensaio ela mesma, sem depender de fora.
    demo = (RAIZ / "ferramentas" / "demo.py").read_text("utf-8")
    checa('"PROTOCOL_MODO_ENSAIO": "1"' in demo,
          "ferramentas/demo.py não liga mais o modo ensaio por conta própria")


def t_com_o_portal_pronto_a_demo_nao_pede_node():
    """Na imagem hospedada o portal já vem compilado e o Node não está lá."""
    import os
    import sys as _sys

    _sys.path.insert(0, str(RAIZ))
    from ferramentas import demo

    antes = os.environ.get("PATH", "")
    os.environ["PATH"] = ""
    try:
        try:
            demo.conferir_a_maquina(precisa_de_node=False)
        except demo.NaoDa as e:
            checa(False, f"com o portal pronto, ainda pediu: {e}")
        try:
            demo.conferir_a_maquina()
            checa(False, "sem Node e sem portal pronto, não reclamou")
        except demo.NaoDa:
            pass
    finally:
        os.environ["PATH"] = antes


def t_a_lista_de_frases_esta_em_dia():
    """`docs/frases_do_filiado.md` é para quem revisa texto sem abrir o
    código. Lista que não acompanha o código é pior que lista nenhuma: a
    pessoa aprova uma frase que já não é a que vai para a tela."""
    import sys as _sys

    _sys.path.insert(0, str(RAIZ))
    from ferramentas import frases

    lista = frases.frases()
    checa(len(lista) >= 20, f"a ferramenta só achou {len(lista)} frases")
    for f in lista:
        checa("escritório" not in f["voce"].lower(),
              f"frase do filiado fala em escritório: {f['voce']!r}")
    checa(frases.DESTINO.read_text("utf-8") == frases.documento(),
          "docs/frases_do_filiado.md está desatualizado: rode "
          "`python3 ferramentas/frases.py --gravar`")


def t_as_dependencias_estao_travadas():
    """`requirements.txt` diz "fastapi de 0.115 até antes da 1": o que de
    fato se instala depende do DIA em que se instala. A trava diz a versão
    exata de cada pacote — inclusive os que vêm por tabela — e a impressão
    digital de cada arquivo: a máquina de produção instala exatamente o que
    a suíte testou, e um pacote adulterado no caminho não instala.
    (Item h6-2 da auditoria de segurança, que tinha ficado em parte.)"""
    import hashlib
    import re

    try:
        from packaging.specifiers import SpecifierSet
    except ImportError:
        from pip._vendor.packaging.specifiers import SpecifierSet

    def pedidos(caminho):
        """nome -> faixa, das linhas que instalam."""
        saida = {}
        for linha in caminho.read_text("utf-8").splitlines():
            linha = linha.split("#")[0].strip()
            m = re.match(r"^([A-Za-z0-9_.-]+)(\[[^\]]*\])?(.*)$", linha)
            if linha and not linha.startswith("-") and m:
                saida[m.group(1).lower().replace("_", "-")] = m.group(3).strip()
        return saida

    def travados(caminho):
        """nome -> versão; e confere que TODA entrada tem versão e hash."""
        texto = caminho.read_text("utf-8")
        saida, atual = {}, None
        for linha in texto.splitlines():
            if not linha.strip() or linha.lstrip().startswith("#"):
                continue
            if linha.startswith((" ", "\t")):
                if "--hash=sha256:" in linha and atual:
                    saida[atual][1] += 1
                continue
            m = re.match(r"^([A-Za-z0-9_.-]+)(\[[^\]]*\])?==([^ ;\\]+)", linha)
            checa(bool(m), f"{caminho.name}: linha sem versão exata: {linha!r}")
            if m:
                atual = m.group(1).lower().replace("_", "-")
                saida[atual] = [m.group(3), 0]
        for nome, (versao, hashes) in saida.items():
            checa(hashes >= 1, f"{caminho.name}: {nome}=={versao} sem "
                  "impressão digital")
        return {n: v for n, (v, _) in saida.items()}

    casos = ((RAIZ / "servidor" / "requirements.txt",
              RAIZ / "servidor" / "requirements.lock"),
             (RAIZ / "requirements.txt", RAIZ / "requirements.lock"))
    for entrada, trava in casos:
        checa(trava.is_file(), f"não existe {trava.relative_to(RAIZ)}")
        if not trava.is_file():
            return
    do_servidor = travados(casos[0][1])
    de_tudo = travados(casos[1][1])
    checa(len(do_servidor) >= 15,
          f"a trava do servidor só tem {len(do_servidor)} pacotes: os que "
          "vêm por tabela ficaram de fora?")
    for nome, faixa in pedidos(casos[0][0]).items():
        checa(nome in do_servidor, f"{nome} está pedido e não está travado")
        if nome in do_servidor and faixa:
            checa(do_servidor[nome] in SpecifierSet(faixa),
                  f"{nome}=={do_servidor[nome]} está travado fora da faixa "
                  f"pedida ({faixa})")
    for nome in ("httpx", "reportlab"):
        checa(nome in de_tudo, f"{nome} (suíte e demonstração) sem trava")
    # A SUÍTE E A DEMONSTRAÇÃO RODAM O QUE A PRODUÇÃO RODA: as mesmas versões.
    for nome, versao in do_servidor.items():
        checa(de_tudo.get(nome) == versao,
              f"{nome}: a produção trava {versao} e a suíte roda "
              f"{de_tudo.get(nome)}")

    # A TRAVA É DESTES PEDIDOS. Mudou o `requirements.txt` e não gerou a
    # trava de novo: ela trava outra coisa, e este teste acusa.
    marca = hashlib.sha256(
        (RAIZ / "servidor" / "requirements.txt").read_bytes()
        + (RAIZ / "requirements.txt").read_bytes()).hexdigest()
    for _, trava in casos:
        checa(f"# pedidos: sha256={marca}" in trava.read_text("utf-8"),
              f"{trava.relative_to(RAIZ)} não é da versão atual dos "
              "pedidos: rode `python3 ferramentas/travar_dependencias.py`")

    # E É A TRAVA QUE A IMPLANTAÇÃO INSTALA, exigindo as impressões.
    passo = (RAIZ / "implantacao" / "LEIAME.md").read_text("utf-8")
    instalam = [l for l in passo.splitlines() if "pip install" in l]
    checa(len(instalam) >= 2, f"esperava dois `pip install` no passo a passo")
    for linha in instalam:
        checa("--require-hashes" in linha
              and "servidor/requirements.lock" in linha,
              f"o passo a passo instala sem a trava: {linha.strip()[:120]}")
    imagem = (RAIZ / "implantacao" / "demo" / "Dockerfile").read_text("utf-8")
    instalam = [l for l in imagem.splitlines() if "pip install" in l]
    checa(instalam and all("--require-hashes" in l and "requirements.lock" in l
                           for l in instalam),
          f"a imagem da demonstração instala sem a trava: {instalam}")


def t_a_producao_nao_carrega_a_demonstracao():
    """O FLY É SÓ O PRODUTO; a demonstração mora no Render (29/11/2026).

    Duas travas, e as duas conferidas aqui:

    1. A entrada do contêiner de produção RECUSA subir se alguém ligar o modo
       de demonstração nele — antes de tocar em qualquer coisa. Modo ensaio
       mostra o código de acesso na tela: num servidor com gente de verdade,
       isso é entregar a conta de qualquer um a quem souber o CPF.
    2. A imagem de produção não leva os arquivos que só servem à
       demonstração e aos testes.
    """
    import subprocess

    entrada = RAIZ / "implantacao" / "fly" / "entrar.sh"
    for variavel in ("PROTOCOL_MODO_ENSAIO", "PROTOCOL_CATEGORIAS_DA_DEMONSTRACAO"):
        r = subprocess.run(
            ["sh", str(entrada)], capture_output=True, text=True, timeout=30,
            env={"PATH": "/usr/bin:/bin", variavel: "1"})
        checa(r.returncode != 0 and "demonstra" in (r.stderr + r.stdout).lower(),
              f"a entrada de produção subiu com {variavel}: {r.returncode} "
              f"{(r.stderr + r.stdout)[:200]}")
        checa("chown" not in r.stderr and "setpriv" not in r.stderr,
              f"a recusa veio DEPOIS de a entrada começar a trabalhar: {r.stderr[:200]}")
    docker = (RAIZ / "implantacao" / "fly" / "Dockerfile").read_text(encoding="utf-8")
    for so_da_demo in ("tests", "implantacao/demo", "implantacao/ensaio",
                       "ferramentas/demo.py", "ferramentas/ensaio_portal.py",
                       "ferramentas/ensaio"):
        checa(so_da_demo in docker.split("RUN rm -rf", 1)[-1].split("\n\n", 1)[0]
              if "RUN rm -rf" in docker else False,
              f"a imagem de produção ainda leva {so_da_demo}")
    checa("demo.py" not in docker.split("ENTRYPOINT", 1)[-1],
          "a imagem de produção sobe a demonstração")
    toml = (RAIZ / "fly.toml").read_text(encoding="utf-8")
    checa("MODO_ENSAIO" not in toml and "DEMONSTRACAO" not in toml,
          "o fly.toml liga a demonstração")


def t_nada_que_demora_roda_na_linha_que_atende_todo_mundo():
    """AUDITORIA DE 29/11/2026. O servidor atende todos os pedidos numa
    linha só. O envio do cadastro abria PDF, esperava a tranca do sindicato
    e gravava no depósito NESSA linha: um lote grande em andamento, ou um
    PDF lento, e ninguém mais era atendido.

    Rota `async def` não chama, diretamente, nada da lista abaixo. O que
    demora vai para a fila de trabalho (`run_in_threadpool`).
    """
    import ast

    DEMORA = {("validacao", "examinar_pdf"), ("documentos", "ler_pdf"),
              ("lote", "abrir_zip"), ("lote", "casar"),
              ("deposito", "travada"), ("deposito", "depositar"),
              ("pdf_isolado", "abrir"), ("ingestao", "gravar_documentos"),
              ("ingestao", "gravar_planilha"), ("acervo", "ler_bytes")}
    arvore = ast.parse((RAIZ / "servidor" / "app.py").read_text(encoding="utf-8"))
    achados = []

    def chamadas_diretas(no):
        for filho in ast.iter_child_nodes(no):
            if isinstance(filho, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue                    # outra função: outra conversa
            if isinstance(filho, ast.Call) and isinstance(filho.func, ast.Attribute) \
                    and isinstance(filho.func.value, ast.Name):
                yield filho.func.value.id, filho.func.attr, filho.lineno
            yield from chamadas_diretas(filho)

    vistas = 0
    for no in ast.walk(arvore):
        if isinstance(no, ast.AsyncFunctionDef):
            vistas += 1
            for modulo, funcao, linha in chamadas_diretas(no):
                if (modulo, funcao) in DEMORA:
                    achados.append(f"{no.name}: {modulo}.{funcao} (linha {linha})")
    checa(vistas >= 3, f"só {vistas} rotas async — o arquivo mudou de forma?")
    checa(not achados, "trabalho demorado na linha que atende todos: " + "; ".join(achados))


def t_toda_rota_que_mostra_gente_deixa_registro():
    """AUDITORIA DE 29/11/2026, item 12. "Quem viu o dado de quem" só tem
    resposta se a rota registrou. Toda rota de gestor e de escritório chama
    `_auditar` — ou está na lista abaixo, com o motivo escrito. Rota nova
    que não registra falha aqui, e não numa investigação."""
    import ast

    DISPENSADAS = {
        "ver_entidade": "pública: nome do sindicato, sem dado de pessoa",
        "apagar_filiado": "o registro é o próprio pedido de apagamento, "
                          "gravado para sempre com quem pediu",
        "enviar_documentos_do_sindicato": "registra em `_abrir_e_processar`",
        "atender_o_escritorio": "chama `casos_do_escritorio`, que registra",
        "visao_unica_do_escritorio": "idem, sindicato por sindicato",
        "atender_o_escritorio_em_todos": "idem",
        "exportar_pessoas": "registro SÍNCRONO próprio: sem ele não exporta",
        "atender_o_gestor": "responde com `ver_panorama` e `ver_completude`, "
                            "que registram",
    }
    arvore = ast.parse((RAIZ / "servidor" / "app.py").read_text(encoding="utf-8"))
    sem, vistas = [], 0
    for no in ast.walk(arvore):
        if not isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for d in no.decorator_list:
            if not (isinstance(d, ast.Call) and d.args
                    and isinstance(d.args[0], ast.Constant)
                    and str(d.args[0].value).startswith(
                        ("/api/entidade/", "/api/escritorio"))):
                continue
            vistas += 1
            chama = {c.func.id for c in ast.walk(no)
                     if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
            if "_auditar" not in chama and no.name not in DISPENSADAS:
                sem.append(f"{no.name} ({d.args[0].value})")
    checa(vistas >= 20, f"só {vistas} rotas — o arquivo mudou de forma?")
    checa(not sem, "rota que mostra gente e não registra: " + "; ".join(sem))
    usadas = {no.name for no in ast.walk(arvore)
              if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef))}
    checa(set(DISPENSADAS) <= usadas,
          f"dispensa de rota que não existe mais: {set(DISPENSADAS) - usadas}")


def t_o_volume_de_producao_tem_copia_de_seguranca():
    """AUDITORIA DE 29/11/2026, item 7. O diário e as contas moram no volume
    do Fly, e o banco não os refaz. A retenção da fotografia diária fica
    escrita no `fly.toml`, e não numa configuração feita à mão e esquecida."""
    import re

    texto = (RAIZ / "fly.toml").read_text(encoding="utf-8")
    achado = re.search(r"^\s*snapshot_retention\s*=\s*(\d+)", texto, re.M)
    checa(achado is not None and int(achado.group(1)) >= 7,
          "fly.toml sem `snapshot_retention` de pelo menos 7 dias")
    checa("Cópia de segurança" in (RAIZ / "docs" / "hospedagem.md").read_text("utf-8"),
          "docs/hospedagem.md não diz como voltar a cópia")


TESTES = [
    ("as dependências estão travadas, com impressão digital",
     t_as_dependencias_estao_travadas),
    ("a lista de frases para revisão está em dia",
     t_a_lista_de_frases_esta_em_dia),
    ("a demo hospedada só roda a demonstração",
     t_a_demo_hospedada_so_roda_a_demonstracao),
    ("com o portal pronto a demo não pede Node",
     t_com_o_portal_pronto_a_demo_nao_pede_node),
    ("a raiz de dados padrão está ignorada", t_a_raiz_padrao_esta_ignorada),
    ("todo arquivo que a aplicação escreve está ignorado",
     t_cada_arquivo_que_a_aplicacao_escreve_esta_ignorado),
    ("nada sensível já entrou no índice", t_nada_sensivel_ja_entrou_no_indice),
    ("a pasta antiga continua ignorada", t_a_pasta_antiga_continua_ignorada),
    ("escritório não é arquitetura (Regra Zero)",
     t_escritorio_nao_e_arquitetura),
    ("um só lugar monta os fatos de uma pessoa",
     t_ha_um_so_lugar_que_monta_os_fatos_de_uma_pessoa),
    ("só quem opera troca o e-mail de quem já entra",
     t_so_quem_opera_troca_o_email_de_quem_ja_entra),
    ("gestor não nomeia gestor, e rota não cria sindicato",
     t_gestor_nao_nomeia_gestor),
    ("o servidor instala tudo o que importa",
     t_o_servidor_instala_tudo_o_que_importa),
    ("o ambiente de exemplo é o que o servidor lê",
     t_o_ambiente_de_exemplo_e_o_que_o_servidor_le),
    ("os caminhos da implantação concordam",
     t_os_caminhos_da_implantacao_concordam),
    ("o Caddy lê o portal, e ninguém mais lê os dados",
     t_quem_le_cada_pasta_da_implantacao),
    ("o ensaio conhece cada comando do passo a passo",
     t_o_ensaio_conhece_cada_comando_do_passo_a_passo),
    ("a produção não carrega a demonstração", t_a_producao_nao_carrega_a_demonstracao),
    ("nada que demora roda na linha que atende todos",
     t_nada_que_demora_roda_na_linha_que_atende_todo_mundo),
    ("toda rota que mostra gente deixa registro",
     t_toda_rota_que_mostra_gente_deixa_registro),
    ("o volume de produção tem cópia de segurança",
     t_o_volume_de_producao_tem_copia_de_seguranca),
]


def main() -> int:
    print("=" * 70)
    print("HIGIENE DO REPOSITÓRIO (dado de filiado nunca vira commit)")
    print("=" * 70)
    for nome, fn in TESTES:
        antes = len(falhas)
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            falhas.append(f"{nome}: levantou {type(exc).__name__}: {exc}")
        print(f"  {'FALHA' if len(falhas) > antes else 'ok   '}  {nome}")
    print("-" * 70)
    if falhas:
        print(f"{len(falhas)} falha(s):")
        for f in falhas:
            print(f"  - {f}")
        return 1
    print(f"{len(TESTES)} testes passaram")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
