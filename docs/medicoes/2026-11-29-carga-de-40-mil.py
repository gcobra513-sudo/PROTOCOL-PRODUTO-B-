"""MEDIÇÃO: carga de 40 mil pessoas FICTÍCIAS num servidor de verdade, local.
Os resultados estão no .md ao lado. Precisa de um Postgres em /tmp/pgb:54329.
Uso: python carga.py <total> [--so-planilha]"""
import concurrent.futures as cf, csv, json, os, pathlib, shutil, statistics, subprocess, sys, tempfile, time
REPO = pathlib.Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO)); sys.path.insert(0, str(REPO / "tests"))
import httpx
import testes_espelho as te

TOTAL = int(sys.argv[1]) if len(sys.argv) > 1 else 40000
PONTOS = [int(x) for x in os.environ.get("PONTOS", "0,5000,10000,20000,40000").split(",") if int(x) <= TOTAL]
ENT = "demo-carga"
PORTA = 8097
BANCO = "postgresql://postgres@127.0.0.1:54329/protocol_carga"
GESTOR = te._cpf_sintetico(990001)
cpf_de = lambda i: te._cpf_sintetico(500000 + i)

def sh(*a): subprocess.run(a, check=False, capture_output=True)
sh("psql", "-h", "/tmp/pgb", "-p", "54329", "-U", "postgres", "-c", "drop database if exists protocol_carga")
sh("psql", "-h", "/tmp/pgb", "-p", "54329", "-U", "postgres", "-c", "create database protocol_carga")
raiz = pathlib.Path(tempfile.mkdtemp(prefix="carga-"))
from servidor import banco, entidades as mod
banco.criar_esquema(BANCO)
ent = mod.Cadastro(raiz).criar(ENT, "Sindicato de Carga (FICTÍCIO)", categorias=("auditor-fiscal-receita-federal",))
pasta = raiz / ENT; pasta.mkdir(parents=True, exist_ok=True)
with open(pasta / "gestores.csv", "w", newline="") as fh:
    w = csv.writer(fh); w.writerow(["cpf", "email"]); w.writerow([GESTOR, "gestor@exemplo.invalid"])
amb = {**os.environ, "PROTOCOL_MODO_ENSAIO": "1", "PROTOCOL_RAIZ": str(raiz), "PROTOCOL_DATABASE_URL": BANCO,
       "PROTOCOL_AGENDAR": "0", "PROTOCOL_EMISSOES_POR_CPF_HORA": "100000", "PROTOCOL_EMISSOES_POR_ORIGEM_HORA": "10000000"}
log = open(raiz / "servidor.log", "w")
srv = subprocess.Popen([sys.executable, "-m", "servidor", "--host", "127.0.0.1", "--porta", str(PORTA)], cwd=REPO, env=amb, stdout=log, stderr=log)
c = httpx.Client(base_url=f"http://127.0.0.1:{PORTA}", timeout=600)
for _ in range(60):
    try:
        if c.get("/saude").status_code == 200: break
    except Exception: time.sleep(0.5)

def pico():
    try: return int(next(l for l in open(f"/proc/{srv.pid}/status") if l.startswith("VmHWM")).split()[1]) // 1024
    except Exception: return -1
def rss():
    try:
        return int(next(l for l in open(f"/proc/{srv.pid}/status") if l.startswith("VmRSS")).split()[1]) // 1024
    except Exception: return -1
def token(cpf, cl=c):
    r = cl.post("/api/acesso/codigo", json={"entidade": ENT, "cpf": cpf}).json()
    if "codigo_do_ensaio" not in r: print("SEM CODIGO", cpf, r, open(raiz / "servidor.log").read()[-1500:])
    return cl.post("/api/acesso/conferir", json={"entidade": ENT, "cpf": cpf, "codigo": r["codigo_do_ensaio"]}).json()["token"]
def H(t): return {"Authorization": f"Bearer {t}"}
def cron(nome, f):
    t0 = time.monotonic(); r = f(); d = time.monotonic() - t0
    st = getattr(r, "status_code", "")
    print(f"  {nome:<46} {d*1000:9.0f} ms  {st}  (memória do servidor {rss()} MB)", flush=True)
    return r, d
RES = {}
try:
    print(f"== PLANILHA de {TOTAL} pessoas", flush=True)
    corpo = te._planilha([(cpf_de(i), f"PESSOA {i} DE EXEMPLO (FICTICIA)", f"p{i}@d{i//3}.invalid") for i in range(TOTAL)])
    print(f"  arquivo: {len(corpo)/1e6:.1f} MB")
    g = token(GESTOR)
    def planilha(conf=""):
        return c.post(f"/api/entidade/{ENT}/planilha", data={"confirmar": conf}, files={"arquivo": ("base.csv", corpo, "text/csv")}, headers=H(g))
    r, RES["planilha_previa_s"] = cron("prévia", planilha)
    if r.status_code != 200: print(r.text[:400]); raise SystemExit(1)
    sha = r.json()["sha256"]
    r, RES["planilha_gravar_s"] = cron("gravar", lambda: planilha(sha))
    if r.status_code != 200: print(r.text[:400]); raise SystemExit(1)
    RES["memoria_apos_planilha_mb"] = rss()

    pdf = te._pdf(te.CONTRIB)
    def depositar(i, cl=c):
        t = token(cpf_de(i), cl)
        t0 = time.monotonic()
        r = cl.post("/api/cadastro", data={"token": t, "linha": json.dumps(te.linha(cpf_de(i)))},
                    files=[("arquivos", ("contribuicao-1.pdf", pdf, "application/pdf"))])
        return r.status_code, time.monotonic() - t0
    PAINEL = ["panorama", "completude", "pessoas", "escritorios", "teses", "conferencia", "identidades"]
    feitos = 0; modelo = None
    for ponto in PONTOS:
        # SEMEIA até `ponto` cadastros: escreve o diário e projeta no banco, em blocos.
        if ponto > feitos:
            if modelo is None:
                depositar(TOTAL - 1)
                from servidor import deposito
                modelo = [x for x in deposito.ler_diario(pasta)][-1]
            from servidor import deposito
            t0 = time.monotonic()
            novos = []
            with open(pasta / deposito.DIARIO, "a") as fh:
                for i in range(feitos, ponto):
                    reg = json.loads(json.dumps(modelo)); reg["protocolo"] = f"PRT-CARGA-{i:06d}"
                    reg["linha"] = {**reg["linha"], "cpf": cpf_de(i), "nome_completo": f"PESSOA {i} DE EXEMPLO (FICTICIA)"}
                    fh.write(json.dumps(reg, ensure_ascii=False, sort_keys=True) + "\n"); novos.append(reg)
            for k in range(0, len(novos), 2000):
                banco.reconstruir(BANCO, ENT, novos[k:k + 2000], consentimento_novo=True)
            feitos = ponto
            print(f"  (semeados {ponto} cadastros em {time.monotonic()-t0:.0f} s)", flush=True)
        print(f"== COM {ponto} CADASTROS NA BASE", flush=True)
        base_i = 30000 + ponto // 4 if TOTAL >= 40000 else TOTAL - 500
        tempos = []
        for k in range(15):
            st, d = depositar(min(TOTAL - 2 - k, base_i + k)); tempos.append(d)
            if st != 200: print("   depósito:", st)
        RES[f"deposito_ms@{ponto}"] = round(statistics.median(tempos) * 1000)
        print(f"  envio de um filiado (mediana de 15)          {statistics.median(tempos)*1000:9.0f} ms   pior {max(tempos)*1000:.0f} ms", flush=True)
        g = token(GESTOR)
        for volta in ("1ª vez", "2ª vez"):
            for rota in PAINEL:
                r, d = cron(f"gestor: {rota} ({volta})", lambda: c.get(f"/api/entidade/{ENT}/{rota}", headers=H(g)))
                RES[f"{rota}_ms@{ponto}/{volta}"] = round(d * 1000)
        # O PAINEL ABRE QUATRO TELAS DE UMA VEZ, logo depois de um envio.
        depositar(min(TOTAL - 30, base_i + 20))
        def abre(rota):
            with httpx.Client(base_url=f"http://127.0.0.1:{PORTA}", timeout=600) as cl:
                return cl.get(f"/api/entidade/{ENT}/{rota}", headers=H(g)).status_code
        t0 = time.monotonic()
        with cf.ThreadPoolExecutor(4) as ex: sts = list(ex.map(abre, ["panorama", "pessoas", "escritorios", "teses"]))
        RES[f"painel_inteiro_s@{ponto}"] = round(time.monotonic() - t0, 1)
        print(f"  gestor: o painel inteiro (4 telas juntas, após um envio)  {time.monotonic()-t0:6.1f} s  {sts}", flush=True)
        f = token(cpf_de(5))
        for rota in ("minhas-acoes", "meus-processos", "meu-cadastro"):
            r, d = cron(f"filiado: {rota}", lambda: c.get(f"/api/{rota}", headers=H(f)))
            RES[f"{rota}_ms@{ponto}"] = round(d * 1000)
        r, d = cron("pedir código (entrar)", lambda: c.post("/api/acesso/codigo", json={"entidade": ENT, "cpf": cpf_de(7)}))
        RES[f"codigo_ms@{ponto}"] = round(d * 1000)

    print(f"== 20 FILIADOS ENVIANDO AO MESMO TEMPO, com {feitos} na base", flush=True)
    def um(k):
        with httpx.Client(base_url=f"http://127.0.0.1:{PORTA}", timeout=600) as cl:
            return depositar(TOTAL - 100 - k, cl)
    t0 = time.monotonic(); fora = []
    with cf.ThreadPoolExecutor(21) as ex:
        fut = [ex.submit(um, k) for k in range(20)]
        time.sleep(0.3)
        for _ in range(5):
            ta = time.monotonic(); c.get("/saude"); fora.append(time.monotonic() - ta); time.sleep(0.2)
        res = [x.result() for x in fut]
    tot = time.monotonic() - t0; ds = sorted(d for _, d in res)
    print(f"  os 20 terminaram em {tot:.1f} s; mediana {statistics.median(ds):.2f} s; o mais lento {ds[-1]:.2f} s; status {sorted(set(s for s,_ in res))}")
    print(f"  /saude durante os envios: pior {max(fora)*1000:.0f} ms")
    RES["memoria_pico_mb"] = pico(); print(f"  pico de memória do servidor: {pico()} MB")
    RES.update(simultaneos_total_s=round(tot, 1), simultaneos_pior_s=round(ds[-1], 2), saude_durante_ms=round(max(fora) * 1000), memoria_final_mb=rss())
    tam = sum(f.stat().st_size for f in pasta.rglob("*") if f.is_file())
    RES["disco_da_entidade_mb"] = round(tam / 1e6, 1)
finally:
    print("RESULTADO", json.dumps(RES, ensure_ascii=False))
    srv.terminate(); srv.wait(timeout=20)
    print("RAIZ", raiz)
    if not os.environ.get("KEEP"): shutil.rmtree(raiz, ignore_errors=True)
