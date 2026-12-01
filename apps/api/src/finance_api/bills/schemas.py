import datetime as dt
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from finance_api.core.permissions import Owner


class RecurringBillOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner: Owner
    name: str
    amount_cents: int
    due_day: int
    start_month: date
    end_month: date | None = None
    account_id: int | None = None
    category_id: int | None = None
    payment_method: str | None = None
    debt_id: int | None = None  # conta gerida por um empréstimo (só leitura)
    pays_card_account_id: int | None = None  # fatura deste cartão (pagar = transferência)


class RecurringBillCreate(BaseModel):
    owner: Owner
    name: str = Field(min_length=1, max_length=120)
    amount_cents: int = Field(gt=0)
    due_day: int = Field(ge=1, le=31)
    start_month: date
    end_month: date | None = None
    account_id: int | None = None
    category_id: int | None = None
    payment_method: str | None = Field(default=None, max_length=40)
    pays_card_account_id: int | None = None


class RecurringBillUpdate(BaseModel):
    owner: Owner | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    amount_cents: int | None = Field(default=None, gt=0)
    due_day: int | None = Field(default=None, ge=1, le=31)
    start_month: date | None = None
    end_month: date | None = None
    account_id: int | None = None
    category_id: int | None = None
    payment_method: str | None = Field(default=None, max_length=40)
    pays_card_account_id: int | None = None


class RecurringBillPage(BaseModel):
    items: list[RecurringBillOut]
    total: int


class BillInstanceOut(BaseModel):
    id: int
    recurring_bill_id: int
    name: str | None = None
    owner: Owner | None = None
    month: date
    due_date: date
    amount_cents: int
    status: Literal["open", "paid", "prepaid"]  # prepaid = parcela de empréstimo adiantada
    paid_transaction_id: int | None = None
    debt_id: int | None = None  # empréstimo dono da conta, se houver
    pays_card_account_id: int | None = None  # fatura de cartão, se for


class BillInstancePage(BaseModel):
    items: list[BillInstanceOut]
    total: int


class BillPayRequest(BaseModel):
    transaction_id: int | None = None
    # Parcela de empréstimo: valor realmente cobrado, conta de origem e data (padrão hoje).
    amount_cents: int | None = Field(default=None, gt=0)
    account_id: int | None = None
    date: dt.date | None = None
    # Fatura de cartão: categoria da diferença ("Outras compras no cartão"), se houver.
    category_id: int | None = None
