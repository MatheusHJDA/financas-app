"""Transferência para cartão = pagamento de fatura: marca a fatura aberta e lança a diferença.

Spec 2026-12-01-cartao-de-credito ("Pagar pelo chat ou por Lançar à mão").
"""

import datetime as dt

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from finance_api.db.models import AuditLog, BillInstance, RecurringBill, Transaction

DIFF = "Outras compras no cartão"
D = dt.date(2026, 12, 5)


@pytest.fixture
def world(make_account, make_category):
    return {
        "corrente": make_account("Nubank (Matheus)", owner="AMBOS"),
        "cartao": make_account("Cartão Nubank", type="credit_card", owner="AMBOS", due_day=10),
        "outros": make_category("Outros"),
        "assinaturas": make_category("Assinaturas", card_ok=True),
    }


def _transfer(client, world, cents: int, date: dt.date = D, **kw):
    body = {
        "kind": "transfer",
        "amount_cents": cents,
        "date": date.isoformat(),
        "description": "Fatura",
        "account_id": world["corrente"].id,
        "to_account_id": world["cartao"].id,
        "owner": "AMBOS",
    }
    body.update(kw)
    resp = client.post("/api/transactions", json=body)
    assert resp.status_code == 201, resp.text
    return resp


def _diffs(db: Session) -> list[Transaction]:
    return list(db.scalars(select(Transaction).where(Transaction.description == DIFF)))


def _fatura(db: Session, world, *dues: dt.date) -> list[BillInstance]:
    bill = RecurringBill(
        owner="AMBOS",
        name="Fatura Nubank",
        amount_cents=50000,
        due_day=10,
        start_month=dt.date(2026, 1, 1),
        account_id=world["corrente"].id,
        pays_card_account_id=world["cartao"].id,
    )
    db.add(bill)
    db.flush()
    rows = [
        BillInstance(
            recurring_bill_id=bill.id,
            month=due.replace(day=1),
            due_date=due,
            amount_cents=50000,
        )
        for due in dues
    ]
    db.add_all(rows)
    db.flush()
    return rows


@pytest.fixture
def client(client_as, users):
    return client_as(users["matheus"])


def test_pagamento_sem_lancamentos_vira_diferenca(client, db, world) -> None:
    resp = _transfer(client, world, 50000)
    (diff,) = _diffs(db)
    assert diff.kind == "expense"
    assert diff.amount_cents == 50000
    assert diff.account_id == world["cartao"].id
    assert diff.category_id == world["outros"].id
    assert diff.origin_transaction_id == resp.json()["id"]
    assert diff.date == D
    cards = client.get(f"/api/accounts/{world['cartao'].id}").json()
    assert cards["current_balance_cents"] == 0


def test_pagamento_igual_ao_lancado_nao_cria_diferenca(client, db, world, make_tx) -> None:
    make_tx(world["cartao"], amount=12000, category=world["assinaturas"], owner="AMBOS")
    _transfer(client, world, 12000)
    assert _diffs(db) == []


def test_pagamento_maior_cria_so_o_excedente(client, db, world, make_tx) -> None:
    make_tx(world["cartao"], amount=12000, category=world["assinaturas"], owner="AMBOS")
    _transfer(client, world, 15000)
    (diff,) = _diffs(db)
    assert diff.amount_cents == 3000


def test_pagamento_menor_fica_para_a_proxima(client, db, world, make_tx) -> None:
    make_tx(world["cartao"], amount=12000, category=world["assinaturas"], owner="AMBOS")
    _transfer(client, world, 10000)
    assert _diffs(db) == []
    card = client.get(f"/api/accounts/{world['cartao'].id}").json()
    assert card["current_balance_cents"] == -2000


def test_diferenca_limitada_ao_valor_transferido(client, db, world, make_tx) -> None:
    make_tx(
        world["corrente"], kind="transfer", amount=5000, to_account=world["cartao"], owner="AMBOS"
    )
    _transfer(client, world, 10000)
    (diff,) = _diffs(db)
    assert diff.amount_cents == 10000


def test_transferencia_marca_fatura_mais_antiga(client, db, world) -> None:
    old, new = _fatura(db, world, dt.date(2026, 11, 10), dt.date(2026, 12, 10))
    resp = _transfer(client, world, 50000)
    db.refresh(old)
    db.refresh(new)
    assert old.status == "paid"
    assert old.paid_transaction_id == resp.json()["id"]
    assert new.status == "open"
    assert resp.headers["X-Card-Bill-Paid"] == str(old.id)


def test_fatura_fora_da_janela_nao_e_marcada(client, db, world) -> None:
    (inst,) = _fatura(db, world, D + dt.timedelta(days=30))
    resp = _transfer(client, world, 50000)
    db.refresh(inst)
    assert inst.status == "open"
    assert "X-Card-Bill-Paid" not in resp.headers


def test_transferencia_para_cartao_sem_fatura(client, db, world) -> None:
    resp = _transfer(client, world, 20000)
    assert resp.headers["X-Card-Difference-Cents"] == "20000"
    assert len(_diffs(db)) == 1


def test_cabecalho_sem_diferenca_nao_aparece(client, db, world, make_tx) -> None:
    make_tx(world["cartao"], amount=12000, category=world["assinaturas"], owner="AMBOS")
    resp = _transfer(client, world, 12000)
    assert "X-Card-Difference-Cents" not in resp.headers


def test_apagar_transferencia_apaga_diferenca_e_reabre_fatura(client, db, world) -> None:
    (inst,) = _fatura(db, world, dt.date(2026, 12, 10))
    tx_id = _transfer(client, world, 50000).json()["id"]
    (diff,) = _diffs(db)
    diff_id = diff.id
    assert client.delete(f"/api/transactions/{tx_id}").status_code == 204
    db.expire_all()
    assert db.get(Transaction, diff_id) is None
    assert db.get(BillInstance, inst.id).status == "open"
    deleted = db.scalars(
        select(AuditLog).where(
            AuditLog.entity == "transactions",
            AuditLog.entity_id == str(diff_id),
            AuditLog.action == "delete",
        )
    ).all()
    assert len(deleted) == 1


def test_editar_transferencia_da_fatura(client, db, world, make_account) -> None:
    (inst,) = _fatura(db, world, dt.date(2026, 12, 10))
    tx_id = _transfer(client, world, 50000).json()["id"]
    resp = client.patch(f"/api/transactions/{tx_id}", json={"amount_cents": 52000})
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(BillInstance, inst.id).status == "paid"
    assert [d.amount_cents for d in _diffs(db)] == [50000]

    poupanca = make_account("Poupança", type="savings", owner="AMBOS")
    resp = client.patch(f"/api/transactions/{tx_id}", json={"to_account_id": poupanca.id})
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(BillInstance, inst.id).status == "open"


def test_transferencia_entre_contas_comuns_nao_muda(client, db, world, make_account) -> None:
    poupanca = make_account("Poupança", type="savings", owner="AMBOS")
    resp = _transfer(client, world, 30000, to_account_id=poupanca.id)
    assert _diffs(db) == []
    assert "X-Card-Difference-Cents" not in resp.headers


def test_sem_categoria_outros_a_diferenca_fica_sem_categoria(client, db, world) -> None:
    db.delete(world["outros"])
    db.flush()
    _transfer(client, world, 1000)
    (diff,) = _diffs(db)
    assert diff.category_id is None


# --- Correções da revisão final -------------------------------------------------------------


def test_trocar_destino_apaga_a_diferenca(client, db, world, make_account) -> None:
    (inst,) = _fatura(db, world, dt.date(2026, 12, 10))
    tx_id = _transfer(client, world, 50000).json()["id"]
    poupanca = make_account("Poupança", type="savings", owner="AMBOS")
    assert (
        client.patch(f"/api/transactions/{tx_id}", json={"to_account_id": poupanca.id}).status_code
        == 200
    )
    db.expire_all()
    assert _diffs(db) == []
    assert db.get(BillInstance, inst.id).status == "open"


def test_trocar_para_despesa_solta_a_fatura_e_apaga_a_diferenca(client, db, world) -> None:
    (inst,) = _fatura(db, world, dt.date(2026, 12, 10))
    tx_id = _transfer(client, world, 50000).json()["id"]
    resp = client.patch(
        f"/api/transactions/{tx_id}",
        json={"kind": "expense", "to_account_id": None, "category_id": world["outros"].id},
    )
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert _diffs(db) == []
    assert db.get(BillInstance, inst.id).status == "open"


def test_fatura_paga_guarda_o_valor_pago(client, db, world) -> None:
    (inst,) = _fatura(db, world, dt.date(2026, 12, 10))
    _transfer(client, world, 47000)
    db.expire_all()
    assert db.get(BillInstance, inst.id).amount_cents == 47000


def test_pagamento_antes_do_inicio_do_cartao_e_recusado(client, db, world) -> None:
    world["cartao"].initial_balance_date = dt.date(2026, 12, 1)
    db.flush()
    body = {
        "kind": "transfer",
        "amount_cents": 1000,
        "date": "2026-11-30",
        "description": "Fatura",
        "account_id": world["corrente"].id,
        "to_account_id": world["cartao"].id,
        "owner": "AMBOS",
    }
    resp = client.post("/api/transactions", json=body)
    assert resp.status_code == 422
    assert resp.json()["detail"] == (
        "A data do pagamento é anterior ao início do Cartão Nubank (01/12/2026)."
    )


def test_fatura_indicada_que_ja_nao_esta_aberta_da_409(db, users, world) -> None:
    from fastapi import HTTPException

    from finance_api.cards.service import settle_card_payment

    (inst,) = _fatura(db, world, dt.date(2026, 12, 10))
    inst.status = "paid"
    db.flush()
    transfer = Transaction(
        kind="transfer",
        amount_cents=1000,
        date=D,
        description="Fatura",
        account_id=world["corrente"].id,
        to_account_id=world["cartao"].id,
        owner="AMBOS",
        created_by=users["matheus"].id,
        source="manual",
    )
    db.add(transfer)
    db.flush()
    with pytest.raises(HTTPException) as exc:
        settle_card_payment(
            db, users["matheus"], transfer, bill_instance_id=inst.id, difference_category_id=None
        )
    assert exc.value.status_code == 409
