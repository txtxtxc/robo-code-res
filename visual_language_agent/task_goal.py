"""结构化交付任务；离线规划输出，不代表执行授权。"""
from dataclasses import asdict, dataclass, field

GOAL_STATUSES = (
    "task_ready",
    "waiting_target",
    "waiting_visitor",
    "waiting_drop",
    "needs_clarification",
    "failed",
)


@dataclass
class TaskGoal:
    goal_id: str
    session_id: str
    turn_id: str
    order_version: int
    active_visitor_id: str | None
    item: dict = field(default_factory=dict)
    quantity: int = 1
    unit_index: int = 1
    units_total: int = 1
    status: str = "waiting_target"
    reason_code: str | None = None
    reason_zh: str = ""
    missing: list[str] = field(default_factory=list)
    action: str = "deliver"
    target: dict | None = None
    drop: dict | None = None
    selection: dict | None = None
    completion: dict = field(default_factory=dict)
    instruction_zh: str | None = None
    instruction_en: str | None = None
    execution_authorized: bool = False
    physbrain_called: bool = False
    preview_only: bool = True

    def __post_init__(self):
        if self.status not in GOAL_STATUSES:
            raise ValueError(f"UNKNOWN_STATUS: {self.status}")

    def to_dict(self):
        return asdict(self)
