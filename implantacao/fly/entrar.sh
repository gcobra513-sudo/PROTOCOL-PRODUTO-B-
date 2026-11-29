#!/bin/sh
# A entrada do contêiner de produção.
#
# O DISCO PERMANENTE CHEGA COMO ROOT. O Fly monta o volume em /dados com
# dono root, e o servidor não roda como root. Então esta entrada — e só ela
# — roda como root, pelo tempo de entregar a pasta ao usuário do servidor,
# e em seguida LARGA o privilégio de vez (`setpriv`, sem volta).
set -eu

# AQUI É SÓ O PRODUTO. A demonstração mora em outro lugar (o Render), e o
# modo de demonstração mostra o código de acesso na TELA: num servidor com
# gente de verdade, isso entregaria a conta de qualquer um a quem soubesse o
# CPF. Se alguém ligar uma destas duas variáveis nesta implantação, ela não
# sobe — e a recusa vem ANTES de qualquer outra coisa.
if [ -n "${PROTOCOL_MODO_ENSAIO:-}" ] || [ -n "${PROTOCOL_CATEGORIAS_DA_DEMONSTRACAO:-}" ]; then
    echo "NÃO SUBI: esta implantação é a de produção, e o modo de demonstração" >&2
    echo "(PROTOCOL_MODO_ENSAIO / PROTOCOL_CATEGORIAS_DA_DEMONSTRACAO) não" >&2
    echo "pode ser ligado nela. Remova a variável." >&2
    exit 2
fi

mkdir -p /dados
chown protocol:protocol /dados
# Só o servidor entra: é onde ficam o diário de envios e as planilhas.
chmod 700 /dados

exec setpriv --reuid=protocol --regid=protocol --init-groups \
    python -m servidor --host 0.0.0.0 --porta 8080
