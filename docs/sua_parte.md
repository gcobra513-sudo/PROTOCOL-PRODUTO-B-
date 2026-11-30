# A sua parte para entrar em produção

O que só você consegue fazer, na ordem em que convém fazer. Em cada passo
está escrito o que me dizer quando terminar.

**Regra que vale para todos:** chave, senha e segredo nunca são colados na
conversa. Você cola direto no painel do serviço (Fly, Resend, Supabase), e
me diz apenas "salvei".

## 1. Deixar o repositório privado

No GitHub, abra o repositório, vá em *Settings*, role até *Danger Zone* e
clique em *Change visibility* → *Make private*.

Hoje ele está público. Não há dado de pessoa nem chave nele, mas a decisão
é que seja privado.

## 2. Domínio e e-mail (Resend)

1. Compre o domínio.
2. No Resend, adicione o domínio. Ele mostra alguns registros de DNS;
   copie cada um para o painel de onde você comprou o domínio.
3. Espere o Resend marcar o domínio como verificado.
4. Crie uma chave de API no Resend.
5. No Fly, em *Secrets* do aplicativo `protocol-producao`, crie:
   - `PROTOCOL_SMTP_SENHA` com a chave do Resend;
   - `PROTOCOL_SMTP_REMETENTE` com o endereço de envio, por exemplo
     `nao-responda@seudominio.com.br`.

**Sobre o plano do Resend:** o gratuito permite 100 e-mails por dia, o que
serve para testar. Uma inscrição aberta num sindicato grande manda um
convite e até um lembrete por filiado; 40 mil filiados podem passar de 50
mil e-mails num mês. Escolha o plano com isso em mente.

**Quando terminar, me diga:** "e-mail salvo". Eu confiro se o servidor
passou a enviar.

## 3. Banco de dados (Supabase Pro)

1. Assine o plano Pro no projeto "PROTOCOL DATABASE".
2. Copie o endereço de conexão do banco.
3. No Fly, crie o segredo `PROTOCOL_DATABASE_URL` com esse endereço.

**Quando terminar, me diga:** "banco salvo". Eu confiro a conexão e as
regras de isolamento entre sindicatos.

## 4. Depósito dos documentos

São cinco valores que entram **juntos**. Se entrar só uma parte, o servidor
se recusa a subir, de propósito.

**Antes de salvar qualquer um, me avise.** Eu digo os cinco nomes exatos e
acompanho a subida.

## 5. O seu e-mail de operação

No Fly, crie o segredo `PROTOCOL_EMAIL_DE_QUEM_OPERA` com o endereço em que
você quer receber os avisos do sistema: pedido de troca de e-mail de um
filiado e tema do radar que um escritório marcou como de interesse.

## 6. Memória do servidor

O servidor está com 1 GB. Antes de entrar um sindicato de 40 mil filiados,
suba para 2 GB no painel do Fly.

## 7. Onde fica a cópia de segurança dos PDFs

O plano pago do banco copia o banco, não os documentos. A cópia dos
documentos já está construída e desligada, esperando você escolher o
segundo lugar: outro projeto no Supabase em São Paulo, ou outro fornecedor
no Brasil. Me diga qual, e eu digo o que salvar.

## 8. Com o advogado

- O texto do aviso de privacidade.
- Se os e-mails de convite e de lembrete de inscrição podem sair como
  estão. Cada filiado já consegue desligá-los na tela dele.
- Os quatro temas em que o catálogo e os tribunais não dizem a mesma coisa:
  STJ 1302, 1410 e 1299, e STF 1119.

## Depois disso

Com os passos 2 a 5 feitos, eu crio um primeiro sindicato fictício em
produção, faço o percurso inteiro (filiado, gestor e escritório) e ataco o
servidor de verdade antes de entrar o primeiro sindicato real.
