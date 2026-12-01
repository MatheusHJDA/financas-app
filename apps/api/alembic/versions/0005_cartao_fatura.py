"""Cartão de crédito: conta fixa de fatura e despesa de diferença ligada ao pagamento.

Revision ID: 0005_cartao_fatura
Revises: 0004_login_attempts_source_idx
"""

import sqlalchemy as sa
from alembic import op

revision = "0005_cartao_fatura"
down_revision = "0004_login_attempts_source_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Conta fixa que paga a fatura deste cartão (nulo = conta normal).
    op.add_column(
        "recurring_bills",
        sa.Column(
            "pays_card_account_id",
            sa.BigInteger(),
            sa.ForeignKey(
                "accounts.id",
                ondelete="RESTRICT",
                name="fk_recurring_bills_pays_card_account_id_accounts",
            ),
            nullable=True,
        ),
    )
    # Despesa "Outras compras no cartão": apaga junto com a transferência que a criou.
    op.add_column(
        "transactions",
        sa.Column(
            "origin_transaction_id",
            sa.BigInteger(),
            sa.ForeignKey(
                "transactions.id",
                ondelete="CASCADE",
                name="fk_transactions_origin_transaction_id_transactions",
            ),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_transactions_origin_transaction_id", "transactions", ["origin_transaction_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_transactions_origin_transaction_id", table_name="transactions")
    op.drop_column("transactions", "origin_transaction_id")
    op.drop_column("recurring_bills", "pays_card_account_id")
