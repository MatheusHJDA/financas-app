import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { bodyOf, MATHEUS, renderApp, writes } from "../../test/appTesting";
import { AFTER_PAID } from "./api";
import FixedBillsPage from "./FixedBillsPage";
import { FIXED_BILLS, makeBillsServer } from "./testing";

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-11-14T15:00:00Z"));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

// Fatura do Cartão Nubank (id 4, saldo −420,00 = lançado no cartão), paga pela Itaú Matheus (id 2).
const FATURA_BILL = { ...FIXED_BILLS[0], id: 60, name: "Fatura Nubank", account_id: 2, category_id: null, pays_card_account_id: 4 };
const FATURA = {
  id: 70,
  recurring_bill_id: 60,
  name: "Fatura Nubank",
  owner: "AMBOS" as const,
  month: "2026-11-01",
  due_date: "2026-11-20",
  amount_cents: 30_000,
  status: "open" as const,
  pays_card_account_id: 4,
};
const OUTROS = { id: 16, name: "Outros", kind: "expense" as const, is_recurring_card_allowed: false };

async function openPayInvoice(cardBalance = -42_000) {
  const server = makeBillsServer(MATHEUS, {
    bills: [...FIXED_BILLS, FATURA_BILL],
    extra: { "GET /categories": () => new Response(JSON.stringify({ items: [OUTROS, { id: 10, name: "Mercado", kind: "expense", is_recurring_card_allowed: false }], total: 2 }), { headers: { "Content-Type": "application/json" } }) },
  });
  server.state.upcoming = [...server.state.upcoming, FATURA];
  server.state.accounts = server.state.accounts.map((a) => (a.id === 4 ? { ...a, current_balance_cents: cardBalance } : a));
  const view = renderApp(<FixedBillsPage />);
  const region = within(await screen.findByRole("region", { name: "Contas a pagar" }));
  const row = (await region.findByText("Fatura Nubank")).closest("li") as HTMLElement;
  fireEvent.click(within(row).getByRole("button", { name: "Pagar fatura" }));
  const form = await screen.findByRole("form", { name: "Pagar fatura" });
  return { ...server, ...view, form };
}
const valueOf = (form: HTMLElement, term: string) => within(form).getByText(term).nextElementSibling!.textContent;

it("abre com o valor lançado no cartão e a conta da conta fixa", async () => {
  const { form } = await openPayInvoice();
  await waitFor(() => expect((within(form).getByLabelText("Paga pela conta") as HTMLSelectElement).value).toBe("2"));
  expect((within(form).getByLabelText("Valor pago") as HTMLInputElement).value).toBe("420,00");
});

it("sem nada lançado no cartão, o valor sugerido é a estimativa", async () => {
  const { form } = await openPayInvoice(0);
  await waitFor(() => expect((within(form).getByLabelText("Valor pago") as HTMLInputElement).value).toBe("300,00"));
});

it("mostra lançado, pago e diferença; categoria só com diferença, em Outros", async () => {
  const { form } = await openPayInvoice();
  await waitFor(() => expect(valueOf(form, "Lançado no cartão")).toContain("R$ 420,00"));
  expect(valueOf(form, "Diferença que vira gasto")).toContain("R$ 0,00");
  expect(within(form).queryByLabelText("Categoria da diferença")).toBeNull();
  fireEvent.change(within(form).getByLabelText("Valor pago"), { target: { value: "450,00" } });
  expect(valueOf(form, "Fatura paga")).toContain("R$ 450,00");
  expect(valueOf(form, "Diferença que vira gasto")).toContain("R$ 30,00");
  await waitFor(() => expect((within(form).getByLabelText("Categoria da diferença") as HTMLSelectElement).value).toBe("16"));
});

it("confirmar envia amount_cents, account_id, date e category_id (com diferença) e atualiza as telas", async () => {
  const { form, calls, client } = await openPayInvoice();
  const spy = vi.spyOn(client, "invalidateQueries");
  await waitFor(() => expect((within(form).getByLabelText("Paga pela conta") as HTMLSelectElement).value).toBe("2"));
  fireEvent.change(within(form).getByLabelText("Valor pago"), { target: { value: "450,00" } });
  fireEvent.change(within(form).getByLabelText("Data"), { target: { value: "2026-11-20" } });
  await waitFor(() => expect((within(form).getByLabelText("Categoria da diferença") as HTMLSelectElement).value).toBe("16"));
  fireEvent.click(within(form).getByRole("button", { name: "Confirmar pagamento" }));
  await waitFor(() => expect(writes(calls)).toEqual(["POST /bill-instances/70/pay"]));
  expect(await bodyOf(calls, "POST /bill-instances/70/pay")).toEqual({
    amount_cents: 45_000,
    account_id: 2,
    date: "2026-11-20",
    category_id: 16,
  });
  await waitFor(() => {
    for (const key of AFTER_PAID) expect(spy).toHaveBeenCalledWith({ queryKey: [key] });
  });
  await waitFor(() => expect(screen.queryByRole("form", { name: "Pagar fatura" })).toBeNull());
});

it("sem diferença não manda category_id", async () => {
  const { form, calls } = await openPayInvoice();
  await waitFor(() => expect((within(form).getByLabelText("Paga pela conta") as HTMLSelectElement).value).toBe("2"));
  fireEvent.click(within(form).getByRole("button", { name: "Confirmar pagamento" }));
  await waitFor(() => expect(writes(calls)).toEqual(["POST /bill-instances/70/pay"]));
  expect(await bodyOf(calls, "POST /bill-instances/70/pay")).not.toHaveProperty("category_id");
});
