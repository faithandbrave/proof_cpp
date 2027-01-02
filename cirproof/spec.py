"""関数契約を記述する仕様ファイル (`.proof`) の構文解析。

仕様は C++ ソースとは別のファイルに書く。記法は Rattle と、その契約を書く証明
支援系 AnTT に寄せてある。節は `requires { ... }` のようにカッコで囲み、式は
AnTT と同じく関数適用を並置で書く。

    -- 2つの int を足す関数の契約
    fn add (a : int) (b : int) -> int {
        requires { intMin ≤ a + b × a + b ≤ intMax }
        ensures  { result ≡ a + b }
    }

記号は AnTT の綴りと ASCII の綴りの両方を受け付ける。

    ≡ ==      等しい
    ≢ !=      等しくない
    ≤ <=      以下         ≥ >=  以上
    × ∧ &&    かつ         ∨ ||  または
    ¬ !       でない       →     ならば
    λ x. e    関数         let x = e in f

式の中の整数は数学的な整数（桁あふれのない整数）として解釈する。`intMax` の
ような定数はターゲット環境から供給される（`INT_MAX` と書いてもよい）。ループを
含む関数では `invariant` でループ不変条件を与えるか、`unroll` で展開回数を指定
する。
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
class Real(Expr):
    """小数のリテラル。浮動小数点の比較に使う。"""

    value: float


@dataclass
class Ref(Expr):
    name: str

    def __str__(self) -> str:
        return self.name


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
class Lambda(Expr):
    param: str
    body: Expr


@dataclass
class Let(Expr):
    name: str
    value: Expr
    body: Expr


@dataclass
class Quant(Expr):
    """`∀ i. 式` と `∃ i. 式`。有界量化は `0 ≤ i × i < n → …` の形で書く。"""

    kind: str  # "∀" または "∃"
    var: str
    body: Expr

    def __str__(self) -> str:
        return f"{self.kind} {self.var}. {self.body}"


@dataclass
class Member(Expr):
    """`s.count`。構造体のメンバを指す。"""

    base: Expr
    name: str

    def __str__(self) -> str:
        return f"{self.base}.{self.name}"


@dataclass
class Index(Expr):
    """`p[i]`。記憶域の1要素を指す。"""

    base: Expr
    index: Expr


@dataclass
class Range(Expr):
    """`p[lo .. hi]`。記憶域の連続した範囲を指す。"""

    base: Expr
    low: Expr
    high: Expr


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
    origin: str = "spec-file"  # spec-file / source / stdlib
    qualifier: str = ""  # 資源の種別（new と new[] の区別など）


@dataclass
class TypeSpec:
    """型の不変条件。`type Buffer { invariant { … } }` の形で書く。

    公開メンバ関数の入口で仮定し、出口で証明義務にする。private メンバと公開
    メンバ関数の組は、Rust の `unsafe` が担う「安全な抽象」と同じ構造を持つ。
    """

    name: str
    clauses: list[Clause] = field(default_factory=list)
    line: int = 0
    # `member data_ : int* at 0` と宣言したメンバの並び。(名前, 型表記, 添字)。
    # メンバの名前は ClangIR の `cir.get_member` にしか現れないため、その
    # メンバに触るコードが同じ翻訳単位にないと契約から指せない。ヘッダだけを
    # 見る翻訳単位でもクラスの契約を使えるよう、並びを書けるようにする。
    members: list[tuple[str, str, int]] = field(default_factory=list)

    def of_kind(self, kind: str) -> list[Clause]:
        return [c for c in self.clauses if c.kind == kind]


@dataclass
class PredicateSpec:
    """ユーザー定義の述語。`predicate sorted (a : int*) (n : int) { … }`。

    使うところで展開する。検証器が持っている語彙（`size` や `separated`）は
    決まった数しかないので、それ以上の性質に名前を付けるための仕組みである。
    記憶域を引数に取れるのは、展開してから評価するためで、記憶域について量化
    しているわけではない。
    """

    name: str
    params: list[tuple[str, str]]  # (型表記, 引数名)
    body: Expr
    source: str = ""
    line: int = 0


@dataclass
class GhostSpec:
    """仕様のなかだけで使う関数。`ghost fn sum_to (n : int) : int { axiom { … } }`。

    C++ の関数ではなく、仕様を書くための関数である。再帰的な定義を公理として
    与えられるので、「0 から n までの和」のような、C++ の側に対応する実装が
    なくても書きたい量を名前で呼べるようになる。SMT ソルバにとっては未解釈
    関数で、公理が決めるぶんだけ性質が分かる。

    公理は証明の対象ではなく前提である。矛盾した公理を書くとそこから何でも
    証明できるので、読み込んだ時点で充足可能かどうかを確かめる。
    """

    name: str
    params: list[tuple[str, str]]
    return_type: str
    axioms: list[Clause] = field(default_factory=list)
    line: int = 0


@dataclass
class LemmaSpec:
    """補題。証明義務になり、通れば以後は仮定として使える。

    `lemma name (n : int) { requires { … } ensures { … } }` の形で書く。
    `by induction n` を付けると、基底（n = 0）と段階（n → n + 1）に分けて
    証明する。SMT ソルバは帰納法を自分では使えないので、この 2 つに割って
    渡すことで、添字についての帰納的な性質を証明できるようにする。

    引数は整数型だけ。記憶域についての性質は、述語にして使う場所で展開する。
    補題は引数について全称量化した形で仮定に加わるので、記憶域を引数に取ると
    「記憶域について量化する」ことになり、この論理では表せない。
    """

    name: str
    params: list[tuple[str, str]]
    clauses: list[Clause] = field(default_factory=list)
    induction_var: str | None = None
    line: int = 0

    def of_kind(self, kind: str) -> list[Clause]:
        return [c for c in self.clauses if c.kind == kind]


@dataclass
class FunctionSpec:
    name: str
    params: list[tuple[str, str]]  # (型表記, 引数名)
    return_type: str | None
    clauses: list[Clause] = field(default_factory=list)
    unroll: int | None = None
    line: int = 0
    # const メンバ関数か。同名の const 版と非 const 版を区別するために使う。
    is_const: bool = False

    def of_kind(self, kind: str) -> list[Clause]:
        return [c for c in self.clauses if c.kind == kind]

    def invariants_for(self, loop_index: int) -> list[Clause]:
        return self._for_loop("invariant", loop_index)

    def decreases_for(self, loop_index: int) -> list[Clause]:
        return self._for_loop("decreases", loop_index)

    def _for_loop(self, kind: str, loop_index: int) -> list[Clause]:
        out = []
        for c in self.clauses:
            if c.kind != kind:
                continue
            if c.label is None or c.label == str(loop_index):
                out.append(c)
        return out

    def invariants_for_label(self, label: str) -> list[Clause]:
        """`goto` のラベルに書かれた不変条件。

        番号で指すループと違い、ラベルは名前で指す。名前を書いていない節まで
        拾うと、同じ関数の `for` 文に向けて書いた不変条件がラベルにも課され
        てしまうので、名前が一致するものだけを返す。
        """
        return [c for c in self.clauses if c.kind == "invariant" and c.label == label]

    def decreases_for_label(self, label: str) -> list[Clause]:
        return [c for c in self.clauses if c.kind == "decreases" and c.label == label]

    @property
    def param_names(self) -> list[str]:
        return [name for _, name in self.params]


def referenced_names(expr: Expr) -> set[str]:
    """式のなかに現れる名前（関数適用と識別子）を集める。"""
    found: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, Call):
            found.add(node.name)
            for arg in node.args:
                walk(arg)
        elif isinstance(node, Ref):
            found.add(node.name)
        elif isinstance(node, Unary):
            walk(node.operand)
        elif isinstance(node, Binary):
            walk(node.lhs)
            walk(node.rhs)
        elif isinstance(node, Cond):
            walk(node.cond)
            walk(node.then)
            walk(node.otherwise)
        elif isinstance(node, Lambda):
            walk(node.body)
        elif isinstance(node, Let):
            walk(node.value)
            walk(node.body)
        elif isinstance(node, Quant):
            walk(node.body)
        elif isinstance(node, Member):
            walk(node.base)
        elif isinstance(node, Index):
            walk(node.base)
            walk(node.index)
        elif isinstance(node, Range):
            walk(node.base)
            walk(node.low)
            walk(node.high)

    walk(expr)
    return found


def names_used(
    clauses: list[Clause], predicates: dict[str, PredicateSpec]
) -> set[str]:
    """節のなかで使われている名前。述語の本体もたどる。"""
    found: set[str] = set()
    pending = list(clauses)
    seen_predicates: set[str] = set()
    while pending:
        clause = pending.pop()
        names = referenced_names(clause.expr)
        found |= names
        for name in names & predicates.keys():
            if name in seen_predicates:
                continue
            seen_predicates.add(name)
            pending.append(
                Clause(kind="predicate", expr=predicates[name].body, source=name)
            )
    return found


class SpecError(Exception):
    pass


# --- 字句解析 --------------------------------------------------------------

_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<comment>--[^\n]*|//[^\n]*|/\*.*?\*/)
  | (?P<real>\d+\.\d+(?:[eE][-+]?\d+)?)
  | (?P<number>0[xX][0-9a-fA-F]+|\d+)
  # `$` は、ラムダのマングル名（`_ZZ11fooiENK3$_0clEi` など）に現れる。
  # 名前の一部として受け取らないと、ラムダに契約を書けない。
  | (?P<ident>[A-Za-z_$][A-Za-z_0-9'$]*)
  | (?P<op>
        ::|<<|>>|<=|>=|==|!=|&&|\|\||->|\.\.|/\\|\\/|
        [≤≥≡≢∧∨¬→×λ∀∃]|
        [-+*/%<>!?:;,(){}=\[\].\\&~]
    )
    """,
    re.VERBOSE | re.DOTALL,
)

# AnTT の綴りへ正規化する。検証器は正規化後の綴りだけを見る。
_NORMALIZE = {
    "==": "≡",
    "!=": "≢",
    "<=": "≤",
    ">=": "≥",
    "&&": "×",
    "∧": "×",
    # Coq などで論理積・論理和に使う綴り。打てる記号が限られる環境のため。
    # 入れておかないと `\\` がラムダとして読まれ、λ の話になって分からない。
    "/\\": "×",
    "\\/": "∨",
    "||": "∨",
    "!": "¬",
    "->": "→",
    "\\": "λ",
    "forall": "∀",
    "exists": "∃",
}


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
            if kind == "op":
                value = _NORMALIZE.get(value, value)
            tokens.append(Token(kind, value, line))
        pos = m.end()
    tokens.append(Token("eof", "", line))
    return tokens


def _is_atom_call(node: object) -> bool:
    """引数のない呼び出しは、ひとつの名前として扱ってよい。"""
    return isinstance(node, Call) and not node.args


def unparse(node: object) -> str:
    """式を、書いたときに近い形の文字列に戻す。

    誤りを知らせるときに内部表現をそのまま見せると読めないので、ここで整える。
    カッコは、読み違えようのないところでは省く。
    """
    if isinstance(node, Num):
        return str(node.value)
    if isinstance(node, Ref):
        return node.name
    if isinstance(node, Unary):
        return f"{node.op} {unparse(node.operand)}"
    if isinstance(node, Binary):
        left, right = unparse(node.lhs), unparse(node.rhs)
        # 関数適用は並置で書くので、二項演算の項になるときはカッコで囲む。
        # そうしないと `max x y + 1` が `max x (y + 1)` に読めてしまう。
        if isinstance(node.lhs, (Binary, Call)) and not _is_atom_call(node.lhs):
            left = f"({left})"
        if isinstance(node.rhs, (Binary, Call)) and not _is_atom_call(node.rhs):
            right = f"({right})"
        return f"{left} {node.op} {right}"
    if isinstance(node, Lambda):
        return f"λ {node.param}. {unparse(node.body)}"
    if isinstance(node, Let):
        return f"let {node.name} = {unparse(node.value)} in {unparse(node.body)}"
    if isinstance(node, Quant):
        return f"{node.kind} {node.var}. {unparse(node.body)}"
    if isinstance(node, Member):
        return f"{unparse(node.base)}.{node.name}"
    if isinstance(node, Index):
        return f"{unparse(node.base)}[{unparse(node.index)}]"
    if isinstance(node, Call):
        return " ".join([node.name, *(unparse(a) for a in node.args)])
    return str(node)


# --- 構文解析 --------------------------------------------------------------

# 優先順位の低いものから並べる。`→` だけ右結合。
# 比較の演算子。連鎖した比較（`0 ≤ k ≤ 1`）をまとめて扱うために名前を付ける。
_COMPARISONS = ("≡", "≢", "≤", "<", "≥", ">")

_BINARY_LEVELS: list[tuple[str, ...]] = [
    ("→",),
    ("∨",),
    ("×",),
    _COMPARISONS,
    ("<<", ">>"),
    ("+", "-"),
    ("*", "/", "%"),
]

# 標準ライブラリの契約表だけが使う節。`.proof` に書いても呼び出し側の
# 置き換えにしか効かないので、利用者向けの一覧には出さない。
_LIBRARY_ONLY_KINDS = (
    # 引数のオブジェクトに旗を立てる。`sets` は `this` の旗を立てる節なので、
    # `regex_search(s, m, r)` のように結果を引数へ書く関数には当てられない。
    # 「どの引数の」「どの旗か」を 2 つ並べて書く。
    "sets_arg",
    # 先頭と個数で表す範囲。大きさの分かる領域でだけ、その個数が収まっている
    # ことを確かめる。`fill_n` や `copy_n` のように、終端ではなく個数で区切る
    # 操作に付ける。事前条件として書くと、大きさの分からないポインタを渡す
    # 呼び出しが必ず落ちる。
    "counted_range",
    # 終端まで読む文字列。大きさの分かる領域でだけ、終端がその中にあることを
    # 確かめる。大きさが分からないポインタでは何も言わない。事前条件として
    # 書いてしまうと、`strlen(p)` が `const char*` の引数では必ず落ちる。
    "nul_terminated",
    # 列を書き換えるアルゴリズム。要素の値を捨てる目印で、契約表の側だけに置く。
    "writes_elements",
    # スレッドの本体へ引数を渡す構築。渡した先の寿命を見るための目印。
    "starts_thread",
    # 第1引数のその状態を、分からなくする。`clears`（偽にする）とは違う。
    "forgets",
    # 戻り値の旗を、条件そのものとして置く。
    "sets_result_pred",
    # 戻り値の旗を、分からないものとして置く。
    "sets_result_unknown",
    # 値で返ってきたオブジェクトが持っている値を置く。
    "sets_result_value",
    # 旗を、条件そのものとして置く（代入であって等号ではない）。
    "sets_pred",
    # 取れたかどうかが戻り値で決まる取得（try_lock）。両方の道を作る。
    "tries_acquire",
    # 所有だけを手放し、解放はしない（unique_ptr::release）。
    "hands_over",
)

# 状態の名前を 1 つだけ書く節。条件式を書いても当たらないので、読み込みの
# 時点で弾く。`swaps` は入れ替える 2 つを引数の並びから取るので、ここでも
# 名前は 1 つである。
_NAME_ONLY_KINDS = frozenset(
    {"sets", "clears", "returns", "counts", "swaps", "copies"}
)

_CLAUSE_KINDS = (
    # 返したオブジェクトの状態。ソース内の注釈と同じものを `.proof` にも書ける。
    "sets_result",
    "clears_result",
    "requires",
    "ensures",
    "invariant",
    "assume",
    "acquires",
    "releases",
    "allocates",
    "frees",
    "owns",
    "decreases",
    "modifies",
    "sets",
    "clears",
    "returns",
    "returns_pred",
    "counts",
    "derives",
    "invalidates",
    "throws",
    "may_return_null",
    "blocking",
    # 連想コンテナが、その鍵を持つようになる／持たなくなる。
    "inserts",
    "removes",
    # 先頭と末尾のイテレータが、同じ列の正しい並びであること。
    "same_range",
    # 相手の状態をそのまま受け取る（コピー代入・ムーブ代入）。等号で結ぶのでは
    # なく代入として扱うので、古い状態との間で矛盾が起きない。
    "copies",
    # 相手と状態を入れ替える（swap）。
    "swaps",

)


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

    def parse_file(self) -> list[FunctionSpec | TypeSpec | PredicateSpec | LemmaSpec]:
        specs: list[FunctionSpec | TypeSpec | PredicateSpec | LemmaSpec] = []
        while self.current.kind != "eof":
            if self.at("type"):
                specs.append(self.parse_type())
            elif self.at("ghost"):
                specs.append(self.parse_ghost())
            elif self.at("predicate"):
                specs.append(self.parse_predicate())
            elif self.at("lemma"):
                specs.append(self.parse_lemma())
            else:
                specs.append(self.parse_function())
        return specs

    def parse_ghost(self) -> GhostSpec:
        line = self.current.line
        self.expect("ghost")
        if not (self.accept("fn") or self.accept("function")):
            raise SpecError(f"{line} 行目: `ghost fn 名前 (引数) : 型` の形で書くこと")
        name = self.qualified_name("関数の名前")
        params = self.parse_params()
        if not params:
            raise SpecError(f"{line} 行目: 仕様のなかだけで使う関数にも引数が 1 つ以上要る")
        for ty, pname in params:
            if "*" in ty or "&" in ty:
                raise SpecError(
                    f"{line} 行目: 引数 `{pname}` が記憶域を指している。"
                    "仕様のなかだけで使う関数の引数は整数型だけにすること"
                )
        self.expect(":")
        words: list[str] = []
        while self.current.kind == "ident":
            words.append(self.current.text)
            self.pos += 1
        if not words:
            raise SpecError(f"{line} 行目: 戻り値の型が必要")
        spec = GhostSpec(name=name, params=params, return_type=" ".join(words), line=line)
        self.expect("{")
        while not self.at("}"):
            kind_tok = self.current
            if kind_tok.kind != "ident" or kind_tok.text != "axiom":
                raise SpecError(
                    f"{kind_tok.line} 行目: 仕様のなかだけで使う関数には `axiom` を書く"
                )
            self.pos += 1
            self.expect("{")
            start = self.pos
            expr = self.parse_expr()
            source = " ".join(tok.text for tok in self.tokens[start : self.pos])
            self.expect("}")
            self.accept(";")
            spec.axioms.append(
                Clause(kind="axiom", expr=expr, source=source, line=kind_tok.line)
            )
        self.expect("}")
        if not spec.axioms:
            raise SpecError(
                f"{line} 行目: 公理が 1 つもない関数は、何の性質も持たないので書く意味がない"
            )
        return spec

    def parse_predicate(self) -> PredicateSpec:
        line = self.current.line
        self.expect("predicate")
        name = self.qualified_name("述語の名前")
        params = self.parse_params()
        if not params:
            raise SpecError(f"{line} 行目: 述語には引数が 1 つ以上要る")
        self.expect("{")
        start = self.pos
        body = self.parse_expr()
        source = " ".join(tok.text for tok in self.tokens[start : self.pos])
        self.expect("}")
        self.accept(";")
        return PredicateSpec(name=name, params=params, body=body, source=source, line=line)

    def parse_lemma(self) -> LemmaSpec:
        line = self.current.line
        self.expect("lemma")
        name = self.qualified_name("補題の名前")
        params = self.parse_params()
        if not params:
            raise SpecError(f"{line} 行目: 補題には引数が 1 つ以上要る")
        for ty, pname in params:
            if "*" in ty or "&" in ty:
                raise SpecError(
                    f"{line} 行目: 補題の引数 `{pname}` が記憶域を指している。"
                    "補題は引数について全称量化した形で仮定に加わるので、引数は"
                    "整数型だけにすること（記憶域についての性質は `predicate` に"
                    "して、使う場所で展開する）"
                )
        induction_var: str | None = None
        if self.current.kind == "ident" and self.current.text == "by":
            self.pos += 1
            if not (self.current.kind == "ident" and self.current.text == "induction"):
                raise SpecError(f"{self.current.line} 行目: `by induction 引数名` の形で書くこと")
            self.pos += 1
            var = self.current
            if var.kind != "ident":
                raise SpecError(f"{var.line} 行目: `induction` のあとに引数名が必要")
            self.pos += 1
            if var.text not in [pname for _, pname in params]:
                raise SpecError(
                    f"{var.line} 行目: `{var.text}` は補題の引数にない。"
                    "帰納法を回す引数の名前を書くこと"
                )
            induction_var = var.text
        spec = LemmaSpec(name=name, params=params, induction_var=induction_var, line=line)
        self.expect("{")
        while not self.at("}"):
            kind_tok = self.current
            if kind_tok.kind != "ident" or kind_tok.text not in ("requires", "ensures"):
                raise SpecError(
                    f"{kind_tok.line} 行目: 補題には `requires` と `ensures` が書ける"
                )
            self.pos += 1
            self.expect("{")
            start = self.pos
            expr = self.parse_expr()
            source = " ".join(tok.text for tok in self.tokens[start : self.pos])
            self.expect("}")
            self.accept(";")
            spec.clauses.append(
                Clause(kind=kind_tok.text, expr=expr, source=source, line=kind_tok.line)
            )
        self.expect("}")
        if not spec.of_kind("ensures"):
            raise SpecError(f"{line} 行目: 補題には `ensures` が要る（示したいこと）")
        return spec

    def template_suffix(self) -> str:
        """`<int>` のようなテンプレート実引数を、綴りのまま読む。

        実体化された関数しか ClangIR に現れないので、契約も `Box<int>::twice`
        のように実引数まで書いて指せるようにする。`Vec<Box<int>>` の `>>` は
        1 つのトークンになるので、深さを 2 つ閉じたものとして数える。
        """
        depth = 0
        text = ""
        while True:
            tok = self.current
            if tok.kind == "eof":
                raise SpecError(f"{tok.line} 行目: テンプレート実引数が閉じていない")
            self.pos += 1
            # マングル名から戻した綴り（`Ring<int, 4>`）に揃える。報告に出る
            # 名前を 1 つにしておくため。
            text += ", " if tok.text == "," else tok.text
            if tok.text == "<":
                depth += 1
            elif tok.text == ">":
                depth -= 1
            elif tok.text == ">>":
                depth -= 2
            if depth <= 0:
                break
        if depth < 0:
            raise SpecError(f"{self.current.line} 行目: `>` が多い")
        return text

    # 利用者が定義する演算子の名前。`operator+` のように綴る。
    _OPERATOR_SPELLINGS = (
        "<=>", "<<=", ">>=", "->*",
        "==", "!=", "<=", ">=", "&&", "||", "++", "--", "+=", "-=", "*=", "/=",
        "%=", "&=", "|=", "^=", "<<", ">>", "->", "()", "[]",
        "+", "-", "*", "/", "%", "^", "&", "|", "~", "!", "=", "<", ">", ",",
    )

    def _operator_suffix(self) -> str | None:
        """`operator` に続く綴りを読む。

        記号（`operator+`、`operator[]`）のほか、変換演算子の型名
        （`operator int`、`operator unsigned long`）も受け取る。
        """
        if self.current.kind == "ident":
            words: list[str] = []
            while self.current.kind == "ident":
                words.append(self.current.text)
                self.pos += 1
            return " " + " ".join(words)
        for spelling in self._OPERATOR_SPELLINGS:
            saved = self.pos
            matched = True
            for piece in self._operator_pieces(spelling):
                if self.current.kind == "op" and self.current.text == piece:
                    self.pos += 1
                else:
                    matched = False
                    break
            if matched:
                return spelling
            self.pos = saved
        return None

    @staticmethod
    def _operator_pieces(spelling: str) -> list[str]:
        """綴りを、字句解析が返す単位に割る。

        字句解析は `==` を `≡` のように正規化するので、その形で突き合わせる。
        `[]` のように 2 つの字句に割れるものもある。
        """
        known = {
            "<=>": ["≤", ">"],
            "<<=": ["<<", "="],
            ">>=": [">>", "="],
            "->*": ["→", "*"],
            "()": ["(", ")"],
            "[]": ["[", "]"],
            "++": ["+", "+"],
            "--": ["-", "-"],
            "+=": ["+", "="],
            "-=": ["-", "="],
            "*=": ["*", "="],
            "/=": ["/", "="],
            "%=": ["%", "="],
            "&=": ["&", "="],
            "|=": ["|", "="],
            "^=": ["^", "="],
            "==": ["≡"],
            "!=": ["≢"],
            "<=": ["≤"],
            ">=": ["≥"],
            "&&": ["×"],
            "||": ["∨"],
            "->": ["→"],
            "!": ["¬"],
        }
        return known.get(spelling, [spelling])

    def qualified_name(self, what: str) -> str:
        """`geo::clamp_to` や `Box<int>::twice` のような名前を読む。"""
        tok = self.current
        if tok.kind != "ident":
            raise SpecError(f"{tok.line} 行目: {what}が必要")
        self.pos += 1
        parts = [tok.text]
        if tok.text == "operator":
            suffix = self._operator_suffix()
            if suffix is None:
                raise SpecError(
                    f"{tok.line} 行目: `operator` のあとに演算子の綴りが必要"
                )
            parts[-1] += suffix
        if self.at("<") and not parts[-1].startswith("operator"):
            parts[-1] += self.template_suffix()
        while self.at("::"):
            self.pos += 1
            # 破棄子は `Box::~Box` と綴る。
            tilde = ""
            if self.at("~"):
                self.pos += 1
                tilde = "~"
            part = self.current
            if part.kind != "ident":
                raise SpecError(f"{part.line} 行目: `::` のあとに名前が必要")
            self.pos += 1
            name = tilde + part.text
            if name == "operator":
                suffix = self._operator_suffix()
                if suffix is None:
                    raise SpecError(
                        f"{part.line} 行目: `operator` のあとに演算子の綴りが必要"
                    )
                name += suffix
            elif self.at("<"):
                name += self.template_suffix()
            parts.append(name)
        return "::".join(parts)

    def parse_params(self) -> list[tuple[str, str]]:
        """`(n : int) (a : int*)` のような仮引数の並びを読む。"""
        params: list[tuple[str, str]] = []
        while self.at("("):
            self.expect("(")
            while not self.at(")"):
                pname_tok = self.current
                if pname_tok.kind != "ident":
                    raise SpecError(f"{pname_tok.line} 行目: 引数名が必要")
                self.pos += 1
                self.expect(":")
                words: list[str] = []
                # `Ring<int, 4>*` のように、テンプレート実引数のなかにも `,` が
                # 来る。深さを数えて、引数の切れ目と区別する。
                depth = 0
                while not (depth == 0 and (self.at(")") or self.at(","))):
                    if self.current.kind == "eof":
                        raise SpecError(f"{self.current.line} 行目: `)` が必要")
                    text = self.current.text
                    if text == "<":
                        depth += 1
                    elif text == ">":
                        depth -= 1
                    elif text == ">>":
                        depth -= 2
                    words.append(text)
                    self.pos += 1
                if not words:
                    raise SpecError(f"{self.current.line} 行目: 引数の型が必要")
                params.append((" ".join(words), pname_tok.text))
                if not self.accept(","):
                    break
            self.expect(")")
        return params

    def parse_type(self) -> TypeSpec:
        line = self.current.line
        self.expect("type")
        spec = TypeSpec(name=self.qualified_name("型の名前"), line=line)

        self.expect("{")
        while not self.at("}"):
            kind_tok = self.current
            if kind_tok.kind != "ident" or kind_tok.text not in (
                "invariant",
                "guarded_by",
                "member",
            ):
                raise SpecError(
                    f"{kind_tok.line} 行目: 型には `invariant`、`guarded_by`、"
                    "`member` が書ける"
                )
            self.pos += 1
            if kind_tok.text == "guarded_by":
                spec.clauses.extend(self.parse_guarded_by(kind_tok.line))
                continue
            if kind_tok.text == "member":
                spec.members.append(self.parse_member_layout(kind_tok.line))
                continue
            self.expect("{")
            start = self.pos
            expr = self.parse_expr()
            source = " ".join(t.text for t in self.tokens[start : self.pos])
            self.expect("}")
            self.accept(";")
            spec.clauses.append(Clause(kind="invariant", expr=expr, source=source))
        self.expect("}")
        return spec

    def parse_member_layout(self, line: int) -> tuple[str, str, int]:
        """`member data_ : int* at 0` を読む。

        メンバの名前と型と並び順を宣言する。クラスをヘッダで宣言し、そのメンバに
        触るコードが別の翻訳単位にあるとき、呼び出し側では名前が ClangIR に
        現れない。そこでも契約を使えるようにするための宣言である。
        """
        name_tok = self.current
        if name_tok.kind != "ident":
            raise SpecError(f"{line} 行目: `member` のあとにメンバの名前が必要")
        self.pos += 1
        self.expect(":")
        words: list[str] = []
        while (
            self.current.kind == "ident" and self.current.text != "at"
        ) or self.current.text in ("*", "&"):
            words.append(self.current.text)
            self.pos += 1
        if not words:
            raise SpecError(f"{line} 行目: `member` に型が必要")
        if not (self.current.kind == "ident" and self.current.text == "at"):
            raise SpecError(
                f"{self.current.line} 行目: `member 名 : 型 at 添字` の形で書くこと"
            )
        self.pos += 1
        index_tok = self.current
        if index_tok.kind != "number":
            raise SpecError(f"{index_tok.line} 行目: `at` のあとに添字が必要")
        self.pos += 1
        self.accept(";")
        return (name_tok.text, " ".join(words), int(index_tok.text, 0))

    def parse_guarded_by(self, line: int) -> list[Clause]:
        """`guarded_by m { n, tail }` を、メンバごとの条項にほどく。

        Clang の Thread Safety Analysis の `GUARDED_BY` と同じ考えで、
        「このメンバは、このロックを保持しているあいだだけ触ってよい」と宣言する。
        メンバへの属性は ClangIR がまだ扱えないため、仕様ファイルに書く。
        """
        lock_tok = self.current
        if lock_tok.kind != "ident":
            raise SpecError(f"{line} 行目: `guarded_by` のあとにロックのメンバ名が必要")
        self.pos += 1
        self.expect("{")
        clauses: list[Clause] = []
        while not self.at("}"):
            member = self.current
            if member.kind != "ident":
                raise SpecError(f"{member.line} 行目: 守られるメンバの名前が必要")
            self.pos += 1
            clauses.append(
                Clause(
                    kind="guarded_by",
                    expr=Ref(member.text),
                    qualifier=lock_tok.text,
                    source=f"{member.text} は {lock_tok.text} が守る",
                    line=member.line,
                )
            )
            if not self.accept(","):
                break
        self.expect("}")
        self.accept(";")
        if not clauses:
            raise SpecError(f"{line} 行目: `guarded_by` に守られるメンバがない")
        return clauses

    def parse_function(self) -> FunctionSpec:
        line = self.current.line
        if not (self.accept("fn") or self.accept("function")):
            raise SpecError(f"{line} 行目: `fn` で始まる関数仕様が必要")

        # 名前空間やクラスの中の関数は `geo::clamp_to` のように書く。テンプレート
        # は実体化したものが `add<int>` / `Box<int>::twice` として現れる。実引数を
        # 書かなければ、実体化したものすべてに当たる。
        name = self.qualified_name("関数名")

        # 仮引数は `(n : int)` の形で、いくつでも並べられる。
        params = self.parse_params()

        # const メンバ関数は、引数のあとに const と書いて区別する。
        # 同じ名前の const 版と非 const 版は、これで別の契約を与えられる。
        is_const = bool(self.accept("const"))
        if not is_const and params:
            # 書き忘れても、`this` を `const T*` と宣言していればそれを signal と
            # して読む。そう書いたのに非 const 版に当たると、書いた覚えのない
            # 関数に契約が付くことになる。
            first_type, first_name = params[0]
            if first_name == "this" and "const" in first_type.split():
                is_const = True

        return_type = None
        if self.accept("→"):
            words = []
            while self.current.kind == "ident" or self.current.text in ("*", "&"):
                words.append(self.current.text)
                self.pos += 1
            return_type = " ".join(words)

        spec = FunctionSpec(
            name=name, params=params, return_type=return_type, line=line, is_const=is_const
        )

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
                self.accept(";")
                continue

            if kind not in _CLAUSE_KINDS:
                raise SpecError(
                    f"{spec_line} 行目: 未知の節 {kind!r}"
                    "（" + " / ".join(_CLAUSE_KINDS) + " / unroll のいずれか）"
                )

            # `invariant 1 { ... }` のようにループ番号を指定できる。`goto` の
            # ラベルは名前で指す（`invariant loop { ... }`）。節の本体は必ず
            # `{` で始まるので、ここに識別子があればラベルである。
            label = None
            if kind in ("invariant", "decreases") and self.current.kind in ("number", "ident"):
                label = self.current.text
                self.pos += 1
                self.accept(":")

            self.expect("{")
            start = self.pos
            expr = self.parse_expr()
            source = " ".join(t.text for t in self.tokens[start : self.pos])
            self.expect("}")
            self.accept(";")
            # 状態の名前を 1 つ書く節に、条件式を書いていないか。`clears` に
            # `b.n ≡ 0` と書きたくなるが、それは `ensures` の仕事である。
            # 当てる側で落とすと気づきにくいので、読み込みの時点で言う。
            if kind in _NAME_ONLY_KINDS and not isinstance(expr, Ref):
                raise SpecError(
                    f"{spec_line} 行目: `{kind}` には状態の名前を 1 つ書く"
                    f"（`{kind} {{ engaged }}` のように）。"
                    f"`{source}` は条件や式になっている。"
                    "条件を課すなら `requires` か `ensures` に書くこと"
                )
            spec.clauses.append(
                Clause(kind=kind, expr=expr, label=label, source=source, line=spec_line)
            )

        self.expect("}")
        return spec

    # 式 -------------------------------------------------------------------

    def parse_expr(self) -> Expr:
        # `∀ i. 式` / `∃ i. 式`。ASCII では forall / exists と書ける。
        for sign in ("∀", "∃"):
            if self.at(sign) or (self.current.kind == "ident" and self.current.text in
                                 ("forall", "exists") and _NORMALIZE[self.current.text] == sign):
                self.pos += 1
                names: list[str] = []
                while self.current.kind == "ident":
                    names.append(self.current.text)
                    self.pos += 1
                if not names:
                    raise SpecError(f"{self.current.line} 行目: {sign} の変数名が必要")
                self.expect(".")
                body = self.parse_expr()
                for vname in reversed(names):
                    body = Quant(sign, vname, body)
                return body

        if self.at("λ"):
            self.pos += 1
            names: list[str] = []
            while self.current.kind == "ident":
                names.append(self.current.text)
                self.pos += 1
            if not names:
                raise SpecError(f"{self.current.line} 行目: λ の引数名が必要")
            self.expect(".")
            body = self.parse_expr()
            for pname in reversed(names):
                body = Lambda(pname, body)
            return body

        if self.at("let"):
            self.pos += 1
            name_tok = self.current
            if name_tok.kind != "ident":
                raise SpecError(f"{name_tok.line} 行目: let の変数名が必要")
            self.pos += 1
            # 型注釈は読み飛ばす（`let x : int = e in f`）。
            if self.accept(":"):
                while not self.at("="):
                    self.pos += 1
            self.expect("=")
            value = self.parse_expr()
            if not self.accept("in"):
                raise SpecError(f"{self.current.line} 行目: let には `in` が必要")
            return Let(name_tok.text, value, self.parse_expr())

        if self.at("if"):
            self.pos += 1
            cond = self.parse_expr()
            if not self.accept("then"):
                raise SpecError(f"{self.current.line} 行目: if には `then` が必要")
            then = self.parse_expr()
            if not self.accept("else"):
                raise SpecError(f"{self.current.line} 行目: if には `else` が必要")
            return Cond(cond, then, self.parse_expr())

        return self.parse_binary(0)

    def parse_binary(self, level: int) -> Expr:
        if level >= len(_BINARY_LEVELS):
            return self.parse_unary()
        ops = _BINARY_LEVELS[level]

        if ops == ("→",):
            # 含意は右結合。
            lhs = self.parse_binary(level + 1)
            if self.current.kind == "op" and self.at("→"):
                self.pos += 1
                return Binary("→", lhs, self.parse_binary(level))
            return lhs

        node = self.parse_binary(level + 1)
        while self.current.kind == "op" and self.current.text in ops:
            op = self.current.text
            self.pos += 1
            rhs = self.parse_binary(level + 1)
            if ops is _COMPARISONS and isinstance(node, Binary) and node.op in ops:
                # 連鎖した比較は、数学と同じ意味に読む。`0 ≤ k ≤ 1` は
                # `(0 ≤ k) ≤ 1`（真偽値と数の比較）ではなく
                # `0 ≤ k × k ≤ 1` である。真偽値と数を比べる式として読むと、
                # 常に成り立つ条件になってしまい、書いた契約が黙って空振りする。
                node = Binary("×", node, Binary(op, node.rhs, rhs))
            else:
                node = Binary(op, node, rhs)
        return node

    def parse_unary(self) -> Expr:
        tok = self.current
        if tok.kind == "op" and tok.text in ("-", "+", "¬", "*"):
            self.pos += 1
            return Unary(tok.text, self.parse_unary())
        return self.parse_application()

    def parse_application(self) -> Expr:
        """関数適用は AnTT と同じく並置で書く（`abs x`、`max a b`）。"""
        at = self.current
        head = self.parse_atom()
        args: list[Expr] = []
        while self._starts_atom():
            args.append(self.parse_atom())
        if not args:
            return head
        if isinstance(head, Ref):
            return Call(head.name, args)
        raise SpecError(f"{at.line} 行目: 関数適用の先頭には名前を書くこと")

    def _starts_atom(self) -> bool:
        tok = self.current
        if tok.kind in ("number", "real"):
            return True
        if tok.kind == "ident":
            return tok.text not in ("in", "then", "else", "let", "if")
        return tok.kind == "op" and tok.text == "("

    def parse_atom(self) -> Expr:
        node = self.parse_atom_head()
        # `p[i]`、`p[lo .. hi]`、`s.member` の後置。
        while self.at("[") or self.at("."):
            if self.at("."):
                self.pos += 1
                field = self.current
                if field.kind != "ident":
                    raise SpecError(f"{field.line} 行目: `.` のあとにメンバ名が必要")
                self.pos += 1
                node = Member(node, field.text)
                continue
            self.expect("[")
            low = self.parse_expr()
            if self.accept(".."):
                high = self.parse_expr()
                self.expect("]")
                node = Range(node, low, high)
            else:
                self.expect("]")
                node = Index(node, low)
        return node

    def parse_atom_head(self) -> Expr:
        tok = self.current
        if tok.kind == "number":
            self.pos += 1
            return Num(int(tok.text, 0))
        if tok.kind == "real":
            self.pos += 1
            return Real(float(tok.text))
        if tok.kind == "ident":
            self.pos += 1
            return Ref(tok.text)
        if self.accept("("):
            inner = self.parse_expr()
            self.expect(")")
            return inner
        raise SpecError(f"{tok.line} 行目: 式が必要だが {tok.text!r} が現れた")


def parse_spec_file(text: str) -> list[FunctionSpec]:
    items = Parser(tokenize(text)).parse_file()

    # 同じ関数を 2 度書くと、呼び出し側には後に書いたほうだけが効く。どちらが
    # 使われたのか見出しからは分からないので、誤りとして止める。
    seen: dict[tuple[str, int, bool], int] = {}
    named: dict[str, int] = {}
    for item in items:
        if isinstance(item, (PredicateSpec, LemmaSpec, GhostSpec)):
            first = named.get(item.name)
            if first is not None:
                raise SpecError(
                    f"{item.line} 行目: `{item.name}` の定義が {first} 行目にもある"
                )
            named[item.name] = item.line
            continue
        if isinstance(item, TypeSpec):
            continue
        key = (
            item.name,
            tuple(ty for ty, _ in item.params),
            item.is_const,
        )
        first = seen.get(key)
        if first is not None:
            raise SpecError(
                f"{item.line} 行目: `{item.name}` の契約が {first} 行目にもある。"
                "節を 1 つの `fn` にまとめること"
            )
        seen[key] = item.line
    return items


# --- ソース内契約 (CIR の #cir.annotation) --------------------------------

_CONTRACT_KINDS = {
    "pre": "requires",
    "requires": "requires",
    "post": "ensures",
    "ensures": "ensures",
    "invariant": "invariant",
    "assume": "assume",
    "acquires": "acquires",
    "releases": "releases",
    "allocates": "allocates",
    "frees": "frees",
    "owns": "owns",
    "decreases": "decreases",
    "modifies": "modifies",
    "sets": "sets",
    "clears": "clears",
    "sets_result": "sets_result",
    "clears_result": "clears_result",
    "returns": "returns",
    "counts": "counts",
    "returns_pred": "returns_pred",
    "derives": "derives",
    "invalidates": "invalidates",
    "throws": "throws",
    "may_return_null": "may_return_null",
    "blocking": "blocking",
    # `.proof` に書けるものはソース内の契約にも書ける、という対応を保つ。
    # 片方にしか無いと、同じことを言うのに書き方で差が出る。
    "copies": "copies",
    "swaps": "swaps",
    "inserts": "inserts",
    "removes": "removes",
    "same_range": "same_range",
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
        # 状態の名前を 1 つ書く節に、条件式を書いていないか。`.proof` と同じ
        # 検査をここでも行う。注釈のほうだけ素通りすると、同じ間違いが片方の
        # 書き方でだけ黙って落ちる。
        if kind in _NAME_ONLY_KINDS and not isinstance(expr, Ref):
            raise SpecError(
                f"`{name}` の注釈 `{kind}({body.strip()})`: "
                f"`{kind}` には状態の名前を 1 つ書く（`{kind}(engaged)` のように）。"
                "条件を課すなら `pre` か `post` に書くこと"
            )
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
