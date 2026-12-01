"""跨领域共享的最小领域类型。"""

from enum import StrEnum


class ManagedObjectType(StrEnum):
    """受管对象类型：主机 / 服务 / 进程。"""

    HOST = "host"
    SERVICE = "service"
    PROCESS = "process"
