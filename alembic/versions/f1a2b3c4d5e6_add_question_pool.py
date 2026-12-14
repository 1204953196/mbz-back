"""新增候选题池表，用于补足试卷题量。"""

from alembic import op
from shared.infrastructure.db.models.question_pool import QuestionPool

revision = "f1a2b3c4d5e6"
down_revision = "e6f7a8b9c0d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    QuestionPool.__table__.create(bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    QuestionPool.__table__.drop(bind, checkfirst=True)
