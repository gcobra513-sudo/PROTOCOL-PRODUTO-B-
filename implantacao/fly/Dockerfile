# O servidor de PRODUÇÃO, para o Fly em São Paulo (gru).
#
# NÃO É A DEMONSTRAÇÃO. A de `implantacao/demo/` sobe em modo ensaio, com
# banco temporário e código de acesso na tela. Esta sobe o servidor de
# verdade: sem as variáveis de produção (segredo, e-mail, banco) ele se
# RECUSA a subir, dizendo o que falta — e é o comportamento certo.
#
# Construir a partir da RAIZ do repositório (o `fly.toml` já aponta para cá).

FROM node:22-bookworm-slim AS portal
WORKDIR /app
COPY compartilhado/ compartilhado/
COPY portal/package.json portal/package-lock.json portal/
RUN cd portal && npm ci
COPY portal/ portal/
RUN cd portal && VITE_API=/ npx vite build --outDir /portal-pronto --emptyOutDir

FROM python:3.13-slim-bookworm
WORKDIR /app
# O LEITOR DE DOCUMENTO DIGITALIZADO (`servidor/ocr.py`): o Tesseract, com o
# português, e o poppler para tirar a imagem da página. Roda AQUI, no
# servidor: o documento não sai para serviço de ninguém.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-por poppler-utils \
 && rm -rf /var/lib/apt/lists/*
# A TRAVA DO SERVIDOR, com impressão digital de cada pacote: a imagem de
# amanhã instala exatamente o que a suíte testou hoje.
COPY servidor/requirements.lock servidor/requirements.lock
RUN pip install --no-cache-dir --require-hashes -r servidor/requirements.lock
COPY . .
COPY --from=portal /portal-pronto /portal-pronto
# SÓ O PRODUTO. O que serve à demonstração e aos testes não vem para a
# imagem de produção: menos arquivo é menos coisa para alguém rodar por
# engano — e a demonstração nem teria como subir daqui. (O código-fonte do
# portal também sai: o que o servidor entrega é o `/portal-pronto`.)
RUN rm -rf tests docs portal implantacao/demo implantacao/ensaio \
    ferramentas/demo.py ferramentas/ensaio_portal.py ferramentas/ensaio

RUN useradd --system --create-home --uid 10001 protocol \
 && chmod 755 /app/implantacao/fly/entrar.sh

# O que é igual em toda máquina desta implantação. O que é segredo (o
# segredo das sessões, o banco, o e-mail, a chave do depósito) NÃO está
# aqui: vai por `fly secrets`, e nunca para o repositório.
ENV PROTOCOL_RAIZ=/dados \
    PROTOCOL_PORTAL_ESTATICO=/portal-pronto \
    PROTOCOL_REGIAO=sa-east-1 \
    PROTOCOL_CABECALHO_DO_CLIENTE=Fly-Client-IP \
    PROTOCOL_AGENDAR=1 \
    PYTHONUNBUFFERED=1
EXPOSE 8080
ENTRYPOINT ["/app/implantacao/fly/entrar.sh"]
