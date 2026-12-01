"""Carga dos cartões do casal (spec 2026-12-01-cartao-de-credito, "Dados do casal").

`python -m finance_api.seed.cartoes`          -> dry-run: só imprime o que faria.
`python -m finance_api.seed.cartoes --apply`  -> grava (faça backup antes). Idempotente.

Cadastra Cartão Nubank/Sicredi/Santander, liga cada assinatura ao cartão em que é cobrada,
exclui a conta fixa duplicada "Cartão de todos" (dono Matheus), transforma a conta fixa
"Cartão Santander" em fatura e cria "Fatura Nubank" e "Fatura Sicredi". Tudo por nome.
"""

import sys
from dataclasses import dataclass
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from finance_api.bills.schemas import RecurringBillOut
from finance_api.bills.service import ensure_upcoming_bill_instances, first_of_month, today_sp
from finance_api.core.audit import record_audit
from finance_api.db.models import Account, BillInstance, RecurringBill, User
from finance_api.db.session import get_sessionmaker

PAYER_ACCOUNT = "Nubank (Matheus)"
CARDS_START = date(2026, 12, 1)  # saldo inicial 0 nesta data (spec), mesmo rodando depois


@dataclass(frozen=True)
class Card:
    name: str
    owner: str
    closing_day: int
    due_day: int
    subscriptions: tuple[str, ...] = ()
    invoice_bill: str | None = None  # conta fixa da fatura a criar (None = já existe)


CARDS = (
    Card(
        "Cartão Nubank",
        "AMBOS",
        3,
        10,
        (
            "Amil (odontológico)",
            "Cartão de Todos",
            "Apple",
            "Amazon Prime",
            "Google",
            "Spotify",
            "Beat tênis",
            "Claude",
            "VPS",
            "Hostinger",
        ),
        "Fatura Nubank",
    ),
    Card(
        "Cartão Sicredi",
        "MATHEUS",
        4,
        20,
        ("Seguro Loovi", "Academia (Contorno do Corpo)"),
        "Fatura Sicredi",
    ),
    Card("Cartão Santander", "MATHEUS", 27, 2),
)
DUPLICATE = ("Cartão de todos", "MATHEUS")
SANTANDER_BILL = ("Cartão Santander", "Cartão Santander")  # (conta fixa, cartão)


def _brl(cents: int) -> str:
    reais, resto = divmod(cents, 100)
    return f"R$ {reais:,}".replace(",", ".") + f",{resto:02d}"


def _snap(bill: RecurringBill) -> dict:
    return RecurringBillOut.model_validate(bill).model_dump(mode="json")


class _Run:
    def __init__(self, db: Session, apply: bool, today: date, admin_id: int) -> None:
        self.db, self.apply, self.today, self.admin_id = db, apply, today, admin_id
        self.lines: list[str] = []

    def audit(self, entity: str, entity_id: int, action: str, before=None, after=None) -> None:
        record_audit(
            self.db,
            user_id=self.admin_id,
            entity=entity,
            entity_id=entity_id,
            action=action,
            before=before,
            after=after,
        )

    def bill(self, name: str, owner: str | None = None) -> RecurringBill | None:
        stmt = select(RecurringBill).where(RecurringBill.name == name)
        if owner is not None:
            stmt = stmt.where(RecurringBill.owner == owner)
        return self.db.scalars(stmt.order_by(RecurringBill.id)).first()

    def card(self, spec: Card) -> Account | None:
        found = self.db.scalar(
            select(Account).where(Account.name == spec.name, Account.type == "credit_card")
        )
        if found is not None:
            self.lines.append(f"{spec.name}: já existe (id {found.id})")
            return found
        self.lines.append(
            f"{spec.name}: criar cartão, dono {spec.owner}, fecha {spec.closing_day}, "
            f"vence {spec.due_day}"
        )
        if not self.apply:
            return None
        row = Account(
            owner=spec.owner,
            created_by=self.admin_id,
            name=spec.name,
            type="credit_card",
            initial_balance_cents=0,
            initial_balance_date=CARDS_START,
            closing_day=spec.closing_day,
            due_day=spec.due_day,
        )
        self.db.add(row)
        self.db.flush()
        self.audit("accounts", row.id, "create", after={"name": row.name, "type": row.type})
        return row

    def relink(self, name: str, card: Account | None, card_name: str) -> int:
        bill = self.bill(name, "AMBOS") or self.bill(name)
        if bill is None:
            self.lines.append(f"  {name}: conta fixa não encontrada (ignorada)")
            return 0
        self.lines.append(f"  {name} ({_brl(bill.amount_cents)}) -> {card_name}")
        if card is not None and bill.account_id != card.id:
            before = _snap(bill)
            bill.account_id = card.id
            bill.payment_method = "Cartão"
            self.db.flush()
            self.audit("recurring_bills", bill.id, "update", before, _snap(bill))
        return bill.amount_cents

    def invoice(self, spec: Card, card: Account | None, payer: Account, estimate: int) -> None:
        assert spec.invoice_bill is not None
        if self.bill(spec.invoice_bill) is not None:
            self.lines.append(f"  {spec.invoice_bill}: já existe")
            return
        self.lines.append(
            f"  {spec.invoice_bill}: criar fatura, vence {spec.due_day}, "
            f"estimativa {_brl(estimate)}, paga por {payer.name}"
        )
        if card is None or estimate <= 0:
            return
        row = RecurringBill(
            owner=spec.owner,
            name=spec.invoice_bill,
            amount_cents=estimate,
            due_day=spec.due_day,
            start_month=first_of_month(self.today),
            account_id=payer.id,
            payment_method="Pix",
            pays_card_account_id=card.id,
        )
        self.db.add(row)
        self.db.flush()
        self.audit("recurring_bills", row.id, "create", after=_snap(row))

    def duplicate(self) -> None:
        name, owner = DUPLICATE
        bill = self.bill(name, owner)
        if bill is None:
            self.lines.append(f"{name} ({owner}): já não existe")
            return
        paid = self.db.scalar(
            select(func.count())
            .select_from(BillInstance)
            .where(BillInstance.recurring_bill_id == bill.id, BillInstance.status != "open")
        )
        if paid:
            self.lines.append(f"{name} ({owner}): tem pagamento, encerrar no mês atual")
            if self.apply and bill.end_month is None:
                before = _snap(bill)
                bill.end_month = first_of_month(self.today)
                self.db.execute(
                    delete(BillInstance).where(
                        BillInstance.recurring_bill_id == bill.id,
                        BillInstance.status == "open",
                        BillInstance.month > bill.end_month,
                    )
                )
                self.db.flush()
                self.audit("recurring_bills", bill.id, "update", before, _snap(bill))
            return
        self.lines.append(f"{name} ({owner}): excluir (duplicada)")
        if self.apply:
            before = _snap(bill)
            self.db.execute(delete(BillInstance).where(BillInstance.recurring_bill_id == bill.id))
            self.db.delete(bill)
            self.db.flush()
            self.audit("recurring_bills", before["id"], "delete", before=before)

    def santander(self, cards: dict[str, Account | None]) -> None:
        bill_name, card_name = SANTANDER_BILL
        bill = self.bill(bill_name)
        if bill is None:
            self.lines.append(f"{bill_name}: conta fixa não encontrada (ignorada)")
            return
        card = cards[card_name]
        if card is not None and bill.pays_card_account_id == card.id:
            self.lines.append(f"{bill_name}: já é fatura do {card_name}")
            return
        self.lines.append(f"{bill_name}: vira fatura do {card_name} (sem categoria)")
        if self.apply and card is not None:
            before = _snap(bill)
            bill.pays_card_account_id = card.id
            bill.category_id = None
            self.db.flush()
            self.audit("recurring_bills", bill.id, "update", before, _snap(bill))


def run(db: Session, *, apply: bool, today: date | None = None) -> list[str]:
    """Devolve as linhas do relatório; só grava (sem commit) com `apply=True`."""
    today = today or today_sp()
    admin = db.scalar(select(User).where(User.role == "admin").order_by(User.id))
    if admin is None:
        raise LookupError("Nenhum usuário admin para a auditoria.")
    payer = db.scalar(select(Account).where(Account.name == PAYER_ACCOUNT))
    if payer is None:
        raise LookupError(f"Conta '{PAYER_ACCOUNT}' não encontrada.")

    r = _Run(db, apply, today, admin.id)
    cards: dict[str, Account | None] = {}
    for spec in CARDS:
        card = r.card(spec)
        cards[spec.name] = card
        estimate = sum(r.relink(name, card, spec.name) for name in spec.subscriptions)
        if spec.invoice_bill:
            r.invoice(spec, card, payer, estimate)
    r.duplicate()
    r.santander(cards)
    if not apply:
        r.lines.append("DRY-RUN: nada foi alterado. Use --apply para gravar.")
        return r.lines
    ensure_upcoming_bill_instances(db, today)
    r.lines.append("APLICADO.")
    return r.lines


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    apply = "--apply" in args
    try:
        with get_sessionmaker()() as db:
            lines = run(db, apply=apply)
            if apply:
                db.commit()
            else:
                db.rollback()
    except LookupError as exc:
        print(f"cartoes: {exc}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
