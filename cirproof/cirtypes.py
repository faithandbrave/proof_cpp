"""CIR (ClangIR) の型を表現する。

ClangIR の型は C++ の型をほぼそのまま保持しているため、符号の有無・ビット幅と
いった「未定義動作の判定に必要な情報」が LLVM IR よりも素直に取り出せる。
"""

from __future__ import annotations

from dataclasses import dataclass


class Type:
    """CIR 型の基底。"""

    def __str__(self) -> str:  # pragma: no cover - 各派生で実装する
        raise NotImplementedError


@dataclass(frozen=True)
class IntType(Type):
    """`!cir.int<s, 32>` のような整数型。"""

    signed: bool
    width: int

    def __str__(self) -> str:
        return f"!{'s' if self.signed else 'u'}{self.width}i"

    @property
    def min_value(self) -> int:
        return -(1 << (self.width - 1)) if self.signed else 0

    @property
    def max_value(self) -> int:
        if self.signed:
            return (1 << (self.width - 1)) - 1
        return (1 << self.width) - 1


@dataclass(frozen=True)
class BoolType(Type):
    """`!cir.bool`。"""

    def __str__(self) -> str:
        return "!cir.bool"


@dataclass(frozen=True)
class VoidType(Type):
    def __str__(self) -> str:
        return "!cir.void"


@dataclass(frozen=True)
class FloatType(Type):
    """浮動小数点型。現時点の検証器は記号実行の対象外とする。"""

    name: str
    width: int

    def __str__(self) -> str:
        return f"!cir.{self.name}"


@dataclass(frozen=True)
class PtrType(Type):
    pointee: Type

    def __str__(self) -> str:
        return f"!cir.ptr<{self.pointee}>"


@dataclass(frozen=True)
class ArrayType(Type):
    element: Type
    count: int

    def __str__(self) -> str:
        return f"!cir.array<{self.element} x {self.count}>"


@dataclass(frozen=True)
class OpaqueType(Type):
    """検証器が意味を与えていない型。"""

    text: str

    def __str__(self) -> str:
        return self.text


_FLOAT_WIDTH = {
    "float": 32,
    "double": 64,
    "long_double": 64,
    "f16": 16,
    "bf16": 16,
    "f80": 80,
    "f128": 128,
}


def parse_type(text: str, aliases: dict[str, str] | None = None) -> Type:
    """CIR の型表記を `Type` に変換する。

    `aliases` には `!s32i` のような型エイリアスの定義を渡す。
    """
    aliases = aliases or {}
    text = text.strip()

    # エイリアスは定義へ展開してから解析する。
    seen: set[str] = set()
    while text in aliases and text not in seen:
        seen.add(text)
        text = aliases[text].strip()

    if text == "!cir.bool":
        return BoolType()
    if text == "!cir.void":
        return VoidType()

    if text.startswith("!cir.int<"):
        inner = text[len("!cir.int<") : -1]
        sign, width = (part.strip() for part in inner.split(","))
        return IntType(signed=(sign == "s"), width=int(width))

    if text.startswith("!cir.ptr<"):
        return PtrType(parse_type(_strip_outer(text, "!cir.ptr<"), aliases))

    if text.startswith("!cir.long_double<"):
        # `long double` は、その表現に使う型を中に持つ（`!cir.long_double<
        # !cir.double>`）。幅は中の型から取り、名前は long double のまま残す。
        # C++ では double とは別の型なので、型を読み替えたアクセスの判定で
        # 同じ型と見なしてはならない。
        inner = parse_type(_strip_outer(text, "!cir.long_double<"), aliases)
        if isinstance(inner, FloatType):
            return FloatType("long_double", inner.width)
        return OpaqueType(text)

    if text.startswith("!cir.array<"):
        inner = _strip_outer(text, "!cir.array<")
        elem, _, count = inner.rpartition(" x ")
        return ArrayType(parse_type(elem, aliases), int(count.strip()))

    for name, width in _FLOAT_WIDTH.items():
        if text == f"!cir.{name}":
            return FloatType(name, width)

    # `!s32i` のような短縮表記が alias 表に無い場合の保険。
    if len(text) > 2 and text[1] in "su" and text.endswith("i"):
        body = text[2:-1]
        if body.isdigit():
            return IntType(signed=(text[1] == "s"), width=int(body))

    return OpaqueType(text)


def _strip_outer(text: str, prefix: str) -> str:
    if not (text.startswith(prefix) and text.endswith(">")):
        # 読めない型（関数ポインタなど）を assert で落とすと、呼び出し側には
        # 文面の無い内部エラーとして出てしまう。何が読めなかったかを言う。
        raise ValueError(f"`{prefix}…>` の形ではない型: {text}")
    return text[len(prefix) : -1]
