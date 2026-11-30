"""时间描述值对象与 UTC 校验。"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Self


def ensure_utc(value: datetime, field_name: str) -> None:
    """校验时间使用 UTC 时区。"""
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError(f"{field_name}必须使用 UTC 时区")


@dataclass(frozen=True)
class TimeDescription:
    """
    时间描述，支持时间窗口、只有起始时间的描述
    """

    start: datetime  # 起始时间
    end: datetime | None = None  # 结束时间；None 表示未知

    def __post_init__(self) -> None:
        """校验起始时间必填且为 UTC，结束时间必须晚于起始时间。"""
        if self.start is None:
            raise ValueError("必须有起始时间")
        ensure_utc(self.start, "起始时间")
        if self.end is not None:
            ensure_utc(self.end, "结束时间")
            if self.start >= self.end:
                raise ValueError("end 必须晚于 start")

    @classmethod
    def only_start_time(cls, start_time: datetime) -> Self:
        """创建只有起始时间的描述。"""
        return cls(start=start_time, end=None)

    def end_time(self, end_time: datetime) -> TimeDescription:
        """补充结束时间，返回新的时间描述。"""
        if end_time is None:
            raise ValueError("结束时间不能为空")
        return TimeDescription(start=self.start, end=end_time)
