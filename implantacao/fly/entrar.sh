#!/bin/sh
# A entrada do contêiner de produção.
#
# O DISCO PERMANENTE CHEGA COMO ROOT. O Fly monta o volume em /dados com
# dono root, e o servidor não roda como root. Então esta entrada — e só ela
# — roda como root, pelo tempo de entregar a pasta ao usuário do servidor,
# e em seguida LARGA o privilégio de vez (`setpriv`, sem volta).
set -eu

mkdir -p /dados
chown protocol:protocol /dados
# Só o servidor entra: é onde ficam o diário de envios e as planilhas.
chmod 700 /dados

exec setpriv --reuid=protocol --regid=protocol --init-groups \
    python -m servidor --host 0.0.0.0 --porta 8080
