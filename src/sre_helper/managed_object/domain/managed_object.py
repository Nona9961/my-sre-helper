"""受管对象聚合与类型。"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Self


class ManagedObjectType(StrEnum):
    """受管对象类型。"""

    HOST = "host"
    SERVICE = "service"
    PROCESS = "process"


@dataclass(frozen=True, eq=False)
class ManagedObject:
    """
    受管对象聚合根：被诊断的主机、服务或进程。

    对象身份由 object_type + object_id 唯一确定，name 只是显示名。
    """

    _object_id: str  # 受管对象唯一标识
    _object_type: ManagedObjectType  # 受管对象类型：host / service / process
    _name: str  # 受管对象显示名

    @classmethod
    def create(
        cls,
        object_id: str,
        object_type: ManagedObjectType,
        name: str,
    ) -> Self:
        """创建受管对象：先校验和规范化，再分配实例。"""
        if not object_id or not object_id.strip():
            raise ValueError("对象 ID 不能为空")
        if object_type is None:
            raise ValueError("对象类型不能为空")
        if not name or not name.strip():
            raise ValueError("对象名称不能为空")

        return cls(
            _object_id=object_id.strip(),
            _object_type=object_type,
            _name=name.strip(),
        )

    def is_same_object(self, other: object) -> bool:
        """对象相等只看身份，不看显示名。"""
        return (
            isinstance(other, ManagedObject)
            and self._object_type == other._object_type
            and self._object_id == other._object_id
        )

    def __eq__(self, other: object) -> bool:
        """按对象身份比较相等性。"""
        return self.is_same_object(other)

    def __hash__(self) -> int:
        """按对象类型与 ID 生成哈希。"""
        return hash((self._object_type, self._object_id))
