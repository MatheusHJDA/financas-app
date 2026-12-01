"""Carga dos cartões do casal (spec 2026-12-01-cartao-de-credito, "Dados do casal")."""

from datetime import date

import pytest
from sqlalchemy import func, select

from finance_api.db.models import Account, BillInstance, Category, RecurringBill
from finance_api.seed import cartoes

TODAY = date(2026, 12, 1)
NUBANK_SUBS = {
    "Amil (odontológico)": 5780,
    "Cartão de Todos": 3340,
    "Apple": 1990,
    "Amazon Prime": 1490,
    "Google": 2399,
    "Spotify": 1290,
    "Beat tênis": 10900,
    "Claude": 11840,
    "VPS": 3079,
    "Hostinger": 6499,
}
SICREDI_SUBS = {"Seguro Loovi": 28423, "Academia (Contorno do Corpo)": 12990}


@pytest.fixture
def world(db, users):
    corrente = Account(
        owner="AMBOS",
        created_by=users["matheus"].id,
        name="Nubank (Matheus)",
        type="checking",
        initial_balance_cents=0,
        initial_balance_date=date(2026, 1, 1),
    )
    casa = Category(name="Contas da casa", kind="expense")
    db.add_all([corrente, casa])
    db.flush()

    def bill(name: str, cents: int, owner: str = "AMBOS", **kw) -> RecurringBill:
        row = RecurringBill(
            owner=owner,
            name=name,
            amount_cents=cents,
            due_day=10,
            start_month=date(2026, 12, 1),
            account_id=corrente.id,
            payment_method="Cartão",
            **kw,
        )
        db.add(row)
        return row

    for name, cents in {**NUBANK_SUBS, **SICREDI_SUBS}.items():
        bill(name, cents)
    dup = bill("Cartão de todos", 3340, owner="MATHEUS")
    santander = bill("Cartão Santander", 97423, owner="MATHEUS", category_id=casa.id)
    db.flush()
    db.add(BillInstance(recurring_bill_id=dup.id, month=TODAY, due_date=TODAY, amount_cents=3340))
    db.flush()
    return {"corrente": corrente, "dup": dup, "santander": santander}


def _card(db, name: str) -> Account | None:
    return db.scalar(select(Account).where(Account.name == name, Account.type == "credit_card"))


def _bill(db, name: str, owner: str | None = None) -> RecurringBill | None:
    stmt = select(RecurringBill).where(RecurringBill.name == name)
    if owner:
        stmt = stmt.where(RecurringBill.owner == owner)
    return db.scalar(stmt)


def test_dry_run_nao_grava(db, world) -> None:
    lines = cartoes.run(db, apply=False, today=TODAY)
    assert lines[-1].startswith("DRY-RUN")
    assert _card(db, "Cartão Nubank") is None
    assert _bill(db, "Fatura Nubank") is None


def test_apply_cria_cartoes_e_religa(db, world) -> None:
    cartoes.run(db, apply=True, today=TODAY)
    nubank, sicredi, santander = (
        _card(db, n) for n in ("Cartão Nubank", "Cartão Sicredi", "Cartão Santander")
    )
    assert (nubank.owner, nubank.closing_day, nubank.due_day) == ("AMBOS", 3, 10)
    assert (sicredi.owner, sicredi.closing_day, sicredi.due_day) == ("MATHEUS", 4, 20)
    assert (santander.owner, santander.closing_day, santander.due_day) == ("MATHEUS", 27, 2)
    assert nubank.initial_balance_cents == 0 and nubank.initial_balance_date == TODAY

    for name in NUBANK_SUBS:
        b = _bill(db, name, "AMBOS")
        assert (b.account_id, b.payment_method) == (nubank.id, "Cartão"), name
    for name in SICREDI_SUBS:
        assert _bill(db, name).account_id == sicredi.id, name

    assert db.get(RecurringBill, world["dup"].id) is None

    fat_santander = db.get(RecurringBill, world["santander"].id)
    assert fat_santander.pays_card_account_id == santander.id
    assert fat_santander.category_id is None
    assert fat_santander.account_id == world["corrente"].id

    fat_nubank = _bill(db, "Fatura Nubank")
    assert fat_nubank.pays_card_account_id == nubank.id
    assert (fat_nubank.owner, fat_nubank.due_day) == ("AMBOS", 10)
    assert fat_nubank.amount_cents == sum(NUBANK_SUBS.values())
    assert fat_nubank.account_id == world["corrente"].id
    assert fat_nubank.start_month == TODAY
    fat_sicredi = _bill(db, "Fatura Sicredi")
    assert (fat_sicredi.owner, fat_sicredi.due_day) == ("MATHEUS", 20)
    assert fat_sicredi.amount_cents == sum(SICREDI_SUBS.values())
    assert db.scalar(
        select(func.count())
        .select_from(BillInstance)
        .where(BillInstance.recurring_bill_id == fat_nubank.id, BillInstance.month == TODAY)
    )


def test_apply_duas_vezes_nao_duplica(db, world) -> None:
    cartoes.run(db, apply=True, today=TODAY)
    cartoes.run(db, apply=True, today=TODAY)
    assert (
        db.scalar(select(func.count()).select_from(Account).where(Account.type == "credit_card"))
        == 3
    )
    assert (
        db.scalar(
            select(func.count())
            .select_from(RecurringBill)
            .where(RecurringBill.name == "Fatura Nubank")
        )
        == 1
    )


def test_duplicada_com_pagamento_e_encerrada(db, world) -> None:
    inst = db.scalar(select(BillInstance).where(BillInstance.recurring_bill_id == world["dup"].id))
    inst.status = "paid"
    db.flush()
    cartoes.run(db, apply=True, today=TODAY)
    dup = db.get(RecurringBill, world["dup"].id)
    assert dup is not None and dup.end_month == TODAY


def test_conta_fixa_ausente_e_avisada_sem_quebrar(db, world) -> None:
    db.delete(_bill(db, "Spotify"))
    db.flush()
    lines = cartoes.run(db, apply=True, today=TODAY)
    assert any("Spotify" in line and "não encontrada" in line for line in lines)
    assert _bill(db, "Apple").account_id == _card(db, "Cartão Nubank").id


def test_inicio_dos_cartoes_e_01_12_mesmo_rodando_depois(db, world) -> None:
    cartoes.run(db, apply=True, today=date(2026, 12, 5))
    assert _card(db, "Cartão Nubank").initial_balance_date == date(2026, 12, 1)
