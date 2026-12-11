"""拼装“目标—源位置—终止点”任务提示词；只用于预览，不含米制坐标。"""

_ZH_NUM = {1: "一", 2: "两", 3: "三", 4: "四", 5: "五",
           6: "六", 7: "七", 8: "八", 9: "九", 10: "十"}
_EN_NUM = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five",
           6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}
# 演示目录的量词；其他物品退回“个”。
_ZH_UNIT = {"water": "瓶", "coke": "瓶", "sprite": "瓶", "fanta": "瓶",
            "paper": "份", "souvenir": "个"}
_DRINK_IDS = {"water", "coke", "sprite", "fanta"}


def _non_empty(value):
    return isinstance(value, str) and bool(value.strip())


def build_instructions(goal):
    if not isinstance(goal, dict) or goal.get("status") != "task_ready":
        raise ValueError("TASK_NOT_READY")
    item = goal.get("item") or {}
    target = goal.get("target") or {}
    drop = goal.get("drop") or {}
    display_name = item.get("display_name")
    target_id = target.get("target_id")
    source_label = target.get("source_label")
    drop_id = drop.get("drop_id")
    quantity = goal.get("quantity")
    if not (_non_empty(display_name) and _non_empty(target_id)
            and _non_empty(source_label) and _non_empty(drop_id)
            and type(quantity) is int and quantity >= 1):
        raise ValueError("TASK_NOT_READY")

    item_id = item.get("item_id") or ""
    unit_zh = _ZH_UNIT.get(item_id, "个")
    quantity_zh = _ZH_NUM.get(quantity, str(quantity))
    quantity_en = _EN_NUM.get(quantity, str(quantity))
    name_en = item.get("english_name") or display_name
    if name_en and name_en[0].isascii():
        name_en = name_en[0].upper() + name_en[1:]
    if item_id in _DRINK_IDS:
        name_en = f"{name_en} bottle" if quantity == 1 else f"{name_en} bottles"
    source_en = target.get("source_label_en") or source_label
    frozen = bool((goal.get("selection") or {}).get("frozen"))
    if frozen:
        drop_note_zh = f"{drop_id} 是确认任务时选定并已预约的交付点。"
        drop_note_en = "selected and reserved when the task was confirmed. "
    else:
        drop_note_zh = f"{drop_id} 是当前客户最近的可用交付点。"
        drop_note_en = "selected as the nearest available delivery point to the current customer. "

    instruction_zh = (
        f"目标：领取{quantity_zh}{unit_zh}{display_name}，图中标为 {target_id}。"
        f"源位置：{source_label}。"
        f"终止点：将{display_name}竖直放入交付区 {drop_id}；"
        f"{drop_note_zh}"
        f"完成条件：物品已释放并稳定放置在 {drop_id} 区域内。"
    )
    instruction_en = (
        f"Pick up {quantity_en} {name_en} marked {target_id} in {source_en}. "
        f"Place it upright inside delivery region {drop_id}, "
        f"{drop_note_en}"
        f"The task ends after the item is released and rests stably inside {drop_id}."
    )
    return {"instruction_zh": instruction_zh, "instruction_en": instruction_en}
