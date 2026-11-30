"""受管对象快照值对象。"""

from dataclasses import dataclass
from typing import Self

from sre_helper.managed_object.domain.managed_object import ManagedObjectType


@dataclass(frozen=True)
class ManagedObjectSnapshot:
    """
    受管对象在诊断创建时刻的状态快照。

    快照属于诊断上下文，与受管对象聚合相互独立；生成后不再感知受管对象，
    受管对象之后的状态变化不会影响快照。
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
        """创建快照：先校验和规范化，再分配实例。"""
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

    def object_id(self) -> str:
        """受管对象唯一标识。"""
        return self._object_id

    def object_type(self) -> ManagedObjectType:
        """受管对象类型。"""
        return self._object_type

    def name(self) -> str:
        """受管对象显示名。"""
        return self._name
