"""低信息量事件的一次性端点存活探测。"""

import asyncio
import hashlib
import time
from datetime import UTC, datetime
from urllib.parse import quote
from urllib.request import urlopen

from sre_helper.diagnosis.application.ports import LowInformationProbe
from sre_helper.diagnosis.domain.evidence import Evidence, SignalKind
from sre_helper.diagnosis.domain.managed_object_snapshot import ManagedObjectSnapshot
from sre_helper.diagnosis.domain.time_description import TimeDescription
from sre_helper.shared.domain_types import ManagedObjectType


class HttpEndpointProbe(LowInformationProbe):
    """对事件给出的 HTTP 端点做一次 GET 探测，全程只访问该目标。"""

    def __init__(self, timeout_seconds: float = 2.0) -> None:
        """保存单次探测超时。"""
        if timeout_seconds <= 0:
            raise ValueError("探测超时必须大于 0")
        self._timeout_seconds = timeout_seconds

    async def probe(self, target: str | None) -> Evidence | None:
        """探测端点是否存活；无目标时返回 None，失败也返回可回溯证据。"""
        if target is None or not target.strip():
            return None

        started = time.monotonic()
        status_code: int | None = None
        error_text: str | None = None
        try:
            status_code = await asyncio.to_thread(self._fetch_status, target)
        except Exception as error:
            error_text = type(error).__name__

        elapsed_ms = (time.monotonic() - started) * 1000
        now = datetime.now(UTC)
        if status_code is not None:
            value = f"HTTP {status_code}，耗时 {elapsed_ms:.0f}ms"
            signature = f"probe|{target}|http-{status_code}"
        else:
            value = f"探测失败：{error_text}，耗时 {elapsed_ms:.0f}ms"
            signature = f"probe|{target}|error-{error_text}"

        return Evidence.create(
            evidence_id=(
                "ev-"
                + hashlib.sha1(
                    f"probe|{target}|{now.isoformat()}".encode()
                ).hexdigest()[:16]
            ),
            possibly_affected_entity=ManagedObjectSnapshot.create(
                object_id=target,
                object_type=ManagedObjectType.SERVICE,
                name=target,
            ),
            signal_kind=SignalKind.METRIC,
            signal="endpoint.alive",
            time_window=TimeDescription.only_start_time(now),
            value=value,
            deviation="无基线（首次探测）",
            signature=signature,
            raw_ref=f"probe://{quote(target, safe='')}",
        )

    def _fetch_status(self, target: str) -> int:
        """在线程中执行阻塞的 HTTP GET，返回状态码。"""
        # 注意：target 由事件输入提供；Core 不做目标校验/白名单，部署方需自行限制。
        with urlopen(target, timeout=self._timeout_seconds) as response:
            return int(response.status)
