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


# --- Pagar a fatura pela conta fixa (Task 3) -------------------------------------------------


def _pay_setup(db, users, account, card, owner_card="AMBOS"):
    """Assinatura de 120,00 já lançada no cartão + fatura aberta de dezembro."""
    from finance_api.db.models import BillInstance, RecurringBill, Transaction

    card.owner = owner_card
    db.add(
        Transaction(
            kind="expense",
            amount_cents=12000,
            date=date(2026, 12, 4),
            description="Spotify",
            account_id=card.id,
            owner=owner_card,
            created_by=users["matheus"].id,
            source="manual",
        )
    )
    bill = RecurringBill(
        owner="AMBOS",
        name="Fatura Nubank",
        amount_cents=12000,
        due_day=10,
        start_month=date(2026, 12, 1),
        account_id=account.id,
        pays_card_account_id=card.id,
    )
    db.add(bill)
    db.flush()
    inst = BillInstance(
        recurring_bill_id=bill.id,
        month=date(2026, 12, 1),
        due_date=date(2026, 12, 10),
        amount_cents=12000,
    )
    db.add(inst)
    db.flush()
    return inst


def test_pagar_fatura_cria_transferencia_e_diferenca(client_as, users, db, account, card) -> None:
    from sqlalchemy import select

    from finance_api.db.models import BillInstance, Category, Transaction

    assinaturas = Category(name="Assinaturas", kind="expense", is_recurring_card_allowed=True)
    db.add(assinaturas)
    inst = _pay_setup(db, users, account, card)
    resp = client_as(users["matheus"]).post(
        f"/api/bill-instances/{inst.id}/pay",
        json={
            "amount_cents": 15000,
            "account_id": account.id,
            "date": "2026-12-10",
            "category_id": assinaturas.id,
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "paid"
    db.expire_all()
    paid = db.get(BillInstance, inst.id)
    transfer = db.get(Transaction, paid.paid_transaction_id)
    assert transfer.kind == "transfer"
    assert transfer.amount_cents == 15000
    assert transfer.description == "Fatura Cartão Nubank"
    assert (transfer.account_id, transfer.to_account_id) == (account.id, card.id)
    assert transfer.date == date(2026, 12, 10)
    diff = db.scalar(select(Transaction).where(Transaction.origin_transaction_id == transfer.id))
    assert diff.amount_cents == 3000
    assert diff.category_id == assinaturas.id


def test_pagar_fatura_sem_valor_422(client_as, users, db, account, card) -> None:
    inst = _pay_setup(db, users, account, card)
    resp = client_as(users["matheus"]).post(f"/api/bill-instances/{inst.id}/pay", json={})
    assert resp.status_code == 422
    assert resp.json()["detail"] == "Para a fatura, informe o valor pago e a conta."


def test_pagar_fatura_com_transaction_id_422(client_as, users, db, account, card) -> None:
    inst = _pay_setup(db, users, account, card)
    resp = client_as(users["matheus"]).post(
        f"/api/bill-instances/{inst.id}/pay", json={"transaction_id": 1}
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "Para a fatura, informe o valor pago e a conta."


def test_ruth_nao_paga_fatura_de_cartao_do_matheus(client_as, users, db, account, card) -> None:
    from sqlalchemy import func, select

    from finance_api.db.models import Transaction

    inst = _pay_setup(db, users, account, card, owner_card="MATHEUS")
    before = db.scalar(select(func.count()).select_from(Transaction))
    resp = client_as(users["ruth"]).post(
        f"/api/bill-instances/{inst.id}/pay",
        json={"amount_cents": 50000, "account_id": account.id},
    )
    assert resp.status_code == 403
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(Transaction)) == before


def test_relatorio_do_mes_ignora_fatura(client_as, users, db, account, card) -> None:
    from finance_api.db.models import BillInstance, RecurringBill

    inst = _pay_setup(db, users, account, card)
    sub = RecurringBill(
        owner="AMBOS",
        name="Spotify",
        amount_cents=12000,
        due_day=4,
        start_month=date(2026, 12, 1),
        account_id=card.id,
    )
    db.add(sub)
    db.flush()
    db.add(
        BillInstance(
            recurring_bill_id=sub.id,
            month=date(2026, 12, 1),
            due_date=date(2026, 12, 4),
            amount_cents=12000,
        )
    )
    db.flush()
    client = client_as(users["matheus"])
    sub_inst = next(
        i
        for i in client.get("/api/bill-instances", params={"limit": 200}).json()["items"]
        if i["recurring_bill_id"] == sub.id
    )
    assert client.post(f"/api/bill-instances/{sub_inst['id']}/pay").status_code == 200
    assert (
        client.post(
            f"/api/bill-instances/{inst.id}/pay",
            json={"amount_cents": 15000, "account_id": account.id, "date": "2026-12-10"},
        ).status_code
        == 200
    )
    bills = client.get("/api/reports/month?month=2026-12").json()["bills"]
    assert bills["paid_cents"] == 12000
    assert bills["total_count"] == 1


def test_overview_traz_o_cartao_da_fatura_nas_contas_a_pagar(
    client_as, users, db, account, card
) -> None:
    """Contas a pagar (/overview) precisa do cartão para a tela mostrar "Pagar fatura"."""
    from finance_api.bills.service import today_sp
    from finance_api.db.models import BillInstance, RecurringBill

    today = today_sp()
    bill = RecurringBill(
        owner="AMBOS",
        name="Fatura Nubank",
        amount_cents=12000,
        due_day=today.day,
        start_month=today.replace(day=1),
        account_id=account.id,
        pays_card_account_id=card.id,
    )
    db.add(bill)
    db.flush()
    db.add(
        BillInstance(
            recurring_bill_id=bill.id,
            month=today.replace(day=1),
            due_date=today,
            amount_cents=12000,
        )
    )
    db.flush()
    overview = client_as(users["matheus"]).get("/api/overview").json()
    bills = overview["upcoming_bills"] + overview["overdue_bills"]
    (mine,) = [b for b in bills if b["recurring_bill_id"] == bill.id]
    assert mine["pays_card_account_id"] == card.id
