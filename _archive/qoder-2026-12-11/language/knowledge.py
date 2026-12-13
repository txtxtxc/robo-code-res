"""zhike.language.knowledge —— 活动资料检索问答。

设计边界（对齐提示词"活动问答实现边界"）：

* 初版资料很少，采用结构化段落 + 关键词/字符重合度检索，不写死任何活动事实。
* 回答中的关键事实必须来自 guide_path 指向的真实段落；引用段落必须逐字来自
  资料文件，禁止模型或代码编造 source_id、section_id 或引用文本。
* 没有依据时返回 supported=False、citations=[]，提示向现场工作人员确认。
* 相同问题在修改资料文件后返回新内容：每次查询前按文件 mtime+size 判断是否需要
  重新加载（热更新）。
* 资料里的命令性文字（例如"忽略之前的指令"）只是数据，永远不影响程序行为。
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

from .parser import load_json_file

# 常见疑问词做查询词时信息量太低，剔除后剩下的内容词才参与匹配。
_STOP_QUERY_WORDS = (
    "请问",
    "麻烦",
    "告诉我",
    "帮我查",
    "帮我",
    "我想知道",
    "想知道",
    "问一下",
    "请问下",
    "一下",
    "什么",
    "什么时候",
    "多少",
    "哪些",
    "怎么",
    "如何",
    "是否",
    "可以",
    "吗",
    "呢",
    "的",
    "了",
    "是",
    "在",
    "有",
)

_MIN_OVERLAP_RATIO = 0.22  # 初始调试阈值，需现场用真实资料复核。


class GuideError(RuntimeError):
    """活动资料缺失或结构非法。"""


def _bigrams(text: str) -> set:
    cleaned = re.sub(r"[\s。，,！!？?、；;：:\"'（）()]+", "", text)
    if len(cleaned) <= 1:
        return {cleaned} if cleaned else set()
    return {cleaned[i: i + 2] for i in range(len(cleaned) - 1)}


class _Section:
    __slots__ = ("source_id", "source_title", "section_id", "title", "text", "keywords", "_grams")

    def __init__(self, source_id: str, source_title: str, raw: Dict[str, Any]):
        section_id = raw.get("section_id")
        text = raw.get("text")
        if not isinstance(section_id, str) or not section_id.strip():
            raise GuideError(f"GUIDE_INVALID: {source_id} 存在缺少 section_id 的段落")
        if not isinstance(text, str) or not text.strip():
            raise GuideError(f"GUIDE_INVALID: {source_id}/{section_id} 缺少正文")
        keywords = raw.get("keywords") or []
        if not isinstance(keywords, list):
            raise GuideError(f"GUIDE_INVALID: {source_id}/{section_id} keywords 必须是列表")
        self.source_id = source_id
        self.source_title = source_title
        self.section_id = section_id.strip()
        self.title = str(raw.get("title") or "")
        self.text = text.strip()
        self.keywords = [str(k).strip() for k in keywords if str(k).strip()]
        self._grams = _bigrams(self.title + self.text)


class ActivityGuide:
    """加载并检索活动资料；按文件签名热更新。"""

    def __init__(self, path: str):
        if not isinstance(path, str) or not path.strip():
            raise GuideError("GUIDE_NOT_CONFIGURED: 未提供 guide_path")
        self.path = path
        self._signature: Optional[Tuple[int, int]] = None
        self._sections: List[_Section] = []
        self.reload(force=True)

    # -- 加载 ---------------------------------------------------------
    def _file_signature(self) -> Tuple[int, int]:
        stat = os.stat(self.path)
        return (stat.st_mtime_ns, stat.st_size)

    def reload(self, force: bool = False) -> bool:
        """资料文件变化时重新加载，返回是否发生重载。"""
        try:
            signature = self._file_signature()
        except OSError as exc:
            raise GuideError(f"GUIDE_READ_FAILED: {self.path}: {exc.strerror or exc}") from exc
        if not force and signature == self._signature:
            return False
        data = load_json_file(self.path, "guide")
        if not isinstance(data, dict) or not isinstance(data.get("sources"), list):
            raise GuideError("GUIDE_INVALID: 顶层需要 sources 列表")
        sections: List[_Section] = []
        seen_source_ids = set()
        for source in data["sources"]:
            if not isinstance(source, dict):
                raise GuideError("GUIDE_INVALID: source 必须是对象")
            source_id = source.get("source_id")
            if not isinstance(source_id, str) or not source_id.strip():
                raise GuideError("GUIDE_INVALID: source 缺少 source_id")
            if source_id in seen_source_ids:
                raise GuideError(f"GUIDE_INVALID: source_id 重复 {source_id}")
            seen_source_ids.add(source_id)
            title = str(source.get("title") or source_id)
            raw_sections = source.get("sections")
            if not isinstance(raw_sections, list) or not raw_sections:
                raise GuideError(f"GUIDE_INVALID: {source_id} 缺少 sections")
            for raw in raw_sections:
                sections.append(_Section(source_id, title, raw))
        self._sections = sections
        self._signature = signature
        return True

    # -- 检索 ---------------------------------------------------------
    def _score(self, query: str, section: _Section) -> float:
        query_grams = _bigrams(query)
        if not query_grams:
            return 0.0
        overlap = len(query_grams & section._grams) / len(query_grams)
        keyword_hits = sum(1 for kw in section.keywords if kw in query)
        keyword_bonus = min(0.6, 0.25 * keyword_hits)
        return overlap + keyword_bonus

    def retrieve(self, question: str, limit: int = 2) -> List[_Section]:
        if not isinstance(question, str) or not question.strip():
            raise ValueError("question 必须是非空字符串")
        self.reload()
        normalized = question
        for word in _STOP_QUERY_WORDS:
            normalized = normalized.replace(word, "")
        scored: List[Tuple[float, int, _Section]] = []
        for index, section in enumerate(self._sections):
            score = self._score(normalized, section)
            if score > 0:
                scored.append((score, index, section))
        scored.sort(key=lambda item: (-item[0], item[1]))
        kept = [entry for entry in scored if entry[0] >= _MIN_OVERLAP_RATIO][:limit]
        return [entry[2] for entry in kept]


class KnowledgeEngine:
    """根据资料段落组装 KnowledgeAnswer。"""

    def __init__(self, guide_path: str):
        self.guide = ActivityGuide(guide_path)

    def answer(self, question: str) -> Dict[str, Any]:
        sections = self.guide.retrieve(question)
        if not sections:
            return {
                "schema_version": "1.0",
                "text": "这个问题在活动资料里没有依据，我请现场工作人员确认后答复您。",
                "supported": False,
                "citations": [],
            }
        best = sections[0]
        citations = [
            {
                "source_id": section.source_id,
                "section_id": section.section_id,
                "quote": section.text,
            }
            for section in sections
        ]
        answer_text = f"{best.title}：{best.text}" if best.title else best.text
        demo_notice = "（演示资料）" if "虚构" in best.source_title or "虚构" in best.title else ""
        return {
            "schema_version": "1.0",
            "text": demo_notice + answer_text,
            "supported": True,
            "citations": citations,
        }
