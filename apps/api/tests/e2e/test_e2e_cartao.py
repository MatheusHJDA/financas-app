"""Cartão de crédito (spec 2026-12-01): assinatura no cartão + "Pagar fatura" sem gasto em dobro.

Cria o próprio cartão, a assinatura e a fatura pela API (nomes com o aparelho), marca a
assinatura como paga e paga a fatura pela tela, com valor maior que o lançado.
"""

import datetime as dt
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from e2e_support import assert_layout
from playwright.sync_api import BrowserContext, Page, expect

from finance_api.ai.context import today_sp

pytestmark = pytest.mark.e2e

ARTIFACTS = Path(__file__).resolve().parent / "artifacts"  # fora do git


def _ok(resp) -> dict:
    assert resp.ok, resp.text()
    return resp.json()


def _cleanup(api, card_id: int, payer_id: int, bill_ids: list[int]) -> None:
    """Tira do banco compartilhado do e2e tudo o que o teste criou (outros testes contam linhas)."""
    txs = api.get("/api/transactions", params={"account_id": card_id, "limit": 200}).json()["items"]
    for tx in sorted(
        txs, key=lambda t: t["kind"] != "transfer"
    ):  # a transferência leva a diferença
        api.delete(f"/api/transactions/{tx['id']}")
    for bill_id in bill_ids:
        api.delete(f"/api/recurring-bills/{bill_id}")
    for account_id in (card_id, payer_id):
        api.delete(f"/api/accounts/{account_id}")


def test_pagar_fatura_lanca_so_a_diferenca(
    page: Page,
    context: BrowserContext,
    login_as: Callable[[str], None],
    device: str,
) -> None:
    login_as("Matheus")
    today = today_sp()
    due = min(today.day + 3, 28)
    first = today.replace(day=1).isoformat()
    api = context.request
    card = _ok(
        api.post(
            "/api/accounts",
            data={
                "owner": "MATHEUS",
                "name": f"Cartão e2e {device}",
                "type": "credit_card",
                "initial_balance_cents": 0,
                "initial_balance_date": (today - dt.timedelta(days=1)).isoformat(),
                "closing_day": 3,
                "due_day": due,
            },
        )
    )
    # Conta pagadora própria: a do Matheus é compartilhada e outros testes conferem o saldo dela.
    payer = _ok(
        api.post(
            "/api/accounts",
            data={
                "owner": "MATHEUS",
                "name": f"Corrente e2e {device}",
                "type": "checking",
                "initial_balance_cents": 100000,
                "initial_balance_date": (today - dt.timedelta(days=1)).isoformat(),
            },
        )
    )
    sub = _ok(
        api.post(
            "/api/recurring-bills",
            data={
                "owner": "MATHEUS",
                "name": f"Streaming e2e {device}",
                "amount_cents": 12000,
                "due_day": due,
                "start_month": first,
                "account_id": card["id"],
                "payment_method": "Cartão",
            },
        )
    )
    fatura_name = f"Fatura e2e {device}"
    fatura = _ok(
        api.post(
            "/api/recurring-bills",
            data={
                "owner": "MATHEUS",
                "name": fatura_name,
                "amount_cents": 12000,
                "due_day": due,
                "start_month": first,
                "account_id": payer["id"],
                "pays_card_account_id": card["id"],
            },
        )
    )
    try:
        instances = _ok(api.get("/api/bill-instances", params={"status": "open", "limit": 200}))
        sub_inst = next(i for i in instances["items"] if i["recurring_bill_id"] == sub["id"])
        _ok(api.post(f"/api/bill-instances/{sub_inst['id']}/pay"))  # despesa de 120,00 no cartão

        page.goto("/contas-fixas")
        pagar = page.get_by_role("region", name="Contas a pagar")
        row = pagar.get_by_role("listitem").filter(has_text=fatura_name)
        row.get_by_role("button", name="Pagar fatura").tap()

        form = page.get_by_role("form", name="Pagar fatura")
        expect(form).to_be_visible()
        expect(form.get_by_label("Valor pago")).to_have_value("120,00")
        form.get_by_label("Valor pago").fill("150,00")
        expect(form).to_contain_text(re.compile(r"Diferença que vira gasto\s*R\$\s*30,00"))
        assert_layout(page)
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(ARTIFACTS / f"pagar-fatura-{device}.png"), animations="disabled")
        form.get_by_role("button", name="Confirmar pagamento").tap()
        expect(form).to_have_count(0)

        after = _ok(api.get(f"/api/accounts/{card['id']}"))
        assert after["current_balance_cents"] == 0
        txs = _ok(api.get("/api/transactions", params={"account_id": card["id"], "limit": 50}))
        kinds = sorted((t["kind"], t["amount_cents"]) for t in txs["items"])
        assert kinds == [("expense", 3000), ("expense", 12000), ("transfer", 15000)]

    finally:
        _cleanup(api, card["id"], payer["id"], [sub["id"], fatura["id"]])
