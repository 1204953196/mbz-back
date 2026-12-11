"""从咨询原文识别联系方式，并生成适合会话记录的文本。"""

import re

from shared.common.util.string_util import mask_phone

_PHONE = re.compile(
    r"(?:电话(?:号码)?|手机(?:号码?)?|联系方式|请打|^|[，,；;。])(?:是|为)?[\s:：=]*"
    r"(\+?\(?[0-9][0-9() -]*[0-9])(?![A-Za-z0-9_-])"
)
_WECHAT = re.compile(
    # 句末英文句号是标点，点号后仍有账号字符时不能截取前缀。
    r"(?:微信(?:号|账号)?|wechat|wx)(?:是|为|叫)?[\s:：=]*([a-z0-9_-]+)(?!\.*[a-z0-9_@-])",
    re.IGNORECASE | re.ASCII,
)
_CAPTURE_REQUEST = re.compile(
    r"(?:同意|允许|愿意|可以让|请让|麻烦让)(?:由|让)?(?:课程|咨询|顾问)?(?:老师|顾问|你们)?"
    r"[^。！？；，,]{0,30}?(?:联系我|回电|给我(?:打电话|回电))"
    r"|(?:请|麻烦)(?:老师|顾问|你们)?(?:联系我|给我回电|给我打电话)"
    r"|(?:同意|确认|愿意)(?:提交|登记|留下)?(?:留资|联系方式|联系信息|我的电话|我的微信)"
    r"|(?:请|麻烦)(?:帮我)?(?:登记|记下|保存)(?:一下)?"
    r"(?:我的|我(?:刚|之前)确认的)(?:测试)?(?:联系|手机|电话|微信)"
)


# 聊天中经常只粘贴手机号，不带电话标签。
_MOBILE = re.compile(r"(?<![A-Za-z0-9_])(?:\+?86[ -]?)?1[3-9](?:[ -]?[0-9]){9}(?![A-Za-z0-9_])")
_DECLINES_CONTACT = re.compile(
    r"(?:不(?:要|想|愿意|同意|允许|用|必|需要|方便)|别|勿|无需|拒绝|取消|撤回)"
    r"[^。！？!?；;，,.\n]{0,30}?(?:回电|回拨|致电|回(?:个)?电话)"
    r"|(?:不|别|勿|未|没|无需|取消|拒绝|撤回|不要|不想|不同意|不允许|不方便|不愿意)"
    r"[^。！？；，,]{0,9}(?:联系|同意|留资|登记|打电话|加微信|提交|记录|保存)"
)
_WECHAT_ONLY = re.compile(
    r"(?:我)?(?:不方便|不能|不想|不要|不用|请别|无需)(?:接电话|打电话|回电话|回电|回拨)"
    r"[，,；;]\s*(?:但(?:是)?|不过)?\s*(?:我)?(?:只|仅)?(?:同意|允许|愿意)(?:让|由)?"
    r"(?:课程)?(?:老师|工作人员|顾问|你们)?(?:用|通过)(?:我本人(?:的)?|我的)?微信(?:号|账号)?"
    r"[\s:：=]*([a-z][a-z0-9_-]{5,19})\s*联系我(?:[，,]?\s*可以吗)?[。！？!?]?",
    re.IGNORECASE | re.ASCII,
)


def explicit_wechat_contact(message: str) -> str | None:
    """拒接电话的同一条消息，可单独明确授权使用一个微信账号。"""
    match = _WECHAT_ONLY.fullmatch(message.strip())
    return match[1] if match else None


def declines_contact(message: str) -> bool:
    return bool(_DECLINES_CONTACT.search(message))


def phone_digits(phone: str | None) -> str:
    return re.sub(r"[^0-9]", "", phone or "")


def has_capture_request(message: str) -> bool:
    """识别留资请求，供意图识别和授权校验使用。"""
    return bool(_CAPTURE_REQUEST.search(message))


def contact_values(message: str) -> tuple[set[str], set[str]]:
    return {phone_digits(value) for value in _PHONE.findall(message)}, set(_WECHAT.findall(message))


def redact_contacts(message: str) -> str:
    def replace_value(match: re.Match, replacement: str) -> str:
        return match[0][:match.start(1) - match.start()] + replacement

    message = _WECHAT.sub(lambda match: replace_value(match, "****"), message)

    def masked_phone(match: re.Match) -> str:
        digits = phone_digits(match[1])
        if len(digits) < 7:
            return match[0]
        return replace_value(match, mask_phone(digits) if len(digits) > 7 else "****")

    message = _PHONE.sub(masked_phone, message)
    return _MOBILE.sub(lambda match: mask_phone(phone_digits(match[0])), message)
