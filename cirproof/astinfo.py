"""ClangIR に残らない情報を、抽象構文木から拾う。

ClangIR は列挙を下敷きの型へ落としてしまうので、`static_cast<Small>(i)` は
`cir.cast integral` としか現れない。下敷きの型を指定しない列挙には、列挙子から
決まる値の範囲があり、その外を入れると動作は未定義である
（[expr.static.cast]/10、[dcl.enum]/8）。範囲を知るには、ひとつ前の段階である
抽象構文木に戻るしかない。

同じコンパイラをもう一度 `-fsyntax-only` で走らせて JSON の木を読み、
「この位置にある整数の変換は、この範囲に収まっていなければならない」という形に
して返す。あとは記号実行が位置で突き合わせる。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

__all__ = ["EnumCast", "collect_enum_casts", "enum_range"]


@dataclass(frozen=True)
class EnumCast:
    """列挙へ変換している場所と、収まっているべき範囲。"""

    file: str
    line: int
    col_begin: int
    col_end: int
    enum_name: str
    lo: int
    hi: int

    def covers(self, loc: tuple[str, int, int] | None) -> bool:
        """ClangIR の演算の位置が、この変換式の中にあるか。

        ClangIR が付ける位置は被演算子を指していることがある
        （`static_cast<Small>(i)` なら `i` の桁）ので、桁がぴったり一致すること
        は期待せず、変換式の範囲に入っているかどうかで見る。
        """
        if loc is None:
            return False
        file, line, col = loc
        if line != self.line:
            return False
        if Path(file).name != Path(self.file).name:
            return False
        return self.col_begin <= col <= self.col_end


def enum_range(values: list[int]) -> tuple[int, int]:
    """列挙子の値から、その列挙が取りうる値の範囲を出す（[dcl.enum]/8）。

    下敷きの型を指定しない列挙の範囲は、すべての列挙子を表せる最小のビット
    フィールドの範囲である。負の値がなければ `0..2**k-1`、あれば
    `-2**k..2**k-1` になる。
    """
    if not values:
        return (0, 0)
    lowest, highest = min(values), max(values)
    if lowest >= 0:
        bits = max(highest.bit_length(), 1)
        return (0, (1 << bits) - 1)
    # 負の値があるときは、最小値も最大値も表せる幅を取る。
    bits = 1
    while not (-(1 << bits) <= lowest and highest <= (1 << bits) - 1):
        bits += 1
    return (-(1 << bits), (1 << bits) - 1)


def _integer_literals(node: object, out: list[int]) -> None:
    if not isinstance(node, dict):
        return
    if node.get("kind") == "IntegerLiteral":
        try:
            out.append(int(node.get("value")))
        except (TypeError, ValueError):
            pass
    for child in node.get("inner") or []:
        _integer_literals(child, out)


class _Walker:
    """JSON の位置は、前と同じ欄が省かれる。覚えておいて補う。"""

    def __init__(self) -> None:
        self.file: str | None = None
        self.line: int | None = None
        self.enums: dict[str, tuple[int, int]] = {}
        self.casts: list[tuple[str, tuple[str, int, int], tuple[str, int, int]]] = []

    def _pos(self, loc: object) -> tuple[str, int, int] | None:
        if not isinstance(loc, dict):
            return None
        if "file" in loc:
            self.file = loc["file"]
        if "line" in loc:
            self.line = loc["line"]
        col = loc.get("col")
        if col is None or self.file is None or self.line is None:
            return None
        return (self.file, self.line, col)

    def walk(self, node: object) -> None:
        if not isinstance(node, dict):
            return
        self._pos(node.get("loc"))
        span = node.get("range") or {}
        begin = self._pos(span.get("begin"))
        end = self._pos(span.get("end"))
        kind = node.get("kind")
        if (
            kind == "EnumDecl"
            and node.get("name")
            and node.get("fixedUnderlyingType") is None
            and not node.get("scopedEnumTag")
        ):
            values: list[int] = []
            for child in node.get("inner") or []:
                if child.get("kind") != "EnumConstantDecl":
                    continue
                found: list[int] = []
                _integer_literals(child, found)
                if found:
                    values.append(found[0])
            if values:
                self.enums[node["name"]] = enum_range(values)
        if kind in ("CXXStaticCastExpr", "CStyleCastExpr", "CXXFunctionalCastExpr"):
            name = (node.get("type") or {}).get("qualType")
            if name and begin and end and begin[1] == end[1]:
                self.casts.append((name, begin, end))
        for child in node.get("inner") or []:
            self.walk(child)


def collect_enum_casts(
    source: Path, clang: str, args: list[str], timeout: float = 60.0
) -> list[EnumCast]:
    """列挙への変換を、その場所と範囲つきで集める。

    取れなければ空を返す。そのときは検査が増えないだけで、いままでと同じになる。
    """
    try:
        text = source.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    # 列挙の宣言が無ければ、もう一度コンパイラを走らせるまでもない。
    if "enum" not in text:
        return []
    try:
        done = subprocess.run(
            [clang, *args, "-Xclang", "-ast-dump=json", "-fsyntax-only", str(source)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if not done.stdout:
        return []
    try:
        doc = json.loads(done.stdout)
    except (ValueError, RecursionError):
        return []
    walker = _Walker()
    try:
        walker.walk(doc)
    except RecursionError:
        return []
    found: list[EnumCast] = []
    for name, begin, end in walker.casts:
        span = walker.enums.get(name)
        if span is None:
            continue
        lo, hi = span
        found.append(
            EnumCast(
                file=begin[0],
                line=begin[1],
                col_begin=begin[2],
                col_end=end[2],
                enum_name=name,
                lo=lo,
                hi=hi,
            )
        )
    # 同じ場所に別の列挙への変換が重なっていたら、どちらとも言えないので外す。
    keep: list[EnumCast] = []
    for cast in found:
        clash = any(
            other is not cast
            and other.line == cast.line
            and other.enum_name != cast.enum_name
            and not (other.col_end < cast.col_begin or cast.col_end < other.col_begin)
            for other in found
        )
        if not clash:
            keep.append(cast)
    return keep
