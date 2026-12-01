# Cartão de crédito sem lançamento duplicado — desenho

Data: 01/12/2026. Pedido do Matheus (conversa de 01/12), aprovado caminho A.

## Por quê

Contas fixas pagas no cartão (Spotify, Claude, Seguro…) viram despesa ao marcar como paga, e a fatura do cartão
(conta fixa "Cartão Santander", paga por Pix) vira despesa de novo: o mesmo dinheiro conta duas vezes nos gastos e
nos relatórios. O app já tem o modelo certo (conta tipo `credit_card`: compra = despesa no cartão; pagamento de fatura
= transferência conta → cartão, que não é gasto — `accounts/service.py`, contexto da IA), mas hoje não existe nenhuma
conta de cartão e as assinaturas estão ligadas às contas correntes.

Matheus vai testar no PC para ver se fica "confuso ou funcional" antes de subir.

## Objetivos

- Nenhum gasto contado duas vezes: assinatura no cartão é despesa (com a categoria dela); fatura paga é transferência.
- Nenhum gasto some: o que a fatura cobrou e não foi lançado no cartão (juros, IOF, anuidade, compra esquecida) vira
  uma despesa automática "Outras compras no cartão" com a diferença (caminho A).
- A fatura continua como conta fixa: lembrete de vencimento, Contas a pagar, avisos — valor fixo é só estimativa,
  o valor real é digitado ao pagar.
- Configurar cartões novos pelo próprio app (fechamento/vencimento já existem no cadastro de conta tipo cartão).

## Não objetivos

- Ciclo de fatura por data de fechamento (que compra cai em qual fatura). A diferença é calculada pelo saldo do
  cartão, que dispensa o ciclo; o fechamento fica só guardado/exibido.
- Reescrever o histórico: lançamentos já feitos (fatura do Santander de 30/11 como despesa, Amil de R$ 0,01) ficam.
- Parcelamento no cartão, limite do cartão, importar fatura.

## Anti-objetivos (falharia mesmo "funcionando")

- Qualquer tela ou relatório somando assinatura + fatura (Total mensal de Contas fixas, "contas do mês" do relatório).
- A Ruth perder a possibilidade de marcar como paga uma assinatura de dono Ambos que ela marca hoje.

## Abordagens consideradas

1. **Cartão como conta + fatura como transferência + diferença automática (escolhida, caminho A).** Mantém as
   categorias nos relatórios e não depende de o casal lançar compras no crédito (eles não fazem; só assinaturas).
2. Marcar a conta fixa do cartão como paga sem lançar nada (sugestão inicial do Matheus): simples, mas as categorias
   (Assinaturas, Saúde, Carro) somem dos relatórios — tudo vira "fatura".
3. Lançar a fatura só pela diferença, à mão: conta de cabeça todo mês, fácil de errar.

## Como funciona (decidido)

### Conta fixa ganha o tipo "Fatura de cartão"

- Novo campo na conta fixa: `pays_card_account_id` (cartão cuja fatura ela paga; nulo = conta normal). Migração
  0005. Regras: o cartão tem de ser conta `credit_card`; a conta de origem (`account_id`) não pode ser cartão nem
  empréstimo; categoria fica vazia (transferência não tem categoria). Uma conta fixa não pode ser ao mesmo tempo
  fatura e parcela de dívida.
- Formulário de conta fixa: escolha "Conta normal" / "Fatura de cartão". Na fatura: "Cartão" (só cartões), "Paga
  pela conta" (contas correntes etc.), vencimento sugerido pelo `due_day` do cartão, sem categoria, forma de
  pagamento livre. Valor mensal = estimativa (rótulo diz isso).
- Decisão aprovada: na conta normal, escolher a forma de pagamento "Cartão" faz a lista de contas mostrar só os
  cartões (e o contrário: escolher um cartão na conta preenche "Cartão").

### Pagar a fatura (Contas a pagar → "Pagar fatura")

Folha própria (como a do empréstimo): valor pago (sugestão = fatura aberta do cartão; se zero, a estimativa),
conta de onde saiu (padrão a da conta fixa), data (hoje), e — só quando houver diferença — a categoria da diferença.
No servidor, numa transação só (`POST /bill-instances/{id}/pay` com `amount_cents`, `account_id`, `date`,
`category_id?`, reaproveitando o `BillPayRequest`):

1. transferência conta → cartão no valor pago (descrição "Fatura <cartão>"), vinculada à instância;
2. se o saldo do cartão ficar **positivo** depois dela, despesa no cartão com esse excedente (descrição "Outras
   compras no cartão", categoria escolhida; sem o aviso do plano), também vinculada/auditada;
3. instância paga com o valor pago.

A folha mostra antes de confirmar: "Lançado no cartão: R$ X · Fatura paga: R$ Y · Diferença que vira gasto: R$ Z".
Pago a menos do que o lançado (assinatura que já cai na próxima fatura) não gera nada: o saldo negativo fica para a
próxima fatura.

### Pagar pelo chat ou por "Lançar à mão" (pedido do Matheus na aprovação)

A mesma regra vale para **qualquer transferência nova para um cartão**, venha de onde vier (folha da fatura, chat,
Lançar à mão): uma função única no servidor, chamada ao criar a transferência.

- Se houver instância **aberta** de fatura daquele cartão (a de vencimento mais antigo, até 20 dias depois da data
  do pagamento), ela é marcada como paga com essa transferência.
- Se o saldo do cartão ficar positivo, cria a despesa "Outras compras no cartão" com o excedente. Pelo chat/Lançar
  não há escolha de categoria: vai em "Outros" (a folha da fatura deixa escolher). A tela avisa depois de gravar
  ("Diferença de R$ X lançada como Outras compras no cartão").
- Editar a transferência depois não recalcula a diferença; apagá-la apaga a despesa de diferença e reabre a fatura.
  Matheus confere e ajusta à mão pelas transações se algo sair do esperado (palavras dele).
- A despesa de diferença guarda de qual transferência veio (`origin_transaction_id`, migração 0005) — é isso que
  permite apagá-la junto.

### Assinatura no cartão

Nada muda no "Marcar como paga": a conta fixa apontada para o cartão gera a despesa no cartão (fatura aberta sobe).
Categorias Assinaturas/Saúde/Carro já permitem cartão (sem aviso do plano).

### Totais sem dobra

- Contas fixas → "Total mensal": soma só contas normais; faturas aparecem à parte ("Faturas de cartão: estimativa
  R$ …").
- Relatório do mês (`MonthBills`): faturas fora das somas `paid_cents`/`open_cents` e das contagens.
- Contas → "Faturas abertas" (já existe) continua mostrando o saldo devedor de cada cartão.

### Dados do casal (script `seed.cartoes --apply`, como o `seed.loan_nubank`)

Roda no PC para o teste e, aprovado, na VPS (dry-run por padrão, idempotente):

- Cartões: **Cartão Nubank** (dono AMBOS — mesma regra da conta corrente Nubank (Matheus), para a Ruth seguir
  marcando as assinaturas; fecha 03, vence 10), **Cartão Sicredi** (dono MATHEUS; fecha 04, vence 20), **Cartão
  Santander** (dono MATHEUS; fecha 27, vence 02). Saldo inicial 0 em 01/12/2026.
- Assinaturas → Cartão Nubank: Amil, Cartão de Todos (AMBOS), Apple, Amazon Prime, Google, Spotify, Beat tênis,
  Claude, VPS, Hostinger. → Cartão Sicredi: Seguro Loovi, Academia. Forma de pagamento "Cartão".
- Excluir a conta fixa duplicada "Cartão de todos" (dono MATHEUS, id 15) — instâncias abertas somem; se tiver
  instância paga, encerra em vez de excluir.
- "Cartão Santander" (id 26) vira fatura do Cartão Santander (paga pela Nubank (Matheus), sem categoria).
- Novas faturas: "Fatura Nubank" (cartão Nubank, paga pela Nubank (Matheus), vence 10, estimativa = soma das
  assinaturas dele) e "Fatura Sicredi" (vence 20, estimativa = soma das dele), a partir de dez/2026.
- Instâncias **abertas** das assinaturas passam a gerar despesa no cartão ao pagar (já valem pela conta da conta
  fixa no momento do pagamento); instâncias pagas não mudam.

## Restrições

- Mesmas permissões de hoje (D6): pagar a fatura exige poder movimentar a conta de origem e o cartão.
- Migração reversível; VPS só depois da aprovação do Matheus, com backup antes (deploy-vps seção 7).
- App do PC só sobe com VAPID zerado (dados da VPS).

## Decisões do lead na revisão (o Matheus pode corrigir)

- **Desfazer:** apagar a transferência que pagou uma fatura reabre a instância (como hoje) e apaga junto a despesa
  "Outras compras no cartão" criada por ela (`origin_transaction_id`). Hoje mudar um lançamento
  para não-despesa solta a conta paga (`transactions/service.py`, `release_bill_instance`): para faturas, a
  transferência é o lançamento válido — editar valor/data dela não solta; trocar o tipo ou a conta de destino solta.
- **Vincular lançamento existente** (`transaction_id`) a uma fatura: fora desta versão (422 com mensagem clara).
- **Transição:** saldo inicial dos cartões 0 em 01/12/2026. A primeira fatura de cada cartão cobre compras de antes
  do app; como as instâncias de dezembro das assinaturas também são pagas no cartão, a diferença tende a zero e nada
  conta em dobro (as de novembro nunca foram lançadas). Instâncias já pagas (Amil R$ 0,01 em 01/12) ficam como estão.
- **Validação da conta fixa no servidor:** categoria obrigatória só para conta normal; fatura sem categoria.
- **Notificações e sugestão de conta da IA (`suggest_bill_instance`):** sem mudança (a IA só sugere para despesas).

## Fica com quem constrói

- Textos exatos da folha e do formulário (seguir o tom das telas atuais).
- Categoria padrão sugerida para a diferença (proposta: "Outros").
- Se a estimativa da fatura deve se recalcular sozinha quando assinaturas mudam (proposta: não; o script só preenche
  a primeira vez).
