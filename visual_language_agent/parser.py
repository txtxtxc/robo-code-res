"""visual_language_agent.parser —— 确定性的任务理解（不接相机、网络或模型）。

复用 ``zhike.language.parser`` 的离线规则引擎，但使用本模块显式配置的
``catalog.json``：保留 water/paper/souvenir，并增加 coke/sprite/fanta。
输出只是"理解结果"，不是执行授权；pointing/rank 引用原样交给 agent.py 和
视觉模块，不在语言层猜测位置或物品。

明确不支持的输入会返回 ``kind="clarify"``，而不是猜成某个物品：
非递送技能（开门、播放、查询等）、指定放置位置、未知品牌、模糊
数量、0/负数以及超过 catalog 上限（默认 20）的数量；确认词不是执行授权。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from zhike.language.parser import ItemCatalog, UtteranceParser, chinese_number
from .speech_normalizer import normalize_speech

_CATALOG_PATH = Path(__file__).with_name("catalog.json")
_DEFAULT_MAX_QUANTITY = 20
_SPATIAL_RE = re.compile(r"左边|右边|左侧|右侧")


def _extract_visual_descriptions(text, aliases):
    """Extract descriptions rather than treating them as product names."""
    boundaries = "|".join(re.escape(x) for x in sorted(aliases, key=len, reverse=True))
    appearance = re.compile(r"(?:长得像|看起来像|形状像|外形像|像)[\u4e00-\u9fffA-Za-z]{1,16}?(?=的|那个|这个|[，,。；;]|$|" + boundaries + r")")
    # Hair colour and gender describe the person, but still gate the same vision check.
    person = re.compile(r"(?:[红橙黄绿蓝紫黑白灰粉棕褐金银]色(?:的)?头发(?:的)?|(?:女|男)(?:的|士|生))")
    color = re.compile(r"(?:红|橙|黄|绿|蓝|紫|黑|白|灰|粉|棕|褐|金|银)色")
    attributes = {}
    for key, pattern in (("appearance", appearance), ("person", person), ("color", color)):
        values = list(dict.fromkeys(
            m.group().rstrip("的") if key == "person" else m.group()
            for m in pattern.finditer(text)
        ))
        if key == "person":
            if values:
                attributes.setdefault("appearance", []).extend(values)
        elif values:
            attributes[key] = values
        text = pattern.sub("", text)
    return text, attributes

# 老 parser 需要完整 Intent 上下文，这里全部给确定性常量；不传入 pending
# confirmation，因此任何"好的/确认"都不会被当成执行授权。
_CONTEXT = {
    "session_id": "visual-language-agent",
    "turn_id": "turn-deterministic",
    "order_version": 0,
    "now_ms": 0,
}

_UNIT_CHOICES = "份张套本个只件瓶罐听杯包袋盒支台"

_NUMERAL_UNIT_RE = re.compile(
    r"(?P<num>[零〇一二两俩三四五六七八九十百千万亿]+|\d+)\s*(?P<unit>[" + _UNIT_CHOICES + r"])"
)
_NEGATIVE_RE = re.compile(r"(?:负|[-−－])\s*(?:\d+|[零〇一二两俩三四五六七八九十百千])")
_COLOR_RE = re.compile(r"(?:红|橙|黄|绿|蓝|紫|黑|白|灰|粉|棕|褐|金|银)(?:色)?(?:的)?")

_FUZZY_TOKENS = (
    "一些",
    "一点儿",
    "一点",
    "少许",
    "少量",
    "若干",
    "好几",
    "几瓶",
    "几份",
    "几个",
    "几件",
    "几只",
    "几盒",
    "几罐",
    "几杯",
    "几包",
    "几袋",
    "几张",
    "半瓶",
    "半份",
    "半个",
    "半杯",
)

_DESTINATION_TOKENS = (
    "放到",
    "放在",
    "放上",
    "放下",
    "放进",
    "送去",
    "送到",
    "送给",
    "搬到",
    "搬去",
    "移到",
    "挪到",
    "摆到",
    "搁到",
    "送过去",
    "带过去",
    "带回家",
    "窗台",
    "桌上",
    "桌子",
    "门口",
    "前台",
    "抽屉",
)

_UNSUPPORTED_TOKENS = (
    "打开",
    "关掉",
    "关闭",
    "开灯",
    "关灯",
    "开门",
    "关门",
    "启动",
    "播放",
    "唱歌",
    "跳舞",
    "拍照",
    "照片",
    "录像",
    "录音",
    "翻译",
    "导航",
    "带路",
    "带我去",
    "搜索",
    "查询",
    "查一下",
    "查查",
    "天气预报",
    "讲故事",
    "讲笑话",
    "计算",
    "打电话",
    "拨号",
    "扫地",
    "打扫",
    "扔掉",
    "丢掉",
    "搬走",
    "移动",
)

# 物品别名之外的常见口语成分；用于判断一句里是否夹带了词表外实词。
_EXTRA_FILLERS = tuple(
    sorted(
        {
            "麻烦您",
            "请给我",
            "能不能",
            "可不可以",
            "给我拿",
            "帮我拿",
            "能否",
            "拿取",
            "拿来",
            "递给",
            "给我",
            "帮我",
            "递",
            "把",
            "您",
            "这个",
            "那个",
            "这只",
            "那只",
            "这件",
            "那件",
            "这款",
            "那款",
            "这些",
            "那些",
            "它",
            "份",
            "张",
            "套",
            "本",
            "个",
            "只",
            "件",
            "瓶",
            "罐",
            "听",
            "杯",
            "包",
            "袋",
            "盒",
            "支",
            "台",
        },
        key=len,
        reverse=True,
    )
)


class _ExtendedCatalogParser(UtteranceParser):
    """老规则引擎 + 扩展物品词表。

    老 parser 的团队协议校验把 item_id 限死在 paper/souvenir/water，本模块
    catalog 还含 coke/sprite/fanta，故跳过该协议层的 _finish 校验；脏数据
    仍会被 ItemCatalog 和本模块的守卫检查拦住。
    """

    def _finish(self, intent: Dict[str, Any]) -> Dict[str, Any]:
        return intent


@lru_cache(maxsize=1)
def _load() -> Tuple[Dict[str, Any], ItemCatalog, UtteranceParser, Tuple[str, ...]]:
    with _CATALOG_PATH.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    catalog = ItemCatalog(data)
    parser = _ExtendedCatalogParser(
        catalog,
        {
            "default_quantity": data.get("default_quantity", 1),
            "max_quantity_per_item": data.get("max_quantity_per_item", _DEFAULT_MAX_QUANTITY),
        },
    )
    aliases = tuple(
        sorted(
            {name for item in catalog.items for name in item["names"]},
            key=len,
            reverse=True,
        )
    )
    return data, catalog, parser, aliases


def item_info(item_id: str) -> Dict[str, str]:
    """返回 catalog 中的固定信息；未知编号直接报错，不做近似匹配。"""
    data, _, _, _ = _load()
    for item in data["items"]:
        if item.get("item_id") != item_id:
            continue
        names = item.get("names") or []
        display_name = item.get("display_name") or (names[0] if names else item_id)
        return {
            "item_id": item_id,
            "display_name": str(display_name),
            "english_name": str(item.get("english_name") or item_id),
        }
    raise KeyError(f"未知物品编号: {item_id!r}")


def find_item_id(name: str) -> Optional[str]:
    """只在 catalog 的编号、名称、英文名里精确匹配；不猜未知品牌。"""
    if not isinstance(name, str):
        return None
    needle = name.strip()
    if not needle:
        return None
    folded = needle.casefold()
    data, _, _, _ = _load()
    for item in data["items"]:
        item_id = item.get("item_id")
        if not isinstance(item_id, str):
            continue
        if needle == item_id or folded == item_id.casefold():
            return item_id
        english = item.get("english_name")
        if isinstance(english, str) and folded == english.casefold():
            return item_id
        names = item.get("names") or []
        if needle in names:
            return item_id
        display_name = item.get("display_name")
        if isinstance(display_name, str) and needle == display_name:
            return item_id
    return None


def parse_utterance(text: str) -> Dict[str, Any]:
    """把一句中文理解成 task/cancel/clarify；不做任何物理或视觉动作。"""
    if not isinstance(text, str):
        raise TypeError("text 必须是字符串")
    if not text.strip():
        return _result(text, "clarify", [], "没有听到内容，请再说一遍。")

    _, catalog, parser, aliases = _load()
    normalized = normalize_speech(text)
    lexical_text, visual_attributes = _extract_visual_descriptions(normalized, aliases)

    try:
        # Paraformer emits text without punctuation. Explicit correction words
        # provide a conservative clause boundary; the returned raw_text stays original.
        parse_text = re.sub(r"(?<=[^\s，,。；;])(?=改成|改为)", "，", lexical_text)
        legacy = parser.parse(parse_text, _CONTEXT)
    except ValueError:
        return _result(text, "clarify", [], "这句话无法解析，请直接说物品名称和数量。")

    if legacy.get("cancel_order"):
        return _result(text, "cancel", [], "收到取消本次任务的指令。")

    guard_problem = _guard_problem(normalized, parser.max_quantity, allow_visual_descriptions=bool(visual_attributes))
    if guard_problem is not None:
        return _result(text, "clarify", [], guard_problem)

    # Do this before the legacy parser's item merging can collapse two instances
    # of a category into one, or attach all colours to a single reference.
    compound = _compound_visual_request(normalized, aliases)
    if compound is not None:
        return _result(text, "clarify", compound,
                       "已保留各项需求；多个带外观或指代条件的目标需要逐项确认。")

    # The current catalog has bottled water but no cups. Substring matching 水
    # inside 水杯 must never turn an unsupported object into bottled water.
    if re.search(r"水杯|杯子|马克杯|玻璃杯|纸杯|保温杯", lexical_text):
        return _result(text, "clarify", [_unresolved_request(normalized, visual_attributes)],
                       "目前物品目录不支持杯子，请先确认物品类别；已保留原始需求，不会按瓶装水处理。")

    if (not catalog.match_items(normalized) and not re.search(r"这个|那个|这瓶|那瓶", normalized)
            and re.search(r"太.*(?:垃圾|差)|性能|不好用|显示|识别.*(?:错|不好)", normalized)):
        return _result(text, "ignore", [], "未检测到物品任务，本句作为非任务语句忽略。")

    changes = [_map_change(change) for change in legacy.get("changes", [])]
    if visual_attributes and len(changes) > 1:
        return _result(text, "clarify", changes, "多个物品带有外观描述，请逐项说明对应条件。")

    # A unit is not a product identity. The old three-item demo may infer water
    # from 瓶; with several drinks this would silently choose the wrong item.
    for change in changes:
        reference = change["reference"]
        if reference["kind"] == "item" and not catalog.match_items(lexical_text):
            return _result(text, "clarify", [], "请说明是哪种物品，不能只凭数量和单位判断。")
        # Naming a category does not resolve the demonstrative to an instance.
        if reference["kind"] == "item" and re.search(r"这个|那个|这款|那款|这瓶|那瓶|这份|那份", reference["raw_text"]):
            reference["item_id_hint"] = reference.pop("item_id")
            reference["kind"] = "pointing"
        spatial = _SPATIAL_RE.search(reference["raw_text"])
        if spatial and reference["kind"] in ("item", "pointing"):
            if reference["kind"] == "item":
                reference["item_id_hint"] = reference.pop("item_id")
                reference["kind"] = "pointing"
            reference["spatial_constraint"] = {"relation": "left" if spatial.group().startswith("左") else "right",
                                                "raw_text": spatial.group(), "perspective": "unspecified"}
        if visual_attributes and reference["kind"] in ("item", "pointing"):
            if reference["kind"] == "item":
                reference["item_id_hint"] = reference.pop("item_id")
                reference["kind"] = "pointing"
            reference["visual_attributes"] = visual_attributes

    clarification = legacy.get("clarification_text")
    if legacy.get("needs_clarification") or clarification:
        reason = clarification or "请把物品和数量说得更明确一些。"
        return _result(text, "clarify", changes, reason)

    if legacy.get("question") and not changes:
        return _result(text, "clarify", [], "这是询问，不是领取任务；本模块只处理物品递送。")

    if changes:
        kept, unknown = _split_unknown(
            changes, legacy.get("changes", []), parser, aliases
        )
        if unknown:
            reason = (
                "没有识别到"
                + "、".join(f"“{word}”" for word in unknown)
                + "。目前支持"
                + catalog.known_names_text()
                + "，不会猜测未知品牌或物品。"
            )
            return _result(text, "clarify", kept, reason)
        return _result(text, "task", kept, "")

    return _result(text, "clarify", [], "没有识别到领取任务，请直接说物品名称和数量。")


def _unresolved_request(text, attributes):
    amounts = list(_NUMERAL_UNIT_RE.finditer(text))
    quantity = chinese_number(amounts[0].group("num")) if len(amounts) == 1 else None
    reference = {"kind": "unresolved", "raw_text": text}
    if attributes:
        reference["visual_attributes"] = attributes
    return {"operation": "set_quantity", "quantity": quantity, "reference": reference}


def _compound_visual_request(text, aliases):
    # Corrections are a sequence of edits, not two requested objects.
    if re.search(r"改成|改为|不对|取消|不要", text):
        return None
    clauses = [part.strip() for part in re.split(r"以及|还有|另外|和|[、，,；;]", text) if part.strip()]
    if len(clauses) < 2:
        return None
    described = [bool(_extract_visual_descriptions(part, aliases)[1])
                 or bool(re.search(r"这个|那个|这瓶|那瓶|这款|那款|这些|那些", part))
                 for part in clauses]
    if not any(described):
        return None
    changes = []
    for clause in clauses:
        parsed = parse_utterance(clause)
        changes.extend(parsed["changes"] or
                       [_unresolved_request(clause, _extract_visual_descriptions(clause, aliases)[1])])
    return changes


def _result(
    raw_text: str, kind: str, changes: List[Dict[str, Any]], reason: str
) -> Dict[str, Any]:
    return {
        "raw_text": raw_text,
        "kind": kind,
        "changes": changes,
        "reason": reason,
    }


def _map_change(change: Dict[str, Any]) -> Dict[str, Any]:
    reference = change["reference"]
    mapped_reference: Dict[str, Any] = {
        "kind": reference["kind"],
        "raw_text": reference["raw_text"],
    }
    if reference["kind"] == "item":
        mapped_reference["item_id"] = reference["item_id"]
    elif reference["kind"] == "rank":
        mapped_reference["rank"] = reference["rank"]
    return {
        "operation": change["operation"],
        "quantity": change["quantity"],
        "reference": mapped_reference,
    }


def _guard_problem(text: str, max_quantity: int, *, allow_visual_descriptions=False) -> Optional[str]:
    if _NEGATIVE_RE.search(text):
        return "数量必须大于 0，请重新说明。"

    for match in _NUMERAL_UNIT_RE.finditer(text):
        token = match.group("num")
        start = match.start()
        if start > 0 and text[start - 1] == "第":
            continue
        if any(character in token for character in "百千万亿"):
            return f"一次最多领取 {max_quantity} 个，请说明更小的数量。"
        value = chinese_number(token)
        if value is None:
            continue
        if value <= 0:
            return "数量必须大于 0，请重新说明。"
        if value > max_quantity:
            return f"一次最多领取 {max_quantity} 个，请说明更小的数量。"

    if any(token in text for token in _FUZZY_TOKENS):
        return "数量不明确，请直接说具体数字，例如“两瓶水”。"
    if re.search(r"不在(?:左边|右边|左侧|右侧)|不像|不是(?:长得像|看起来像|[红橙黄绿蓝紫黑白灰粉棕褐金银]色)", text):
        return "这句包含否定的外观或位置条件，需要进一步确认，不能按正向条件理解。"
    if _COLOR_RE.search(text) and not allow_visual_descriptions:
        return "无法根据颜色确定物品，请直接说物品名称，例如“可乐”或“水”。"
    if any(token in text for token in _DESTINATION_TOKENS):
        return "目前只支持把物品递给你，不支持指定放置位置。请直接说物品和数量。"
    if any(token in text for token in _UNSUPPORTED_TOKENS):
        return "这句话包含暂不支持的操作，我只处理物品递送。请直接说物品和数量。"
    return None


def _split_unknown(
    changes: List[Dict[str, Any]],
    legacy_changes: List[Dict[str, Any]],
    parser: UtteranceParser,
    aliases: Tuple[str, ...],
) -> Tuple[List[Dict[str, Any]], List[str]]:
    kept: List[Dict[str, Any]] = []
    unknown: List[str] = []
    for change, legacy in zip(changes, legacy_changes):
        reference = legacy["reference"]
        if reference["kind"] in ("item", "pointing"):
            residual = _residual_unknown(reference["raw_text"], parser, aliases)
            if residual:
                if residual not in unknown:
                    unknown.append(residual)
                continue
        kept.append(change)
    return kept, unknown


def _residual_unknown(text: str, parser: UtteranceParser, aliases: Tuple[str, ...]) -> str:
    # Remove amounts before aliases such as 瓶水; otherwise 一瓶水 leaves 一.
    remaining = parser._qty_re.sub("", text)
    remaining = re.sub(r"这个|那个|这款|那款|这瓶|那瓶|这份|那份", "", remaining)
    remaining = _SPATIAL_RE.sub("", remaining)
    for alias in aliases:
        remaining = remaining.replace(alias, "")
    remaining = parser._unknown_residual(remaining)
    for token in _EXTRA_FILLERS:
        remaining = remaining.replace(token, "")
    return re.sub(r"[\s。，,！!？?、的]+", "", remaining)
