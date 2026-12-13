"""Vendored 视觉算法（来自 zhike vision 附件，未改动逻辑）。

这里只放**主线要用**的四个模块；``guard.py`` 不进包（guard 暂不安装，
接入方式见 ``vision_assist.guard_hook``，外部 guard 进程写决策文件即可）：

    menu_locator.py  菜单卡定位/指尖判定/会话与放物区几何（hand_vis/slots/stock 的底座）
    hand_vis.py      手部 21 关键点（hand/1 契约）
    slots.py         放物区空/占判定（slots/1 契约）
    stock.py         货架物体定位（stock/1 契约）
    models/hand_landmarker.task  MediaPipe 手部模型（menu/hand 工具共用）

注意：这些模块在 import 时会导入 numpy/PIL，并优先使用 ``MENU_LOCATOR_DEPS``
指向的隔离依赖目录——services 侧在 import 前设置好（见 tools._attach_modules）。
"""
