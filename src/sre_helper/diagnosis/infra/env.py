"""DeepSeek 环境配置读取。"""

from dataclasses import dataclass
from pathlib import Path

_PROJECT_ENV_PATH = Path(__file__).resolve().parents[4] / ".env"
_PLACEHOLDER_API_KEYS = {
    "your_deepseek_api_key_here",
    "your-deepseek-api-key",
    "sk-your-key-here",
}


@dataclass(frozen=True)
class DeepSeekEnv:
    """DeepSeek 的 .env 配置。"""

    api_key: str
    base_url: str
    model: str


def load_deepseek_env(env_path: Path | None = None) -> DeepSeekEnv:
    """从 .env 读取 DeepSeek 配置；缺失必填项直接报错。"""
    path = env_path or _PROJECT_ENV_PATH
    values = _read_env_file(path)
    api_key = _require_value(values, "DEEPSEEK_API_KEY")
    if api_key in _PLACEHOLDER_API_KEYS:
        raise RuntimeError("请在 .env 中填写真实的 DEEPSEEK_API_KEY")
    return DeepSeekEnv(
        api_key=api_key,
        base_url=_require_value(values, "DEEPSEEK_BASE_URL"),
        model=_require_value(values, "DEEPSEEK_MODEL"),
    )


def _read_env_file(path: Path) -> dict[str, str]:
    """解析简单的 KEY=VALUE .env 文件。"""
    if not path.is_file():
        raise RuntimeError(f"找不到 .env 文件: {path}")

    values: dict[str, str] = {}
    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8-sig").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise RuntimeError(f".env 第 {line_number} 行格式错误: {raw_line}")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise RuntimeError(f".env 第 {line_number} 行缺少键名")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[key] = value
    return values


def _require_value(values: dict[str, str], key: str) -> str:
    """读取必填项。"""
    value = values.get(key, "").strip()
    if not value:
        raise RuntimeError(f".env 缺少必填项: {key}")
    return value
