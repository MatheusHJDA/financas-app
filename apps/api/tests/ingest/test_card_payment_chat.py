"""Pagar a fatura pelo chat segue a mesma regra do Lançar à mão (spec 2026-12-01-cartao)."""

import datetime as dt

from sqlalchemy import select

from finance_api.ai.schemas import ExtractedTransaction, ExtractionResult
from finance_api.db.models import Transaction


def test_confirmar_transferencia_para_cartao_lanca_diferenca_e_avisa(
    db, users, world, use_ai, client_as
) -> None:
    client = client_as(users["ruth"])
    use_ai(
        result=ExtractionResult(
            transactions=[
                ExtractedTransaction(
                    kind="transfer",
                    amount_cents=8000,
                    date=dt.date(2026, 12, 5),
                    description="Pagamento fatura",
                    account_hint="Nubank Ruth",
                    to_account_hint="Cartão Nubank Ruth",
                    category_hint=None,
                    owner_hint=None,
                    is_credit_card=False,
                    confidence=0.9,
                    notes=None,
                )
            ],
            document_type="free_text",
            warnings=[],
        )
    )
    (draft,) = client.post("/api/ingest", data={"text": "paguei a fatura"}).json()["drafts"]
    edited = dict(
        draft["payload"], account_id=world.nubank_ruth.id, to_account_id=world.cartao_ruth.id
    )
    resp = client.post(f"/api/drafts/{draft['id']}/confirm", json=edited)
    assert resp.status_code == 200, resp.text
    assert resp.headers["X-Card-Difference-Cents"] == "8000"
    diff = db.scalar(
        select(Transaction).where(Transaction.description == "Outras compras no cartão")
    )
    assert diff is not None and diff.account_id == world.cartao_ruth.id
