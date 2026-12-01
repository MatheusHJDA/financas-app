# Cartão de crédito sem lançamento duplicado — plano de execução

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fatura de cartão paga por transferência (nunca gasto em dobro), com a diferença não lançada virando a despesa "Outras compras no cartão", pela conta fixa da fatura, pelo chat ou por Lançar à mão.

**Architecture:** Conta fixa ganha `pays_card_account_id` (fatura). Uma função única `settle_card_payment` roda dentro de `create_transaction` para toda transferência nova cujo destino é cartão: marca a fatura aberta e cria a despesa de diferença (ligada por `transactions.origin_transaction_id`). Web: tipo "Fatura de cartão" no formulário de conta fixa, folha "Pagar fatura" em Contas a pagar e avisos por cabeçalho.

**Tech Stack:** FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL 16; React 18 + TS + react-query + openapi-fetch; pytest, vitest, Playwright (e2e).

**Spec:** `docs/superpowers/specs/2026-12-01-cartao-de-credito-design.md`

## Global Constraints

- Branch novo `cartao-de-credito` saído do `master`. Nada vai à VPS sem aprovação do Matheus (backup antes).
- Migração `0005_cartao_fatura` (revisa `0004_login_attempts_source_idx`), com downgrade.
- Textos fixos: descrição da diferença **"Outras compras no cartão"**; categoria padrão da diferença **"Outros"** (por nome; se não existir, sem categoria); descrição da transferência da folha: **"Fatura <nome do cartão>"**.
- Janela da fatura aberta casada com uma transferência: vencimento **até 20 dias depois** da data da transferência (e qualquer vencimento anterior); escolhe o vencimento mais antigo.
- Diferença = `min(valor da transferência, max(0, saldo do cartão depois dela))`; zero → nada criado.
- Cabeçalhos ASCII (o padrão dos atuais): `X-Card-Difference-Cents: <int>` e `X-Card-Bill-Paid: <bill_instance_id>`.
- Permissões de hoje (D6): mover a conta de origem; a despesa de diferença tem o dono do cartão e exige poder escrever nele (senão 403, nada gravado).
- `docs/api/openapi.yaml` segue o código (há `tests/test_openapi_contract.py`); tipos web por `npm run gen:api`.
- Teste local: Postgres de teste em `TEST_DATABASE_ADMIN_URL` se a 55432 estiver reservada; app do PC só com VAPID zerado.

## Review Focus

1. Cartão já com saldo positivo antes do pagamento → a diferença não pode passar do valor transferido (Task 2: `test_diferenca_limitada_ao_valor_transferido`).
2. Ruth paga fatura do Sicredi (dono MATHEUS) → 403 e nada gravado, nem transferência nem diferença (Task 3: `test_ruth_nao_paga_fatura_de_cartao_do_matheus`).
3. Duas faturas abertas do mesmo cartão (mês esquecido) → a transferência pelo chat marca a de vencimento mais antigo (Task 2: `test_transferencia_marca_fatura_mais_antiga`).
4. Editar o valor da transferência que pagou a fatura → a fatura continua paga e a diferença não muda; trocar o destino para outra conta solta a fatura (Task 2: `test_editar_transferencia_da_fatura`).
5. Transferência para cartão sem conta fixa de fatura (cartão novo) → só a diferença, sem erro (Task 2: `test_transferencia_para_cartao_sem_fatura`).

---

### Task 1: Modelo, migração e contrato

**Files:**
- Create: `apps/api/alembic/versions/0005_cartao_fatura.py`
- Modify: `apps/api/src/finance_api/db/models.py` (RecurringBill, Transaction), `apps/api/src/finance_api/bills/schemas.py`, `apps/api/src/finance_api/bills/router.py` (`_check_refs`, create/update, `_instance_out`), `docs/api/openapi.yaml`, `apps/web/src/api/schema.d.ts` (gerado)
- Test: `apps/api/tests/test_bills_card.py` (novo)

**Interfaces:**
- Produces: `RecurringBill.pays_card_account_id: int | None` (FK accounts, RESTRICT); `Transaction.origin_transaction_id: int | None` (FK transactions, ON DELETE CASCADE, índice); `pays_card_account_id` em `RecurringBillOut/Create/Update` e `BillInstanceOut`; `BillPayRequest.category_id: int | None`.

- [ ] **Step 1: Testes que falham** (`test_bills_card.py`, fixtures dos testes de bills existentes):
  - `test_cria_fatura_de_cartao`: POST `/recurring-bills` com `pays_card_account_id=<cartão>`, `account_id=<corrente>`, sem categoria → 201 e `pays_card_account_id` no corpo e nas instâncias (`GET /bill-instances`).
  - `test_fatura_recusa_destino_que_nao_e_cartao` → 422 "A fatura precisa apontar para um cartão de crédito."
  - `test_fatura_recusa_origem_cartao_ou_emprestimo` → 422 "A fatura é paga por uma conta corrente, poupança ou dinheiro."
  - `test_fatura_nao_tem_categoria` → 422 se vier `category_id`.
- [ ] **Step 2:** `uv run pytest tests/test_bills_card.py -q` → falha.
- [ ] **Step 3:** Migração + modelos + schemas + validação em `_check_refs` (novo parâmetro `pays_card_account_id`, também no PATCH com os valores combinados). `openapi.yaml` com os campos novos; `npm run gen:api`.
- [ ] **Step 4:** pytest do arquivo + `tests/test_openapi_contract.py` passam; `alembic upgrade head` e `downgrade -1` no banco de teste.
- [ ] **Step 5:** Commit `feat(cartao): conta fixa de fatura e vínculo da diferença (migração 0005)`.

### Task 2: `settle_card_payment` em todo lançamento para cartão

**Files:**
- Create: `apps/api/src/finance_api/cards/__init__.py`, `apps/api/src/finance_api/cards/service.py`
- Modify: `apps/api/src/finance_api/transactions/service.py` (`TxResult`, `create_transaction`, `update_transaction`), `apps/api/src/finance_api/transactions/router.py` (`_signal`, delete), `apps/api/src/finance_api/ingest/router.py` (confirm usa `_signal`; nada a mudar se já usar)
- Test: `apps/api/tests/test_card_settlement.py` (novo)

**Interfaces:**
- Consumes: Task 1 (campos).
- Produces:
  - `@dataclass CardSettlement: paid_instance_id: int | None; difference: Transaction | None`
  - `settle_card_payment(db, user, transfer: Transaction, *, bill_instance_id: int | None, difference_category_id: int | None) -> CardSettlement` — se `bill_instance_id` vier, usa essa instância; senão procura a fatura aberta (regra da janela). Marca `paid`/`paid_transaction_id`/`transfer.bill_instance_id` com auditoria e cria a diferença por `create_transaction(kind="expense", account_id=cartão, owner=dono do cartão, date=transfer.date, description="Outras compras no cartão", category_id=difference_category_id ou "Outros")` com `origin_transaction_id=transfer.id`, sem aviso do plano.
  - `create_transaction(..., card_difference_category_id: int | None = None)`; `TxResult.card: CardSettlement | None`. A chamada a `settle_card_payment` acontece só quando `kind == "transfer"` e o destino é `credit_card`; a despesa de diferença não dispara de novo (é despesa).
  - `_signal` adiciona `X-Card-Difference-Cents` e `X-Card-Bill-Paid`.

- [ ] **Step 1: Testes que falham:**
  - `test_pagamento_sem_lancamentos_vira_diferenca`: cartão saldo 0; transferência 500,00 → despesa 500,00 "Outras compras no cartão" em "Outros", `origin_transaction_id` = transferência; saldo do cartão 0.
  - `test_pagamento_igual_ao_lancado_nao_cria_diferenca`: despesa 120,00 no cartão; transferência 120,00 → nenhuma diferença.
  - `test_pagamento_maior_cria_so_o_excedente`: lançado 120,00; pago 150,00 → diferença 30,00.
  - `test_pagamento_menor_fica_para_a_proxima`: lançado 120,00; pago 100,00 → sem diferença; saldo −20,00.
  - `test_diferenca_limitada_ao_valor_transferido` (Review 1): cartão com saldo +50,00; transferência 100,00 → diferença 100,00, não 150,00.
  - `test_transferencia_marca_fatura_mais_antiga` (Review 3): duas instâncias abertas da fatura (vencimentos 10/11 e 10/12), transferência em 05/12 → a de 10/11 fica paga com `paid_transaction_id`.
  - `test_fatura_fora_da_janela_nao_e_marcada`: única aberta vence 30 dias depois → continua aberta.
  - `test_transferencia_para_cartao_sem_fatura` (Review 5): só a diferença.
  - `test_cabecalhos_no_post_e_no_confirmar_do_chat`: POST `/transactions` e `POST /drafts/{id}/confirm` com transferência para cartão devolvem `X-Card-Difference-Cents` e `X-Card-Bill-Paid`.
  - `test_apagar_transferencia_apaga_diferenca_e_reabre_fatura`: DELETE → diferença some (auditada como delete), instância `open`.
  - `test_editar_transferencia_da_fatura` (Review 4): PATCH do valor → instância segue paga, diferença igual; PATCH de `to_account_id` para conta corrente → instância reaberta.
  - `test_transferencia_entre_contas_comuns_nao_muda`: destino conta corrente → nada extra.
- [ ] **Step 2:** `uv run pytest tests/test_card_settlement.py -q` → falha.
- [ ] **Step 3:** Implementar. Em `update_transaction`, trocar o `if data.kind != "expense": release_bill_instance(...)` por: soltar só se não for (transferência para o mesmo cartão da fatura daquela instância). No DELETE, antes de `db.delete(tx)`, apagar (com auditoria) as despesas com `origin_transaction_id == tx.id`.
- [ ] **Step 4:** Arquivo novo + `tests/` inteiro (`uv run pytest -q`) verdes; ruff ok.
- [ ] **Step 5:** Commit `feat(cartao): pagamento de fatura por transferência com diferença automática`.

### Task 3: Pagar a fatura pela conta fixa + relatório sem dobra

**Files:**
- Modify: `apps/api/src/finance_api/bills/router.py` (`pay_bill_instance`, novo `_pay_card_instance`), `apps/api/src/finance_api/reports/service.py` (`_bills`)
- Test: `apps/api/tests/test_bills_card.py`, `apps/api/tests/test_reports*.py` (o existente)

**Interfaces:**
- Consumes: Task 2 (`create_transaction(..., bill_instance_id=..., card_difference_category_id=...)`).
- Produces: `POST /bill-instances/{id}/pay` em fatura exige `amount_cents` e `account_id`; `date` (padrão hoje) e `category_id` opcionais; `transaction_id` → 422 "Para a fatura, informe o valor pago e a conta."

- [ ] **Step 1: Testes que falham:**
  - `test_pagar_fatura_cria_transferencia_e_diferenca`: assinatura 120,00 paga no cartão; fatura paga 150,00 com `category_id=<Assinaturas>` → transferência "Fatura Cartão Nubank" 150,00 da corrente para o cartão, diferença 30,00 em Assinaturas, instância `paid`.
  - `test_pagar_fatura_sem_valor_422` e `test_pagar_fatura_com_transaction_id_422`.
  - `test_ruth_nao_paga_fatura_de_cartao_do_matheus` (Review 2): conta fixa AMBOS paga por conta AMBOS, cartão MATHEUS, cartão com saldo 0 → 403 e nenhuma linha nova em `transactions`.
  - `test_relatorio_do_mes_ignora_fatura`: mês com assinatura paga 120,00 e fatura paga 150,00 → `bills.paid_cents == 12000`, `total_count` sem a fatura.
- [ ] **Step 2:** pytest → falha.
- [ ] **Step 3:** Implementar (`_pay_card_instance` ao lado de `_pay_debt_instance`; `_bills` filtra `RecurringBill.pays_card_account_id IS NULL` com join).
- [ ] **Step 4:** `uv run pytest -q` verde.
- [ ] **Step 5:** Commit `feat(cartao): pagar fatura pela conta fixa; relatório sem dobra`.

### Task 4: Carga dos cartões do casal (`seed.cartoes`)

**Files:**
- Create: `apps/api/src/finance_api/seed/cartoes.py`
- Test: `apps/api/tests/test_seed_cartoes.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `python -m finance_api.seed.cartoes` (dry-run, imprime o plano) e `--apply` (grava, idempotente, audita como o `loan_nubank`), procurando tudo **por nome**.

Dados exatos (spec, "Dados do casal"):
- Cartões (`credit_card`, saldo inicial 0 em 2026-12-01): `Cartão Nubank` AMBOS fecha 3 vence 10; `Cartão Sicredi` MATHEUS fecha 4 vence 20; `Cartão Santander` MATHEUS fecha 27 vence 2.
- → Cartão Nubank, forma "Cartão": `Amil (odontológico)`, `Cartão de Todos` (AMBOS), `Apple`, `Amazon Prime`, `Google`, `Spotify`, `Beat tênis`, `Claude`, `VPS`, `Hostinger`. → Cartão Sicredi: `Seguro Loovi`, `Academia (Contorno do Corpo)`.
- `Cartão de todos` dono MATHEUS: excluir (instâncias abertas juntas); se tiver instância paga, `end_month` = mês corrente.
- `Cartão Santander` (conta fixa): `pays_card_account_id` = Cartão Santander, `category_id` = null, conta de origem mantida.
- Criar `Fatura Nubank` (vence 10) e `Fatura Sicredi` (vence 20), dono = dono do cartão, paga por `Nubank (Matheus)`, `start_month` 2026-12-01, valor = soma das assinaturas do cartão, forma "Pix".

- [ ] **Step 1: Testes que falham:** `test_dry_run_nao_grava`, `test_apply_cria_cartoes_e_religa`, `test_apply_duas_vezes_nao_duplica`, `test_conta_fixa_ausente_e_avisada_sem_quebrar` (nome que não existe → linha "não encontrada" no relatório, segue).
- [ ] **Step 2:** pytest → falha. **Step 3:** implementar. **Step 4:** pytest verde.
- [ ] **Step 5:** Commit `feat(cartao): carga dos cartões e faturas do casal`.

### Task 5: Web — conta fixa do tipo fatura e "Total mensal"

**Files:**
- Modify: `apps/web/src/features/bills/FixedBillFields.tsx`, `apps/web/src/features/bills/fixedBillForm.ts`, `apps/web/src/features/bills/FixedBillsPage.tsx`, `apps/web/src/features/bills/FixedBillSheet.tsx` (detalhe mostra "Fatura do <cartão>")
- Test: `apps/web/src/features/bills/FixedBillsPage.test.tsx`, servidor de teste em `apps/web/src/features/bills/testing.tsx`

**Interfaces:**
- Consumes: tipos gerados (Task 1).
- Produces: `FixedBillValues.kind: "normal" | "card"` e `cardAccountId: string`; `monthlyTotalCents(bills)` passa a ignorar faturas; `cardBillsEstimateCents(bills)`.

- [ ] **Step 1: Testes que falham:**
  - `escolher "Fatura de cartão" mostra Cartão (só cartões) e Paga pela conta (sem cartões/empréstimo), esconde categoria e grava pays_card_account_id`.
  - `ao escolher o cartão, o vencimento vem do due_day dele`.
  - `forma de pagamento "Cartão" na conta normal filtra a lista de contas para cartões; escolher um cartão preenche "Cartão"`.
  - `Total mensal não soma faturas; mostra "Faturas de cartão: estimativa R$ …" à parte`.
- [ ] **Step 2:** `npx vitest run src/features/bills` → falha. **Step 3:** implementar (rótulo do valor na fatura: "Valor estimado da fatura (R$)"). **Step 4:** verde + lint/typecheck.
- [ ] **Step 5:** Commit `feat(cartao): conta fixa do tipo fatura no formulário`.

### Task 6: Web — "Pagar fatura" e avisos do chat/Lançar

**Files:**
- Create: `apps/web/src/features/bills/CardBillPay.tsx`
- Modify: `apps/web/src/features/bills/PayableBills.tsx` (botão "Pagar fatura" quando `pays_card_account_id`), `apps/web/src/features/bills/api.ts` (`payCardBill`), `apps/web/src/features/chat/useDraftController.ts` (`serverWarnings`)
- Test: `apps/web/src/features/bills/CardBillPay.test.tsx` (novo), `apps/web/src/features/chat/*.test.tsx` (o de `serverWarnings`)

**Interfaces:**
- Consumes: Task 3 (corpo do pay), `useAllAccounts`, `useAllCategories`.
- Produces: `CardBillPay({ bill: BillInstance, onClose })`. Importa `../accounts/ui.css` (lição de 01/12).

- [ ] **Step 1: Testes que falham:**
  - `abre com valor = fatura aberta do cartão (saldo negativo) e conta da conta fixa`; com saldo 0, valor = estimativa.
  - `mostra "Lançado no cartão", "Fatura paga" e "Diferença que vira gasto"; categoria só aparece com diferença > 0 e vem em "Outros"`.
  - `confirmar envia amount_cents, account_id, date e category_id (só se houver diferença) e invalida AFTER_PAID`.
  - `serverWarnings`: `X-Card-Difference-Cents: 3000` → "Diferença de R$ 30,00 lançada como Outras compras no cartão."; `X-Card-Bill-Paid` → "Fatura do cartão marcada como paga."
- [ ] **Step 2:** vitest → falha. **Step 3:** implementar (mesmo leiaute da folha "Revisar pagamento": `.loan-review`-like em CSS próprio de bills). **Step 4:** verde + lint/typecheck/build.
- [ ] **Step 5:** Commit `feat(cartao): folha Pagar fatura e avisos da diferença`.

### Task 7: E2E, dados no PC e registro

**Files:**
- Create: `apps/api/tests/e2e/test_e2e_cartao.py`
- Modify: `.planning/STATE.md`

- [ ] **Step 1:** e2e (3 aparelhos): cria cartão + assinatura no cartão + fatura pela API; marca assinatura paga; "Pagar fatura" com valor maior → aviso da diferença; Contas mostra a fatura zerada; `assert_layout`; captura em `artifacts/`.
- [ ] **Step 2:** `./tasks.ps1 check` (ou passos com `TEST_DATABASE_ADMIN_URL`) e e2e completo verdes.
- [ ] **Step 3:** No PC: backup, `up` com override sem VAPID (aplica 0005), `python -m finance_api.seed.cartoes` (dry-run) → mostrar ao Matheus → `--apply`.
- [ ] **Step 4:** STATE com o ponto de retomada; commit `docs: estado — cartão de crédito no PC para teste`.
