"""関数契約を記述する仕様ファイル (`.proof`) の構文解析。

仕様は C++ ソースとは別のファイルに書く。書式は次のとおり。

    fn add(int a, int b) -> int {
        requires  a + b >= INT_MIN;
        requires  a + b <= INT_MAX;
        ensures   result == a + b;
    }

式の中の整数は数学的な整数（桁あふれのない整数）として解釈する。`INT_MAX` の
ような定数はターゲット環境から供給される。ループを含む関数では `invariant` で
ループ不変条件を与えるか、`unroll` で展開回数を指定する。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


# --- 式の抽象構文木 --------------------------------------------------------


class Expr:
    pass


@dataclass
class Num(Expr):
    value: int


@dataclass
class Ref(Expr):
    name: str


@dataclass
class Unary(Expr):
    op: str
    operand: Expr


@dataclass
class Binary(Expr):
    op: str
    lhs: Expr
    rhs: Expr


@dataclass
class Cond(Expr):
    cond: Expr
    then: Expr
    otherwise: Expr


@dataclass
class Call(Expr):
    name: str
    args: list[Expr]


# --- 仕様 ------------------------------------------------------------------


@dataclass
class Clause:
    kind: str  # requires / ensures / invariant / assume
    expr: Expr
    label: str | None = None
    source: str = ""
    line: int = 0
    result_name: str | None = None  # post(r: ...) の結果名
    origin: str = "spec-file"  # spec-file / source


@dataclass
class FunctionSpec:
    name: str
    params: list[tuple[str, str]]  # (型表記, 引数名)
    return_type: str | None
    clauses: list[Clause] = field(default_factory=list)
    unroll: int | None = None
    line: int = 0

    def of_kind(self, kind: str) -> list[Clause]:
        return [c for c in self.clauses if c.kind == kind]

    def invariants_for(self, loop_index: int) -> list[Clause]:
        out = []
        for c in self.clauses:
            if c.kind != "invariant":
                continue
            if c.label is None or c.label == str(loop_index):
                out.append(c)
        return out

    @property
    def param_names(self) -> list[str]:
        return [name for _, name in self.params]


class SpecError(Exception):
    pass


# --- 字句解析 --------------------------------------------------------------

_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<comment>//[^\n]*|/\*.*?\*/)
  | (?P<number>0[xX][0-9a-fA-F]+|\d+)
  | (?P<ident>[A-Za-z_\\][A-Za-z_0-9]*)
  | (?P<op><<|>>|<=|>=|==|!=|&&|\|\||[-+*/%<>!?:;,(){}=\[\]])
    """,
    re.VERBOSE | re.DOTALL,
)


@dataclass
class Token:
    kind: str
    text: str
    line: int


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    pos = 0
    line = 1
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if m is None:
            raise SpecError(f"{line} 行目: 解釈できない文字 {text[pos]!r}")
        kind = m.lastgroup
        value = m.group()
        if kind in ("ws", "comment"):
            line += value.count("\n")
        else:
            tokens.append(Token(kind, value, line))
        pos = m.end()
    tokens.append(Token("eof", "", line))
    return tokens


# --- 構文解析 --------------------------------------------------------------

_BINARY_LEVELS: list[tuple[str, ...]] = [
    ("||",),
    ("&&",),
    ("==", "!="),
    ("<", "<=", ">", ">="),
    ("<<", ">>"),
    ("+", "-"),
    ("*", "/", "%"),
]


class Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.pos = 0

    # 基本操作 -------------------------------------------------------------

    @property
    def current(self) -> Token:
        return self.tokens[self.pos]

    def at(self, text: str) -> bool:
        return self.current.text == text

    def accept(self, text: str) -> bool:
        if self.at(text):
            self.pos += 1
            return True
        return False

    def expect(self, text: str) -> Token:
        if not self.at(text):
            raise SpecError(
                f"{self.current.line} 行目: {text!r} が必要だが {self.current.text!r} が現れた"
            )
        tok = self.current
        self.pos += 1
        return tok

    # 仕様全体 -------------------------------------------------------------

    def parse_file(self) -> list[FunctionSpec]:
        specs: list[FunctionSpec] = []
        while self.current.kind != "eof":
            specs.append(self.parse_function())
        return specs

    def parse_function(self) -> FunctionSpec:
        line = self.current.line
        if not (self.accept("fn") or self.accept("function")):
            raise SpecError(f"{line} 行目: `fn` で始まる関数仕様が必要")

        name_tok = self.current
        if name_tok.kind != "ident":
            raise SpecError(f"{line} 行目: 関数名が必要")
        self.pos += 1
        name = name_tok.text

        params: list[tuple[str, str]] = []
        self.expect("(")
        while not self.at(")"):
            words: list[str] = []
            while self.current.kind == "ident" or self.current.text in ("*", "&", "[", "]"):
                words.append(self.current.text)
                self.pos += 1
            if not words:
                raise SpecError(f"{self.current.line} 行目: 引数宣言が読み取れない")
            if len(words) == 1:
                params.append((words[0], ""))
            else:
                params.append((" ".join(words[:-1]), words[-1]))
            if not self.accept(","):
                break
        self.expect(")")

        return_type = None
        if self.accept("-"):
            self.expect(">")
            words = []
            while self.current.kind == "ident" or self.current.text in ("*", "&"):
                words.append(self.current.text)
                self.pos += 1
            return_type = " ".join(words)

        spec = FunctionSpec(name=name, params=params, return_type=return_type, line=line)

        self.expect("{")
        while not self.at("}"):
            spec_line = self.current.line
            kind_tok = self.current
            if kind_tok.kind != "ident":
                raise SpecError(f"{spec_line} 行目: 節の種別が必要")
            kind = kind_tok.text
            self.pos += 1

            if kind == "unroll":
                num = self.current
                if num.kind != "number":
                    raise SpecError(f"{spec_line} 行目: unroll には回数を書く")
                self.pos += 1
                spec.unroll = int(num.text, 0)
                self.expect(";")
                continue

            if kind not in ("requires", "ensures", "invariant", "assume"):
                raise SpecError(
                    f"{spec_line} 行目: 未知の節 {kind!r}"
                    "（requires / ensures / invariant / assume / unroll のいずれか）"
                )

            label = None
            if kind == "invariant":
                # `invariant 0: ...` のようにループ番号を指定できる。
                if self.current.kind == "number" and self.tokens[self.pos + 1].text == ":":
                    label = self.current.text
                    self.pos += 2

            start = self.pos
            expr = self.parse_expr()
            source = " ".join(t.text for t in self.tokens[start : self.pos])
            self.expect(";")
            spec.clauses.append(Clause(kind=kind, expr=expr, label=label, source=source, line=spec_line))

        self.expect("}")
        return spec

    # 式 -------------------------------------------------------------------

    def parse_expr(self) -> Expr:
        return self.parse_conditional()

    def parse_conditional(self) -> Expr:
        cond = self.parse_binary(0)
        if self.accept("?"):
            then = self.parse_expr()
            self.expect(":")
            otherwise = self.parse_conditional()
            return Cond(cond, then, otherwise)
        return cond

    def parse_binary(self, level: int) -> Expr:
        if level >= len(_BINARY_LEVELS):
            return self.parse_unary()
        ops = _BINARY_LEVELS[level]
        node = self.parse_binary(level + 1)
        while self.current.text in ops and self.current.kind == "op":
            op = self.current.text
            self.pos += 1
            rhs = self.parse_binary(level + 1)
            node = Binary(op, node, rhs)
        return node

    def parse_unary(self) -> Expr:
        tok = self.current
        if tok.kind == "op" and tok.text in ("-", "+", "!"):
            self.pos += 1
            return Unary(tok.text, self.parse_unary())
        return self.parse_primary()

    def parse_primary(self) -> Expr:
        tok = self.current
        if tok.kind == "number":
            self.pos += 1
            return Num(int(tok.text, 0))
        if tok.kind == "ident":
            self.pos += 1
            if self.at("("):
                self.expect("(")
                args: list[Expr] = []
                while not self.at(")"):
                    args.append(self.parse_expr())
                    if not self.accept(","):
                        break
                self.expect(")")
                return Call(tok.text, args)
            return Ref(tok.text)
        if self.accept("("):
            inner = self.parse_expr()
            self.expect(")")
            return inner
        raise SpecError(f"{tok.line} 行目: 式が必要だが {tok.text!r} が現れた")


def parse_spec_file(text: str) -> list[FunctionSpec]:
    return Parser(tokenize(text)).parse_file()


# --- ソース内契約 (CIR の #cir.annotation) --------------------------------

_CONTRACT_KINDS = {
    "pre": "requires",
    "requires": "requires",
    "post": "ensures",
    "ensures": "ensures",
    "invariant": "invariant",
    "assume": "assume",
}


def parse_contract_annotations(
    annotations: list[str], name: str, params: list[tuple[str, str]]
) -> FunctionSpec | None:
    """`pre:` / `post:` の注釈から関数仕様を組み立てる。

    C++26 の契約 (P2900R14) は Clang が未実装のため、同じ書き味になるマクロで
    `__attribute__((annotate(...)))` を付け、ClangIR に残った注釈を読み取る。
    """
    clauses: list[Clause] = []
    unroll: int | None = None

    for text in annotations:
        head, _, rest = text.partition(":")
        kind = _CONTRACT_KINDS.get(head.strip())
        if kind is None:
            continue
        body = rest.strip()

        label = None
        result_name = None

        if kind == "ensures":
            # `post(r: r == a + b)` の結果名束縛。
            m = re.match(r"\s*([A-Za-z_]\w*)\s*:\s*(.+)$", body)
            if m and not re.match(r"^\s*[A-Za-z_]\w*\s*:\s*:", body):
                result_name, body = m.group(1), m.group(2)
        elif kind == "invariant":
            m = re.match(r"\s*(\d+)\s*:\s*(.+)$", body)
            if m:
                label, body = m.group(1), m.group(2)

        expr = Parser(tokenize(body)).parse_expr()
        clauses.append(
            Clause(
                kind=kind,
                expr=expr,
                label=label,
                source=body.strip(),
                result_name=result_name,
                origin="source",
            )
        )

    if not clauses:
        return None
    return FunctionSpec(name=name, params=params, return_type=None, clauses=clauses, unroll=unroll)


def merge_specs(primary: FunctionSpec | None, extra: FunctionSpec | None) -> FunctionSpec | None:
    """仕様ファイルとソース内契約を1つにまとめる。"""
    if primary is None:
        return extra
    if extra is None:
        return primary
    merged = FunctionSpec(
        name=primary.name,
        params=primary.params or extra.params,
        return_type=primary.return_type or extra.return_type,
        clauses=list(extra.clauses) + list(primary.clauses),
        unroll=primary.unroll if primary.unroll is not None else extra.unroll,
        line=primary.line,
    )
    return merged
