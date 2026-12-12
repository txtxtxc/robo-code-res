"""情境表：把「现场正在发生什么」翻译成「屏上该摆什么表情、说什么话」。

调度层拿到语音理解结果与视觉返还后，不再逐处硬写文案，而是报一个情境名，
由这张表统一决定状态、表情与文字。表里的表情沿用约定的那几个：

    -_- 待机 / (*^ω^*) 开心 / (≧∇≦) 专注 / (＾ω＾) 说话 / O_o 困惑 / (-.-)zzZ 睡眠

文字受屏宽约束（state.MAX_HEADLINE_LEN / MAX_NOTE_LEN），这里写的都留了余量。
底色恒黑，这里只给表情与文字，不涉及任何色块。
"""

IDLE_FACE = "-_-"
HAPPY_FACE = "(*^ω^*)"
FOCUS_FACE = "(≧∇≦)"
SPEAK_FACE = "(＾ω＾)"
CONFUSED_FACE = "O_o"
SLEEP_FACE = "(-.-)zzZ"

# 用户约定：漏拿 / 错拿时切困惑表情并说这句
REASK = "可能我没有听清楚，能再说一遍吗"

# 情境名 -> 屏面。state 是屏显状态机的五态之一；face 为空表示沿用该状态的推导。
SCENES = {
    "idle": {
        "state": "idle", "face": IDLE_FACE, "headline": "", "note": "",
        "why": "无人，常住平静",
    },
    "sleep": {
        "state": "idle", "face": SLEEP_FACE, "headline": "需要时叫我", "note": "",
        "why": "长时间无人，屏面待机",
    },
    "guest": {
        "state": "guest", "face": HAPPY_FACE, "headline": "您好，需要什么请讲", "note": "",
        "why": "识别到客人",
    },
    "listening": {
        "state": "guest", "face": SPEAK_FACE, "headline": "我在听，您说", "note": "",
        "why": "检测到人声，正在转写",
    },
    "waiting_vision": {
        "state": "guest", "face": FOCUS_FACE, "headline": "我看一下您指的是哪一款",
        "note": "请保持指向",
        "why": "语音有指代，等视觉返还目标",
    },
    "pointed": {
        "state": "guest", "face": FOCUS_FACE, "headline": "", "note": "我看清您指的那一款了",
        "why": "视觉返还 unique，追问句由 links 现算（要带上认出的品名）",
    },
    "confirm": {
        "state": "confirm", "face": HAPPY_FACE, "headline": "", "note": "",
        "why": "清单复述，文案由订单内容现算",
    },
    "executing": {
        "state": "executing", "face": FOCUS_FACE, "headline": "好的，马上为您取", "note": "",
        "why": "确认通过，进入执行",
    },
    "unclear": {
        "state": "error", "face": CONFUSED_FACE, "headline": REASK, "note": "",
        "why": "没听清 / 转写为空",
    },
    "miss": {
        "state": "error", "face": CONFUSED_FACE, "headline": REASK, "note": "",
        "why": "用户回答漏拿",
    },
    "wrong": {
        "state": "error", "face": CONFUSED_FACE, "headline": REASK, "note": "",
        "why": "用户回答错拿 / 理解偏差",
    },
    "ambiguous_point": {
        "state": "error", "face": CONFUSED_FACE, "headline": "您指的是哪一款？再说个名字也行",
        "note": "两件证据太接近，不猜",
        "why": "视觉返还 ambiguous",
    },
    "no_point": {
        "state": "error", "face": CONFUSED_FACE, "headline": "麻烦指一下要哪一款",
        "note": "画面里没看到手",
        "why": "视觉返还 unknown",
    },
    "camera_fault": {
        "state": "error", "face": CONFUSED_FACE, "headline": "视觉暂时用不了，直接说品类也行",
        "note": "相机或定位故障",
        "why": "视觉返还 error（不能当成「没有物品」）",
    },
    "stock_empty": {
        "state": "error", "face": CONFUSED_FACE, "headline": "这款已经空了，换一个好吗",
        "note": "",
        "why": "所选料位已空",
    },
    "clarify": {
        "state": "error", "face": CONFUSED_FACE, "headline": "", "note": "请补充或改正，我再确认一次",
        "why": "语言侧要求澄清，追问句由 clarification 提供",
    },
    "cancelled": {
        "state": "guest", "face": HAPPY_FACE, "headline": "好的，那您还需要别的吗", "note": "",
        "why": "用户取消本轮需求",
    },
    "ignored": {
        "state": "guest", "face": IDLE_FACE, "headline": "我没听出要拿什么", "note": "",
        "why": "转写里没有任务",
    },
    "asr_failed": {
        "state": "error", "face": CONFUSED_FACE, "headline": REASK, "note": "识别服务异常",
        "why": "ASR / 理解链路失败",
    },
    "done": {
        "state": "idle", "face": HAPPY_FACE, "headline": "给您，慢走", "note": "",
        "why": "交付完成",
    },
}

# 视觉四态 -> 情境（联动说明：unknown 不许猜，error 不能当成「没识别到物品」）
VISION_SCENES = {
    "unique": None,
    "ambiguous": "ambiguous_point",
    "unknown": "no_point",
    "error": "camera_fault",
}

# 语音理解状态 -> 情境
VOICE_SCENES = {
    "waiting_vision": "waiting_vision",
    "clarifying": "clarify",
    "cancelled": "cancelled",
    "ignored": "ignored",
    "failed": "asr_failed",
}

# 用户口头反馈关键词。只有一轮确认窗口开着时才生效（联动说明 §9）。
AFFIRM_WORDS = ("对", "对的", "是", "是的", "好", "好的", "嗯", "可以", "没问题",
                "确认", "就这样", "没错", "ok", "OK")
DENY_WORDS = ("不对", "不是", "不要", "错", "错了", "不不", "取消", "算了", "别")
MISS_WORDS = ("漏", "少拿", "少给", "没拿", "没给", "还差", "没给我")
WRONG_WORDS = ("拿错", "错拿", "不是这个", "要错", "搞错", "给错")

# 品类别名：视觉只回品牌名，这里把它并到协议里的 item_id 上。
ITEM_ALIASES = {
    "water": ("water", "瓶装水", "水", "矿泉水", "纯净水"),
    "coke": ("coke", "可乐"),
    "sprite": ("sprite", "雪碧"),
    "fanta": ("fanta", "芬达"),
    "paper": ("paper", "宣传资料", "资料", "宣传册", "手册", "传单", "折页"),
    "souvenir": ("souvenir", "纪念品", "伴手礼", "礼品", "公仔", "玩偶", "冰箱贴"),
}

_ALIAS_LOOKUP = {}
for _item_id, _names in ITEM_ALIASES.items():
    for _name in _names:
        _ALIAS_LOOKUP[_name] = _item_id


def scene_names():
    return tuple(SCENES)


def get_scene(name):
    """返回情境的副本；未知名字返回 None，交给调用方决定怎么报错。"""
    entry = SCENES.get(name)
    return dict(entry) if entry else None


def item_id_for(name):
    """把「雪碧 / 瓶装水 / 纪念品」这类说法归到协议 item_id。认不出返回 None。"""
    if not name:
        return None
    text = str(name).strip()
    if text in _ALIAS_LOOKUP:
        return _ALIAS_LOOKUP[text]
    for alias, item_id in _ALIAS_LOOKUP.items():
        if len(alias) >= 2 and alias in text:
            return item_id
    return None


def matched_words(text, words):
    """返回文本里命中的关键词，按出现先后排。"""
    if not text:
        return []
    body = str(text)
    hits = [w for w in words if w and w in body]
    hits.sort(key=lambda w: body.find(w))
    return hits


def answer_kind(text):
    """把一句口头反馈归成 confirm / deny / miss / wrong / none。

    先判否定与漏拿，再判肯定：「不对」里含「对」，反过来会读错。
    """
    if not text:
        return "none"
    body = str(text).strip()
    if matched_words(body, WRONG_WORDS):
        return "wrong"
    if matched_words(body, MISS_WORDS):
        return "miss"
    if matched_words(body, DENY_WORDS):
        return "deny"
    if matched_words(body, AFFIRM_WORDS):
        return "confirm"
    return "none"
