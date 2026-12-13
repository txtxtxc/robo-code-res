"""Human-readable understanding output, reviewed from a Qoder draft."""
_OP = {"set_quantity": "数量设为", "add_quantity": "增加", "remove_item": "移除"}
_ROUTE = {"language_only": "仅语音", "visual": "语音＋视觉"}


def format_understanding(result: dict) -> str:
    data = result if isinstance(result, dict) else {}
    state = data.get("state")
    if state == "ready":
        tasks = data.get("tasks") or []
        lines = ["理解完成", "处理方式：" + _ROUTE.get(data.get("route"), "待定")]
        if not tasks:
            lines.append("本次没有识别到物品")
        for i, raw in enumerate(tasks, 1):
            task = raw if isinstance(raw, dict) else {}
            item = task.get("display_name") or "未命名物品"
            op = _OP.get(task.get("operation"), "操作未知")
            qty = task.get("quantity")
            if task.get("operation") == "remove_item":
                lines.append(f"{i}. {item}：移除")
            elif qty is None:
                lines.append(f"{i}. {item}：{op}（数量未给出）")
            else:
                lines.append(f"{i}. {item}：{op} {qty}")
        return "\n".join(lines)
    if state == "waiting_vision":
        from .parser import item_info
        lines = ["等待视觉结果"]
        for change in data.get("changes", []):
            reference = change.get("reference", {})
            item_id = reference.get("item_id_hint")
            if item_id:
                detail = "操作：移除" if change.get("operation") == "remove_item" else f"数量：{change.get('quantity')}"
                lines.append(f"已理解物品：{item_info(item_id)['display_name']}；{detail}")
            spatial = reference.get("spatial_constraint")
            if spatial:
                lines.append("位置条件：" + spatial["raw_text"] + "（视角待确认）")
            for key, values in reference.get("visual_attributes", {}).items():
                lines.append(("外观条件：" if key == "appearance" else "颜色条件：") + "、".join(values))
        lines.append("当前语音验收尚未接入视觉；描述条件已保留，等待后续核验。")
        return "\n".join(lines)
    if state == "clarifying":
        return "需要澄清\n" + (data.get("clarification") or "请再说得具体一些。")
    if state == "cancelled":
        return "本轮已取消"
    if state == "ignored":
        return "未检测到任务指令\n" + data.get("note", "本句已忽略。")
    if state == "failed":
        return "理解失败\n" + (data.get("error") or "未提供错误原因")
    return "尚无理解结果"
