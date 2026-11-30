"""诊断上下文状态枚举。"""

from enum import StrEnum


class DiagStatus(StrEnum):
    """诊断上下文状态。"""

    CREATED = "created"  # 已创建，尚未开始采集
    COLLECTING = "collecting"  # 拓面采集中
    ANALYZING = "analyzing"  # 定位、假设与证伪
    CONCLUDED = "concluded"  # 已结案
