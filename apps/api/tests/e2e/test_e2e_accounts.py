"""Excluir conta (correções de 01/12/2026): só conta vazia sai; conta em uso oferece inativar.

Cada teste cria a própria conta pela API (nome com o aparelho): não depende da carga nem de outro
teste.
"""

import datetime as dt
from collections.abc import Callable
from pathlib import Path

import pytest
from e2e_support import assert_layout
from playwright.sync_api import BrowserContext, Page, expect

pytestmark = pytest.mark.e2e

ARTIFACTS = Path(__file__).resolve().parent / "artifacts"  # fora do git


def create_account(context: BrowserContext, name: str) -> int:
    resp = context.request.post(
        "/api/accounts",
        data={
            "owner": "MATHEUS",
            "name": name,
            "type": "checking",
            "initial_balance_cents": 0,
            "initial_balance_date": dt.date.today().isoformat(),
        },
    )
    assert resp.ok, resp.text()
    return int(resp.json()["id"])


def open_delete(page: Page, name: str) -> None:
    page.goto("/contas")
    expect(page.get_by_role("heading", name="Contas", exact=True, level=1)).to_be_visible()
    page.get_by_role("button", name=f"Editar conta {name}").tap()
    page.get_by_role("button", name=f"Excluir conta {name}").tap()
    expect(page.get_by_text(f"Excluir a conta {name}?")).to_be_visible()
    expect(page.get_by_text("não dá para desfazer")).to_be_visible()
    assert_layout(page)


def test_excluir_conta_vazia_com_confirmacao(
    page: Page, context: BrowserContext, login_as: Callable[[str], None], device: str
) -> None:
    login_as("Matheus")
    name = f"Vazia e2e {device}"
    account_id = create_account(context, name)

    open_delete(page, name)
    page.get_by_role("button", name="Sim, excluir").tap()

    expect(page.get_by_role("dialog")).to_have_count(0)
    expect(page.get_by_text(name, exact=True)).to_have_count(0)
    assert context.request.get(f"/api/accounts/{account_id}").status == 404


def test_conta_em_uso_nao_sai_e_oferece_inativar(
    page: Page, context: BrowserContext, login_as: Callable[[str], None], device: str
) -> None:
    login_as("Matheus")
    name = f"Em uso e2e {device}"
    account_id = create_account(context, name)
    category_id = context.request.get("/api/categories").json()["items"][0]["id"]
    resp = context.request.post(
        "/api/transactions",
        data={
            "kind": "expense",
            "amount_cents": 1000,
            "date": dt.date.today().isoformat(),
            "description": "Lançamento e2e",
            "account_id": account_id,
            "category_id": category_id,
            "owner": "MATHEUS",
        },
    )
    assert resp.ok, resp.text()

    open_delete(page, name)
    page.get_by_role("button", name="Sim, excluir").tap()
    expect(page.get_by_role("alert")).to_contain_text("está em uso")
    expect(page.get_by_role("button", name="Sim, excluir")).to_have_count(0)
    assert_layout(page)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"conta-em-uso-{device}.png"), animations="disabled")

    page.get_by_role("button", name=f"Inativar {name}").tap()
    expect(page.get_by_role("dialog")).to_have_count(0)
    account = context.request.get(f"/api/accounts/{account_id}").json()
    assert account["active"] is False
