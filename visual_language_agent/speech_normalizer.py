"""Finite colloquial repairs, reviewed from a Qoder draft; raw ASR is kept."""
import re


def normalize_speech(text: str) -> str:
    if not isinstance(text, str):
        raise TypeError("text must be str")
    s = re.sub(r"[嗯呃]+", "", text)
    # Restart only an unfinished demonstrative phrase, never a quantity/item.
    s = re.sub(r"(?P<p>我想要|我要)(?:那个|这个)(?P=p)", r"\g<p>", s)
    for pattern, replacement in (
        (r"(?:我想要)+", "我想要"), (r"(?:我要)+", "我要"),
        (r"(?:帮我)+", "帮我"), (r"我{2,}", "我"), (r"拿{2,}", "拿"),
        (r"(?<![申邀聘恳回提])请{2,}", "请"),
        (r"(?<![现存正所实自不还就都也好全])在(?=左边|右边|左侧|右侧)", ""),
        (r"(这个|那个)跟(?=长得像|看起来像|形状像|外形像)", r"\1"),
        (r"(这个|那个)(?:\1)+", r"\1"),
    ):
        s = re.sub(pattern, replacement, s)
    return s.strip()


def has_multiple_references(text: str) -> bool:
    """Repeated same demonstrative in one description is not another target."""
    s = normalize_speech(text)
    mentions = list(re.finditer(r"这个|那个|这瓶|那瓶|这款|那款|这些|那些", s))
    if len(mentions) <= 1:
        return False
    if len({m.group() for m in mentions}) > 1:
        return True
    between = s[mentions[0].end():mentions[-1].start()]
    if re.search(r"和|还有|以及|另外|跟|再来", between):
        return True
    quantities = re.findall(r"(?:[一二两三四五六七八九十]|\d)+[瓶个份罐件]", s)
    return len(quantities) > 1 and not re.search(r"改成|改为", s)
