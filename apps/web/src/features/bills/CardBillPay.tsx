import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { api } from "../../api/client";
import { useAuth } from "../../auth/AuthProvider";
import { Button, Money, Sheet } from "../../ui";
import { useAllAccounts, useAllCategories } from "../accounts/queries";
import { ApiError, accountOptionLabel, assertOk, canWrite, errorMessage, type BillInstance } from "../accounts/shared";
import { todayIso } from "../chat/dates";
import { centsToInput, parseBRL } from "../chat/money";
import { AFTER_PAID, useRecurringBills } from "./api";
import "../accounts/ui.css";
import "./bills.css";

const DIFFERENCE_CATEGORY = "Outros";

interface Props {
  /** Instância aberta de uma conta fixa de fatura (`pays_card_account_id`). */
  bill: BillInstance;
  onClose: () => void;
  onDone: (notice: string) => void;
}

/** Diferença que vira "Outras compras no cartão": a mesma conta do servidor (saldo do cartão depois). */
export function differenceCents(cardBalanceCents: number, paidCents: number): number {
  return Math.min(paidCents, Math.max(0, cardBalanceCents + paidCents));
}

/** Pagar fatura: transferência da conta para o cartão; o que não estava lançado vira gasto. */
export function CardBillPay(props: Props) {
  return (
    <Sheet open title="Pagar fatura" onClose={props.onClose}>
      <PayForm {...props} />
    </Sheet>
  );
}

type PayBody = { amount_cents: number; account_id: number; date: string; category_id?: number };

function PayForm({ bill, onClose, onDone }: Props) {
  const uid = useId();
  const id = (f: string) => `${uid}-${f}`;
  const { me } = useAuth();
  const queryClient = useQueryClient();
  const accounts = useAllAccounts();
  const categories = useAllCategories();
  const recurring = useRecurringBills();

  const card = accounts.data?.find((a) => a.id === bill.pays_card_account_id);
  const recorded = card ? Math.max(0, -card.current_balance_cents) : 0;
  const suggested = recorded > 0 ? recorded : bill.amount_cents;
  const payerDefault = recurring.data?.find((b) => b.id === bill.recurring_bill_id)?.account_id ?? null;

  const [amount, setAmount] = useState<string | null>(null);
  const [accountChoice, setAccountChoice] = useState<string | null>(null);
  const [categoryChoice, setCategoryChoice] = useState<string | null>(null);
  const [date, setDate] = useState(todayIso());
  const [fieldError, setFieldError] = useState("");

  // Só contas que o usuário movimenta e que não são cartão nem empréstimo.
  const options = (accounts.data ?? []).filter(
    (a) => a.active && a.type !== "credit_card" && a.type !== "loan" && canWrite(me, a.owner),
  );
  const accountId =
    accountChoice ?? (payerDefault != null && options.some((a) => a.id === payerDefault) ? String(payerDefault) : "");
  const amountText = amount ?? (card ? centsToInput(suggested) : "");
  const paid = parseBRL(amountText) ?? 0;
  const difference = card ? differenceCents(card.current_balance_cents, paid) : 0;
  const expense = (categories.data ?? []).filter((c) => c.kind === "expense");
  const categoryId = categoryChoice ?? String(expense.find((c) => c.name === DIFFERENCE_CATEGORY)?.id ?? "");

  const pay = useMutation({
    mutationFn: async () => {
      const body: PayBody = { amount_cents: paid, account_id: Number(accountId), date };
      if (difference > 0 && categoryId) body.category_id = Number(categoryId);
      const { response, error } = await api.POST("/bill-instances/{id}/pay", { params: { path: { id: bill.id } }, body });
      assertOk(response, error);
    },
    onSuccess: async () => {
      await Promise.all(AFTER_PAID.map((key) => queryClient.invalidateQueries({ queryKey: [key] })));
      onDone(`${bill.name ?? "Fatura"} paga.`);
    },
    onError: (error) => {
      // 409: a fatura já foi paga em outro lugar; a lista está velha.
      if (error instanceof ApiError && error.status === 409) void queryClient.invalidateQueries({ queryKey: ["overview"] });
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (pay.isPending) return;
    if (parseBRL(amountText) === null) return setFieldError("Informe o valor pago.");
    if (!accountId) return setFieldError("Escolha a conta de onde saiu o dinheiro.");
    if (!date) return setFieldError("Informe a data do pagamento.");
    setFieldError("");
    pay.mutate();
  };
  const error = fieldError || (pay.isError ? errorMessage(pay.error, "Você não pode pagar essa fatura.") : "");

  return (
    <form className="u8-form" onSubmit={submit} noValidate aria-label="Pagar fatura">
      <dl className="card-review" aria-label="Resumo da fatura">
        <div className="card-review__row">
          <dt>Lançado no cartão</dt>
          <dd>
            <Money cents={recorded} />
          </dd>
        </div>
        <div className="card-review__row">
          <dt>Fatura paga</dt>
          <dd className="card-review__total">
            <Money cents={paid} />
          </dd>
        </div>
        <div className={difference > 0 ? "card-review__row card-review__row--diff" : "card-review__row"}>
          <dt>Diferença que vira gasto</dt>
          <dd>
            <Money cents={difference} />
          </dd>
        </div>
      </dl>
      <p className="card-review__hint">
        Pagar a fatura não conta como gasto de novo: é uma transferência para o cartão. Só o que não estava lançado
        nele vira “Outras compras no cartão”.
      </p>
      <div className="u8-field">
        <label htmlFor={id("amount")}>Valor pago</label>
        <input
          id={id("amount")}
          inputMode="decimal"
          autoComplete="off"
          value={amountText}
          onChange={(e) => setAmount(e.target.value)}
        />
      </div>
      <div className="u8-field">
        <label htmlFor={id("account")}>Paga pela conta</label>
        <select id={id("account")} value={accountId} onChange={(e) => setAccountChoice(e.target.value)}>
          <option value="">Escolha a conta</option>
          {options.map((a) => (
            <option key={a.id} value={a.id}>
              {accountOptionLabel(a)}
            </option>
          ))}
        </select>
      </div>
      <div className="u8-field">
        <label htmlFor={id("date")}>Data</label>
        <input id={id("date")} type="date" value={date} onChange={(e) => setDate(e.target.value)} />
      </div>
      {difference > 0 ? (
        <div className="u8-field">
          <label htmlFor={id("category")}>Categoria da diferença</label>
          <select id={id("category")} value={categoryId} onChange={(e) => setCategoryChoice(e.target.value)}>
            <option value="">Sem categoria</option>
            {expense.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      {error ? (
        <p className="u8-err" role="alert">
          {error}
        </p>
      ) : null}
      <div className="u8-actions">
        <Button type="submit" variant="primary" disabled={pay.isPending || !card}>
          {pay.isPending ? "Gravando…" : "Confirmar pagamento"}
        </Button>
        <Button variant="secondary" disabled={pay.isPending} onClick={onClose}>
          Cancelar
        </Button>
      </div>
    </form>
  );
}
