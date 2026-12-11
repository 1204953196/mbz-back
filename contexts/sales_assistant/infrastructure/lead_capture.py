"""确认游客授权后抽取本轮留资字段，在写库前校验联系方式的原文依据。"""

import json
import re

from contexts.sales_assistant.application.support_turn import SupportTurn
from contexts.sales_assistant.domain.direction import DirectionState
from contexts.sales_assistant.domain.lead_ports import VipReportPort
from contexts.sales_assistant.domain.leads import LeadFields
from contexts.sales_assistant.infrastructure.lead_repository import LeadReceipt, LeadRepository, phone_digits
from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.llm.port import LLMPort

_KEYS = {"phone", "wechat", "intentSubject", "intentPosition", "remark"}
_ASK_CONSENT = "如果希望老师跟进，请明确同意联系，并提供你本人的电话或微信。"
_ASK_CONTACT = "还无法确认你的联系方式，请重新填写你本人的电话或微信并确认留资。"
_CONFIRM = re.compile(
    r"(?:同意|允许|愿意|可以让|请让|麻烦让)(?:由|让)?(?:课程|咨询|顾问)?(?:老师|顾问|你们)?"
    r"[^。！？；，,]{0,30}?(?:联系我|回电|给我(?:打电话|回电))"
    r"|(?:请|麻烦)(?:老师|顾问|你们)?(?:联系我|给我回电|给我打电话)"
    r"|(?:同意|确认|愿意)(?:提交|登记|留下)?(?:留资|联系方式|联系信息|我的电话|我的微信)"
    r"|(?:请|麻烦)(?:帮我)?(?:登记|记下|保存)(?:一下)?我的(?:联系|手机|电话|微信)"
)
_UNCONFIRMED = re.compile(
    r"如果|假如|假设|举例|示例|比如|能否|是否|[“「『\"]|(?:吗|么)[？?]"
    r"|(?:不|别|勿|未|没|无需|取消|拒绝|撤回|不要|不想|不同意|不允许|不方便|不愿意)"
    r"[^。！？；，,]{0,9}(?:联系|同意|留资|登记|打电话|加微信|提交|记录|保存)"
    r"|不是(?:我(?:本人)?的|本人(?:的|使用))|(?:朋友|同学|同事|家人|别人|他|她)的"
    r"|(?:代替|帮)(?:朋友|同学|同事|别人)(?:登记|留资|报名)"
)
_PHONE = re.compile(
    r"(?:电话(?:号码)?|手机(?:号码?)?|联系方式|请打|^|[，,；;。])(?:是|为)?[\s:：=]*"
    r"(\+?\(?[0-9][0-9() -]*[0-9])(?![A-Za-z0-9_-])"
)
_WECHAT = re.compile(
    r"(?:微信(?:号|账号)?|wechat|wx)(?:是|为|叫)?[\s:：=]*([a-z0-9_-]+)(?![a-z0-9_@.-])",
    re.IGNORECASE | re.ASCII,
)


def contact_values(message: str) -> tuple[set[str], set[str]]:
    return {phone_digits(value) for value in _PHONE.findall(message)}, set(_WECHAT.findall(message))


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
    return fields


class LeadCapture:
    def __init__(self, llm: LLMPort, repository: LeadRepository, vip: VipReportPort) -> None:
        self.llm = llm
        self.repository = repository
        self.vip = vip

    def __call__(self, turn: SupportTurn, state: DirectionState) -> tuple[str, str | None]:
        message = turn.message
        if _UNCONFIRMED.search(message) or not _CONFIRM.search(message):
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
                           "intentSubject、intentPosition、remark。"
                           "值须为原文中的字符串或 null，禁止猜测、补全或改写。",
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
                receipt = self.repository.capture(turn.conversation_id, turn.user_id, fields, self.vip)
                return self._reply(receipt)
        return _ASK_CONTACT, None

    @staticmethod
    def _reply(receipt: LeadReceipt) -> tuple[str, str]:
        contact = f"（{receipt.masked_phone}）" if receipt.masked_phone else ""
        status = "VIP 报到已登记。" if receipt.vip_reported else "VIP 报到暂未完成。"
        return f"已保存你的联系方式{contact}。{status}", receipt.lead_id
