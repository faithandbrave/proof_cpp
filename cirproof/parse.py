"""ClangIR のテキスト表現を読み取る。

MLIR の汎用構文を完全に実装するのではなく、`clang -fclangir -emit-cir` が出力
する CIR 方言の形だけを対象にした軽量パーサである。CIR は構造化制御フロー
(`cir.if` / `cir.for` / `cir.scope`) をリージョンとして保持するため、リージョン
の入れ子をそのまま木構造として取り出す。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Region:
    """演算が持つリージョン。`label` は `} body {` のような区切り名。"""

    label: str | None
    ops: list[Op] = field(default_factory=list)


@dataclass
class Op:
    """1つの演算。リージョンを持つ場合は `regions` に入れ子の演算列が入る。"""

    name: str
    results: list[str] = field(default_factory=list)
    operands: list[str] = field(default_factory=list)
    regions: list[Region] = field(default_factory=list)
    header: str = ""
    lines: list[str] = field(default_factory=list)
    # この演算が対応するソースの位置 (ファイル, 行, 列)。
    loc: tuple[str, int, int] | None = None

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def region(self, key: int | str) -> list[Op]:
        """位置またはラベルでリージョンの演算列を取り出す。"""
        if isinstance(key, int):
            return self.regions[key].ops if key < len(self.regions) else []
        for r in self.regions:
            if r.label == key:
                return r.ops
        return []

    def has_region(self, label: str) -> bool:
        return any(r.label == label for r in self.regions)

    def __repr__(self) -> str:  # pragma: no cover - デバッグ用
        return f"Op({self.name}, results={self.results}, operands={self.operands})"


@dataclass
class Func:
    """`cir.func`。"""

    symbol: str
    params: list[tuple[str, str]]  # (SSA 名, 型表記)
    return_type: str | None
    body: list[Op]
    header: str
    annotations: list[str] = field(default_factory=list)
    # null を取らないと分かっている引数（参照など）の SSA 名。
    nonnull_params: set[str] = field(default_factory=set)
    # 特殊メンバ関数の種別。CIR が func_info<#cir.cxx_ctor<T, move>> のように
    # 持っていて、宣言だけの関数にも付く。
    special: str = ""  # "move-ctor" / "copy-ctor" / "move-assign" / "dtor" など


@dataclass
class Global:
    """`cir.global`。変数に付けた注釈もここに入る。"""

    name: str
    type_text: str
    annotations: list[str] = field(default_factory=list)
    init_text: str = ""  # 初期値の表記（`#cir.const_array<[...]>` など）
    # `constant` が付いているか。書き込むと未定義動作になる（[dcl.type.cv]/4）。
    constant: bool = False


@dataclass
class Module:
    aliases: dict[str, str]
    # 属性の別名。`#bfi_a` のような名前から、その本文を引く。
    attr_aliases: dict[str, str]
    attributes: str
    funcs: dict[str, Func]
    globals: dict[str, Global] = field(default_factory=dict)
    # (レコードの型表記, バイトオフセット) -> メンバの名前。クラス型のメンバへの
    # アクセスは `get_member` にならずバイトオフセットの計算として出るため、
    # 名前は `loc` が指すメンバの宣言位置から読む。
    member_names: dict[tuple[str, int], str] = field(default_factory=dict)


_LOC_RE = re.compile(r"\s+loc\((?:[^()\[\]]|\[[^\]]*\])*\)")
# 型の別名。負の非型テンプレート引数があると、別名そのものに `-` が入る
# （`!rec_proof3A3Aranged3Cint2C_-52C_53E`）。
_ALIAS_RE = re.compile(r"^(![A-Za-z_][\w.$-]*)\s*=\s*(.+)$")
# 属性の別名。ビットフィールドの情報（`#bfi_a = #cir.bitfield_info<...>`）が
# モジュールの先頭にまとめて置かれ、演算からは名前で参照される。
_ATTR_ALIAS_RE = re.compile(r"^(#[A-Za-z_][\w.$-]*)\s*=\s*(.+)$")
_SSA_RE = re.compile(r"%[\w.]+")
_RESULT_RE = re.compile(r"^((?:%[\w.]+\s*,\s*)*%[\w.]+)\s*=\s*(.*)$")
_OPNAME_RE = re.compile(r"^([a-z_][\w.]*)")
_BLOCK_LABEL_RE = re.compile(r"^\^([\w.]+)\s*:")
_REGION_LABELS = {
    "cond", "body", "step", "else", "true", "false", "then", "do", "while",
    # cir.cleanup.scope の後始末リージョン。all と normal は常に走り、eh は
    # 例外が飛んだときだけ走る。`delete[]` の解放呼び出しは normal に入る。
    "all", "normal", "eh",
}


class _MangleError(Exception):
    """マングル名のうち、この実装が読めない綴りに当たった。"""


# Itanium ABI の組み込み型の綴り。テンプレート実引数を `Box<int>` のように
# 読める形へ戻すために要る。
# The builtin type codes of the Itanium ABI, needed to render a template
# argument list back into a readable form such as `Box<int>`.
_BUILTIN_TYPES = {
    "v": "void", "w": "wchar_t", "b": "bool", "c": "char", "a": "signed char",
    "h": "unsigned char", "s": "short", "t": "unsigned short", "i": "int",
    "j": "unsigned int", "l": "long", "m": "unsigned long", "x": "long long",
    "y": "unsigned long long", "n": "__int128", "o": "unsigned __int128",
    "f": "float", "d": "double", "e": "long double", "g": "__float128",
    "z": "...", "Dn": "std::nullptr_t", "Di": "char32_t", "Ds": "char16_t",
    "Du": "char8_t", "Da": "auto", "Dc": "decltype(auto)", "Dh": "_Float16",
}


#: ABI が決めている置換の略号。表の番号とは別に、固定の意味を持つ。
_SHORT_SUBSTITUTIONS = {
    "St": "std",
    "Sa": "std::allocator",
    "Sb": "std::basic_string",
    "Ss": "std::string",
    "Si": "std::istream",
    "So": "std::ostream",
    "Sd": "std::iostream",
}

_SUBSTITUTION_RE = re.compile(r"S([0-9A-Z]*)_")


class _Demangler:
    """Itanium ABI のマングル名から、人が読める関数名を組み立てる。

    必要なのは名前だけなので、引数の型は読み飛ばす。テンプレートの実引数は
    `Box<int>::twice` のように綴りへ戻す。これが無いと、クラステンプレートの
    メンバ関数を契約から名前で指せない。

    読めない綴り（置換 `S_`、ラムダ、関数型など）に当たったら _MangleError を
    投げる。呼び出し側はマングル名をそのまま使う。
    """

    def __init__(self, text: str) -> None:
        self.s = text
        self.i = 0
        # 置換の表。Itanium ABI では、読んだ要素を順に番号で参照できる
        # （`S_` が 0 番、`S0_` が 1 番、`S1_` が 2 番…）。表を持たないと、
        # `std::less<int>` を 2 度目に書いた箇所が読めず、名前ごと諦めることに
        # なる。実際、コンセプトで制約したテンプレートがそれで綴りへ戻せなかった。
        self.subs: list[str] = []

    def remember(self, text: str) -> str:
        """置換の表に積む。同じものを 2 度積まない。"""
        if text and text not in self.subs:
            self.subs.append(text)
        return text

    def substitution(self) -> str:
        """`S_` / `S0_` / `St` などを読む。

        `St` のような略号は ABI が決めている固定の意味で、表とは別に扱う。
        """
        assert self.peek() == "S"
        short = _SHORT_SUBSTITUTIONS.get(self.s[self.i : self.i + 2])
        if short is not None:
            self.i += 2
            return short
        m = _SUBSTITUTION_RE.match(self.s, self.i)
        if m is None:
            raise _MangleError(f"置換が読めない: {self.s[self.i :]!r}")
        self.i = m.end()
        digits = m.group(1)
        # `S_` は 0 番。`S0_` は 1 番、`S9_` は 10 番、`SA_` は 11 番（36 進）。
        index = 0 if not digits else int(digits, 36) + 1
        if index >= len(self.subs):
            raise _MangleError(f"置換 {m.group(0)} の行き先が無い")
        return self.subs[index]

    # --- 読み取りの道具 ---

    def eof(self) -> bool:
        return self.i >= len(self.s)

    def peek(self) -> str:
        return "" if self.eof() else self.s[self.i]

    def take(self, text: str) -> bool:
        if self.s.startswith(text, self.i):
            self.i += len(text)
            return True
        return False

    def expect(self, text: str) -> None:
        if not self.take(text):
            raise _MangleError(f"{text!r} が必要: {self.s[self.i :]!r}")

    def source_name(self) -> str:
        m = re.compile(r"(\d+)").match(self.s, self.i)
        if m is None:
            raise _MangleError(f"名前の長さが読めない: {self.s[self.i :]!r}")
        length = int(m.group(1))
        start = m.end()
        if start + length > len(self.s):
            raise _MangleError("名前が途中で切れている")
        self.i = start + length
        name = self.s[start : start + length]
        self.abi_tags()
        return name

    def abi_tags(self) -> None:
        """`B11n240000qe17` のような ABI タグを読み飛ばす。"""
        while self.peek() == "B":
            save = self.i
            self.i += 1
            m = re.compile(r"(\d+)").match(self.s, self.i)
            if m is None:
                self.i = save
                return
            self.i = m.end() + int(m.group(1))

    # --- 名前 ---

    def name(self) -> str:
        """`_Z` のあとの名前を読む。"""
        if self.take("N"):
            return self.nested_name()
        if self.take("Z"):
            raise _MangleError("局所スコープの名前は読まない")
        parts = [self.component()]
        return "::".join(part for part in parts if part)

    def nested_name(self) -> str:
        """`N [CV] <要素>+ E` を読む。"""
        while self.peek() in "KVRO":
            self.i += 1
        parts: list[str] = []
        while not self.take("E"):
            if self.eof():
                raise _MangleError("入れ子の名前が閉じていない")
            parts.append(self.component(parts))
            # 入れ子の接頭辞は、そこまでの綴りで置換の表に載る
            # （`std`、`std::less`、`std::less<int>` がそれぞれ別の番号）。
            self.remember(
                "::".join(part for part in parts if part and part != "__1")
            )
        # libc++ の inline namespace (std::__1) は省いて読みやすくする。
        return "::".join(part for part in parts if part and part != "__1")

    def component(self, parts: list[str] | None = None) -> str:
        """名前の 1 要素。構築子・破棄子・演算子・テンプレートも読む。"""
        if self.peek() == "S":
            # 置換。`St`（std）のような略号も、表の番号もここで読む。
            return self.substitution()
        if self.peek() == "T":
            raise _MangleError("テンプレート仮引数の参照は読まない")
        m = re.compile(r"(C[1234]|D[0125])").match(self.s, self.i)
        if m is not None:
            # 構築子と破棄子は名前の代わりに C1/C2/C3、D0/D1/D2 が並ぶ。読める
            # 名前がないと `.proof` から指せないので、クラス名から組み立てる。
            self.i = m.end()
            self.abi_tags()
            owner = parts[-1] if parts else ""
            if not owner:
                raise _MangleError("構築子・破棄子の持ち主が分からない")
            base = owner.split("<", 1)[0]
            return base if m.group(1).startswith("C") else f"~{base}"
        if self.peek() == "L":
            # 内部リンケージの名前。`L` のあとに長さ付きの名前が続く。
            self.i += 1
            return self.templated(self.source_name())
        if self.peek().isdigit():
            return self.templated(self.source_name())
        if self.s[self.i : self.i + 2] == "cv":
            # 変換演算子。`cv` のあとに変換先の型が続く（`cvi` なら
            # `operator int`）。契約から `Box::operator int` と指せるようにする。
            self.i += 2
            target = self.type_name()
            self.abi_tags()
            return self.templated(f"operator {target}")
        op = _OPERATOR_NAMES.get(self.s[self.i : self.i + 2])
        if op is not None:
            self.i += 2
            self.abi_tags()
            return self.templated(op)
        raise _MangleError(f"読めない名前: {self.s[self.i :]!r}")

    def templated(self, name: str) -> str:
        """名前のあとにテンプレート実引数が続いていれば付ける。"""
        if self.peek() != "I":
            return name
        # 実引数を読む前に、素の名前を表へ載せる。ABI では接頭辞と、実引数を
        # 付けた形が別の番号になる。
        self.remember(name)
        return f"{name}<{self.template_args()}>"

    def template_args(self) -> str:
        self.expect("I")
        args: list[str] = []
        while not self.take("E"):
            if self.eof():
                raise _MangleError("テンプレート実引数が閉じていない")
            if self.s.startswith("Q", self.i):
                # 末尾の requires 節 (`Qsr3stdE8integralIT_E`)。制約は式なので
                # 綴りへ戻さない。ここで打ち切らないと、式の中の `E` を実引数の
                # 終わりと取り違えて、読めない名前として諦めることになる。
                # 契約は型だけで指すので、制約を落としても指し方は変わらない。
                self.i = len(self.s)
                break
            args.append(self.template_arg())
        if not args:
            raise _MangleError("テンプレート実引数が空")
        return ", ".join(args)

    def template_arg(self) -> str:
        if self.take("J"):
            # 引数パック。中身をそのまま並べる。
            args = []
            while not self.take("E"):
                if self.eof():
                    raise _MangleError("引数パックが閉じていない")
                args.append(self.template_arg())
            return ", ".join(args)
        if self.take("L"):
            # 型なしのテンプレート実引数 (`Li3E` = 3)。
            self.type_name()
            m = re.compile(r"(n?[0-9a-f]*)").match(self.s, self.i)
            if m is None:
                raise _MangleError("定数の値が読めない")
            self.i = m.end()
            self.expect("E")
            value = m.group(1)
            return ("-" + value[1:]) if value.startswith("n") else value
        if self.take("X"):
            raise _MangleError("式のテンプレート実引数は読まない")
        if self.take("Tk"):
            # 制約つきのテンプレート実引数 (`Tk5Smalli` = コンセプト `Small` を
            # 満たす `int`)。契約は型だけで指すので、コンセプトの名前は読み飛ばす。
            # 綴りに残すと `twice<Small int>` のようになり、書き手が綴れない。
            # コンセプト名は入れ子のこともある（`std::strict_weak_order<int,
            # int>`）。`source_name()` だけでは読めないので `name()` で読む。
            self.name()
            return self.template_arg()
        return self.type_name()

    # --- 型 ---

    def type_name(self) -> str:
        """テンプレート実引数に出てくる型を綴りへ戻す。"""
        for code in ("Dn", "Di", "Ds", "Du", "Da", "Dc", "Dh"):
            if self.take(code):
                return _BUILTIN_TYPES[code]
        ch = self.peek()
        if ch in _BUILTIN_TYPES:
            self.i += 1
            return _BUILTIN_TYPES[ch]
        if self.take("P"):
            return self.type_name() + "*"
        if self.take("R"):
            return self.type_name() + "&"
        if self.take("O"):
            return self.type_name() + "&&"
        if self.take("K"):
            return "const " + self.type_name()
        if self.take("V"):
            return "volatile " + self.type_name()
        if self.take("A"):
            m = re.compile(r"(\d*)_").match(self.s, self.i)
            if m is None:
                raise _MangleError("配列の要素数が読めない")
            self.i = m.end()
            return f"{self.type_name()}[{m.group(1)}]"
        if self.take("N"):
            return self.nested_name()
        if ch.isdigit():
            return self.templated(self.source_name())
        raise _MangleError(f"読めない型: {self.s[self.i :]!r}")


# 演算子のオーバーロードの綴り。契約から `Vec::operator+` のように指せる。
_OPERATOR_NAMES = {
    "ps": "operator+", "ng": "operator-", "ad": "operator&", "de": "operator*",
    "co": "operator~", "pl": "operator+", "mi": "operator-", "ml": "operator*",
    "dv": "operator/", "rm": "operator%", "an": "operator&", "or": "operator|",
    "eo": "operator^", "aS": "operator=", "pL": "operator+=", "mI": "operator-=",
    "mL": "operator*=", "dV": "operator/=", "rM": "operator%=", "aN": "operator&=",
    "oR": "operator|=", "eO": "operator^=", "ls": "operator<<", "rs": "operator>>",
    "lS": "operator<<=", "rS": "operator>>=", "eq": "operator==", "ne": "operator!=",
    "lt": "operator<", "gt": "operator>", "le": "operator<=", "ge": "operator>=",
    "ss": "operator<=>", "nt": "operator!", "aa": "operator&&", "oo": "operator||",
    "pp": "operator++", "mm": "operator--", "cm": "operator,", "pm": "operator->*",
    "pt": "operator->", "cl": "operator()", "ix": "operator[]", "qu": "operator?",
    "nw": "operator new", "na": "operator new[]", "dl": "operator delete",
    "da": "operator delete[]",
}


def demangle(symbol: str) -> str:
    """Itanium ABI のマングル名から関数名を取り出す。

    テンプレートの実引数は `add<int>` / `Box<int>::twice` のように綴りへ戻す。
    実体化された関数しか ClangIR に現れないので、契約もこの綴りで指す。
    読めない綴りに当たったら、マングル名をそのまま返す。
    """
    if not symbol.startswith("_Z"):
        return symbol
    reader = _Demangler(symbol[2:])
    try:
        name = reader.name()
    except _MangleError:
        return symbol
    return name or symbol



def constraining_concepts(symbol: str) -> list[str]:
    """マングル名に書かれたコンセプトの名前を集める。

    制約つきのテンプレート実引数は `Tk<コンセプト名>` として名前に入る。
    `_Z12pick_smallerITkNSt3__117strict_weak_orderIiiEE...` なら
    `std::strict_weak_order` が返る。

    綴りへ戻すときはコンセプト名を読み飛ばす（`twice<Small int>` と書いても
    書き手が綴れないため）。一方、規格がコンセプトに課す意味的な要件を公理
    として置くには、この名前が要る。読み飛ばす側と取り出す側で同じ場所を
    2 度読むことになるが、戻り値の用途が違うので分けてある。

    読めない綴りに当たったら、それまでに取れたぶんを返す。
    """
    if not symbol.startswith("_Z"):
        return []
    found: list[str] = []
    body = symbol[2:]
    at = 0
    while True:
        at = body.find("Tk", at)
        if at < 0:
            return found
        reader = _Demangler(body[at + 2 :])
        try:
            found.append(reader.name())
        except _MangleError:
            return found
        at += 2

#: 特殊な名前の前置。仮想関数表と型情報は関数ではないが、クラスの名前を
#: 取り出したいので、同じ読み手で読む。
_SPECIAL_NAMES = {"TV": "vtable for", "TT": "VTT for", "TI": "typeinfo for", "TS": "typeinfo name for"}


def special_name(symbol: str) -> tuple[str, str] | None:
    """`_ZTV4Base` のような特殊な名前を (種別, クラス名) に読む。

    仮想関数表から、どのクラスのものかを引くために使う。仮想呼び出しの行き先は
    「静的な型の表の、この位置」という形でしか決まらないので、表とクラスの対応が
    要る。
    """
    if not symbol.startswith("_Z") or len(symbol) < 4:
        return None
    tag = symbol[2:4]
    if tag not in _SPECIAL_NAMES:
        return None
    reader = _Demangler(symbol[4:])
    try:
        name = reader.name()
    except _MangleError:
        return None
    return (_SPECIAL_NAMES[tag], name) if name else None


def collect_vtables(module: Module) -> dict[str, list[str]]:
    """仮想関数表を、クラスごとの行き先の並びとして集める。

    Itanium ABI の表は「上端までの差」「型情報」に続いて仮想関数が並ぶ。
    `cir.vtable.get_virtual_fn_addr [n]` の n は、その関数の並びの n 番目を指す。
    多重継承では表が組に分かれるが、ここでは並べたものを返す。呼び出し側は
    静的な型の表を引くので、その型の組の先頭から数えた位置になる。
    """
    out: dict[str, list[str]] = {}
    for name, groups in collect_vtable_groups(module).items():
        entries = [symbol for group in groups for symbol in group]
        if entries:
            out[name] = entries
    return out


def collect_vtable_groups(module: Module) -> dict[str, list[list[str]]]:
    """仮想関数表を、組ごとに分けて集める。

    多重継承では、クラスの表が基底の部分オブジェクトごとの組に分かれる
    （`#cir.vtable<{#cir.const_array<[...]>, #cir.const_array<[...]>}>`）。
    先頭の組が主基底とそのクラス自身のもので、続く組が 2 つめ以降の基底の
    ものである。上書きの対応をとるには、この分かれ目が要る。
    """
    out: dict[str, list[list[str]]] = {}
    for name, info in module.globals.items():
        special = special_name(name)
        if special is None or special[0] != "vtable for":
            continue
        groups: list[list[str]] = []
        for array in re.findall(r"const_array<\[(.*?)\]>", info.init_text, re.S):
            entries = [
                thunk_target(symbol)
                for symbol in re.findall(r"global_view<@([\w.$]+)>", array)
                if special_name(symbol) is None
            ]
            if entries:
                groups.append(entries)
        if not groups:
            # 組に分かれていない書き方。全体をひとつの組として読む。
            entries = [
                thunk_target(symbol)
                for symbol in re.findall(r"global_view<@([\w.$]+)>", info.init_text)
                if special_name(symbol) is None
            ]
            if entries:
                groups.append(entries)
        if groups:
            out.setdefault(special[1], groups)
    return out


_THUNK_RE = re.compile(r"^_ZT(?:h|v)[^_]*_(?:[^_]*_)?(?=\w)")


def thunk_target(symbol: str) -> str:
    """呼び出し調整のための中継（thunk）なら、その行き先の記号名を返す。

    2 つめ以降の基底を通して呼ぶと、`this` をずらしてから本体へ渡す中継が
    表に並ぶ（`_ZThn8_NK1C1bEv`）。中継の名前のままでは、どの関数を上書きして
    いるのかが引けない。
    """
    if not symbol.startswith("_ZTh") and not symbol.startswith("_ZTv"):
        return symbol
    stripped = _THUNK_RE.sub("", symbol)
    return f"_Z{stripped}" if stripped and stripped != symbol else symbol


_RECORD_NAME_RE = re.compile(r'(?:struct|record)<(?:class|struct|union)?\s*"([^"]+)"')


def base_classes(module: Module) -> dict[str, list[str]]:
    """クラスの名前から、その基底クラスの名前を並び順で引く。

    CIR のクラス型は、基底を先頭のメンバとして持つ
    （`!cir.struct<"Derived" {data !rec_Base}>`）。多重継承では基底が宣言の順に
    並ぶので、先頭から続くレコード型のメンバを基底の候補として読む。仮想継承は
    拾わない（拾えなければ、仮想呼び出しは契約の無い呼び出しとして扱われる）。
    """
    named: dict[str, str] = {}
    for alias, text in module.aliases.items():
        m = _RECORD_NAME_RE.search(text)
        if m is not None:
            # 仮想継承では、基底の部分オブジェクトが `"Base.base"` という別の
            # 型として現れる。クラスとしては同じものを指すので、`.base` を落とす。
            name = m.group(1)
            named[alias] = name[: -len(".base")] if name.endswith(".base") else name
    out: dict[str, list[str]] = {}
    for alias, text in module.aliases.items():
        name = named.get(alias)
        if name is None:
            continue
        body = text.split("{", 1)[1] if "{" in text else ""
        found: list[str] = []
        for member in _split_toplevel(body):
            if "!cir.vptr" in member and "!rec_" not in member:
                # 自分で仮想関数を持つクラスは、先頭に vptr を置く。基底の
                # 並びはそのあとに続く。
                continue
            m = re.search(r"(!rec_[\w.$-]+)", member)
            if m is None or m.group(1) == alias or m.group(1) not in named:
                # レコード型のメンバが途切れたところで基底の並びは終わる。
                break
            base = named[m.group(1)]
            if base != name and base not in found:
                found.append(base)
        if found:
            out[name] = found
    return out


def overrides(module: Module) -> dict[str, str]:
    """上書きしている仮想関数を、派生の記号 -> 基底の記号で返す。

    同じ位置に別の関数が並んでいれば、それが上書きである。表そのものが対応を
    持っているので、宣言を読み直さずに引ける。

    多重継承では、派生の表が基底の部分オブジェクトごとの組に分かれる。先頭の
    組を主基底に、続く組を 2 つめ以降の基底に、宣言の順で突き合わせる。
    """
    tables = collect_vtable_groups(module)
    bases = base_classes(module)
    out: dict[str, str] = {}
    for derived, base_list in bases.items():
        mine = tables.get(derived)
        if not mine:
            continue
        polymorphic = [base for base in base_list if tables.get(base)]
        if not polymorphic:
            continue
        # 先頭の組は主基底と自分自身のもの。続く組は 2 つめ以降の基底のもの。
        for position, base in enumerate(polymorphic):
            if position >= len(mine):
                break
            theirs = tables[base][0]
            for index, symbol in enumerate(theirs):
                if index < len(mine[position]) and mine[position][index] != symbol:
                    out[mine[position][index]] = symbol
    return out


_TEMPLATE_ARGS_RE = re.compile(r"<[^<>]*(?:<[^<>]*>[^<>]*)*>")


def strip_template_args(name: str) -> str:
    """`Box<int>::twice` から実引数を落として `Box::twice` にする。

    契約にテンプレート実引数を書かなければ、実体化したものすべてに当たる。
    """
    prev = None
    while prev != name:
        prev = name
        name = _TEMPLATE_ARGS_RE.sub("", name)
    return name


#: `4UL` のような整数リテラルの接尾辞。テンプレート実引数の綴りが、CIR の型名と
#: デマングルした関数名とで食い違う（`proof::fin<4UL>` と `proof::fin<4>`）。
_LITERAL_SUFFIX_RE = re.compile(r"\b(\d+)(?:[uU][lL]{0,2}|[lL]{1,2}[uU]?|[zZ][uU]?)\b")


def canonical_name(name: str) -> str:
    """名前を比較できる形にする。

    テンプレート実引数の空白と、整数リテラルの接尾辞を無視する。CIR のクラス名は
    非型テンプレート引数を `proof::fin<4UL>` と綴るのに対し、関数名をデマングル
    すると `proof::fin<4>` になる。同じ型なので、どちらの綴りでも契約が当たる
    ようにする。
    """
    return _LITERAL_SUFFIX_RE.sub(r"\1", re.sub(r"\s+", "", name))


# 位置を演算まで運ぶための印。`loc(#locN)` をこの形に書き換えてから構文解析し、
# `_parse_op` が取り除いて `Op.loc` に移す。ヘッダの文字列を正規表現で読む箇所が
# 多いので、印は必ずそこで落とす。
# The marker that carries a location to its operation. `loc(#locN)` is rewritten
# into this form before parsing, and `_parse_op` moves it into `Op.loc`. Many
# places read the header text with regular expressions, so the marker is always
# removed there.
_LOC_MARK_RE = re.compile("\x01([^\x01\x02]*)\x02(\\d+)\x02(\\d+)\x01")


def strip_locations(text: str, sites: dict[str, tuple[str, int, int]] | None = None) -> str:
    """`loc(...)` の注記と `#loc` の定義行を取り除く。

    `sites` を渡すと、解決できた位置を印に書き換えて残す。反例を CIR の生の
    テキストではなく「ファイル:行:列」で指すために使う。
    """
    lines = []
    for line in text.splitlines():
        if re.match(r"^#loc\d*\s*=", line.strip()):
            continue
        mark = ""
        if sites:
            ref = _LOC_REF_RE.search(line)
            if ref is not None:
                site = sites.get(ref.group(0))
                if site is not None:
                    mark = f"\x01{site[0]}\x02{site[1]}\x02{site[2]}\x01"
        # loc(...) は入れ子になり得るため、収束するまで繰り返し削る。
        prev = None
        while prev != line:
            prev = line
            line = _LOC_RE.sub("", line)
        lines.append(line + mark)
    return "\n".join(lines)


_LOC_DEF_RE = re.compile(r"^(#loc\d*)\s*=\s*loc\((.*)\)\s*$")
_LOC_SITE_RE = re.compile(r'^"((?:[^"\\]|\\.)*)":(\d+):(\d+)$')
_LOC_REF_RE = re.compile(r"#loc\d*")
_IDENT_RE = re.compile(r"[A-Za-z_]\w*")

# クラス型のメンバを指すポインタを作る4つの演算。
_U8_VIEW_RE = re.compile(
    r"^(%[\w.]+)\s*=\s*cir\.cast\s+bitcast\s+%[\w.]+\s*:\s*"
    r"!cir\.ptr<(![\w.]+)>\s*->\s*!cir\.ptr<!u8i>"
)
_BYTE_CONST_RE = re.compile(
    r"^(%[\w.]+)\s*=\s*cir\.const\s+#cir\.int<(\d+)>\s*:\s*!u\d+i"
)
_STRIDE_RE = re.compile(
    r"^(%[\w.]+)\s*=\s*cir\.ptr_stride\s+(%[\w.]+)\s*,\s*(%[\w.]+)\b"
)


def collect_locations(text: str) -> dict[str, tuple[str, int, int]]:
    """`#locN = loc("file":行:列)` の対応表を作る。

    `loc(fused[#loc3, #loc4])` のように別の名前を指すものは、辿った先の位置を
    採る。定義は前方参照もするので、変化が止まるまで繰り返し解決する。
    """
    direct: dict[str, tuple[str, int, int]] = {}
    indirect: dict[str, str] = {}
    for line in text.splitlines():
        m = _LOC_DEF_RE.match(line.strip())
        if m is None:
            continue
        name, body = m.group(1), m.group(2).strip()
        site = _LOC_SITE_RE.match(body)
        if site is not None:
            direct[name] = (site.group(1), int(site.group(2)), int(site.group(3)))
            continue
        ref = _LOC_REF_RE.search(body)
        if ref is not None:
            indirect[name] = ref.group(0)

    for _ in range(len(indirect) + 1):
        changed = False
        for name, target in indirect.items():
            if name not in direct and target in direct:
                direct[name] = direct[target]
                changed = True
        if not changed:
            break
    return direct


def _identifier_at(site: tuple[str, int, int], cache: dict[str, list[str]]) -> str | None:
    """ソースの位置にある識別子を読む。読めなければ None。"""
    path, line_no, column = site
    lines = cache.get(path)
    if lines is None:
        try:
            lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        cache[path] = lines
    if not 1 <= line_no <= len(lines):
        return None
    m = _IDENT_RE.match(lines[line_no - 1][column - 1 :])
    return m.group(0) if m is not None else None


def collect_member_names(text: str) -> dict[tuple[str, int], str]:
    """クラス型のメンバの名前を、バイトオフセットごとに集める。

    `s.m` が `m` の型に応じて別の形に落ちるのが CIR の素直でないところで、
    クラス型のメンバは `cir.get_member` ではなく次の4つの演算になる。

        %2 = cir.cast bitcast %1 : !cir.ptr<!rec_Pair> -> !cir.ptr<!u8i>
        %3 = cir.const #cir.int<4> : !u64i
        %4 = cir.ptr_stride %2, %3 : (!cir.ptr<!u8i>, !u64i) -> !cir.ptr<!u8i>
        %5 = cir.cast bitcast %4 : !cir.ptr<!u8i> -> !cir.ptr<!rec_Mutex>

    名前はどの演算にも入っていないが、`cir.ptr_stride` に付いた `loc` が
    メンバの宣言位置を指しているので、そこから読める。ミューテックスは必ず
    クラス型なので、ロックのメンバはすべてこの形になる。
    """
    locations = collect_locations(text)
    names: dict[tuple[str, int], str] = {}
    sources: dict[str, list[str]] = {}
    views: dict[str, str] = {}
    offsets: dict[str, int] = {}

    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("cir.func"):
            # SSA 名は関数ごとに振り直されるので、持ち越さない。
            views.clear()
            offsets.clear()
        m = _U8_VIEW_RE.match(line)
        if m is not None:
            views[m.group(1)] = m.group(2)
            continue
        m = _BYTE_CONST_RE.match(line)
        if m is not None:
            offsets[m.group(1)] = int(m.group(2))
            continue
        m = _STRIDE_RE.match(line)
        if m is None:
            continue
        record = views.get(m.group(2))
        offset = offsets.get(m.group(3))
        if record is None or offset is None:
            continue
        ref = re.search(r"loc\((#loc\d*)\)\s*$", line)
        if ref is None:
            continue
        site = locations.get(ref.group(1))
        if site is None:
            continue
        name = _identifier_at(site, sources)
        if name is not None:
            names.setdefault((record, offset), name)
    return names


def parse_module(text: str) -> Module:
    member_names = collect_member_names(text)
    text = strip_locations(text, collect_locations(text))
    lines = text.splitlines()

    aliases: dict[str, str] = {}
    attr_aliases: dict[str, str] = {}
    attributes = ""
    funcs: dict[str, Func] = {}
    globals_: dict[str, Global] = {}

    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue

        if stripped.startswith("module"):
            attributes = stripped
            i += 1
            continue

        if stripped.startswith("!"):
            m = _ALIAS_RE.match(stripped)
            if m:
                aliases[m.group(1)] = m.group(2).rstrip()
                i += 1
                continue

        if stripped.startswith("#"):
            m = _ATTR_ALIAS_RE.match(stripped)
            if m:
                attr_aliases[m.group(1)] = m.group(2).rstrip()
                i += 1
                continue

        if stripped.startswith("cir.func") or stripped.startswith("cir.global"):
            block, i = _take_block(lines, i)
            head = block[0].strip()
            if head.startswith("cir.func"):
                func = _parse_func(block)
                if func is not None:
                    funcs[func.symbol] = func
            else:
                g = _parse_global(
                    " ".join(_LOC_MARK_RE.sub("", line).strip() for line in block)
                )
                if g is not None:
                    globals_[g.name] = g
            continue

        i += 1

    return Module(
        aliases=aliases,
        attr_aliases=attr_aliases,
        attributes=attributes,
        funcs=funcs,
        globals=globals_,
        member_names=member_names,
    )


_GLOBAL_NAME_RE = re.compile(
    r'cir\.global\s+(?:[\w"]+\s+)*@(?:"(?P<qname>(?:[^"\\]|\\.)*)"|(?P<name>[\w.$]+))'
)


def _parse_global(text: str) -> Global | None:
    m = _GLOBAL_NAME_RE.search(text)
    if m is None:
        return None
    name = m.group("qname") if m.group("qname") is not None else m.group("name")
    # `cir.global "private" constant internal @name` の形。`constant` は名前の
    # 手前に並ぶ修飾のひとつとして現れる。
    constant = re.search(r"\bconstant\b", m.group(0)) is not None

    # 型は最後の `: ` のあとから。初期値や属性に `:` が入ることがあるので、
    # `!` で始まる部分をカッコの対応で切り出す。
    type_text = ""
    for match in re.finditer(r":\s*(!\S)", text):
        start = match.start(1)
        depth = 0
        end = len(text)
        for i in range(start, len(text)):
            ch = text[i]
            if ch in "(<[":
                depth += 1
            elif ch in ")>]":
                # `->` の `>` はカッコの閉じではない。関数の型（`!cir.func<
                # (!s32i) -> !s32i>`）で現れるので、ここを数えると対応が崩れる。
                if ch == ">" and i > start and text[i - 1] == "-":
                    continue
                depth -= 1
                if depth < 0:
                    end = i
                    break
            elif ch == " " and depth == 0:
                end = i
                break
        candidate = text[start:end].strip()
        if candidate.startswith("!"):
            type_text = candidate

    annotations = extract_annotations(text)
    # 初期値は `#cir.const_array<[...]>` のように入れ子になるので、カッコの
    # 対応で切り出す。非貪欲な正規表現では内側の `>` で止まってしまう。
    init_text = ""
    im = re.search(r"=\s*(#cir\.[\w.]+)", text)
    if im:
        init_text = im.group(1)
        tail = text[im.end(1) :]
        if tail.startswith("<"):
            depth = 0
            for i, ch in enumerate(tail):
                if ch in "<[(":
                    depth += 1
                elif ch in ">])":
                    depth -= 1
                    if depth == 0:
                        init_text += tail[: i + 1]
                        break
    return Global(
        name=name,
        type_text=type_text,
        annotations=annotations,
        init_text=init_text,
        constant=constant,
    )


def extract_annotations(text: str) -> list[str]:
    """`#cir.annotation<"...">` の中身を取り出す。"""
    found = re.findall(r'#cir\.annotation<"((?:[^"\\]|\\.)*)"', text)
    return [a.replace('\\"', '"').replace("\\\\", "\\") for a in found]


def _brace_delta(line: str) -> int:
    """行内の波カッコの差分。文字列リテラル内は数えない。"""
    delta = 0
    in_string = False
    prev = ""
    for ch in line:
        if ch == '"' and prev != "\\":
            in_string = not in_string
        elif not in_string:
            if ch == "{":
                delta += 1
            elif ch == "}":
                delta -= 1
        prev = ch
    return delta


def _take_block(lines: list[str], start: int) -> tuple[list[str], int]:
    """`start` 行から始まる1つの演算（リージョン込み）を切り出す。"""
    depth = 0
    out: list[str] = []
    i = start
    while i < len(lines):
        line = lines[i]
        out.append(line)
        depth += _brace_delta(line)
        i += 1
        if depth <= 0:
            # 閉じたあとに `{` が続かなければ演算は終わり。
            if depth == 0 and out[-1].rstrip().endswith("{"):
                continue
            break
    return out, i


_FUNC_HEAD_RE = re.compile(
    r'cir\.func\s+(?:[\w_]+(?:\([^)]*\))?\s+)*@(?:"(?P<qsym>(?:[^"\\]|\\.)*)"|(?P<sym>[\w.$]+))\s*\('
)


def _match_paren(text: str, start: int) -> int:
    """`text[start]` の `(` に対応する `)` の位置。見つからなければ -1。"""
    depth = 0
    for i in range(start, len(text)):
        ch = text[i]
        if ch in "(<[":
            depth += 1
        elif ch in ")>]":
            if ch == ">" and i > 0 and text[i - 1] == "-":
                continue
            depth -= 1
            if depth == 0:
                return i
    return -1


def _parse_func(block: list[str]) -> Func | None:
    # ヘッダを読むあいだは位置の印を外す。本体の行には付けたまま残し、
    # 各演算が自分で取り出す。
    head_src = [_LOC_MARK_RE.sub("", line) for line in block]
    header = head_src[0].strip()
    # 引数リストが複数行にまたがることは現状の出力では無いが、念のため
    # ヘッダ行が `{` で終わるまで連結する。
    hi = 0
    while not header.rstrip().endswith("{") and hi + 1 < len(block):
        hi += 1
        header += " " + head_src[hi].strip()

    m = _FUNC_HEAD_RE.search(header)
    if m is None:
        return None
    open_paren = m.end() - 1
    close_paren = _match_paren(header, open_paren)
    if close_paren < 0:
        return None
    symbol = m.group("qsym") if m.group("qsym") is not None else m.group("sym")
    params_text = header[open_paren + 1 : close_paren]
    rest = header[close_paren + 1 :]

    params: list[tuple[str, str]] = []
    nonnull: set[str] = set()
    for part in _split_toplevel(params_text):
        part = part.strip()
        if not part:
            continue
        pm = re.match(r"(%[\w.]+)\s*:\s*(.+)$", part)
        if pm:
            ty = pm.group(2).strip()
            attrs = ty
            ty = re.sub(r"\s*\{.*\}$", "", ty).strip()  # `{llvm.noundef}` を落とす
            params.append((pm.group(1), ty))
            if "llvm.nonnull" in attrs:
                nonnull.add(pm.group(1))

    return_type = extract_return_type(rest)

    # `#cir.annotation<"...">` には、ソースに書かれた契約が入っている。
    annotations = extract_annotations(header)

    body_lines = block[hi + 1 : -1] if len(block) > hi + 1 else []
    body = parse_region(body_lines)
    return Func(
        symbol=symbol,
        params=params,
        return_type=return_type,
        body=body,
        header=header,
        annotations=annotations,
        nonnull_params=nonnull,
        special=_special_kind(header),
    )


def _special_kind(header: str) -> str:
    """`func_info<#cir.cxx_ctor<T, move>>` から特殊メンバ関数の種別を読む。

    宣言だけの関数にも付くので、マングル名を推測せずに move か copy かが分かる。
    """
    m = re.search(r"func_info<#cir\.cxx_(ctor|assign|dtor)<", header)
    if m is None:
        return ""
    if m.group(1) == "dtor":
        return "dtor"
    rest = header[m.end():]
    depth = 1
    for i, ch in enumerate(rest):
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
            if depth == 0:
                inner = rest[:i]
                break
    else:
        return ""
    tail = inner.rsplit(",", 1)[-1].strip() if "," in inner else ""
    if tail in ("move", "copy", "default"):
        return f"{tail}-{m.group(1)}"
    return m.group(1)


def extract_return_type(text: str) -> str | None:
    """`-> ...` の形から戻り値の型を取り出す。

    型には空白も入れ子の `!` も入る（`!cir.array<!s32i x 4>` など）ので、
    文字クラスではなくカッコの対応で切り出す。
    """
    arrow = text.find("->")
    if arrow < 0:
        return None
    rest = text[arrow + 2 :].lstrip()
    if rest.startswith("("):
        end = _match_paren(rest, 0)
        if end < 0:
            return None
        inner = rest[1:end]
    else:
        inner = rest
    inner = re.sub(r"\s*\{[^{}]*\}\s*$", "", inner.strip())
    # 属性や後続の語を落とす。
    inner = inner.split(" loc(")[0].strip()
    if not inner.startswith("!"):
        return None
    # 型のあとに別の語が続く場合は、型の部分だけを取る。
    depth = 0
    for i, ch in enumerate(inner):
        if ch in "(<[":
            depth += 1
        elif ch in ")>]":
            depth -= 1
        elif ch == " " and depth == 0:
            return inner[:i]
    return inner


def parse_region(lines: list[str]) -> list[Op]:
    """リージョン本体の行列から演算列を作る。"""
    ops: list[Op] = []
    i = 0
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        block, i = _take_block(lines, i)
        op = _parse_op(block)
        if op is not None:
            ops.append(op)
    return ops


def _parse_op(block: list[str]) -> Op | None:
    # 位置の印は、この演算のヘッダから取り出す。リージョンの中の行はそのまま
    # 残し、入れ子の演算が自分で取り出す。
    found = _LOC_MARK_RE.search(block[0])
    loc: tuple[str, int, int] | None = (
        (found.group(1), int(found.group(2)), int(found.group(3)))
        if found is not None
        else None
    )
    header = _LOC_MARK_RE.sub("", block[0]).strip()
    if not header or header.startswith("//"):
        return None

    # `^bb1:  // pred: ^bb0` のような基本ブロックの見出し。goto のある関数では
    # 本体が複数のブロックに分かれ、`cir.br ^bb1` がその名前で跳ぶ。見出しを
    # 落とすと跳び先が分からなくなるので、演算として残す。
    bm = _BLOCK_LABEL_RE.match(header)
    if bm is not None:
        return Op(
            name="cir.block.label",
            results=[],
            header="^" + bm.group(1),
            lines=[_LOC_MARK_RE.sub("", line) for line in block],
            loc=loc,
        )

    results: list[str] = []
    rm = _RESULT_RE.match(header)
    rhs = header
    if rm:
        results = [r.strip() for r in rm.group(1).split(",")]
        rhs = rm.group(2).strip()

    nm = _OPNAME_RE.match(rhs)
    if nm is None:
        return None
    name = nm.group(1)

    op = Op(
        name=name,
        results=results,
        header=header,
        lines=[_LOC_MARK_RE.sub("", line) for line in block],
        loc=loc,
    )

    # リージョンを切り出す。中の行は印を付けたまま渡し、入れ子の演算に任せる。
    regions, head_text = _split_regions(block)
    op.regions = regions
    op.header = _LOC_MARK_RE.sub("", head_text)

    # オペランドはヘッダ（リージョンに入る前）の部分から拾う。
    operand_src = head_text
    if rm:
        operand_src = operand_src.split("=", 1)[1] if "=" in operand_src else operand_src
    op.operands = [s for s in _SSA_RE.findall(operand_src) if s not in results]
    return op


def _split_regions(block: list[str]) -> tuple[list[Region], str]:
    """演算の塊からリージョン（出現順）を取り出す。"""
    regions: list[Region] = []
    head_parts: list[str] = []
    current_label: str | None = None
    current_lines: list[str] = []
    depth = 0

    for line in block:
        # 構造を読むあいだは位置の印を外す。`} body {` のような行は末尾の `{`
        # で見分けるので、印が付いたままだと region の切れ目を見失う。
        # The marker is removed while the structure is read: a line like
        # `} body {` is recognised by the `{` at its end, and a marker there
        # would hide the boundary between regions.
        stripped = _LOC_MARK_RE.sub("", line).strip()
        delta = _brace_delta(line)

        if depth == 0:
            head_parts.append(stripped)
            if delta > 0:
                current_label = _region_label(stripped)
                current_lines = []
                depth += delta
            continue

        new_depth = depth + delta

        if new_depth == 0 and stripped.startswith("}"):
            regions.append(Region(current_label, parse_region(current_lines)))
            current_label, current_lines = None, []
            depth = 0
            head_parts.append(stripped)
            continue

        if depth == 1 and new_depth == 1 and stripped.startswith("}") and stripped.rstrip().endswith("{"):
            # `} body {` のようにリージョンが連続する場合。
            regions.append(Region(current_label, parse_region(current_lines)))
            current_label, current_lines = _region_label(stripped), []
            head_parts.append(stripped)
            depth = 1
            continue

        current_lines.append(line)
        depth = new_depth

    return regions, " ".join(head_parts)


def _region_label(line: str) -> str | None:
    """`} body {` や `cir.for : cond {` からリージョン名を取り出す。"""
    before = line.rstrip()
    if not before.endswith("{"):
        return None
    before = before[:-1].strip()
    m = re.search(r"([A-Za-z_][\w]*)\s*$", before)
    if m and m.group(1) in _REGION_LABELS:
        return m.group(1)
    return None


def _split_toplevel(text: str, sep: str = ",") -> list[str]:
    """カッコの入れ子を考慮して分割する。"""
    out: list[str] = []
    depth = 0
    buf: list[str] = []
    in_string = False
    prev = ""
    for ch in text:
        if ch == '"' and prev != "\\":
            in_string = not in_string
        if not in_string:
            if ch in "<([{":
                depth += 1
            elif ch in ">)]}" and not (ch == ">" and prev == "-"):
                depth -= 1
            elif ch == sep and depth == 0:
                out.append("".join(buf))
                buf = []
                prev = ch
                continue
        buf.append(ch)
        prev = ch
    out.append("".join(buf))
    return out
