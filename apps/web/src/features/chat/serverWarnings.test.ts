import { expect, it } from "vitest";
import { serverWarnings } from "./useDraftController";

const withHeaders = (headers: Record<string, string>) => new Response(null, { headers });

it("diferença lançada no cartão vira aviso em reais", () => {
  expect(serverWarnings(withHeaders({ "X-Card-Difference-Cents": "3000" }))).toBe(
    "Diferença de R$ 30,00 lançada como Outras compras no cartão.",
  );
});

it("fatura marcada como paga vira aviso", () => {
  expect(serverWarnings(withHeaders({ "X-Card-Bill-Paid": "70" }))).toBe("Fatura do cartão marcada como paga.");
});

it("sem cabeçalhos, sem aviso", () => {
  expect(serverWarnings(withHeaders({}))).toBeNull();
});
