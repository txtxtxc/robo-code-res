"""zhike.language.parser —— 离线规则意图解析。

本模块只对访客话语提出"解释"（Intent），不修改订单。订单版本、确认窗口、
已交付数量和库存由版块四的调度层唯一维护。

离线规则明确能识别的句型（超出范围一律要求澄清，不猜测）：

1. 品类 + 数量 + 单位：``两瓶水``、``纸一份``、``水 2 瓶``
2. 数量 + 单位（品类由 catalog.unit_aliases 唯一推断）：``再来两份``
3. 数量 + 类别（省略单位）：``水两瓶``、``纪念品两个``
4. 增加：``再加``/``再要``/``还要``/``增加``/``多要``/``再来`
5. 设置或修改：``改成``/``换成``/``改为``/``变成``/``调整为``/``改到`
6. 取消单类：``水不要了``、``纪念品不要``、``这个不要了``
7. 句中修正：``水不要两瓶，要一瓶``（最终只要一瓶）
8. 指向：``这个``/``那个``/``它``……；序号：``从我左边第二个``
9. 确认：``OK``/``对``/``好的``……，且仅当 context.pending_confirmation 处于
   有效窗口、order_version 一致时生效
10. 整单取消：``取消本次领取`` 等
11. 停止类词：只给出提示，紧急停止必须由调度层在原始输入入口独立处理

注意：单位推断（份→paper、个→souvenir、瓶→water）是初始调试约定，来自样例
catalog；真机上仍需要人工确认后才可作为业务规则。
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = "1.0"

# 公共协议 1.0 固定的物品编号；语言层与模型输出都不得引入新编号。
KNOWN_ITEM_IDS = ("paper", "souvenir", "water")

# 兜底单位：即使 catalog 没有配置，也不会把"两瓶"当成未知内容。
_FALLBACK_UNITS = ("份", "张", "套", "本", "个", "只", "件", "瓶")

_CN_DIGITS = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "俩": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}

_NUM_PATTERN = r"(?:\d{1,2}|[零〇一二两俩三四五六七八九十]{1,3})"

_RANK_RE = re.compile(
    r"第\s*(?P<num>" + _NUM_PATTERN + r")\s*(?:个|位|瓶|份|件|只|张|盒|包|袋|套|本|台)"
)
_SIDE_RIGHT_RE = re.compile(r"(?:右边|右侧|右面|右手边)")
_PERSPECTIVE_RE = re.compile(r"你(?:的)?(?:左边|右侧|左面|右面|左手边|右手边)")

_CLAUSE_SPLIT_RE = re.compile(r"[，,。；;！!、\n]|以及|还有|和|跟")

_ACCEPT_WORDS = (
    "ok",
    "okay",
    "好的",
    "好",
    "好嘞",
    "好吧",
    "对的",
    "对",
    "是",
    "是的",
    "可以",
    "行",
    "行吧",
    "没问题",
    "确认",
    "确定",
    "没错",
    "嗯",
    "就这么办",
    "就这样",
)
_REJECT_WORDS = ("不对", "不是", "不行", "错了", "不对吧", "没对", "不要这样")
_NEG_TOKENS = (
    "不要了",
    "不需要了",
    "不用了",
    "不要",
    "不需要",
    "不用",
    "别要",
    "别拿",
    "别给",
    "去掉",
    "撤掉",
    "取消",
    "不领",
    "别",
)
_ADD_TOKENS = ("再加", "再要", "还要", "增加", "多要", "再来", "再多")
_SET_TOKENS = ("改成", "换成", "改为", "变成", "调整为", "改到", "调成")
_POINT_TOKENS = (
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
)
_STOP_TOKENS = (
    "停一下",
    "停下来",
    "停止",
    "急停",
    "紧急停止",
    "别动",
    "暂停",
    "终止",
)
_CANCEL_PHRASES = (
    "取消本次领取",
    "取消这单",
    "取消订单",
    "取消领取",
    "取消本次",
    "取消全部",
    "不领了",
    "不办了",
    "算了不领",
)
_GREETING_WORDS = ("你好", "您好", "嗨", "hi", "hello", "在吗")
_ORDER_VERBS = ("要", "拿", "取", "来", "给", "领", "需要")

# 单位推断（如"再来两份"→paper）只允许出现在这些功能词之外没有其他内容的句子里。
# 残留实词（如"面包"）必须触发澄清，禁止悄悄映射成近似品类（规则 8）。
_FILLER_TOKENS = sorted(
    {
        "调整为",
        "不需要了",
        "不要了",
        "不用了",
        "我不要",
        "请问",
        "麻烦",
        "帮我",
        "给我",
        "我想",
        "我要",
        "再来",
        "再要",
        "还要",
        "增加",
        "多要",
        "改成",
        "换成",
        "改为",
        "变成",
        "改到",
        "调成",
        "取消",
        "去掉",
        "撤掉",
        "需要",
        "不需要",
        "不要",
        "不用",
        "别要",
        "别拿",
        "别给",
        "就要",
        "只要",
        "也要",
        "可以",
        "谢谢",
        "你好",
        "请",
        "我",
        "你",
        "他",
        "她",
        "来",
        "要",
        "拿",
        "取",
        "给",
        "领",
        "再",
        "加",
        "还",
        "也",
        "就",
        "了",
        "的",
        "吧",
        "呢",
        "啊",
        "呀",
        "嗯",
        "好",
        "行",
        "多",
        "别",
    },
    key=len,
    reverse=True,
)

# 问询判定只覆盖活动资料能回答的领域，避免把"能拿两瓶水吗"误判成问答。
_QUESTION_HINTS = (
    "几点",
    "什么时候",
    "什么时间",
    "多久",
    "在哪",
    "哪里",
    "哪儿",
    "怎么走",
    "怎么去",
    "怎么参加",
    "怎么报名",
    "路线",
    "流程",
    "停车",
    "停车场",
    "入口",
    "出口",
    "报名",
    "讲座",
    "展区",
    "展位",
    "开放日",
    "接待台",
    "需要带",
    "有什么",
    "有哪些",
    "参与",
)

_FULLWIDTH_DIGITS = {0xFF10 + i: ord(str(i)) for i in range(10)}


class CatalogError(RuntimeError):
    """catalog 文件缺失或结构非法。"""


class IntentValidationError(ValueError):
    """意图消息不符合公共协议 1.0。"""


def chinese_number(token: str) -> Optional[int]:
    """把 ``12``/``十``/``十二``/``二十``/``两`` 等数量词转成整数。

    无法解释时返回 None；调用方必须澄清，不得猜测。
    """
    if not isinstance(token, str):
        return None
    token = token.strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if "十" in token:
        if token.count("十") > 1:
            return None
        head, _, tail = token.partition("十")
        tens = 1 if head == "" else _CN_DIGITS.get(head)
        ones = 0 if tail == "" else _CN_DIGITS.get(tail)
        if tens is None or ones is None:
            return None
        return tens * 10 + ones
    if len(token) == 1:
        return _CN_DIGITS.get(token)
    return None


def load_json_file(path: str, label: str) -> Any:
    """读取 UTF-8 JSON，失败时给出带标签的错误（不泄露凭据）。"""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise CatalogError(f"{label}_NOT_FOUND: {path}") from exc
    except json.JSONDecodeError as exc:
        raise CatalogError(f"{label}_INVALID_JSON: {path}: {exc.msg}") from exc
    except OSError as exc:
        raise CatalogError(f"{label}_READ_FAILED: {path}: {exc.strerror}") from exc


class ItemCatalog:
    """物品词表：名称、别名、单位与类别。"""

    def __init__(self, data: Dict[str, Any]):
        if not isinstance(data, dict):
            raise CatalogError("CATALOG_INVALID: 顶层必须是对象")
        items = data.get("items")
        if not isinstance(items, list) or not items:
            raise CatalogError("CATALOG_INVALID: items 必须是非空列表")

        self.items: List[Dict[str, Any]] = []
        self.item_by_id: Dict[str, Dict[str, Any]] = {}
        self._alias_index: List[Tuple[str, str]] = []
        self._unit_index: Dict[str, set] = {}

        for raw in items:
            if not isinstance(raw, dict):
                raise CatalogError("CATALOG_INVALID: 每个 item 必须是对象")
            item_id = raw.get("item_id")
            if not isinstance(item_id, str) or not item_id.strip():
                raise CatalogError("CATALOG_INVALID: item_id 必须是非空字符串")
            if item_id in self.item_by_id:
                raise CatalogError(f"CATALOG_INVALID: item_id 重复 {item_id}")
            names = raw.get("names")
            if not isinstance(names, list) or not names:
                raise CatalogError(f"CATALOG_INVALID: {item_id} 缺少 names")
            clean_names: List[str] = []
            for name in names:
                if not isinstance(name, str) or not name.strip():
                    raise CatalogError(f"CATALOG_INVALID: {item_id} 的别名非法")
                clean_names.append(name.strip())
            display_name = raw.get("display_name") or clean_names[0]
            unit = raw.get("unit") or ""
            unit_aliases = raw.get("unit_aliases") or []
            if not isinstance(unit_aliases, list):
                raise CatalogError(f"CATALOG_INVALID: {item_id} 的 unit_aliases 必须是列表")
            item = {
                "item_id": item_id,
                "display_name": str(display_name),
                "names": clean_names,
                "unit": str(unit),
                "unit_aliases": [str(u).strip() for u in unit_aliases if str(u).strip()],
            }
            self.items.append(item)
            self.item_by_id[item_id] = item
            for name in clean_names:
                self._alias_index.append((name, item_id))
            for alias in list(item["unit_aliases"]) + ([item["unit"]] if item["unit"] else []):
                self._unit_index.setdefault(alias, set()).add(item_id)

        seen: Dict[str, str] = {}
        for name, item_id in self._alias_index:
            if name in seen and seen[name] != item_id:
                raise CatalogError(
                    f"CATALOG_INVALID: 别名 {name} 同时映射到 {seen[name]} 和 {item_id}"
                )
            seen[name] = item_id
        self._alias_index.sort(key=lambda pair: len(pair[0]), reverse=True)

    # -- 查询 ---------------------------------------------------------
    def units(self) -> List[str]:
        return list(self._unit_index.keys())

    def resolve_unit(self, unit: str) -> Optional[str]:
        """单位只映射到唯一品类时返回 item_id，否则 None。"""
        candidates = self._unit_index.get(unit)
        if candidates and len(candidates) == 1:
            return next(iter(candidates))
        return None

    def match_items(self, text: str) -> List[str]:
        """按最长别名优先、互不重叠地匹配，返回出现顺序去重的 item_id 列表。"""
        covered = [False] * len(text)
        hits: List[Tuple[int, str]] = []
        for name, item_id in self._alias_index:
            start = 0
            while True:
                pos = text.find(name, start)
                if pos < 0:
                    break
                end = pos + len(name)
                if not any(covered[pos:end]):
                    hits.append((pos, item_id))
                    for index in range(pos, end):
                        covered[index] = True
                start = pos + 1
        ordered: List[str] = []
        for _, item_id in sorted(hits, key=lambda pair: pair[0]):
            if item_id not in ordered:
                ordered.append(item_id)
        return ordered

    def display_name(self, item_id: str) -> str:
        item = self.item_by_id.get(item_id)
        return item["display_name"] if item else item_id

    def known_names_text(self) -> str:
        return "、".join(item["display_name"] for item in self.items)


# ---------------------------------------------------------------------------
# 公共协议 1.0 的子集校验
# 说明：这不是公共协议文件本身（zhike/protocol.py 由版块四交付）。这里只校验
# 本模块产出的 Intent / Reference，用于保证离线规则与模型输出都不会越界。
# ---------------------------------------------------------------------------

def _require_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise IntentValidationError(f"{field} 必须是非空字符串")
    return value


def _require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise IntentValidationError(f"{field} 必须是布尔值")
    return value


def _require_count(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise IntentValidationError(f"{field} 必须是整数")
    if value < 0:
        raise IntentValidationError(f"{field} 不能为负")
    return value


def validate_reference(reference: Any) -> None:
    if not isinstance(reference, dict):
        raise IntentValidationError("reference 必须是对象")
    kind = reference.get("kind")
    if kind not in ("item", "rank", "pointing", "unresolved"):
        raise IntentValidationError(f"reference.kind 非法: {kind!r}")
    item_id = reference.get("item_id")
    if item_id is not None:
        _require_id(item_id, "reference.item_id")
        if item_id not in KNOWN_ITEM_IDS:
            raise IntentValidationError(f"item_id 必须是协议固定编号 {KNOWN_ITEM_IDS}，收到 {item_id!r}")
    rank = reference.get("rank")
    if rank is not None:
        _require_count(rank, "reference.rank")
        if rank < 1:
            raise IntentValidationError("reference.rank 从 1 开始")
    if reference.get("perspective") != "visitor":
        raise IntentValidationError("reference.perspective 固定为 visitor")
    _require_id(reference.get("raw_text"), "reference.raw_text")

    if kind == "item":
        if item_id is None:
            raise IntentValidationError("kind=item 时 item_id 必填")
        if rank is not None:
            raise IntentValidationError("kind=item 时 rank 必须为 null")
    elif kind == "rank":
        if rank is None:
            raise IntentValidationError("kind=rank 时 rank 必填")
        if item_id is not None:
            raise IntentValidationError("kind=rank 时 item_id 必须为 null")
    else:
        if item_id is not None or rank is not None:
            raise IntentValidationError(f"kind={kind} 时 item_id/rank 必须为 null")


def validate_intent(intent: Any) -> None:
    """严格校验 Intent 必填字段、枚举与条件约束。不符合时抛 ValueError。"""
    if not isinstance(intent, dict):
        raise IntentValidationError("Intent 必须是对象")
    if intent.get("schema_version") != SCHEMA_VERSION:
        raise IntentValidationError("schema_version 必须为 \"1.0\"")
    _require_id(intent.get("session_id"), "session_id")
    _require_id(intent.get("turn_id"), "turn_id")
    _require_count(intent.get("order_version"), "order_version")
    _require_count(intent.get("ts_ms"), "ts_ms")

    changes = intent.get("changes")
    if not isinstance(changes, list):
        raise IntentValidationError("changes 必须是列表")
    for index, change in enumerate(changes):
        if not isinstance(change, dict):
            raise IntentValidationError(f"changes[{index}] 必须是对象")
        operation = change.get("operation")
        if operation not in ("set_quantity", "add_quantity", "remove_item"):
            raise IntentValidationError(f"changes[{index}].operation 非法: {operation!r}")
        validate_reference(change.get("reference"))
        quantity = change.get("quantity")
        if operation == "remove_item":
            if quantity is not None:
                raise IntentValidationError("remove_item 的 quantity 必须为 null")
        else:
            if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
                raise IntentValidationError("set/add 的 quantity 必须是正整数")
            if change["reference"]["kind"] == "unresolved":
                raise IntentValidationError("未解析的 reference 不能直接产生数量变化")

    confirmation = intent.get("confirmation")
    if confirmation not in ("accept", "reject", None):
        raise IntentValidationError(f"confirmation 非法: {confirmation!r}")
    confirmation_id = intent.get("confirmation_id")
    if confirmation is None:
        if confirmation_id is not None:
            raise IntentValidationError("confirmation 为空时 confirmation_id 必须为 null")
    else:
        _require_id(confirmation_id, "confirmation_id")

    _require_bool(intent.get("cancel_order"), "cancel_order")
    question = intent.get("question")
    if question is not None:
        _require_id(question, "question")
    needs = _require_bool(intent.get("needs_clarification"), "needs_clarification")
    clarification = intent.get("clarification_text")
    if clarification is not None:
        _require_id(clarification, "clarification_text")
    if needs and clarification is None:
        raise IntentValidationError("needs_clarification=true 时必须给出 clarification_text")


def validate_pending(pending: Any) -> None:
    """校验 Context.pending_confirmation 的嵌套结构。"""
    if not isinstance(pending, dict):
        raise ValueError("pending_confirmation 必须是对象或 null")
    _require_id(pending.get("id"), "pending_confirmation.id")
    if pending.get("purpose") not in ("order", "pickup"):
        raise ValueError("pending_confirmation.purpose 只能是 order 或 pickup")
    _require_count(pending.get("order_version"), "pending_confirmation.order_version")
    _require_count(pending.get("opened_at_ms"), "pending_confirmation.opened_at_ms")
    _require_count(pending.get("expires_at_ms"), "pending_confirmation.expires_at_ms")
    if pending["expires_at_ms"] < pending["opened_at_ms"]:
        raise ValueError("pending_confirmation.expires_at_ms 不能早于 opened_at_ms")


class UtteranceParser:
    """把一条访客文本解释成 Intent（普通字典）。

    ``last_item_id`` 是上一轮已经明确过、且本句主语省略时的候选品类提示，
    由 LanguageService 按 session 维护；它不是公共协议字段。
    """

    def __init__(self, catalog: ItemCatalog, options: Optional[Dict[str, Any]] = None):
        if not isinstance(catalog, ItemCatalog):
            raise ValueError("catalog 必须是 ItemCatalog")
        self.catalog = catalog
        options = dict(options or {})
        try:
            self.default_quantity = int(options.get("default_quantity", 1))
            self.max_quantity = int(options.get("max_quantity_per_item", 5))
        except (TypeError, ValueError) as exc:
            raise ValueError("default_quantity / max_quantity_per_item 必须是整数") from exc
        if self.default_quantity < 1 or self.max_quantity < 1:
            raise ValueError("default_quantity 与 max_quantity_per_item 必须为正整数")
        units = set(catalog.units()) | set(_FALLBACK_UNITS)
        unit_alt = "|".join(re.escape(unit) for unit in sorted(units, key=len, reverse=True))
        self._qty_re = re.compile(r"(?P<num>" + _NUM_PATTERN + r")\s*(?P<unit>" + unit_alt + r")")

    # -- 入口 ---------------------------------------------------------
    def parse(
        self,
        text: str,
        context: Dict[str, Any],
        last_item_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not isinstance(text, str):
            raise ValueError("text 必须是字符串")
        cleaned = text.translate(_FULLWIDTH_DIGITS).strip()
        if not cleaned:
            raise ValueError("text 不能为空")
        ctx = self._normalise_context(context)
        intent = {
            "schema_version": SCHEMA_VERSION,
            "session_id": ctx["session_id"],
            "turn_id": ctx["turn_id"],
            "order_version": ctx["order_version"],
            "ts_ms": ctx["now_ms"],
            "changes": [],
            "confirmation": None,
            "confirmation_id": None,
            "cancel_order": False,
            "question": None,
            "needs_clarification": False,
            "clarification_text": None,
        }

        # 1) 安全停止类词只提示，绝不当成订单动作。
        if self._contains(cleaned, _STOP_TOKENS):
            intent["clarification_text"] = (
                "检测到停止类请求。停止必须走调度层独立的停止通道；"
                "本解释结果不包含任何物理动作，请按现场确认的停止流程处理。"
            )
            return self._finish(intent)

        # 2) 整单取消。
        if self._contains(cleaned, _CANCEL_PHRASES) or cleaned in ("取消", "取消吧", "全部取消"):
            intent["cancel_order"] = True
            return self._finish(intent)

        head, rest = self._split_head(cleaned)
        decoded = self._decode_head(head)
        confirmation = confirmation_id = None
        window_problem = None
        if decoded in ("accept", "reject"):
            confirmation, confirmation_id, window_problem = self._detect_confirmation(decoded, ctx)
            body = rest
        else:
            body = cleaned

        clauses = [part.strip() for part in _CLAUSE_SPLIT_RE.split(body) if part.strip()]
        question_clauses: List[str] = []
        order_clauses: List[str] = []
        for clause in clauses:
            if self._looks_question(clause):
                question_clauses.append(clause)
            else:
                order_clauses.append(clause)

        changes: List[Dict[str, Any]] = []
        negated_quantities: Dict[str, int] = {}
        decided_items: set = set()
        clarifications: List[str] = []

        for clause in order_clauses:
            result = self._parse_clause(clause, last_item_id)
            if result is None:
                continue
            kind = result["kind"]
            if kind == "clarify":
                clarifications.append(result["text"])
                continue
            if kind == "negated_quantity":
                negated_quantities[result["item_id"]] = result["quantity"]
                continue
            reference = result["reference"]
            operation = result["operation"]
            if operation in ("set_quantity", "remove_item") and reference["kind"] == "item":
                changes = [
                    change
                    for change in changes
                    if not (
                        change["reference"]["kind"] == "item"
                        and change["reference"]["item_id"] == reference["item_id"]
                    )
                ]
            if reference["kind"] == "item":
                decided_items.add(reference["item_id"])
                if operation != "remove_item":
                    # Later clauses may omit the item: "拿一瓶水，再拿一瓶".
                    last_item_id = reference["item_id"]
            changes.append(
                {"operation": operation, "reference": reference, "quantity": result["quantity"]}
            )

        for item_id in negated_quantities:
            if item_id in decided_items:
                continue
            changes = [
                change
                for change in changes
                if not (
                    change["reference"]["kind"] == "item"
                    and change["reference"]["item_id"] == item_id
                )
            ]
            clarifications.append(
                f"“{self.catalog.display_name(item_id)}”是要取消，还是改成其他数量？"
            )

        question: Optional[str] = None
        if question_clauses:
            question = question_clauses[0]
        elif not changes and not clarifications and cleaned.rstrip().endswith(("？", "?")):
            question = cleaned

        if window_problem is not None and not changes:
            clarifications.append(window_problem)

        intent["changes"] = changes
        intent["confirmation"] = confirmation
        intent["confirmation_id"] = confirmation_id
        intent["question"] = question

        if clarifications:
            intent["needs_clarification"] = True
            intent["clarification_text"] = "；".join(clarifications)
        elif not changes and question is None and confirmation is None and not intent["cancel_order"]:
            message = self._fallback_message(cleaned)
            intent["needs_clarification"] = True
            intent["clarification_text"] = message

        return self._finish(intent)

    # -- 确认 ---------------------------------------------------------
    def _detect_confirmation(self, decoded: str, ctx: Dict[str, Any]):
        pending = ctx.get("pending_confirmation")
        if pending is None:
            return None, None, "当前没有等待确认的清单，请先说明需要的物品和数量。"
        if ctx["order_version"] != pending["order_version"]:
            return None, None, "清单已更新，请按最新清单重新确认。"
        if ctx["now_ms"] > pending["expires_at_ms"]:
            return None, None, "确认窗口已过期，请重新确认本次清单。"
        return ("accept" if decoded == "accept" else "reject"), pending["id"], None

    # -- 子句解析 -----------------------------------------------------
    def _parse_clause(self, clause: str, last_item_id: Optional[str]) -> Optional[Dict[str, Any]]:
        text = clause.strip()
        if not text:
            return None
        stripped = text.rstrip("。！!.")
        if stripped.endswith(("吗", "吗？", "吗?")) and not self._looks_question(stripped):
            return {
                "kind": "clarify",
                "text": "这句话我不确定是询问还是领取需求。若要领取，请直接说品类和数量，"
                "例如“水两瓶”；若是活动问题，请换一种问法，我会查资料或请工作人员确认。",
            }
        if _PERSPECTIVE_RE.search(text):
            return {
                "kind": "clarify",
                "text": "无法把机器人自身的左右直接当成你的左右。请说“从我左边数第二个”，或直接说物品名称。",
            }
        rank_match = _RANK_RE.search(text)
        if rank_match and _SIDE_RIGHT_RE.search(text):
            return {
                "kind": "clarify",
                "text": "序号默认按访客视角从左边数。请说“从我左边第二个”，或直接说物品名称。",
            }
        neg = self._find_token(text, _NEG_TOKENS)
        add = self._contains(text, _ADD_TOKENS)
        explicit_set = self._contains(text, _SET_TOKENS)
        pointing = self._contains(text, _POINT_TOKENS)
        item_ids = self.catalog.match_items(text)
        # "第二个" 里的数词属于序号，不能被再次当成数量。
        qty_text = text
        if rank_match is not None:
            qty_text = text[: rank_match.start()] + text[rank_match.end() :]
        quantity, unit, quantity_error = self._extract_quantity(qty_text)
        if quantity_error is not None:
            return {"kind": "clarify", "text": quantity_error}

        reference: Optional[Dict[str, Any]] = None
        if rank_match is not None:
            rank = chinese_number(rank_match.group("num"))
            if rank is None or rank < 1:
                return {"kind": "clarify", "text": "序号无法识别，请说明从访客左边数第几个。"}
            reference = {
                "kind": "rank",
                "item_id": None,
                "rank": rank,
                "perspective": "visitor",
                "raw_text": text,
            }
        elif item_ids:
            if len(item_ids) > 1:
                return {
                    "kind": "clarify",
                    "text": "这句话提到了多种物品，请分开说明各自的品类和数量。",
                }
            reference = {
                "kind": "item",
                "item_id": item_ids[0],
                "rank": None,
                "perspective": "visitor",
                "raw_text": text,
            }
        elif pointing:
            reference = {
                "kind": "pointing",
                "item_id": None,
                "rank": None,
                "perspective": "visitor",
                "raw_text": text,
            }
        elif quantity is not None and unit is not None and self.catalog.resolve_unit(unit):
            residual = self._unknown_residual(text)
            if residual:
                return {
                    "kind": "clarify",
                    "text": (
                        f"没有识别到物品“{residual}”。目前支持{self.catalog.known_names_text()}，"
                        "不会把它猜测成其他品类。"
                    ),
                }
            reference = {
                "kind": "item",
                "item_id": self.catalog.resolve_unit(unit),
                "rank": None,
                "perspective": "visitor",
                "raw_text": text,
            }
        elif last_item_id and last_item_id in self.catalog.item_by_id and quantity is not None:
            residual = self._unknown_residual(text)
            if residual:
                return {
                    "kind": "clarify",
                    "text": (
                        f"没有识别到物品“{residual}”。目前支持{self.catalog.known_names_text()}，"
                        "不会把它猜测成其他品类。"
                    ),
                }
            reference = {
                "kind": "item",
                "item_id": last_item_id,
                "rank": None,
                "perspective": "visitor",
                "raw_text": text,
            }

        if reference is None:
            if neg is not None:
                return {"kind": "clarify", "text": "请说明不要的是哪一类物品。"}
            if quantity is not None or self._contains(text, _ORDER_VERBS):
                return {
                    "kind": "clarify",
                    "text": (
                        f"没有识别到物品。目前支持{self.catalog.known_names_text()}，"
                        "请说明品类和数量。"
                    ),
                }
            return None

        if neg is not None:
            if quantity is not None:
                if reference["kind"] != "item":
                    return {
                        "kind": "clarify",
                        "text": "请用物品名称加数量说明取消，例如“水不要两瓶”。",
                    }
                return {
                    "kind": "negated_quantity",
                    "item_id": reference["item_id"],
                    "quantity": quantity,
                }
            return {
                "kind": "change",
                "operation": "remove_item",
                "reference": reference,
                "quantity": None,
            }

        amount = self.default_quantity if quantity is None else quantity
        operation = "add_quantity" if (add and not explicit_set) else "set_quantity"
        return {"kind": "change", "operation": operation, "reference": reference, "quantity": amount}

    def _unknown_residual(self, text: str) -> str:
        """去掉数量短语与已知功能词后剩下的实词；非空即表示出现词表外物品。"""
        remaining = self._qty_re.sub("", text)
        for token in _FILLER_TOKENS:
            remaining = remaining.replace(token, "")
        remaining = re.sub(r"[\s。，,！!？?、的]+", "", remaining)
        return remaining

    def _extract_quantity(self, text: str):
        matches = list(self._qty_re.finditer(text))
        if not matches:
            return None, None, None
        match = matches[-1]
        unit = match.group("unit")
        amount = chinese_number(match.group("num"))
        if amount is None:
            return None, unit, "数量没有识别出来，请直接说数字，例如“两瓶水”。"
        if amount <= 0:
            return None, unit, "数量必须大于 0，请重新说明。"
        if amount > self.max_quantity:
            return None, unit, f"一次最多领取 {self.max_quantity} {unit}，请确认数量。"
        return amount, unit, None

    # -- 工具 ---------------------------------------------------------
    @staticmethod
    def _split_head(text: str):
        match = re.search(r"[，,。；;！!]", text)
        if match:
            return text[: match.start()].strip(), text[match.end():].strip()
        if " " in text:
            head, _, rest = text.partition(" ")
            if UtteranceParser._decode_head(head) in ("accept", "reject"):
                return head.strip(), rest.strip()
        return text.strip(), ""

    @staticmethod
    def _decode_head(head: str) -> str:
        normalized = head.strip().strip("。！!？?，,、 ").lower()
        normalized = normalized.replace(" ", "")
        if normalized in _ACCEPT_WORDS:
            return "accept"
        if normalized in _REJECT_WORDS:
            return "reject"
        return ""

    @staticmethod
    def _contains(text: str, tokens: Sequence[str]) -> bool:
        return any(token in text for token in tokens)

    @staticmethod
    def _find_token(text: str, tokens: Sequence[str]) -> Optional[str]:
        for token in tokens:
            if token in text:
                return token
        return None

    @staticmethod
    def _looks_question(clause: str) -> bool:
        return any(hint in clause for hint in _QUESTION_HINTS)

    def _fallback_message(self, text: str) -> str:
        lowered = text.strip().strip("。！!？?，, ").lower()
        if lowered in _GREETING_WORDS:
            return (
                f"您好，我可以处理{self.catalog.known_names_text()}的领取，"
                "也可以回答活动时间、地点、流程和路线问题。"
            )
        return (
            "没有识别到要办理的物品。可以说“两瓶水”“纸一份”或“从我左边第二个”，"
            "也可以问活动时间、地点、路线等问题。"
        )

    @staticmethod
    def _normalise_context(context: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(context, dict):
            raise ValueError("context 必须是字典")
        session_id = context.get("session_id")
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("context.session_id 必须是非空字符串")
        turn_id = context.get("turn_id") or f"{session_id}-t1"
        if not isinstance(turn_id, str) or not turn_id.strip():
            raise ValueError("context.turn_id 必须是非空字符串")
        order_version = context.get("order_version", 0)
        if (
            isinstance(order_version, bool)
            or not isinstance(order_version, int)
            or order_version < 0
        ):
            raise ValueError("context.order_version 必须是非负整数")
        now_ms = context.get("now_ms")
        if isinstance(now_ms, bool) or not isinstance(now_ms, int) or now_ms < 0:
            raise ValueError("context.now_ms 必须是毫秒时间戳（非负整数）")
        pending = context.get("pending_confirmation")
        if pending is not None:
            validate_pending(pending)
        return {
            "session_id": session_id.strip(),
            "turn_id": turn_id.strip(),
            "order_version": order_version,
            "now_ms": now_ms,
            "pending_confirmation": pending,
        }

    @staticmethod
    def _finish(intent: Dict[str, Any]) -> Dict[str, Any]:
        validate_intent(intent)
        return intent
