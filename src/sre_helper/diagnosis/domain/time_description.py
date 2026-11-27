from dataclasses import dataclass
from datetime import datetime
from typing import Self


@dataclass(frozen=True)
class TimeDescription:
    """
    时间描述，支持时间窗口、只有起始时间的描述
    """
    start: datetime  # 起始时间
    end: datetime | None = None  # 结束时间；None 表示未知

    def __post_init__(self) -> None:
        if self.start is None:
            raise ValueError("必须有起始时间")
        if self.end is not None and self.start >= self.end:
            raise ValueError("end 必须晚于 start")

    @classmethod
    def only_start_time(cls,start_time:datetime)->Self:
       return cls(start=start_time,end=None)
