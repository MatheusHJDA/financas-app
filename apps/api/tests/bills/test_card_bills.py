"""Conta fixa do tipo fatura de cartão (spec 2026-12-01-cartao-de-credito)."""

from datetime import date

import pytest
from sqlalchemy.orm import Session

from finance_api.core.permissions import CurrentUser
from finance_api.db.models import Account, Category

pytestmark = pytest.mark.usefixtures("users")


def _account(
    db: Session, users: dict[str, CurrentUser], name: str, type_: str, owner="AMBOS"
) -> Account:
    row = Account(
        owner=owner,
        created_by=users["matheus"].id,
        name=name,
        type=type_,
        initial_balance_cents=0,
        initial_balance_date=date(2026, 1, 1),
        due_day=10 if type_ == "credit_card" else None,
        closing_day=3 if type_ == "credit_card" else None,
    )
    db.add(row)
    db.flush()
    return row


@pytest.fixture
def card(db, users) -> Account:
    return _account(db, users, "Cartão Nubank", "credit_card")


def _fatura(**kw) -> dict:
    body = {
        "owner": "AMBOS",
        "name": "Fatura Nubank",
        "amount_cents": 50000,
        "due_day": 10,
        "start_month": "2026-12-01",
    }
    body.update(kw)
    return body


def test_cria_fatura_de_cartao(client_as, users, account, card) -> None:
    client = client_as(users["matheus"])
    resp = client.post(
        "/api/recurring-bills", json=_fatura(account_id=account.id, pays_card_account_id=card.id)
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["pays_card_account_id"] == card.id
    items = client.get("/api/bill-instances", params={"status": "open", "limit": 200}).json()[
        "items"
    ]
    mine = [i for i in items if i["recurring_bill_id"] == resp.json()["id"]]
    assert mine and all(i["pays_card_account_id"] == card.id for i in mine)


def test_fatura_recusa_destino_que_nao_e_cartao(client_as, users, account, db) -> None:
    other = _account(db, users, "Poupança", "savings")
    resp = client_as(users["matheus"]).post(
        "/api/recurring-bills", json=_fatura(account_id=account.id, pays_card_account_id=other.id)
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "A fatura precisa apontar para um cartão de crédito."


@pytest.mark.parametrize("type_", ["credit_card", "loan"])
def test_fatura_recusa_origem_cartao_ou_emprestimo(client_as, users, card, db, type_) -> None:
    origin = _account(db, users, f"Origem {type_}", type_)
    resp = client_as(users["matheus"]).post(
        "/api/recurring-bills", json=_fatura(account_id=origin.id, pays_card_account_id=card.id)
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "A fatura é paga por uma conta corrente, poupança ou dinheiro."


def test_fatura_nao_tem_categoria(client_as, users, account, card, category: Category) -> None:
    resp = client_as(users["matheus"]).post(
        "/api/recurring-bills",
        json=_fatura(account_id=account.id, pays_card_account_id=card.id, category_id=category.id),
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "A fatura não tem categoria (o pagamento é uma transferência)."


def test_patch_valida_com_os_valores_combinados(client_as, users, account, card, category) -> None:
    client = client_as(users["matheus"])
    bill = client.post(
        "/api/recurring-bills", json=_fatura(account_id=account.id, pays_card_account_id=card.id)
    ).json()
    resp = client.patch(f"/api/recurring-bills/{bill['id']}", json={"category_id": category.id})
    assert resp.status_code == 422
    resp = client.patch(f"/api/recurring-bills/{bill['id']}", json={"account_id": card.id})
    assert resp.status_code == 422
