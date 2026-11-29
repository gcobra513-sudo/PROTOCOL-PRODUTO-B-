# Carga: 40 mil filiados (29/11/2026)

**O que foi medido.** Um servidor de verdade (um processo, como em produção),
com Postgres local, num contêiner de 4 núcleos e 16 GB — **não** na máquina
do Fly, que é de 1 núcleo compartilhado e 1 GB. Os tempos em produção serão
maiores; a ordem de grandeza e o que cresce com a base são o que vale daqui.
Todas as pessoas são fictícias (CPF sintético, e-mail em domínio `.invalid`).

Como: planilha de 40 mil enviada pelo painel; 40 mil cadastros semeados no
diário e no banco; depois, pedidos HTTP de verdade.

| | antes | depois |
|---|---|---|
| planilha de 40 mil: prévia | 0,9 s | 0,9 s |
| planilha de 40 mil: gravar | 22 s | 22 s |
| envio de um filiado, base vazia | 18 ms | 19 ms |
| envio de um filiado, 40 mil cadastrados | 933 ms | 20 ms |
| 20 filiados enviando juntos (40 mil cadastrados) | 24,8 s; o mais lento 17 s | 1,4 s; o mais lento 0,25 s |
| conferência de saúde durante esses envios | até 915 ms | 6 ms |
| pedir o código de acesso | 206 ms | 7 ms |
| filiado: minhas ações | 411 ms | 18 ms |
| filiado: meus processos | 611 ms | 9 ms |
| filiado: meu cadastro | 238 ms | 10 ms |
| gestor: panorama, lista, escritórios, teses — cada uma | 6 a 7,4 s | 12 s na primeira; 40 a 260 ms nas seguintes |
| gestor: o painel inteiro, logo depois de um envio | (4 telas × 6 a 7 s) | 11,7 s |
| gestor: completude | 1,3 s | 1,1 s |
| memória do servidor: pico | não medido | 887 MB |

## O que mudou

- **O envio** relia o diário inteiro duas vezes (para saber se a pessoa já
  tinha cadastro e para refazer o manifesto). Agora há um índice que só lê o
  que chegou desde a última vez, e o manifesto, acima de 2 mil envios, é
  refeito no máximo a cada 5 minutos (e na rodada diária).
- **As telas do filiado** reliam a lista de filiados e o diário inteiro,
  calculando 40 mil marcadores para achar uma pessoa. Agora a lista fica
  guardada enquanto o arquivo não muda, e do diário se leem só as linhas
  daquela pessoa.
- **As telas do gestor** buscavam a base e avaliavam as 40 mil pessoas uma
  vez por tela. Agora é uma busca e uma avaliação para as quatro telas, e o
  resultado fica guardado enquanto nada mudou (o servidor confere a cada
  pedido, por uma contagem no banco e pelos arquivos do sindicato).

## O que continua em aberto

- **1 GB não basta para um sindicato de 40 mil.** O pico de 887 MB é do
  cálculo do painel; numa máquina de 1 GB o sistema mata o processo. Antes
  de carregar um sindicato desse tamanho, a máquina do Fly precisa de 2 GB.
- **A primeira abertura do painel depois de qualquer mudança leva ~12 s**
  aqui (mais no Fly). Durante uma campanha, com envios chegando o tempo
  todo, toda abertura é "a primeira". A saída é mostrar os números de
  alguns minutos atrás DIZENDO a hora — decisão de produto, não tomada.
- **A planilha de 40 mil leva 22 s para gravar**, com a tela esperando.
- **A tela do escritório** ainda busca a base inteira para montar os casos.
- **Completude** (1,1 s) ainda relê o acervo e o diário a cada abertura.
- Não medido: o depósito de PDFs no Supabase (rede), e a máquina do Fly.
