"""在同一数据库连接上串行完成联系方式去重、建档和记录桩回执。"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import re

from sqlalchemy import Engine, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from contexts.sales_assistant.domain.lead_ports import VipReportPort
from contexts.sales_assistant.domain.leads import LeadFields
from shared.common.exception.base import InternalErrorException
from shared.common.util.id_util import new_lead_id
from shared.common.util.string_util import mask_phone
from shared.infrastructure.db.models.leads import Lead


@dataclass(frozen=True)
class LeadReceipt:
    lead_id: str
    vip_reported: bool
    masked_phone: str


class LocalVipReport:
    def report(self, lead_id: str) -> bool:
        """本期仅确认收到线索 ID。"""
        return bool(lead_id)


def phone_digits(phone: str | None) -> str:
    return re.sub(r"[^0-9]", "", phone or "")


class LeadRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    @staticmethod
    def _existing(session: Session, conversation_id: str, phones: set[str], wechats: set[str]) -> LeadReceipt | None:
        rows = session.scalars(select(Lead).where(Lead.conversation_id == conversation_id))
        for row in rows:
            if (row.phone and phone_digits(row.phone) in phones) or (row.wechat and row.wechat in wechats):
                return LeadReceipt(row.id, row.vip_reported, mask_phone(phone_digits(row.phone)))
        return None

    def find_receipt(self, conversation_id: str, phones: set[str], wechats: set[str]) -> LeadReceipt | None:
        try:
            with Session(self.engine) as session:
                return self._existing(session, conversation_id, phones, wechats)
        except SQLAlchemyError:
            raise InternalErrorException("线索查询失败，请稍后重试") from None

    @contextmanager
    def _transaction(self, conversation_id: str) -> Iterator[Session]:
        with self.engine.connect() as conn:
            if conn.dialect.name == "sqlite":
                with Session(conn) as session, session.begin():
                    session.execute(text("BEGIN IMMEDIATE"))
                    yield session
                return
            if conn.dialect.name != "mysql":
                raise InternalErrorException("不支持当前线索数据库")
            # MySQL 的命名锁属于连接；须在事务提交之后、连接归还连接池之前释放。
            key = sha256(("sales:lead:" + conversation_id).encode()).hexdigest()
            acquired = conn.scalar(text("SELECT GET_LOCK(:key, 10)"), {"key": key})
            if acquired != 1:
                raise InternalErrorException("线索保存繁忙，请重试")
            try:
                conn.commit()
                with Session(conn) as session, session.begin():
                    yield session
            finally:
                conn.execute(text("SELECT RELEASE_LOCK(:key)"), {"key": key})

    def capture(
        self, conversation_id: str, user_id: str | None, fields: LeadFields, vip: VipReportPort,
    ) -> LeadReceipt:
        phone = phone_digits(fields.phone)
        try:
            with self._transaction(conversation_id) as session:
                saved = self._existing(session, conversation_id, {phone}, {fields.wechat} if fields.wechat else set())
                if saved:
                    return saved
                lead = Lead(
                    id=new_lead_id(), conversation_id=conversation_id, student_id=user_id,
                    phone=phone or None, wechat=fields.wechat, intent_subject=fields.intent_subject,
                    intent_position=fields.intent_position, remark=fields.remark, status="new", channel="web",
                )
                session.add(lead)
                session.flush()
                try:
                    lead.vip_reported = vip.report(lead.id) is True
                except Exception:
                    # 桩回执失败不撤销线索，重试时也沿用此次回执。
                    lead.vip_reported = False
                receipt = LeadReceipt(lead.id, lead.vip_reported, mask_phone(phone_digits(lead.phone)))
        except SQLAlchemyError:
            raise InternalErrorException("线索保存失败，请稍后重试") from None
        return receipt
