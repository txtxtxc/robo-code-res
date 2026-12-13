"""知客具身前台机器人 —— 版块一：语言交互与活动知识。

对外唯一入口是 :class:`LanguageService`（见 service.py）。
本包不导入视觉、执行、调度模块的具体实现。
"""

from .service import LanguageService

__all__ = ["LanguageService"]
