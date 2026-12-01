"""Pagamento de fatura de cartão: transferência conta → cartão (spec 2026-12-01-cartao-de-credito).

Toda transferência nova para um cartão passa por `settle_card_payment`, venha da conta fixa da
fatura, do chat ou do Lançar à mão:

1. marca como paga a fatura aberta daquele cartão (a de vencimento mais antigo, até
   `WINDOW_DAYS` depois da data do pagamento), se houver;
2. o que a fatura cobrou e não estava lançado no cartão (saldo do cartão positivo depois da
   transferência) vira a despesa "Outras compras no cartão", ligada à transferência por
   `origin_transaction_id` — apagar a transferência apaga a diferença junto.
"""

import datetime as dt
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from finance_api.accounts.service import compute_balances
from finance_api.core.audit import record_audit
from finance_api.core.permissions import CurrentUser
from finance_api.db.models import Account, BillInstance, Category, RecurringBill, Transaction

DIFFERENCE_DESCRIPTION = "Outras compras no cartão"
DIFFERENCE_CATEGORY = "Outros"
WINDOW_DAYS = 20


@dataclass
class CardSettlement:
    paid_instance_id: int | None = None
    difference: Transaction | None = None


def is_card(db: Session, account_id: int | None) -> bool:
    if account_id is None:
        return False
    account = db.get(Account, account_id)
    return account is not None and account.type == "credit_card"


def pays_card(db: Session, bill_instance_id: int | None, card_id: int | None) -> bool:
    """A instância é de uma conta fixa que paga a fatura deste cartão?"""
    if bill_instance_id is None or card_id is None:
        return False
    found = db.scalar(
        select(RecurringBill.pays_card_account_id)
        .join(BillInstance, BillInstance.recurring_bill_id == RecurringBill.id)
        .where(BillInstance.id == bill_instance_id)
    )
    return found == card_id


def _open_invoice(
    db: Session, card_id: int, on: dt.date, bill_instance_id: int | None
) -> BillInstance | None:
    if bill_instance_id is not None:
        # populate_existing: quem chamou já carregou a instância; a trava precisa reler a linha,
        # senão dois "Pagar fatura" ao mesmo tempo passam os dois (e o dinheiro sai duas vezes).
        inst = db.get(BillInstance, bill_instance_id, with_for_update=True, populate_existing=True)
        if inst is None or inst.status != "open":
            raise HTTPException(409, "Esta fatura já foi paga.")
        return inst
    return db.scalar(
        select(BillInstance)
        .join(RecurringBill, RecurringBill.id == BillInstance.recurring_bill_id)
        .where(
            RecurringBill.pays_card_account_id == card_id,
            BillInstance.status == "open",
            BillInstance.due_date <= on + dt.timedelta(days=WINDOW_DAYS),
        )
        .order_by(BillInstance.due_date, BillInstance.id)
        .limit(1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def settle_card_payment(
    db: Session,
    user: CurrentUser,
    transfer: Transaction,
    *,
    bill_instance_id: int | None,
    difference_category_id: int | None,
) -> CardSettlement:
    # import tardio: transactions.service chama esta função
    from finance_api.transactions.service import TxData, create_transaction

    assert transfer.to_account_id is not None
    card = db.get(Account, transfer.to_account_id)
    assert card is not None
    result = CardSettlement()

    inst = _open_invoice(db, card.id, transfer.date, bill_instance_id)
    if inst is not None and inst.status == "open":
        before = {
            "status": inst.status,
            "paid_transaction_id": inst.paid_transaction_id,
            "amount_cents": inst.amount_cents,
        }
        inst.status = "paid"
        inst.paid_transaction_id = transfer.id
        inst.amount_cents = transfer.amount_cents  # o valor pago, não a estimativa
        transfer.bill_instance_id = inst.id
        db.flush()
        record_audit(
            db,
            user_id=user.id,
            entity="bill_instances",
            entity_id=inst.id,
            action="update",
            before=before,
            after={
                "status": "paid",
                "paid_transaction_id": transfer.id,
                "amount_cents": transfer.amount_cents,
            },
        )
        result.paid_instance_id = inst.id

    balance = compute_balances(db, [card.id])[card.id]
    excess = min(transfer.amount_cents, max(0, balance))
    if excess > 0:
        category_id = difference_category_id
        if category_id is None:
            category_id = db.scalar(
                select(Category.id).where(
                    Category.name == DIFFERENCE_CATEGORY, Category.kind == "expense"
                )
            )
        result.difference = create_transaction(
            db,
            user,
            TxData(
                kind="expense",
                amount_cents=excess,
                date=transfer.date,
                description=DIFFERENCE_DESCRIPTION,
                account_id=card.id,
                to_account_id=None,
                category_id=category_id,
                owner=card.owner,
            ),
            source=transfer.source,
            origin_transaction_id=transfer.id,
        ).transaction
    return result


def delete_differences(db: Session, user: CurrentUser, transfer: Transaction) -> None:
    """Apaga (com auditoria) as despesas de diferença criadas por esta transferência."""
    from finance_api.transactions.service import snapshot

    for diff in db.scalars(
        select(Transaction).where(Transaction.origin_transaction_id == transfer.id)
    ):
        before = snapshot(diff)
        db.delete(diff)
        record_audit(
            db,
            user_id=user.id,
            entity="transactions",
            entity_id=diff.id,
            action="delete",
            before=before,
        )
    db.flush()
