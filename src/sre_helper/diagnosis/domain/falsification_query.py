"""最快否证查询值对象。"""

import ast
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Self

_AllowedValue = str | int | float | bool | None

_ALLOWED_ARGUMENTS: dict[str, set[str]] = {
    "get_metric": {"name", "start", "end", "points"},
    "search_logs": {"pattern", "service", "start", "end", "limit"},
    "trace_summary": {"service", "start", "end", "top_k"},
    "call_graph": set(),
}


@dataclass(frozen=True)
class FalsificationQuery:
    """一条可执行的最快否证查询：工具名 + 字面量关键字参数。"""

    _tool_name: str  # 只读工具名，如 get_metric / search_logs
    _arguments: tuple[tuple[str, _AllowedValue], ...]  # 调用参数字面量

    @classmethod
    def parse(cls, raw: str) -> Self:
        """解析 tool(key=literal, ...) 形式的查询文本。"""
        if not raw or not raw.strip():
            raise ValueError("最快否证查询不能为空")
        try:
            expression = ast.parse(raw.strip(), mode="eval").body
        except SyntaxError as error:
            raise ValueError(f"最快否证查询不是合法调用表达式: {raw!r}") from error
        if not isinstance(expression, ast.Call) or not isinstance(
            expression.func, ast.Name
        ):
            raise ValueError("最快否证查询必须是 tool(...) 形式的调用")
        if expression.args:
            raise ValueError("最快否证查询只支持关键字参数")

        tool_name = expression.func.id
        allowed_arguments = _ALLOWED_ARGUMENTS.get(tool_name)
        if allowed_arguments is None:
            raise ValueError(f"最快否证查询不支持的工具: {tool_name}")

        arguments: list[tuple[str, _AllowedValue]] = []
        for keyword in expression.keywords:
            if keyword.arg is None:
                raise ValueError("最快否证查询不支持 ** 参数")
            if keyword.arg not in allowed_arguments:
                raise ValueError(f"工具 {tool_name} 不支持参数 {keyword.arg}")
            arguments.append((keyword.arg, _parse_literal(keyword.value)))
        return cls.create(tool_name, arguments)

    @classmethod
    def create(
        cls, tool_name: str, arguments: Iterable[tuple[str, _AllowedValue]]
    ) -> Self:
        """创建查询：校验工具名与参数键，并去重参数。"""
        if not tool_name or not tool_name.strip():
            raise ValueError("最快否证查询的工具名不能为空")

        normalized: list[tuple[str, _AllowedValue]] = []
        seen: set[str] = set()
        for key, value in arguments:
            if not key or not key.strip():
                raise ValueError("最快否证查询的参数名不能为空")
            normalized_key = key.strip()
            if normalized_key in seen:
                raise ValueError(f"最快否证查询参数重复: {normalized_key}")
            seen.add(normalized_key)
            normalized.append((normalized_key, value))
        return cls(_tool_name=tool_name.strip(), _arguments=tuple(normalized))

    def tool_name(self) -> str:
        """只读工具名。"""
        return self._tool_name

    def arguments(self) -> tuple[tuple[str, _AllowedValue], ...]:
        """调用参数字面量。"""
        return self._arguments

    def render(self) -> str:
        """渲染为可读的工具调用文本。"""
        parts = ", ".join(f"{key}={value!r}" for key, value in self._arguments)
        return f"{self._tool_name}({parts})"

    def matches(self, tool_name: str, arguments: Mapping[str, object]) -> bool:
        """判断实际工具调用是否匹配本查询；允许实际调用额外带参数。"""
        if tool_name.strip() != self._tool_name:
            return False
        for key, expected in self._arguments:
            if key not in arguments or arguments[key] != expected:
                return False
        return True


def _parse_literal(node: ast.expr) -> _AllowedValue:
    """把 AST 字面量节点转换为允许的参数值。"""
    if isinstance(node, ast.Constant):
        value = node.value
        if value is None or isinstance(value, (str, bool, int, float)):
            return value
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, (int, float))
        and not isinstance(node.operand.value, bool)
    ):
        return -node.operand.value
    raise ValueError("最快否证查询的参数只支持字面量")
