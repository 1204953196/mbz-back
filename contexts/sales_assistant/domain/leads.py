"""校验已抽取的营销线索字段，供留资用例使用。"""

import re
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from .constants import LEAD_INTENT_MAX_LENGTH, MIN_PHONE_DIGITS, PHONE_MAX_LENGTH, WECHAT_MAX_LENGTH

POSITION_SUFFIXES = ("岗", "岗位", "工程师")


def stated_learning_goal(message: str) -> str | None:
    """只识别独立的学习意向短句，避免将备注、联系方式或否定句一并提取。"""
    goals = re.findall(
        r"(?:^|[，,。；;\n])\s*(?:我)?(?:现在)?(?:想学习?|改学|改选)\s*"
        r"([\w+#.-][\w+#. -]{0,47})(?=[，,。；;\n]|$)", message,
    )
    if len(goals) != 1 or re.search(r"电话|微信|联系|备注|还没|不确定|或者|还是|什么|怎么|\d{7}", goals[0]):
        return None
    return goals[0].strip()


class LeadFields(BaseModel):
    """通过字段校验的线索候选。"""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        strict=True,
        extra="forbid",
        hide_input_in_errors=True,
    )

    phone: str | None = Field(None, max_length=PHONE_MAX_LENGTH, repr=False)
    wechat: str | None = Field(None, max_length=WECHAT_MAX_LENGTH, repr=False)
    intent_subject: str | None = Field(None, max_length=LEAD_INTENT_MAX_LENGTH)
    intent_position: str | None = Field(None, max_length=LEAD_INTENT_MAX_LENGTH)
    remark: str | None = Field(None, repr=False)

    @field_validator("phone", "wechat", "intent_subject", "intent_position", "remark", mode="before")
    @classmethod
    def _strip_optional_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("phone")
    @classmethod
    def _validate_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        digits = re.findall(r"[0-9]", value)
        if len(digits) < MIN_PHONE_DIGITS or not re.fullmatch(r"\+?[0-9() -]+", value):
            raise ValueError("联系电话格式无效")
        return value

    @field_validator("wechat")
    @classmethod
    def _validate_wechat(cls, value: str | None) -> str | None:
        if value is not None and any(character.isspace() for character in value):
            raise ValueError("微信号不能包含空白")
        return value

    @model_validator(mode="after")
    def _require_contact(self) -> Self:
        if self.phone is None and self.wechat is None:
            raise ValueError("至少需要提供电话或微信")
        return self


def default_wechat(fields: LeadFields) -> LeadFields:
    """未填写微信号时按手机号登记（只保留数字，去掉分隔符）。

    产品规则：门户预约表单的微信号选填，留空则与手机号一致。
    """
    if fields.wechat is not None or not fields.phone:
        return fields
    digits = re.sub(r"[^0-9]", "", fields.phone)
    if not digits or len(digits) > WECHAT_MAX_LENGTH:
        return fields
    return fields.model_copy(update={"wechat": digits})
