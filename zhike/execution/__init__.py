"""知客执行版块（版块三 / la）。

唯一导入入口：`from zhike.execution import RobotAdapter`。
本包只写自己的运行数据（runtime/execution/），不修改其他模块。
"""

from .adapter import RobotAdapter, build_adapter
from .artifact_parser import inspect_artifact
from .journal import Journal

__all__ = ["RobotAdapter", "build_adapter", "inspect_artifact", "Journal"]
