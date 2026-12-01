"""运行时配置文件加载。"""

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

_DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.toml"


@dataclass(frozen=True)
class InvestigationConfig:
    """调查预算初值。"""

    max_tool_calls: int = 45
    max_duration_seconds: int = 300
    max_tokens: int = 200_000


def load_investigation_config(path: Path | None = None) -> InvestigationConfig:
    """从 TOML 读取调查预算；环境变量可覆盖配置文件。"""
    config_path = path or Path(
        os.environ.get("SRE_CONFIG_PATH", str(_DEFAULT_CONFIG_PATH))
    )
    if not config_path.is_file():
        raise RuntimeError(f"找不到配置文件: {config_path}")
    with config_path.open("rb") as file:
        data = tomllib.load(file)
    section = data.get("investigation")
    if not isinstance(section, dict):
        raise ValueError("配置缺少 [investigation] 段")
    return InvestigationConfig(
        max_tool_calls=_positive_int(
            section, "max_tool_calls", "SRE_MAX_TOOL_CALLS", 45
        ),
        max_duration_seconds=_positive_int(
            section, "max_duration_seconds", "SRE_MAX_DURATION_SECONDS", 300
        ),
        max_tokens=_positive_int(section, "max_tokens", "SRE_MAX_TOKENS", 200_000),
    )


def _positive_int(
    section: dict[str, object],
    key: str,
    env_name: str,
    default: int,
) -> int:
    """读取正整数配置项；环境变量优先于 TOML。"""
    raw = os.environ.get(env_name, section.get(key, default))
    try:
        value = int(str(raw))
    except (TypeError, ValueError) as error:
        raise ValueError(f"配置项 {key} 必须是整数: {raw!r}") from error
    if value <= 0:
        raise ValueError(f"配置项 {key} 必须大于 0")
    return value
