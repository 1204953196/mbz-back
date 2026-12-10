"""校验已抽取的营销线索字段，供留资用例使用。"""

import re
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from .constants import LEAD_INTENT_MAX_LENGTH, MIN_PHONE_DIGITS, PHONE_MAX_LENGTH, WECHAT_MAX_LENGTH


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
