"""确认游客授权后抽取本轮留资字段，在写库前校验联系方式的原文依据。"""

import json
import re

from contexts.sales_assistant.application.support_turn import SupportTurn
from contexts.sales_assistant.domain.contacts import (
    contact_values,
    declines_contact,
    explicit_wechat_contact,
    has_capture_request,
    phone_digits,
)
from contexts.sales_assistant.domain.direction import DirectionState
from contexts.sales_assistant.domain.lead_ports import VipReportPort
from contexts.sales_assistant.domain.leads import (
    POSITION_SUFFIXES,
    LeadFields,
    default_wechat,
    stated_learning_goal,
)
from contexts.sales_assistant.infrastructure.lead_repository import LeadReceipt, LeadRepository
from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.llm.port import LLMPort

_KEYS = {"phone", "wechat", "intentSubject", "intentPosition", "remark"}
_ASK_CONSENT = "如需课程老师联系您，请提供本人的电话或微信，并明确同意工作人员通过该方式联系您。"
_ASK_CONTACT = "暂时无法确认联系方式。请重新填写您本人的电话或微信，并确认同意联系。"
_UNCONFIRMED = re.compile(
    r"如果|假如|假设|举例|示例|比如|能否|是否|[“「『\"]|(?:吗|么)[？?]"
    r"|不是(?:我(?:本人)?的|本人(?:的|使用))|(?:朋友|同学|同事|家人|别人|他|她)的"
    r"|(?:代替|帮)(?:朋友|同学|同事|别人)(?:登记|留资|报名)"
)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("重复字段")
        result[key] = value
    return result


def _verified(output: str, message: str, phones: set[str], wechats: set[str]) -> LeadFields | None:
    try:
        raw = json.loads(output, object_pairs_hook=_unique_keys)
        if not isinstance(raw, dict) or raw.keys() != _KEYS:
            return None
        fields = LeadFields.model_validate(raw)
    except (ValueError, RecursionError):
        return None
    if fields.phone and phone_digits(fields.phone) not in phones:
        return None
    if fields.wechat and fields.wechat not in wechats:
        return None
    # 无本轮文本依据的方向、岗位或备注留空，不把模型推测写成访客事实。
    for name in ("intent_subject", "intent_position", "remark"):
        value = getattr(fields, name)
        if value and value not in message:
            setattr(fields, name, None)
    # 供应商偶尔会将“想学某方向”填进岗位，或漏掉这项。仅按原文中明确的单一意向纠正。
    goal = stated_learning_goal(message)
    if goal and goal.endswith(POSITION_SUFFIXES):
        fields.intent_position = goal
        if fields.intent_subject == goal:
            fields.intent_subject = None
    elif goal:
        fields.intent_subject = goal
        if fields.intent_position == goal:
            fields.intent_position = None
    return fields


def _with_selected_direction(fields: LeadFields, state: DirectionState) -> LeadFields:
    """本轮明确意向优先。二级分类也可能是课程主题，不能直接当作岗位。"""
    if not state.selection_confirmed or not state.subject_id or not state.subject_name:
        return fields
    subject = state.subject_name
    position = state.sub_subject_name if state.sub_subject_id else None
    if subject.startswith("未列名分类 ") or (fields.intent_subject and fields.intent_subject != subject):
        return fields
    if position and (position.startswith("未列名方向 ") or not position.endswith(POSITION_SUFFIXES)):
        position = None
    if fields.intent_position and fields.intent_position != position:
        return fields
    return fields.model_copy(update={"intent_subject": subject, "intent_position": position})


class LeadCapture:
    def __init__(self, llm: LLMPort, repository: LeadRepository, vip: VipReportPort) -> None:
        self.llm = llm
        self.repository = repository
        self.vip = vip

    def __call__(self, turn: SupportTurn, state: DirectionState) -> tuple[str, str | None]:
        message = turn.message
        wechat_only = explicit_wechat_contact(message)
        if wechat_only:
            saved = self.repository.find_receipt(turn.conversation_id, set(), {wechat_only})
            if not saved:
                fields = _with_selected_direction(LeadFields(wechat=wechat_only), state)
                saved = self.repository.capture(turn.conversation_id, turn.user_id, fields, self.vip)
            acknowledgement = "已按您的要求仅登记微信，供工作人员通过微信与您联系。"
            return acknowledgement, saved.lead_id
        if declines_contact(message):
            return "本次咨询不会登记您的联系方式。您仍可继续咨询课程。", None
        if _UNCONFIRMED.search(message) or not has_capture_request(message):
            return _ASK_CONSENT, None
        phones, wechats = contact_values(message)
        if not (phones or wechats) or len(phones) > 1 or len(wechats) > 1:
            return _ASK_CONTACT, None
        saved = self.repository.find_receipt(turn.conversation_id, phones, wechats)
        if saved:
            return self._reply(saved)
        messages = [
            {
                "role": "system",
                "content": "只抽取本轮用户本人同意登记的资料。返回严格 JSON 对象，恰含 phone、wechat、"
                "intentSubject、intentPosition、remark。学习方向填 intentSubject，明确的目标岗位填 "
                "intentPosition。值须为原文中的字符串或 null，禁止猜测、补全或改写。",
            },
            {"role": "user", "content": message},
        ]
        for _ in range(2):
            try:
                output = self.llm.chat(messages, temperature=0, response_format="json_object")
            except LLMUnavailableException:
                return _ASK_CONTACT, None
            fields = _verified(output.content, message, phones, wechats)
            if fields is not None:
                fields = default_wechat(fields)
                fields = _with_selected_direction(fields, state)
                receipt = self.repository.capture(turn.conversation_id, turn.user_id, fields, self.vip)
                return self._reply(receipt)
        return _ASK_CONTACT, None

    @staticmethod
    def _reply(receipt: LeadReceipt) -> tuple[str, str]:
        contact = f"（{receipt.masked_phone}）" if receipt.masked_phone else ""
        status = "VIP 报到已登记。" if receipt.vip_reported else "VIP 报到暂未完成。"
        return f"已登记您的联系方式{contact}。{status}", receipt.lead_id
