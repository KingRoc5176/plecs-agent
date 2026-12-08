"""V4.0 自主 PI 整定：指标、参数、约束、桥接、台账、引擎的包入口。"""

from .advisor import NumericAdvisor
from .bridge import BridgeError, PlecsBridge
from .metrics import Goals, analyse, evaluate, is_better
from .params import (GuardError, ParamSet, bound_violations, clamp_to_bounds,
                     diff_text, is_duplicate, parse_params)
from .records import TaskStore, new_task_id

__all__ = [
    "NumericAdvisor", "BridgeError", "PlecsBridge", "Goals", "analyse",
    "evaluate", "is_better", "GuardError", "ParamSet", "bound_violations",
    "clamp_to_bounds", "diff_text", "is_duplicate", "parse_params",
    "TaskStore", "new_task_id",
]
