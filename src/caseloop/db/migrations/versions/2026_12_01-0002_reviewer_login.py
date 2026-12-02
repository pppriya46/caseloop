"""reviewer email and password

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01

Both columns are nullable: reviewers created with a plain token (scripts,
tests) keep working; a reviewer with an email and password can also sign in.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('reviewers', sa.Column('email', sa.String(length=254), nullable=True))
    op.add_column('reviewers', sa.Column('password_hash', sa.String(length=256), nullable=True))
    op.create_unique_constraint(op.f('uq_reviewers_email'), 'reviewers', ['email'])


def downgrade() -> None:
    op.drop_constraint(op.f('uq_reviewers_email'), 'reviewers', type_='unique')
    op.drop_column('reviewers', 'password_hash')
    op.drop_column('reviewers', 'email')
