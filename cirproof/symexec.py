"""CIR の記号実行と検証条件 (VC) の生成。

CIR は構造化制御フローを保持しているため、基本ブロックの集合ではなく入れ子に
なった演算の木として実行できる。ここでは関数本体をパスごとに記号実行し、

* 未定義動作が起きない条件（言語仕様に由来する）
* 事後条件

の2種類の検証条件を Z3 の論理式として組み立てる。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

import z3

from . import astinfo, axioms, stdlib
from . import spec as spec_mod
from .cirtypes import (
    ArrayType,
    BoolType,
    FloatType,
    IntType,
    OpaqueType,
    PtrType,
    Type,
    VoidType,
    parse_type,
)
from .parse import (
    Func,
    Module,
    Op,
    canonical_name,
    constraining_concepts,
    demangle,
    special_name,
    strip_template_args,
)
from .target import Environment

_GOTO_RE = re.compile(r'cir\.goto\s+"([^"]*)"')
_BR_RE = re.compile(r"cir\.br\s+(\^[\w.]+)\s*(\(?)")


def _is_terminator(op: Op) -> bool:
    return op.name in ("cir.br", "cir.goto", "cir.return")


def _jump_targets(ops: list[Op]) -> set[str]:
    """演算列（入れ子のリージョンも含む）に現れる跳び先の名前。"""
    found: set[str] = set()

    def walk(op_list: list[Op]) -> None:
        for op in op_list:
            if op.name == "cir.goto":
                m = _GOTO_RE.search(op.header)
                if m is not None:
                    found.add(m.group(1))
            elif op.name == "cir.br":
                target = _br_target(op.header)
                if target is not None:
                    found.add(target)
            for region in op.regions:
                walk(region.ops)

    walk(ops)
    return found


# 同じ型を指すポインタ引数を、何個まで別名の組み合わせとして調べるか。分け方の
# 数は個数とともに急に増える（4 個で 15 通り、5 個で 52 通り、6 個で 203 通り、
# 7 個で 877 通り）。実測では 6 個で 4 秒ほど、7 個からは分単位になる。
_ALIAS_LIMIT = 6


def _partitions(items: list[int]) -> list[list[list[int]]]:
    """集合の分割をすべて並べる。先頭は「すべて別々」。"""
    if not items:
        return [[]]
    first, rest = items[0], items[1:]
    out: list[list[list[int]]] = []
    for partition in _partitions(rest):
        out.append([[first], *partition])
        for i in range(len(partition)):
            copied = [list(block) for block in partition]
            copied[i].insert(0, first)
            out.append(copied)
    # 「すべて別々」が先頭に来るように並べ替える。
    out.sort(key=lambda p: -len(p))
    return out


def _br_target(header: str) -> str | None:
    """`cir.br ^bb1` の跳び先を読む。引数つきの分岐には対応していない。"""
    found = _BR_RE.search(header)
    if found is None or found.group(2):
        return None
    return found.group(1)


class UnsupportedConstruct(Exception):
    """検証器がまだ意味を与えていない構文に出会った。"""


class NotationError(UnsupportedConstruct):
    """記法の取り違え。短絡評価で飲み込まず、そのまま知らせる。

    `result ≡ 2 × 3` のように乗算のつもりで `×` を書くと、`(result ≡ 2) × 3`
    と読まれる。右側が読めないときの短絡評価がこれを飲み込むと、ただの反例に
    なって、書き手には取り違えだと分からない。
    A mistaken notation, not swallowed by the short-circuit: otherwise writing
    `result ≡ 2 × 3` for multiplication comes out as a plain counterexample and
    the writer cannot tell what went wrong.
    """


# --- 値と場所 --------------------------------------------------------------


# null ポインタを表すセル番号。実在の記憶域ではない。
NULL_CELL = -1


@dataclass(frozen=True)
class Place:
    """ポインタ値。記憶域セルとその中のオフセットで表す。

    コンテナから得た参照やイテレータは、取り出した元と、そのときの世代を覚えて
    おく。元が変更されると世代が進み、この参照は無効になる。
    """

    cell: int
    offset: z3.ExprRef  # BitVec(64)
    origin: int | None = None  # 取り出した元の記憶域
    version: object | None = None  # 取り出したときの世代
    # いちばん内側の配列の範囲 (先頭のオフセット, 要素数)。多次元配列では、
    # 平らにした記憶域の端まで進めても、内側の配列の外へ出た時点で未定義動作
    # になる（[expr.add]/4）。どの行の中にいるのかを覚えておく。
    extent: tuple[int, int] | None = None
    # オフセット 1 歩が何バイトか。None はこの記憶域の要素ひとつ分という意味。
    # `char*` に読み替えてから進めた場合は 1 になり、要素の境界に乗っていない
    # 位置を指せる。そこを要素の型として読み書きすると、配置の境界が合わず
    # 未定義動作になる（[basic.align]/1）。
    unit: int | None = None

    @property
    def is_null(self) -> bool:
        return self.cell == NULL_CELL


def null_place() -> Place:
    return Place(NULL_CELL, z3.BitVecVal(0, 64))


@dataclass(frozen=True)
class FunctionRef:
    """関数を指す値。間接呼び出しの行き先を解決するために持つ。"""

    symbol: str


@dataclass(frozen=True)
class ConstRecord:
    """定数の集成体。メンバ関数ポインタがこの形で現れる。

    メンバは整数か、関数の記号名のどちらか。Itanium ABI のメンバ関数ポインタ
    は {関数の番地, this の調整} の組で、AArch64 では調整の低い 1 ビットが
    仮想かどうかを表す。
    """

    fields: tuple


@dataclass(frozen=True)
class Opaque:
    """中身を追わない値。クラスや構造体を、場所としてだけ扱うときに使う。"""


@dataclass(frozen=True)
class Value:
    ty: Type
    expr: object  # BitVecRef / BoolRef / Place / Opaque


@dataclass
class Cell:
    """1つの記憶域（`cir.alloca` または引数ポインタの指す先）。"""

    ident: int
    name: str
    elem_ty: Type
    count: int | None  # 要素数。None は大きさ不明（外部の記憶域）
    external: bool = False
    # この記憶域が属するスコープの深さ。スコープを抜けると寿命が尽きる。
    scope_depth: int = 0
    # `guarded_by` で指定された、この記憶域を守るロックの名前。保持しているかを
    # 照合するための綴りなので、報告にはそのまま出せないことがある。
    guarded_by: str | None = None
    # 同じロックを指す別の綴り。先頭のメンバは、触れ方によって
    # `this.m` とも `this+0` とも呼ばれる。どちらで保持されていても
    # 守られているとみなす。
    guarded_alt: str | None = None
    # 報告に出すときのロックの呼び名。
    guarded_name: str | None = None
    # 確保関数が返した記憶域か。解放後のアクセスの報告を分けるために使う。
    heap: bool = False
    # 何番目の引数が指す記憶域か。関数をまたいでロックを同定するときに、
    # 呼び出し側の実引数へ置き換えるために使う。
    param_index: int | None = None
    # 作られたときの要素型の綴り。`elem_ty` は `void*` の指す型が定まったときに
    # 書き換わるうえ、`u8*` への bitcast でも書き換わるので、メンバの位置を
    # 引くにはこちらを使う。
    declared_ty: str = ""
    # 配列として宣言された記憶域か。`size` を問われたとき、宣言された要素数を
    # そのまま答えてよい（クラスのオブジェクトは 1 要素として持つので、
    # 同じ扱いにすると `size v` が 1 になってしまう）。
    is_array: bool = False
    # 確保したバイト数。`operator new[]` の引数から読む。要素型が定まった
    # ところで要素数に直す。
    alloc_bytes: int | None = None
    # 書き込んではいけない記憶域か。`constant` が付いたグローバルと文字列
    # リテラルがこれにあたる。const_cast で外しても、書き込めば未定義動作
    # （[dcl.type.cv]/4）。
    read_only: bool = False
    # 局所の `const`。CIR の alloca に `const` が付く。宣言の直後に 1 回だけ
    # 初期化され、それ以降の書き込みは未定義動作である（[dcl.type.cv]/4）。
    const_local: bool = False
    # 共用体のメンバなら、(共用体の記憶域, メンバの番号, メンバの名前)。
    # 活性でないメンバの読み出しを見つけるために使う。
    union_member: tuple[int, int, str] | None = None


IDX = z3.BitVecSort(64)

# 仕様の式を評価するときの既定のビット幅。C++ の型より十分に広く取ることで、
# `a + b <= INT_MAX` のような「桁あふれしない整数」としての解釈を実現する。
# 実際の幅は対象の型に合わせて Verifier が決める（広すぎると除算が重くなる）。
DEFAULT_SPEC_WIDTH = 64

# 個数として扱う状態の名前。これ以外は真偽値の状態として扱う。
# 呼び出しの型注釈から戻り値の型を取る。型の名前には、ラムダが定義された位置が
# 入ることがある（テンプレート実引数にラムダを渡すと、その綴りに現れる）。パスに
# `-` を含むディレクトリは珍しくないので、字の並びに入れておく。入れていないと
# 型が読めず、戻り値が置かれないまま「未定義の SSA 値」になる。
# `} catch [type #cir.global_view<@_ZTI7Failure> : …] {` の型。
# The type in a catch clause.
_CATCH_TYPE_RE = re.compile(r"catch \[type #cir\.global_view<@([\w.]+)>")
# `cir.throw %4 : !cir.ptr<!rec_Failure>, @_ZTI7Failure` の型。
# The type of what is thrown.
_THROW_TYPE_RE = re.compile(r"cir\.throw\s+\S+\s*:[^,]+,\s*@([\w.]+)")
# 型情報の種類と、並んだ `@_ZTI…`。公開の単一継承（仮想でない）のときだけ
# `__si_class_type_info` になり、3つめが基底である。private 継承・仮想継承・
# 多重継承は `__vmi_class_type_info` になるので、基底をたどらない。
# Itanium ABI uses `__si_class_type_info` for exactly one public non-virtual
# base at offset zero, and its third entry is that base. Private, virtual and
# multiple inheritance use `__vmi_class_type_info`, whose bases are not followed.
_SI_CLASS_RE = re.compile(r"__cxxabiv120__si_class_type_infoE")
# 関数オブジェクトの呼び出し演算子。`cl` が `operator()` を表す。ラムダの閉包
# （`$_0`）でも `std::less` のような名前付きの型でも、ここが立つ。
_CALL_OPERATOR_RE = re.compile(r"\d*clE|\d*clB\d+[0-9a-z_]+E")
# ラムダの関数呼び出し演算子。Itanium ABI では、閉包型が `$_0`（Clang）か
# `Ul...E_`（GCC 流）として現れ、`cl` が `operator()` を表す。
_LAMBDA_CALL_RE = re.compile(r"(?:\$_\d+|Ul.*?E_)\d*cl")
_TYPEINFO_REF_RE = re.compile(r"global_view<@(_ZTI[\w.]+)>")

def _split_record_members(body: str) -> list[str]:
    """構造体の本体を、入れ子の括弧を数えながら要素ごとに切る。"""
    members: list[str] = []
    depth = 0
    current: list[str] = []
    previous = ""
    for ch in body:
        if ch in "<([":
            depth += 1
        elif ch in ">)]" and not (ch == ">" and previous == "-"):
            depth -= 1
        previous = ch
        if ch == "," and depth == 0:
            members.append("".join(current))
            current = []
            continue
        current.append(ch)
    if "".join(current).strip():
        members.append("".join(current))
    return members


RETURN_TYPE_RE = re.compile(
    r"->\s*\(?\s*(![\w.<>,!+~@:/\- ]+?)\s*(?:\{[^}]*\})?\s*\)?\s*$"
)

COUNTER_NAMES = {"size", "length", "capacity", "count"}

# 対象を並べて書く述語。名前だけ書かれたら、そう案内する。
_STATE_PREDICATES = frozenset(
    COUNTER_NAMES
    | {
        "engaged",
        "held",
        "locked",
        "valid",
        "nul",
        "bytes_of",
        "contains",
        "past_end",
        "owned",
        "index",
    }
)

# optional などが持っている値に付ける名前。数えるものではないので 0 以上とは
# 仮定しない。呼び出しのたびに捨て、置く契約のある呼び出しだけが置き直す。
HELD_VALUE = "held"

# オブジェクトの中身を変えうる節。これを持つ呼び出しでは、持っている値を
# いったん捨てる。
# 要素の値を変えない操作。末尾に足す・末尾を削る・容量を変えるだけのもので、
# 既にある要素は添字も値もそのままである。ここに無い操作は、要素の値を捨てる
# 側に倒す。入れ間違えると偽の証明になるので、増やすときは逆向きの例で確かめる。
# 列を書き換えるアルゴリズム。イテレータで受け取るので、第1引数のオブジェクト
MUTATING_CLAUSES = frozenset(
    {
        "sets",
        "clears",
        "invalidates",
        "modifies",
        "resizes",
        "inserts",
        "removes",
        "rederives",
        "frees",
        "allocates",
    }
)

# `object_counter` に載せてよい名前。この仕組みは「0 以上」という前提を勝手に
# 付けるので、負になりうる値（optional が持っている中身など）を載せてはいけない。
# 載せると偽の前提になり、そこから何でも証明できてしまう。名前を足すときは、
# それが本当に 0 以上かを確かめること。単体テストで突き合わせている。
NONNEGATIVE_COUNTERS = COUNTER_NAMES | {
    # 選択肢の番号。0 以上である。
    "index",
    # 列が変更された回数。参照やイテレータが古くなったかを見るための世代番号。
    "version",
    # 最初の 0 バイトの位置。C の文字列の終端で、索引なので 0 以上である。
    # 書き込みのたびに捨てる（`store_mem`）。捨て忘れると、書き換えたあとも
    # 古い終端の位置が残り、長さについて嘘を言うことになる。
    "nul",
}

# 最初の 0 バイトの位置に付ける名前。
NUL_INDEX = "nul"

# `std::variant` のいま活性な選択肢の番号。数として持つ（0 以上）。
VARIANT_INDEX = "index"

# 数として持っている状態の名前。`copies` と `swaps` は、旗と数で置き場所が違う
# ので、ここで振り分ける。取り違えると、書いたつもりの契約が効かない。
_COUNTER_STATE = NONNEGATIVE_COUNTERS | {HELD_VALUE}

# 資源の種別から、報告に使う呼び名へ。`[単体]` と `[配列]` は new と delete の
# 対応を見るための印なので、呼び名としてはどちらも記憶域である。
RESOURCE_LABELS = {
    "[再帰]": "ロック",
    "[単体]": "記憶域",
    "[配列]": "記憶域",
    "[C の記憶域]": "記憶域",
}


# 共用体の、どのメンバが活性か分からないという印。「まだ何も書かれて
# いない」（印が無い）とは区別する。
_UNION_UNKNOWN = -1


def _zero_offset() -> z3.ExprRef:
    return z3.BitVecVal(0, 64)


# 契約に書く型の綴りを、ClangIR の型の綴りへ直す。`member` の宣言で使う。
_CONTRACT_TYPES: dict[str, str] = {
    "bool": "!cir.bool",
    "char": "!s8i",
    "signed char": "!s8i",
    "unsigned char": "!u8i",
    "short": "!s16i",
    "unsigned short": "!u16i",
    "int": "!s32i",
    "unsigned": "!u32i",
    "unsigned int": "!u32i",
    "long": "!s64i",
    "unsigned long": "!u64i",
    "long long": "!s64i",
    "unsigned long long": "!u64i",
    "size_t": "!u64i",
    "ptrdiff_t": "!s64i",
    "float": "!cir.float",
    "double": "!cir.double",
}


def _contract_ptr_type(text: str) -> str:
    """契約に書いた型から、そのメンバを指すポインタの CIR 綴りを作る。

    `member_cell_for` が要るのは「そのメンバを指すポインタ」の型なので、
    `int` なら `!cir.ptr<!s32i>`、`int*` なら `!cir.ptr<!cir.ptr<!s32i>>` になる。
    """
    words = [w for w in text.replace("*", " * ").replace("&", " * ").split() if w]
    stars = sum(1 for w in words if w == "*")
    plain = " ".join(w for w in words if w != "*" and w != "const")
    inner = _CONTRACT_TYPES.get(plain, "!u8i")
    for _ in range(stars):
        inner = f"!cir.ptr<{inner}>"
    return f"!cir.ptr<{inner}>"


# 戻らない関数。呼ばれた時点でそのパスは続かない。`assert` の失敗側、
# `abort`、`std::terminate`、`std::unreachable` がこれにあたる。
_NORETURN_SYMBOLS = frozenset(
    {
        "__assert_rtn",
        "__assert_fail",
        "__assert",
        "_assert",
        "abort",
        "_Exit",
        "quick_exit",
        "exit",
        "_ZSt9terminatev",
        "_ZSt10unreachablev",
        "_ZNSt3__19terminateEv",
        "_ZNSt3__111unreachableEv",
    }
)


def op_text(value: Value) -> str:
    """値を報告に出すための短い書き方。"""
    if isinstance(value.expr, FunctionRef):
        return f"関数 `{value.expr.symbol}` への参照"
    return f"{value.ty} の値"


def _normalise_symbol(name: str) -> str:
    """asm ラベル付きの名前を、ふつうのシンボル名に直す。

    macOS では libc の関数が `"\01_fopen"` のような綴りで現れる。
    """
    name = name.strip('"')
    if name.startswith("\\01_"):
        return name[4:]
    if name.startswith("\\01"):
        return name[3:]
    return name


# --- 未定義動作の記録 ------------------------------------------------------


@dataclass
class Obligation:
    """「この条件が成り立たなければならない」という証明義務。"""

    kind: str  # ub の種別、または ensures
    message: str
    condition: z3.BoolRef  # 成り立つべき条件
    path: z3.BoolRef
    detail: str = ""
    # 対応するソースの位置 (ファイル, 行, 列)。反例をここで指す。
    loc: tuple[str, int, int] | None = None


# --- 記号実行の状態 --------------------------------------------------------


@dataclass
class State:
    pc: list = field(default_factory=list)
    vals: dict[str, Value] = field(default_factory=dict)
    data: dict[int, z3.ExprRef] = field(default_factory=dict)  # cell -> Array(idx, bv)
    init: dict[int, z3.ExprRef] = field(default_factory=dict)  # cell -> Array(idx, bool)
    # 関数の入口での記憶域。`modifies` に挙げていないものが変わっていないかを
    # 出口で確かめるため、また `old(...)` を評価するために控えておく。
    entry_data: dict[int, z3.ExprRef] = field(default_factory=dict)
    entry_ptr_data: dict[int, dict[int, Place]] = field(default_factory=dict)
    entry_counters: dict[tuple[int, str], z3.ExprRef] = field(default_factory=dict)
    # ポインタを格納する記憶域。ポインタは Z3 の値ではなく場所なので別に持つ。
    # cell -> {オフセット: 指している場所}
    ptr_data: dict[int, dict[int, Place]] = field(default_factory=dict)
    # 関数ポインタを格納する記憶域。cell -> {オフセット: 関数の記号名}
    fn_data: dict[int, dict[int, str]] = field(default_factory=dict)
    # 定数の集成体を入れた記憶域。cell -> メンバごとの中身。名前の無い集成体
    # （メンバ関数ポインタ）は、メンバの記憶域に並べても読み戻せないので、
    # 入れたときの中身をそのまま覚えておく。
    const_record: dict[int, tuple] = field(default_factory=dict)
    names: dict[str, int] = field(default_factory=dict)  # 変数名 -> cell
    dead: set[int] = field(default_factory=set)  # 寿命が尽きた記憶域
    # 保持している資源。名前 -> 種別（"lock" または "memory"）
    held: dict[str, str] = field(default_factory=dict)
    # 再帰ミューテックスの所有段数。lock の回数だけ unlock が要る。
    lock_depth: dict[str, int] = field(default_factory=dict)
    # RAII の所有関係。ガードオブジェクトの記憶域 -> 握っている資源の名前
    owns: dict[int, str] = field(default_factory=dict)
    # オブジェクトの状態。(記憶域, 状態名) -> その状態が成り立つか
    flags: dict[tuple[int, str], z3.BoolRef] = field(default_factory=dict)
    # 個数で表す状態。(記憶域, 状態名) -> 要素数など
    counters: dict[tuple[int, str], z3.ExprRef] = field(default_factory=dict)
    # 連想コンテナが、どの鍵を持っているか。記憶域 -> 鍵から真偽への配列。
    # 旗はオブジェクトごとに 1 つだが、在否は鍵ごとに違うので別に持つ。
    members: dict[int, z3.ExprRef] = field(default_factory=dict)
    # 列が持っている要素の値。記憶域 -> 添字から値への配列。要素数だけでは
    # `for (int x : v) { s += x; }` の桁あふれを排除できないので、値のほうも
    # 置けるようにする。鍵の在否と同じく、幅は仕様の幅に揃える。
    elements: dict[int, z3.ExprRef] = field(default_factory=dict)
    # 記憶域そのものが、どの列のどの世代から取り出されたか。イテレータは値で
    # 返るため場所に印を付けられない。入れ物のほうに覚えておく。
    derived: dict[int, tuple[int, z3.ExprRef]] = field(default_factory=dict)
    # このパスで読み取った、呼び出し側へ渡す効果。パスごとに持つ。全パスの
    # 和をとると、片方の枝でしか起きない効果まで無条件に起きることになる。
    inferred: set[tuple[str, str, str]] = field(default_factory=set)
    # 値で返ってきた、列から取り出したものの由来。SSA 名 -> (もとの列, 世代)。
    # 書き込まれる先に移すまでの控えで、パスごとに別でなければならない。
    # 検証器側に持つと、同じ演算を各パスが順に通るあいだに上書きし合う。
    pending_derive: dict[str, tuple[int, z3.ExprRef]] = field(default_factory=dict)
    # 値で返ってきたオブジェクトに立てる旗。SSA 名 -> [(旗の名前, 真偽)]。
    # `make_unique` のようにオブジェクトを値で返す関数は、戻り値に場所がない。
    # 書き込まれる先に移すまで控えておく。
    # 真偽値のほか、条件そのもの（Z3 の式）も置ける。`find` の結果が終端かは
    # 「その鍵を持っていないこと」なので、立てるか下ろすかでは言えない。
    pending_flags: dict[str, list[tuple[str, object]]] = field(default_factory=dict)
    # 値で返ってきたオブジェクトが持っている値。格納されたところで入れ物へ移す。
    # `make_unique` のように、返ってきた構造体をあとから変数へ格納する形で要る。
    pending_values: dict[str, list[tuple[str, object]]] = field(default_factory=dict)
    # このパスで中身を書き換えた記憶域。呼び出し側が「この関数は何も書かない」
    # と見なせるかの判断に使う。
    touched: set[int] = field(default_factory=set)
    # 共用体で、いまどのメンバが活性か。共用体の記憶域 -> メンバの番号。
    # 活性でないメンバを読むと未定義動作なので（[class.union]/2）、書いたときに
    # 覚えて、読むときに照合する。番号が入っていなければ、まだどれも書かれて
    # いない。
    union_active: dict[int, int] = field(default_factory=dict)
    # try の中にいる深さ。0 なら、ここで飛んだ例外は関数の外へ出ていく。
    in_try: int = 0
    status: str = "run"  # run / return / break / continue / goto
    retval: Value | None = None
    # この経路が `throw` で抜けたか。抜けたなら戻り値が無いので、事後条件は
    # 課さない（`throws` の条件のほうで、投げうることを言う）。
    threw: bool = False
    # `goto` で跳ぶ先のラベル。status が "goto" のときだけ意味を持つ。
    goto_label: str | None = None
    # 本体に入った時点のパス条件。切れ目（ラベル）で任意の状態を作るときに、
    # 事前条件や null の場合分けを引き継ぐために使う。
    entry_pc: list = field(default_factory=list)
    # どの切れ目の「任意の状態」から来た経路か。ここに入っているラベルへ
    # 戻ってきたら、それは後ろ向きの跳躍（ループの一周）である。
    cut_origin: set[str] = field(default_factory=set)
    # 不変条件の無いラベルを、この経路が何回通ったか。展開を打ち切るために使う。
    visits: dict[int, int] = field(default_factory=dict)
    # この経路が関数を抜けた場所。出口で分かる誤り（解放忘れなど）を、
    # どこで抜けた経路の話なのかと一緒に出すために使う。
    exit_loc: tuple[str, int, int] | None = None

    def fork(self) -> State:
        return State(
            pc=list(self.pc),
            vals=dict(self.vals),
            data=dict(self.data),
            init=dict(self.init),
            entry_data=dict(self.entry_data),
            entry_ptr_data={k: dict(v) for k, v in self.entry_ptr_data.items()},
            entry_counters=dict(self.entry_counters),
            ptr_data={k: dict(v) for k, v in self.ptr_data.items()},
            fn_data={k: dict(v) for k, v in self.fn_data.items()},
            const_record=dict(self.const_record),
            names=dict(self.names),
            dead=set(self.dead),
            held=dict(self.held),
            lock_depth=dict(self.lock_depth),
            owns=dict(self.owns),
            flags=dict(self.flags),
            counters=dict(self.counters),
            members=dict(self.members),
            elements=dict(self.elements),
            derived=dict(self.derived),
            pending_derive=dict(self.pending_derive),
            pending_flags={k: list(v) for k, v in self.pending_flags.items()},
            pending_values={k: list(v) for k, v in self.pending_values.items()},
            inferred=set(self.inferred),
            touched=set(self.touched),
            union_active=dict(self.union_active),
            in_try=self.in_try,
            status=self.status,
            retval=self.retval,
            threw=self.threw,
            goto_label=self.goto_label,
            entry_pc=list(self.entry_pc),
            cut_origin=set(self.cut_origin),
            visits=dict(self.visits),
            exit_loc=self.exit_loc,
        )

    @property
    def path(self) -> z3.BoolRef:
        return z3.And(*self.pc) if self.pc else z3.BoolVal(True)


# --- 検証器 ----------------------------------------------------------------


# イテレータが持つ旗。代入で入れ替わったときは、これらも一緒に移す。
_ITERATOR_FLAGS = ("past_end",)


class Verifier:
    def __init__(
        self,
        module: Module,
        env: Environment,
        *,
        default_unroll: int = 8,
        alias_limit: int = _ALIAS_LIMIT,
        specs: dict[str, spec_mod.FunctionSpec] | None = None,
        type_specs: dict[str, spec_mod.TypeSpec] | None = None,
        predicates: dict[str, spec_mod.PredicateSpec] | None = None,
        ghosts: dict[str, spec_mod.GhostSpec] | None = None,
        axioms: list[tuple[str, object]] | None = None,
        check_nan: bool = False,
        timeout_ms: int = 10000,
        enum_casts: list[astinfo.EnumCast] | None = None,
    ):
        self.module = module
        self.env = env
        self.aliases = module.aliases
        self.default_unroll = default_unroll
        # 同じ型を指すポインタ引数を、何個まで別名の組み合わせとして
        # 調べるか。増やすほど分け方が急に増える。
        self.alias_limit = alias_limit
        # 列挙への変換と、その場所で収まっているべき範囲。ClangIR には残らない
        # ので、抽象構文木から拾ったものを受け取る。
        self.enum_casts = enum_casts or []
        # 浮動小数点の結果が NaN や無限大にならないことも確かめるか。
        self._check_nan = check_nan
        self.timeout_ms = timeout_ms
        # パス条件の到達可能性の判定結果を覚えておく。
        self._sat_cache: dict[str, bool] = {}
        # 呼び出し先の契約。呼び出し側では、事前条件を証明義務に、事後条件を
        # 仮定に変える（モジュラ検証）。
        self.specs: dict[str, spec_mod.FunctionSpec] = specs or {}
        # 型の不変条件。公開メンバ関数の入口で仮定し、出口で義務にする。
        # ユーザー定義の述語。使うところで展開する。
        self.predicates: dict[str, spec_mod.PredicateSpec] = dict(predicates or {})
        # 仕様のなかだけで使う関数。SMT ソルバにとっては未解釈関数で、公理が
        # 決めるぶんだけ性質が分かる。同じ名前と型の宣言は z3 の側で同一になる
        # ので、検証器を作り直しても式は噛み合う。
        self.ghosts: dict[str, spec_mod.GhostSpec] = dict(ghosts or {})
        # 証明の済んだ補題。(呼び名, 全称量化した式) の形で、どの関数の入口でも
        # 仮定として置く。証明していないものをここに入れてはならない。
        self.axioms: list[tuple[str, object]] = list(axioms or [])
        # 展開中の述語。述語が自分自身を呼ぶ形を止めるために控える。
        self._expanding: list[str] = []
        # 数学の整数として式を読む（補題と公理のあいだだけ立てる）。
        #
        # プログラムの値はビットベクタで扱う。幅と折り返しを言えないと C++ の
        # 未定義動作を判定できないからである。しかしビットベクタの非線形算術は
        # ソルバがほぼ解けない。`2 * sum_to n ≡ n * (n + 1)` のような、機械の語
        # とは関係のない数学の命題まで同じ理論で読むと、何も証明できなくなる。
        # 補題と公理は数学の整数として読み、プログラムの値と混ざるところだけ
        # 変換する。
        self._int_mode = False
        # 契約に書いた型の名前は、テンプレート実引数の空白を無視して引く。
        self.type_specs: dict[str, spec_mod.TypeSpec] = {
            canonical_name(name): spec for name, spec in (type_specs or {}).items()
        }
        # (構造体の型表記, メンバ名) -> (番号, メンバのポインタ型表記)。
        self.member_layout: dict[tuple[str, str], tuple[int, str]] = {}
        self.global_cells: dict[str, int] = {}
        # 所有権が追跡の届かない場所へ移った資源。
        self.untracked_resources: set[str] = set()
        # 宣言を信じて入口で握っていることにした資源。どの種別として
        # 確保されたかは分からないので、取り違えの検査にはかけない。
        self._assumed_resources: set[str] = set()
        # スレッドの構築に渡した引数の記憶域。切り離したときに、関数ローカルを
        # 渡していないかを調べる。
        self.thread_args: dict[int, list[Place]] = {}
        # 構造体のメンバごとの記憶域。(親の記憶域, メンバの番号) -> 記憶域
        self.member_cells: dict[tuple[int, int], int] = {}
        # ロックの取得順序。(先に保持していたロック, 次に取ったロック)。
        # 関数をまたいで同じロックを指せるよう、宣言の呼び名で記録する。
        self.lock_edges: set[tuple[str, str]] = set()
        # インスタンスの呼び名 -> 宣言の呼び名。
        self.lock_decls: dict[str, str] = {}
        # この関数が取得するロックの宣言の呼び名。
        self.lock_summary: set[str] = set()
        # 本体から読み取った効果。(種別, 対象の綴り, 種別の修飾) の形で、
        # 契約の書かれていない関数の呼び出し側へ渡す。修飾は new と new[] の
        # 区別で、取り違えると確保と解放の対応が合わなくなる。
        # 呼び出しの記録。(呼び出し時点で保持しているロック, 呼び先, 実引数の宣言)。
        # 契約の無い呼び先の中で取られるロックを、あとから順序に算入するために使う。
        self.call_sites: list[tuple[frozenset[str], str, tuple[str | None, ...]]] = []
        self.assumed_calls: list[str] = []
        # 標準ライブラリとして既知の契約を使った呼び出し。
        self.stdlib_used: list[str] = []
        # ループの数と、そのうち停止性の測度が与えられたものの数。
        self.loop_count = 0
        self.loops_with_measure = 0
        # いま検証している関数のシンボルと、その入口での停止性の測度。
        self.current_symbol: str | None = None
        self.entry_measures: list[tuple[spec_mod.Clause, object]] = []
        self.recursive_calls = 0
        # 契約が無いまま呼んだ関数。(シンボル, 本体が無いか)
        self.unchecked_calls: list[tuple[str, bool]] = []
        # コンセプトから導いた公理。呼び出し先ごとに 1 度だけ置く。
        self._concept_fns: dict[str, object] = {}
        # 何を仮定したか。報告に出す（仮定であって証明ではないため）。
        self.concept_axioms: list[tuple[str, str, str]] = []
        # 経路によらず成り立つ公理。検証条件を立てるときに必ず足す。
        self._concept_facts: list[object] = []

        self.cells: dict[int, Cell] = {}
        self.obligations: list[Obligation] = []
        self.warnings: list[str] = []
        self.hints: list[str] = []
        self._counter = 0
        self._loop_counter = 0
        self.scope_depth = 0
        self.spec_width = self._choose_spec_width()
        # メンバの名前は get_member の属性にしかない。契約から名前で参照できる
        # よう、翻訳単位の全関数から並び順を集めておく。検証する関数が触れて
        # いないメンバも、同じ型を扱う別の関数が触れていれば分かる。
        for other in module.funcs.values():
            self.collect_member_layout(other.body)
        # `.proof` の型の節に `member 名 : 型 at 添字` と書いた並びも使う。
        # クラスをヘッダで宣言し、そのメンバに触るコードが別の翻訳単位にある
        # ときは、この翻訳単位のどこにも名前が現れないので、ここが唯一の
        # 手掛かりになる。
        self.declared_members: dict[tuple[str, str], tuple[int, str]] = {}
        for tname, tspec in (type_specs or {}).items():
            for name, ty_text, index in tspec.members:
                for owner in self._record_keys(tname):
                    self.declared_members[(owner, name)] = (
                        index,
                        _contract_ptr_type(ty_text),
                    )
        self._module_member_layout = dict(self.member_layout)
        # クラス型のメンバは get_member にならずバイトオフセットの計算として
        # 出るので、名前はパーサが `loc` から読んだものを使う。型の別名を展開
        # した綴りに揃えて引けるようにしておく。
        self.member_names: dict[tuple[str, int], str] = {}
        for (alias, offset), name in module.member_names.items():
            try:
                key = str(self.ty(alias))
            except Exception:
                key = alias
            self.member_names[(key, offset)] = name
        self.entry_ssa: dict[str, str] = {}
        # 値渡しのクラス引数。SSA 名 -> 解決したクラスの型表記。
        self._record_params: dict[str, str] = {}
        # 局所の `const` で、初期化の書き込みをもう受け取ったもの。
        self._const_initialised: set[int] = set()
        # 仕様で `int&` のように宣言された引数の名前。式のなかでは対象の値として
        # 読む。クラスの参照（`const vector&` など）は場所のままにしておく。
        # `size v` のように場所を取る関数へ渡すからである。
        self._scalar_refs: set[str] = set()
        # 仮想関数表。クラス名 -> 行き先の並び。
        self.vtables = self._collect_vtables()
        # vptr を読んだ SSA 名 -> その vptr を取った静的な型のクラス名。
        self._vptr_static: dict[str, str] = {}
        # 仮想呼び出しとして解決した行き先の SSA 名。基底の契約だけを使う。
        self._virtual_targets: set[str] = set()
        # 関数を整数の番地として表す。メンバ関数ポインタは Itanium ABI の
        # {番地, this の調整} という組で現れ、低い 1 ビットで仮想かどうかを
        # 見分ける。番地を整数で持たないと、そのビット演算が追えない。
        self._member_read_cache: dict[str, set[str]] = {}
        # 仮想関数表の中の位置（バイト）。仮想関数を指すメンバ関数
        # ポインタから取り出した値を、行き先に直すまで運ぶ。
        self._vtable_byte_offset: dict[str, int] = {}
        # 仮想関数表のうち、呼び出し位置より手前にある欄を指す値。
        # 仮想基底までの差がここに置かれる。
        self._vtable_data: set[str] = set()
        # try の中で、例外が飛びうる地点の状態。`throw` はそこまで
        # 進んだ状態から catch へ入るので、資源の持ち主もその時点の
        # ものになる。入れ子の try のぶんだけ積む。
        self._throw_points: list[list[State]] = []
        # 実行中の try が `catch (...)` を持つか（内側から順）。
        # Whether each try being executed has a `catch (...)`, innermost last.
        self._try_catches_all: list[bool] = []
        # 実行中の try が並べている catch の型（`@_ZTI…`）。
        # The types each try being executed lists in its catch clauses.
        self._try_catch_types: list[set[str]] = []
        # その try から例外が出ていきうるか。出ていかないなら unwind 経路は
        # 通らないので、後始末だけの経路を検証しない。
        # Whether an exception can leave that try; if none can, the unwind path
        # is not taken.
        self._try_escapes: list[bool] = []
        self._fn_address: dict[str, int] = {}
        self._address_fn: dict[int, str] = {}
        # 仮想呼び出しとして扱った行き先。報告に出す。
        self.virtual_calls: list[str] = []
        self.current_op: Op | None = None
        # オブジェクトごとの vptr の置き場所。
        self._vptr_cells: dict[int, int] = {}
        # CIR が大きさ（バイト）を書いている記憶域。型から計算しない。
        # Storage whose byte size CIR states; not computed from the type.
        self._cell_bytes: dict[int, int] = {}
        # 記号の名前と、それが符号なしの型かどうか。反例の表示に使う。
        self.unsigned_symbols: set[str] = set()
        self.fspec: spec_mod.FunctionSpec | None = None
        self._result_names: set[str] = {"result"}
        # `old(...)` を使ってよい文脈か。事後条件とループ不変条件では、入口から
        # どう変わったかを述べるために要る。事前条件では、その値がいまの値である。
        self._old_allowed = False
        # `old(...)` をどの状態で読むか。呼び出し先の事後条件を仮定するときは、
        # 「その呼び出しの直前」でなければならない。None なら関数の入口。
        self._old_state: State | None = None
        # 入れ子の量化子で、束縛変数の名前がぶつからないようにする。
        self._quant_depth = 0

    # -- 補助 --------------------------------------------------------------

    def _choose_spec_width(self) -> int:
        """仕様式の評価に使うビット幅を、現れる整数型から決める。"""
        widths = [32]
        for text in list(self.aliases.values()) + list(self.aliases.keys()):
            m = re.fullmatch(r"!cir\.int<[su],\s*(\d+)>", text.strip())
            if m:
                widths.append(int(m.group(1)))
        return max(DEFAULT_SPEC_WIDTH, 2 * max(widths))

    def fresh(self, prefix: str) -> str:
        self._counter += 1
        return f"{prefix}!{self._counter}"

    def ty(self, text: str) -> Type:
        return parse_type(text, self.aliases)

    def new_cell(
        self,
        name: str,
        elem_ty: Type,
        count: int | None,
        *,
        external: bool = False,
        is_array: bool = False,
    ) -> int:
        ident = len(self.cells)
        self.cells[ident] = Cell(
            ident,
            name,
            elem_ty,
            count,
            external,
            scope_depth=self.scope_depth,
            declared_ty=str(elem_ty),
            is_array=is_array,
        )
        return ident

    @staticmethod
    def _offset_key(offset) -> int | None:
        """オフセットが具体値ならその値を返す。記号なら None。"""
        simplified = z3.simplify(offset)
        if z3.is_bv_value(simplified):
            return simplified.as_long()
        return None

    @staticmethod
    def fp_sort(ty: FloatType) -> z3.SortRef:
        """IEEE 754 の形式。float は binary32、double は binary64。"""
        if ty.width == 32:
            return z3.FPSort(8, 24)
        if ty.width == 64:
            return z3.FPSort(11, 53)
        if ty.width == 80:
            # x87 の拡張倍精度。指数 15 ビット、仮数 64 ビット。
            return z3.FPSort(15, 64)
        if ty.width == 128:
            return z3.FPSort(15, 113)
        raise UnsupportedConstruct(
            f"{ty} には対応していない（float / double / long double のみ）"
        )

    def bv_sort(self, ty: Type) -> z3.SortRef:
        if isinstance(ty, FloatType):
            return self.fp_sort(ty)
        if isinstance(ty, IntType):
            return z3.BitVecSort(ty.width)
        if isinstance(ty, BoolType):
            return z3.BitVecSort(8)  # bool の記憶域表現
        if isinstance(ty, PtrType):
            return z3.BitVecSort(self.env.target.pointer_width)
        raise UnsupportedConstruct(f"記憶域に置けない型: {ty}")

    def require(
        self,
        state: State,
        condition,
        kind: str,
        message: str,
        detail: str = "",
        *,
        loc: tuple[str, int, int] | None = None,
    ) -> None:
        """未定義動作を避けるための証明義務を積む。

        単純化して恒真になる条件（添字が定数のスカラー変数へのアクセスなど）は
        積まない。報告を読みやすくするためで、健全性は損なわない。
        """
        if not isinstance(condition, bool):
            simplified = z3.simplify(condition)
            if z3.is_true(simplified):
                return
            condition = simplified
        self.obligations.append(
            Obligation(
                kind=kind,
                message=message,
                condition=condition,
                path=self._path_with_axioms(state),
                detail=detail,
                loc=loc if loc is not None else getattr(self.current_op, "loc", None),
            )
        )

    @staticmethod
    def _used_pointer_params(func: Func) -> set[str]:
        """本体で実際に使われるポインタ引数の SSA 名。

        触れもしない引数について null のパスを作ると、パスの数だけが増えて何も
        得られない。引数は一度 alloca に入ってから読み出されるので、そこを辿る。
        """
        alloca_of: dict[str, str] = {}  # alloca の SSA -> 引数の SSA
        loaded: dict[str, str] = {}  # 読み出した値の SSA -> 引数の SSA
        used: set[str] = set()
        touching = {
            "cir.load",
            "cir.store",
            "cir.get_member",
            "cir.ptr_stride",
            "cir.get_element",
            "cir.cmp",
            "cir.call",
            "cir.copy",
            "cir.base_class_addr",
            "cir.cast",
        }

        def walk(ops: list[Op]) -> None:
            for op in ops:
                if (
                    op.name == "cir.store"
                    and len(op.operands) >= 2
                    and op.operands[0].startswith("%arg")
                ):
                    alloca_of[op.operands[1]] = op.operands[0]
                elif (
                    op.name == "cir.load"
                    and op.operands
                    and op.operands[0] in alloca_of
                    and op.results
                ):
                    loaded[op.results[0]] = alloca_of[op.operands[0]]
                    for region in op.regions:
                        walk(region.ops)
                    continue
                if op.name in touching:
                    for operand in op.operands:
                        if operand in loaded:
                            used.add(loaded[operand])
                        elif operand.startswith("%arg"):
                            used.add(operand)
                for region in op.regions:
                    walk(region.ops)

        walk(func.body)
        return used

    @staticmethod
    def _infer_param_names(func: Func) -> dict[str, str]:
        """`cir.store %argN, %cell` と alloca 名から引数名を復元する。"""
        alloca_names: dict[str, str] = {}
        out: dict[str, str] = {}
        for op in func.body:
            if op.name == "cir.alloca" and op.results:
                m = re.search(r'cir\.alloca\s+"([^"]*)"', op.header)
                if m:
                    alloca_names[op.results[0]] = m.group(1)
            elif op.name == "cir.store" and len(op.operands) >= 2:
                src, dst = op.operands[0], op.operands[1]
                if src.startswith("%arg") and dst in alloca_names:
                    out[src] = alloca_names[dst]
        return out

    # -- 記憶域 ------------------------------------------------------------

    def alloc_state_cell(self, state: State, cell: int, *, initialized: bool) -> None:
        c = self.cells[cell]
        if isinstance(c.elem_ty, PtrType):
            # ポインタは「指している場所」そのものを持つ。
            state.ptr_data[cell] = {}
            state.init[cell] = z3.K(IDX, z3.BoolVal(initialized))
            state.data[cell] = z3.Array(
                self.fresh(f"mem.{c.name}"), IDX, z3.BitVecSort(self.env.target.pointer_width)
            )
            if c.external and initialized:
                # 外部の記憶域にあるポインタの指す先も、大きさ不明の記憶域とする。
                target = self.new_cell(f"*{c.name}", c.elem_ty.pointee, None, external=True)
                self.alloc_state_cell(state, target, initialized=True)
                state.ptr_data[cell][0] = Place(target, _zero_offset())
            return
        try:
            sort = self.bv_sort(c.elem_ty)
        except UnsupportedConstruct:
            # 構造体など、まだ値としては扱わない型。場所としてだけ使う。
            state.init[cell] = z3.K(IDX, z3.BoolVal(initialized))
            return
        data = z3.Array(self.fresh(f"mem.{c.name}"), IDX, sort)
        state.data[cell] = data
        state.init[cell] = z3.K(IDX, z3.BoolVal(initialized))

    def load_mem(self, state: State, place: Place, ty: Type) -> Value:
        if place.cell not in state.data:
            return Value(ty, Opaque())
        raw = z3.Select(state.data[place.cell], place.offset)
        if isinstance(ty, BoolType):
            return Value(ty, raw != 0)
        return Value(ty, raw)

    @property
    def check_nan(self) -> bool:
        return self._check_nan

    def store_mem(self, state: State, place: Place, value: Value) -> None:
        # 書き換えたら、終端の位置は分からなくなる。0 を書いたのか消したのかを
        # 追うより、捨てて「分からない」に倒すほうが安全である。
        state.counters.pop((place.cell, NUL_INDEX), None)
        if isinstance(value.expr, Opaque) or place.cell not in state.data:
            # 中身を追わない値。初期化されたことだけを覚えておく。
            state.init[place.cell] = z3.Store(
                state.init[place.cell], place.offset, z3.BoolVal(True)
            )
            return
        raw = value.expr
        if isinstance(value.ty, BoolType):
            raw = z3.If(raw, z3.BitVecVal(1, 8), z3.BitVecVal(0, 8))
        if isinstance(raw, (Place, FunctionRef)):
            # 関数への参照など、記憶域の中身として表せない値。そのまま Z3 へ
            # 渡すと文面の無い例外になるので、読めなかったことを言う。
            raise UnsupportedConstruct(
                f"この値は記憶域に入れられない: {op_text(value)}"
            )
        expected = state.data[place.cell].range()
        if z3.is_bv(raw) and raw.size() != expected.size():
            raise UnsupportedConstruct(
                f"記憶域の要素は {expected.size()} ビットだが、"
                f"{raw.size()} ビットの値を入れようとしている"
                "（型を読み替えて書き込む形には対応していない）"
            )
        state.data[place.cell] = z3.Store(state.data[place.cell], place.offset, raw)
        state.touched.add(place.cell)
        state.init[place.cell] = z3.Store(state.init[place.cell], place.offset, z3.BoolVal(True))

    def _check_raw_range_pair(
        self, state: State, first: Place, last: Place, op: Op, name: str
    ) -> None:
        """生のポインタの対が、範囲として成り立っているか。

        同じ配列の中を指していること、先頭が末尾を追い越していないことを見る
        （[algorithms.requirements]/1）。どちらかが関数の外から来たものなら、
        呼び出し側が同じ配列を指している場合があるので、何も言わない。
        """
        for place in (first, last):
            if place.is_null or place.cell not in self.cells:
                return
            info = self.cells[place.cell]
            if info.external or info.heap:
                return
        if first.cell != last.cell:
            first_name = self.cells[first.cell].name
            last_name = self.cells[last.cell].name
            self.require(
                state,
                z3.BoolVal(False),
                "mixed-range",
                f"`{name}` に、別々の列を指すポインタを渡している"
                f"（`{first_name}` と `{last_name}`）",
                op.header.strip(),
            )
            return
        self.require(
            state,
            z3.ULE(first.offset, last.offset),
            "mixed-range",
            f"`{name}` に、先頭と末尾を逆に渡している"
            f"（`{self.cells[first.cell].name}`）",
            op.header.strip(),
        )

    def _check_range_pair(
        self, state: State, first: Value, last: Value, op: Op, name: str
    ) -> None:
        """`[first, last)` が範囲として成り立っているか。

        別々の列から取ったイテレータの対や、先頭と末尾を逆に渡した形は、範囲に
        ならない（[algorithms.requirements]/1）。どの列から取ったかは、取り出し
        たときに覚えてある。覚えていないイテレータでは何も言わない。
        """
        if not (isinstance(first.expr, Place) and isinstance(last.expr, Place)):
            return
        begin = state.derived.get(first.expr.cell)
        end = state.derived.get(last.expr.cell)
        if begin is None or end is None:
            # コンテナから取ったイテレータではない。生のポインタでも、この関数
            # の中で作った記憶域どうしなら、同じ列かどうかと並びが分かる。
            # 引数で渡されたポインタは、呼び出し側が同じ配列の中を指している
            # かもしれないので、別の記憶域に見えても何も言わない。
            self._check_raw_range_pair(state, first.expr, last.expr, op, name)
            return
        if begin[0] != end[0]:
            first_name = self.cells[begin[0]].name if begin[0] in self.cells else "?"
            last_name = self.cells[end[0]].name if end[0] in self.cells else "?"
            self.require(
                state,
                z3.BoolVal(False),
                "mixed-range",
                f"`{name}` に、別々の列から取ったイテレータを渡している"
                f"（`{first_name}` と `{last_name}`）",
                op.header.strip(),
            )
            return
        # 同じ列から取っている。末尾のひとつ先を先頭として渡していないか。
        starts_at_end = state.flags.get((first.expr.cell, "past_end"))
        ends_at_end = state.flags.get((last.expr.cell, "past_end"))
        if starts_at_end is None:
            return
        reversed_pair = (
            starts_at_end
            if ends_at_end is None
            else z3.And(starts_at_end, z3.Not(ends_at_end))
        )
        owner = self.cells[begin[0]].name if begin[0] in self.cells else "その列"
        self.require(
            state,
            z3.Not(reversed_pair),
            "mixed-range",
            f"`{name}` に、`{owner}` の末尾のひとつ先を先頭として渡している"
            "（先頭と末尾が逆）",
            op.header.strip(),
        )

    def _key_value(self, state: State, key):
        """連想コンテナの鍵を、ビットベクタの値として読む。

        鍵は `const K&` で渡されるので、呼び出しの場では値ではなく場所として
        現れる。整数として読めなければ None を返す。
        """
        raw = key.expr if isinstance(key, Value) else key
        if isinstance(raw, Place):
            if raw.is_null or raw.cell not in self.cells:
                return None
            info = self.cells[raw.cell]
            if not isinstance(info.elem_ty, IntType):
                return None
            loaded = self.load_mem(state, raw, info.elem_ty).expr
            return loaded if z3.is_bv(loaded) else None
        return raw if z3.is_bv(raw) else None

    def _body_breaks_concept(self, symbol: str) -> str | None:
        """本体が見えるとき、コンセプトの要件を満たしていないと分かるか。

        公理は仮定として置くが、本体が同じ翻訳単位にあるなら、満たしていない
        ことが分かる場合がある。分かったら仮定を外す。外さないと偽の証明に
        なる（状態を持つ比較子で実際になった）。

        ここで見るのは 2 つある。

          記憶域への書き込み  呼ぶたびに答えが変わりうる（`Evil`）
          定数を返す本体      法則を破りうる（`return true;` は非反射性を破る）

        返すのは、満たしていないと分かる場合にその理由。分からなければ None。
        見えない本体については何も言えないので None を返す（仮定のまま）。

        なお、満たしていることを確かめてはいない。本体から法則そのものを
        証明するのは別の作りで、README の「これから」に書いた段階 3 にあたる。
        """
        callee = self.module.funcs.get(symbol)
        if callee is None or not callee.body:
            return None
        # 引数を局所変数へ写す `cir.store` は、純粋な比較子にも出る
        # （`std::equal_to::operator()` がそうだった）。外へ出る書き込みだけを
        # 見たいので、この関数が自分で確保した記憶域への書き込みは除く。
        local: set[str] = set()
        for op in callee.body:
            head = op.header
            m = re.match(r"\s*(%[\w.]+)\s*=\s*cir\.alloca\b", head)
            if m is not None:
                local.add(m.group(1))
                continue
            m = re.search(r"cir\.store[^,]*,\s*(%[\w.]+)", head)
            if m is not None and m.group(1) not in local:
                return "本体が、自分で確保したのではない記憶域へ書き込んでいる"
            if "cir.get_global" in head:
                return "本体が大域変数に触れている"
        # 引数の値を読まずに定数を返す本体。`return true;` は非反射性を破るが、
        # 記憶域は書き換えないので、書き込みの検査では捕まらない。
        #
        # 引数は、まず局所へ写されてから読まれる（`cir.store %arg1, %2` のあと
        # `cir.load %2`）。`this` と戻り値も同じ形で読まれるので、引数を写した
        # 先だけを追う。これを分けないと、`std::equal_to` まで止まる。
        holds_arg: set[str] = set()
        for op in callee.body:
            m = re.search(r"cir\.store\s+(%arg\d+)\s*,\s*(%[\w.]+)", op.header)
            # `this` は第 1 引数に来る。比較の対象ではないので外す。
            if m is not None and m.group(1) != "%arg0":
                holds_arg.add(m.group(2))
        reads_arg = any(
            re.search(r"cir\.load[^%]*(%[\w.]+)", op.header)
            and re.search(r"cir\.load[^%]*(%[\w.]+)", op.header).group(1) in holds_arg
            for op in callee.body
        )
        returns_const = any(
            re.search(r"cir\.const\s+#(true|false)\b", op.header)
            for op in callee.body
        )
        if returns_const and not reads_arg:
            return "本体が引数を読まずに定数を返している"
        return None

    def _constrained_callable(self, symbol: str) -> str | None:
        """いま検証している関数が、この呼び出し先をコンセプトで縛っているか。

        `template <std::strict_weak_order<int, int> C> … C comp` のように書いて
        あれば、マングル名にコンセプトの名前が入る。呼んでいるのがその引数の
        呼び出し演算子なら、規格がそのコンセプトに課す要件を仮定してよい。

        返すのはコンセプトの綴り。縛っていなければ None。
        """
        if self.current_symbol is None:
            return None
        concepts = constraining_concepts(self.current_symbol)
        if not concepts:
            return None
        # 呼んでいるのが関数オブジェクトの呼び出し演算子であること。ラムダや
        # `std::less` のような実体が、ここに来る。
        if not _CALL_OPERATOR_RE.search(symbol):
            return None
        # 本体が見えて、それが要件を満たしていないなら、公理を置かない。
        # 置くと偽の証明になる（状態を持つ比較子で実際になった）。
        if self._body_breaks_concept(symbol) is not None:
            return None
        for concept in concepts:
            if axioms.requirements_for(concept) is not None:
                return concept
        return None

    def _assume_concept_axioms(
        self,
        symbol: str,
        concept: str,
        args: list[Value],
        result: Value,
        state: State,
    ) -> Value | None:
        """コンセプトが課す要件を、この呼び出し先について仮定する。

        戻り値を「引数が同じなら同じ値を返す未解釈関数」として置き直し、その
        関数記号についての一階の命題を前提に加える。述語を量化する必要は
        ない。実体化後の比較子は 1 つに定まるので、その記号に性質を付ける。

        仮定であって証明ではない。渡す側が狭義弱順序でないものを渡せば、
        この仮定は成り立たない。何を仮定したかは報告に出す。
        """
        need = axioms.requirements_for(concept)
        if need is None:
            return None
        # 引数のうち、比較の対象になる値を取る。第 1 引数は関数オブジェクト
        # 自身（閉包）なので外れる。`std::less` のように参照で受ける比較子も
        # あるので、ポインタなら指す先を読む。値渡しと参照渡しで扱いが変わると、
        # 標準の比較子にだけ公理が付かないことになる。
        operands = []
        for arg in args:
            expr = arg.expr
            if isinstance(expr, Place):
                cell = self.cells.get(expr.cell)
                if cell is None or not isinstance(cell.elem_ty, IntType):
                    continue
                try:
                    loaded = self.load_mem(state, expr, cell.elem_ty)
                except UnsupportedConstruct:
                    continue
                expr = self._value_to_bv(loaded)
            if isinstance(expr, Opaque) or not z3.is_bv(expr):
                continue
            operands.append(expr)
        if len(operands) != 2:
            # 2 引数の比較でなければ、狭義弱順序の形に当てはまらない。
            return None
        sort = operands[0].sort()
        if operands[1].sort() != sort:
            return None
        key = f"concept.{symbol}"
        fn = self._concept_fns.get(key)
        if fn is None:
            fn = z3.Function(key, sort, sort, z3.BoolSort())
            self._concept_fns[key] = fn
            a, b, c = (z3.Const(f"{key}#{n}", sort) for n in ("a", "b", "c"))
            facts = []
            for prop in need.properties:
                if prop == "irreflexive":
                    facts.append(z3.ForAll([a], z3.Not(fn(a, a))))
                elif prop == "asymmetric":
                    facts.append(
                        z3.ForAll([a, b], z3.Implies(fn(a, b), z3.Not(fn(b, a))))
                    )
                elif prop == "transitive":
                    facts.append(
                        z3.ForAll(
                            [a, b, c],
                            z3.Implies(z3.And(fn(a, b), fn(b, c)), fn(a, c)),
                        )
                    )
                elif prop == "incomparability-transitive":
                    same_ab = z3.And(z3.Not(fn(a, b)), z3.Not(fn(b, a)))
                    same_bc = z3.And(z3.Not(fn(b, c)), z3.Not(fn(c, b)))
                    facts.append(
                        z3.ForAll(
                            [a, b, c],
                            z3.Implies(
                                z3.And(same_ab, same_bc),
                                z3.And(z3.Not(fn(a, c)), z3.Not(fn(c, a))),
                            ),
                        )
                    )
                elif prop == "reflexive":
                    facts.append(z3.ForAll([a], fn(a, a)))
                elif prop == "symmetric":
                    facts.append(
                        z3.ForAll([a, b], z3.Implies(fn(a, b), fn(b, a)))
                    )
                # deterministic は未解釈関数にした時点で成り立つので、式は要らない。
            # `ghost fn` の公理と同じ置き場所に積む。どの関数の入口でも前提に
            # なり、`--list-axioms` や報告から読める。
            for n, formula in enumerate(facts):
                self.axioms.append((f"{demangle(symbol)}:{need.properties[n]}", formula))
            self.concept_axioms.append((demangle(symbol), concept, need.reference))
        # 入口ではなく呼び出しに当たったところで置くので、経路に足す必要が
        # ある。ただし、いま進んでいる経路だけに足すと足りない。短絡評価で
        # 分かれた別の経路には届かず、そちらで反例が出る（実際に出た）。
        # 公理は経路によらず成り立つので、検証条件を立てるときに必ず入るよう
        # 控えておき、`_require` で足す。
        self._concept_facts.extend(
            formula
            for _, formula in self.axioms[-len(need.properties):]
            if formula not in self._concept_facts
        )
        for formula in self._concept_facts:
            if formula not in state.pc:
                state.pc.append(formula)
        # 戻り値を、その未解釈関数の値に置き直す。`Value` は書き換えられない
        # ので、新しいものを返す。
        applied = fn(operands[0], operands[1])
        if isinstance(result.ty, BoolType):
            return Value(result.ty, applied)
        one = z3.BitVecVal(1, result.ty.width)
        zero = z3.BitVecVal(0, result.ty.width)
        return Value(result.ty, z3.If(applied, one, zero))

    def _path_with_axioms(self, state: State) -> object:
        """経路の前提に、コンセプトから導いた公理を足す。

        公理はどの経路でも成り立つ。呼び出しに当たったところで置いているので、
        分岐のあとで別の経路に移ると届かない。短絡評価（`comp(a,b) && comp(b,a)`）
        で実際に落ちた。検証条件を立てるたびに足すことで、どの経路にも届く。
        """
        if not self._concept_facts:
            return state.path
        return z3.And(state.path, *self._concept_facts)

    def _note_ignored_clause(self, clause, callee: str, reason: str) -> None:
        """当てられなかった節を伝える。

        黙って落とすと、書いた本人は効いているつもりのままになる。契約は
        「書いたことが効く」ことが前提なので、効かなかったことは伝える。
        """
        note = (
            f"`{callee}` の契約の `{clause.kind} {{ {clause.source} }}` を"
            f"当てられなかった（{reason}）。この節は効いていない"
        )
        if note not in self.gaps:
            self.gaps.append(note)

    def object_elements(self, state: State, cell: int):
        """列が持っている要素の値。初めて参照したときは未知とする。

        添字ごとに値が違うので、旗や個数ではなく、添字から値への配列として
        持つ。添字の幅は仕様の幅に揃える。揃えないと、同じ添字についての問いが
        幅ごとに別々の未知になる（鍵の在否で踏んだ形）。
        """
        found = state.elements.get(cell)
        if found is not None:
            return found
        label = self.cells[cell].name if cell in self.cells else str(cell)
        array = z3.Array(
            self.fresh(f"{label}.elems"),
            z3.BitVecSort(self.spec_width),
            z3.BitVecSort(self.spec_width),
        )
        state.elements[cell] = array
        return array

    def object_members(self, state: State, cell: int, key_sort: z3.SortRef):
        """連想コンテナが持っている鍵の集まり。初めて参照したときは未知とする。

        鍵ごとに在否が違うので、旗（オブジェクトに 1 つ）ではなく、鍵から真偽への
        配列として持つ。鍵の値が記号のままでも、同じ鍵についての問いは同じ答えに
        なる。

        鍵の幅は、呼び出し側（`int` のまま）と仕様側（仕様の幅へ広げたもの）とで
        食い違う。幅ごとに別の配列を持つと、同じ鍵についての問いが別々の未知に
        なり、`requires { contains m k }` と書いても `m.contains(k)` の戻り値に
        つながらない。幅は 1 つに揃える。
        """
        del key_sort  # 幅は揃えるので、呼び出し側の幅は使わない。
        found = state.members.get(cell)
        if found is not None:
            return found
        label = self.cells[cell].name if cell in self.cells else str(cell)
        array = z3.Array(
            self.fresh(f"{label}.keys"), z3.BitVecSort(self.spec_width), z3.BoolSort()
        )
        state.members[cell] = array
        return array

    def _member_key(self, raw):
        """鍵を、在否の表で使う幅へ揃える。"""
        if not z3.is_bv(raw):
            return raw
        extend = self.spec_width - raw.size()
        if extend == 0:
            return raw
        if extend < 0:
            return z3.Extract(self.spec_width - 1, 0, raw)
        return z3.SignExt(extend, raw)

    def object_counter(
        self, state: State, cell: int, name: str, *, nonneg: bool = True
    ):
        """個数で表す状態（要素数など）。初めて参照したときは未知とする。

        符号なしの個数なので、仕様の評価幅で 0 以上の値として扱う。

        ここで扱えるのは「数えるもの」だけである。負になりうる値（たとえば
        optional が持っている中身）をこの仕組みに載せると、0 以上という前提が
        勝手に付いて偽の前提になる。`COUNTER_NAMES` 以外の名前を渡していない
        ことを単体テストで見張っている。
        """
        if name in COUNTER_NAMES and name != "capacity":
            fixed = self._declared_extent(cell)
            if fixed is not None:
                # `std::array<T, N>` のように、要素数が型に書いてある。記号に
                # すると、添字が範囲に収まることを呼び出し側が示せなくなる。
                return z3.BitVecVal(fixed, self.spec_width)
        key = (cell, name)
        if key not in state.counters:
            label = self.cells[cell].name if cell in self.cells else str(cell)
            # 名前は毎回作り直す。捨てたあとに同じ名前で引くと、捨てる前に
            # 置いた制約がそのまま効いてしまい、忘却が効かなくなる。
            value = z3.BitVec(
                self.fresh(f"count.{label}.{name}#{cell}"), self.spec_width
            )
            state.counters[key] = value
            if nonneg:
                # 個数は負にならず、ポインタで数えられる範囲に収まる。上限を
                # 置かないと、反例に 2^126 のような、どの機械にも載らない要素数
                # が出る。負にもなりうる値（`held`）はここを通さない。
                state.pc.append(value >= 0)
                limit = 1 << (self.env.target.pointer_width - 1)
                if limit < (1 << (self.spec_width - 1)):
                    state.pc.append(value < z3.BitVecVal(limit, self.spec_width))
        return state.counters[key]

    def _declared_extent(self, cell: int) -> int | None:
        """型に要素数が書いてある容器なら、その数。

        `std::array<int, 3>` は `!cir.struct<"std::__1::array<int, 3UL>"
        {data !cir.array<!s32i x 3>}>` として現れる。要素数は型の一部なので、
        記号ではなくその値を使う。

        ここで型の字面の中の `!cir.array<... x N>` を拾ってはならない。記録の
        中には、並びを揃えるための詰め物が配列として現れる。たとえば
        `priority_queue<int, vector<int>, less<int>>` は末尾に
        `pad !cir.array<!u8i x 7>` を持ち、これを要素数と読むと、任意の
        `priority_queue` について `size p ≡ 7` が証明できてしまう。要素数を
        読むのは、型そのものが配列であるときと、`std::array<T, N>` のように
        クラスの名前に書いてあるときだけにする。
        """
        info = self.cells.get(cell)
        if info is None:
            return None
        text = info.declared_ty or str(info.elem_ty)
        # 型そのものが配列。`!cir.array<!s32i x 3>`。
        m = re.fullmatch(r"!cir\.array<.* x (\d+)>", text.strip())
        if m is not None:
            return int(m.group(1))
        # `std::array<T, N>`。要素数はクラスの名前に書いてある。
        name = re.search(r'!cir\.(?:struct|record)<(?:class |struct )?"([^"]*)"', text)
        if name is None:
            return None
        m = re.search(r"(?:^|::)array<.*,\s*(\d+)(?:U?L?L?)>$", name.group(1))
        if m is not None:
            return int(m.group(1))
        # `std::bitset<N>` も、大きさが型に書いてある。ここで読むのは仕様の
        # `size` だけで、バイト単位の境界検査には使われない（bitset<64> は
        # 8 バイトだが、`size` としては 64 である）。
        m = re.search(r"(?:^|::)bitset<(\d+)(?:U?L?L?)>$", name.group(1))
        return int(m.group(1)) if m is not None else None

    # 既定で偽として扱う旗。立てる側（`v.end()` など）がすべて分かっている
    # ものに限る。未知としてしまうと、どこから来たか分からないイテレータの
    # 参照外しが必ず事前条件違反になり、使いものにならない。偽と置くぶんには、
    # 検査が増えこそすれ、いま通っているものが通らなくなることはない。
    _DEFAULT_FALSE_FLAGS = frozenset({"past_end"})

    def object_flag(self, state: State, cell: int, name: str) -> z3.BoolRef:
        """オブジェクトの状態を表す真偽値。初めて参照したときは未知とする。"""
        key = (cell, name)
        if key not in state.flags and name in self._DEFAULT_FALSE_FLAGS:
            state.flags[key] = z3.BoolVal(False)
        if key not in state.flags:
            label = self.cells[cell].name if cell in self.cells else str(cell)
            # 反例に出すので、読める名前にしておく（末尾の番号は表示で落とす）。
            # 個数と同じく、名前は毎回作り直す（object_counter の注を参照）。
            state.flags[key] = z3.Bool(self.fresh(f"flag.{label}.{name}#{cell}"))
        return state.flags[key]

    def reset_storage(self, state: State, place: Place) -> None:
        """記憶域の内容を未知の値に戻す。呼び出し先が書き換えた場合に使う。"""
        if place.is_null or place.cell not in self.cells:
            return
        cell = self.cells[place.cell]
        try:
            sort = self.bv_sort(cell.elem_ty)
        except UnsupportedConstruct:
            sort = None
        if sort is not None:
            state.counters.pop((place.cell, NUL_INDEX), None)
            state.data[place.cell] = z3.Array(self.fresh(f"mem.{cell.name}"), IDX, sort)
        if place.cell in state.ptr_data:
            state.ptr_data[place.cell] = {}
        if place.cell in state.fn_data:
            state.fn_data[place.cell] = {}
        # 定数の集成体（メンバ関数ポインタ）も、書き換えられたかもしれない。
        state.const_record.pop(place.cell, None)
        # 共用体は、どのメンバが活性かが分からなくなる。消すと「まだ何も書かれて
        # いない」と区別できないので、分からないという印を置く。
        if place.cell in state.union_active:
            state.union_active[place.cell] = _UNION_UNKNOWN
        state.init[place.cell] = z3.K(IDX, z3.BoolVal(True))
        state.touched.add(place.cell)

    def reset_range(self, state: State, place: Place, low, high) -> None:
        """記憶域のうち、与えた範囲の要素だけを未知の値に戻す。

        範囲の外は元のままだと分かるので、呼び出し元の知識を保てる。
        """
        # 範囲の中が変わるなら、終端の位置は当てにできない。`store_mem` と同じ
        # 扱いにしておかないと、書き換えたあとに古い長さが残る。
        state.counters.pop((place.cell, NUL_INDEX), None)
        if place.is_null or place.cell not in state.data:
            self.reset_storage(state, place)
            return
        cell = self.cells[place.cell]
        old = state.data[place.cell]
        new = z3.Array(self.fresh(f"mem.{cell.name}"), IDX, old.range())
        index = z3.BitVec(self.fresh("idx"), 64)
        state.pc.append(
            z3.ForAll(
                [index],
                z3.Implies(
                    z3.Or(z3.ULT(index, low), z3.UGT(index, high)),
                    z3.Select(new, index) == z3.Select(old, index),
                ),
            )
        )
        state.data[place.cell] = new
        state.init[place.cell] = z3.K(IDX, z3.BoolVal(True))
        state.touched.add(place.cell)

    def with_members(self, cells: set[int]) -> set[int]:
        """与えた記憶域と、その中のメンバの記憶域をまとめる。

        メンバは親とは別の記憶域として持っているので、親を未知に戻すときは
        メンバも一緒に戻さないと、古い知識が残ってしまう。
        """
        result = set(cells)
        changed = True
        while changed:
            changed = False
            for (parent, _), member in self.member_cells.items():
                if parent in result and member not in result:
                    result.add(member)
                    changed = True
        return result

    def forget_cell(self, state: State, cell: int, *, invalidate: bool = False) -> None:
        """ひとつの記憶域について、知っていることを捨てる。

        `invalidate` を立てると、取り出してあった参照やイテレータも無効にする。
        何をするか分からない関数へ渡した列がこれにあたる。中で `push_back` を
        呼んでいるかもしれないからである。

        立てない場合でも世代は持ち越す。捨ててしまうと次に引いたときに同じ名前の
        記号が作り直され、古いイテレータの世代と一致してしまう。無効になって
        いるはずのものが有効に戻る、いちばん危ない向きの誤りになる。
        """
        version = (
            self.object_counter(state, cell, "version")
            if (cell, "version") in state.counters or invalidate
            else None
        )
        self.reset_storage(state, Place(cell, _zero_offset()))
        state.counters = {k: v for k, v in state.counters.items() if k[0] != cell}
        state.flags = {k: v for k, v in state.flags.items() if k[0] != cell}
        # どの鍵を持っているかも当てにできない。呼び出し先が入れたり取り除いたり
        # しているかもしれない。
        state.members.pop(cell, None)
        # 要素の値も当てにできない。呼び出し先が書き換えているかもしれない。
        state.elements.pop(cell, None)
        if version is not None:
            state.counters[(cell, "version")] = version + 1 if invalidate else version

    def _member_parent(self, cell: int) -> int | None:
        """メンバの記憶域なら、その親の記憶域。"""
        for (parent, _), member in self.member_cells.items():
            if member == cell:
                return parent
        return None

    def _is_local(self, cell: int) -> bool:
        """この関数の中だけで生きている記憶域か。"""
        info = self.cells.get(cell)
        if info is None or info.external or info.heap:
            return False
        return cell not in self.global_cells.values()

    def _outlives_function(self, cell: int) -> bool:
        """この関数を抜けたあとも残る記憶域か。

        グローバル変数と、引数で渡された記憶域と、その中のメンバがこれにあたる。
        局所変数のメンバは局所変数のままなので、そこへ入れるぶんには問題がない。
        """
        seen: set[int] = set()
        while cell is not None and cell not in seen:
            seen.add(cell)
            if not self._is_local(cell):
                return True
            cell = self._member_parent(cell)
        return False

    def _escapes_tracking(self, cell: int) -> bool:
        """そこへ入れた所有権が、この関数の外へ出ていくか。

        構造体のメンバとグローバル変数がこれにあたる。局所変数に入れるだけなら
        関数の中で追える。
        """
        if cell in self.global_cells.values():
            return True
        return cell in self.member_cells.values()

    def cell_of(self, place: Place) -> Cell | None:
        """場所が指している記憶域。null や未知の場所なら None。

        `Place` を受け取ったら必ずこれを通す。null のパスでは `cell` が
        `NULL_CELL` になるので、辞書を直に引くと落ちる。
        """
        if place.is_null:
            return None
        return self.cells.get(place.cell)

    # -- 資源の呼び名 ------------------------------------------------------
    #
    # ロックには2通りの呼び名が要る。関数の中で「どのオブジェクトのロックか」を
    # 区別するインスタンスの呼び名（`q.left`、`this.left`）と、関数をまたいで
    # 「どの宣言のロックか」を同定する宣言の呼び名（`Pair::left`）である。
    #
    # 手放し忘れや二重取得はインスタンスで見る。`a.m` と `b.m` を順に取るのは
    # 二重取得ではないからである。取得順序は宣言で見る。別々のスレッドが別々の
    # オブジェクトに対して同じ関数を呼ぶ場合を捉えたいので、`Pair::left` →
    # `Pair::left` のような自己ループこそが見たい形になる。

    @staticmethod
    def _record_name(text: str) -> str | None:
        """型表記からクラスの名前を取り出す。"""
        m = re.search(r'(?:struct|record)<(?:class|struct|union)?\s*"([^"]+)"', text)
        return m.group(1) if m is not None else None

    def ghost_decl(self, name: str) -> z3.FuncDeclRef:
        """仕様のなかだけで使う関数の、z3 での宣言。

        数学の整数の上の関数として宣言する。機械の語ではなく数を表すものなので、
        幅も折り返しもない。
        """
        spec = self.ghosts[name]
        sort = z3.IntSort()
        return z3.Function(f"ghost.{name}", *([sort] * len(spec.params)), sort)

    def ghost_axioms(self) -> list[tuple[str, object]]:
        """公理を z3 の式にして返す。前提であって、証明の対象ではない。"""
        out: list[tuple[str, object]] = []
        state = State()
        self._int_mode = True
        try:
            for name, spec in self.ghosts.items():
                for clause in spec.axioms:
                    out.append(
                        (
                            f"{name}: {clause.source}",
                            self._to_bool(
                                self.eval_spec(clause.expr, state, None, local_scope=False)
                            ),
                        )
                    )
        finally:
            self._int_mode = False
        return out

    def _as_int(self, expr):
        """ビットベクタを数学の整数として読む。符号付きとして変換する。"""
        if z3.is_int(expr):
            return expr
        return z3.BV2Int(expr, is_signed=True)

    def _align(self, left, right):
        """片方が数学の整数なら、もう片方も数へ揃える。"""
        if z3.is_int(left) == z3.is_int(right):
            return left, right
        return self._as_int(left), self._as_int(right)

    def _collect_vtables(self) -> dict[str, list[str]]:
        """仮想関数表を、クラスごとの行き先の並びとして集める。

        Itanium ABI では、表の先頭に「上端までの差」と型情報が入り、そのあとに
        仮想関数が宣言順に並ぶ。`get_virtual_fn_addr [n]` の n は、その並びの
        n 番目を指す。型情報の入り口は関数ではないので、ここで落とす。

        多重継承では 1 つのクラスに表が複数できる。その見分けはここでは付けない
        ので、関数の入り口が並ぶ最初の表だけを使う。行き先が決まらなければ、
        契約の無い呼び出しとして扱われる（安全側）。
        """
        out: dict[str, list[str]] = {}
        for name, info in self.module.globals.items():
            special = special_name(name)
            if special is None or special[0] != "vtable for":
                continue
            entries = [
                symbol
                for symbol in re.findall(r"global_view<@([\w.$]+)>", info.init_text)
                if special_name(symbol) is None
            ]
            if entries:
                out.setdefault(special[1], entries)
        return out

    def type_spec_for(self, record: str | None) -> spec_mod.TypeSpec | None:
        """クラスの名前から、契約に書いた型の節を引く。

        クラステンプレートは `Box<int>` のように実体化した綴りで現れる。契約に
        実引数まで書けばその実体だけに、書かなければ（`type Box`）実体化した
        ものすべてに当たる。名前空間の修飾も、付けずに書けるようにしておく。
        """
        if not record:
            return None
        for name in self._record_keys(record):
            spec = self.type_specs.get(name)
            if spec is not None:
                return spec
        return None

    @staticmethod
    def _record_keys(record: str) -> list[str]:
        """クラスの名前を、契約での書き方の候補に展開する。

        テンプレート実引数の空白は無視する（`Box<int>` と `Box< int >`）。
        """
        record = canonical_name(record)
        bare = strip_template_args(record)
        keys = [record, record.rsplit("::", 1)[-1], bare, bare.rsplit("::", 1)[-1]]
        out: list[str] = []
        for key in keys:
            if key and key not in out:
                out.append(key)
        return out

    def _member_at(
        self, place: Place, viewed: Type | None = None
    ) -> tuple[str | None, str | None, int | None]:
        """場所が指しているメンバを (クラス名, メンバ名, オフセット) で返す。

        メンバでなければ (None, None, オフセット)。先頭のメンバはオフセットの
        計算が出ないので、そこを指していることは「見えている型が記憶域の型と
        違う」ことから分かる。`m.lock()` の実引数は `!cir.ptr<!rec_Mutex>` だが、
        記憶域は `!rec_Queue` のまま、という食い違いになる。
        """
        cell = self.cell_of(place)
        if cell is None:
            return None, None, None
        offset = self._offset_key(place.offset)
        if offset is None:
            return None, None, None
        record = self._record_name(cell.declared_ty)
        if record is None:
            return None, None, offset
        if offset == 0 and (viewed is None or str(viewed) == cell.declared_ty):
            # オブジェクトそのものを指している。
            return None, None, offset
        return record, self.member_names.get((cell.declared_ty, offset)), offset

    def resource_label(self, place: Place, viewed: Type | None = None) -> str:
        """インスタンスとしての呼び名。同じ関数の中で区別が付く綴り。"""
        cell = self.cell_of(place)
        if cell is None:
            return "（不明な記憶域）"
        record, member, offset = self._member_at(place, viewed)
        if member is not None:
            return f"{cell.name}.{member}"
        if record is not None:
            # クラス型のメンバだが名前が読めなかった。オフセットで指す。
            return f"{cell.name}+{offset}"
        return cell.name

    def lock_declaration(self, place: Place, viewed: Type | None = None) -> str | None:
        """宣言としての呼び名。関数をまたいで同じロックを指す綴り。

        静的に同定できないものは None。呼び出し側で実引数に置き換わるまで、
        どの宣言のロックかは決まらない。
        """
        cell = self.cell_of(place)
        if cell is None:
            return None
        if place.cell in self.global_cells.values():
            return cell.name
        record, member, offset = self._member_at(place, viewed)
        if record is not None:
            # 名前が読めなければオフセットで指す。先頭のメンバがこれにあたる。
            return f"{record}::{member}" if member is not None else f"{record}::@{offset}"
        if cell.param_index is not None and not offset:
            # 引数として渡されたロック。どの宣言のものかは呼び出し側で決まる。
            return f"@arg{cell.param_index}"
        return None

    def forget_reachable(
        self, state: State, args: list[Value], *, invalidate: bool = True
    ) -> None:
        """外から触れる記憶域について、知っていることを捨てる。

        契約の無い関数を呼んだあとに使う。呼び出し先はグローバル変数を書き換えて
        いるかもしれないし、渡したポインタの指す先も書き換えているかもしれない。
        要素数や状態（`std::optional` が値を持つか、など）も当てにできなくなる。
        """
        touched = set(self.global_cells.values())
        for arg in args:
            if isinstance(arg.expr, Place) and not arg.expr.is_null:
                touched.add(arg.expr.cell)

        # 外から渡された記憶域は、呼び出し先からも届きうる。
        touched |= {ident for ident, cell in self.cells.items() if cell.external}

        # ポインタを辿った先も同じく届きうるので、変化が無くなるまで広げる。
        changed = True
        while changed:
            changed = False
            for cell in list(touched):
                for place in state.ptr_data.get(cell, {}).values():
                    if not place.is_null and place.cell not in touched:
                        touched.add(place.cell)
                        changed = True

        for cell in self.with_members(touched):
            self.forget_cell(state, cell, invalidate=invalidate)
        if invalidate:
            # 何をするか分からない関数を通ったので、ここから取り出した
            # イテレータの由来も当てにできない。
            for cell in self.with_members(touched):
                state.derived.pop(cell, None)

    def check_access(
        self, state: State, place: Place, op: Op, what: str, *, writing: bool = False
    ) -> bool:
        """参照外しできる場所かを検査する。続行してよければ True。"""
        if place.origin is not None and place.version is not None:
            # 取り出したあとに元が変更されていないか。
            current = self.object_counter(state, place.origin, "version")
            origin_name = (
                self.cells[place.origin].name if place.origin in self.cells else "元の列"
            )
            self.require(
                state,
                current == place.version,
                "invalidated",
                f"`{origin_name}` から取り出した参照だが、そのあと `{origin_name}` が"
                f"変更されているため、この{what}は無効になっている",
                op.header.strip(),
            )
        if not place.is_null and place.cell in self.cells:
            cell = self.cells[place.cell]
            if writing and cell.const_local:
                # 宣言の直後の 1 回は初期化なので通す。CIR では alloca の
                # すぐ後ろに初期化の store が来るので、この数え方で足りる。
                if place.cell not in self._const_initialised:
                    self._const_initialised.add(place.cell)
                else:
                    self.require(
                        state,
                        z3.BoolVal(False),
                        "const-write",
                        f"`{cell.name}` は const として宣言された局所オブジェクト"
                        "である（const_cast で修飾を外しても、書き込めば未定義動作）",
                        op.header.strip(),
                    )
                    return False
            if writing and cell.read_only:
                self.require(
                    state,
                    z3.BoolVal(False),
                    "const-write",
                    f"`{cell.name}` は書き換えてはいけない記憶域である"
                    "（const_cast で修飾を外しても、書き込めば未定義動作）",
                    op.header.strip(),
                )
                return False
            if cell.guarded_by is not None:
                holding = state.held.get(cell.guarded_by, "")
                if not holding.startswith("lock") and cell.guarded_alt:
                    holding = state.held.get(cell.guarded_alt, "")
                lock_name = cell.guarded_name or cell.guarded_by
                if not holding.startswith("lock"):
                    self.require(
                        state,
                        z3.BoolVal(False),
                        "unguarded-access",
                        f"`{cell.name}` は `{lock_name}` が"
                        f"守っているが、ロックを保持しないまま{what}している",
                        op.header.strip(),
                    )
                elif writing and holding == "lock[共有]":
                    # 読み取りロックでは書き込みを守れない。ほかのスレッドも
                    # 同時に読み取りロックを取れるので、読み手と競合する
                    # （[thread.sharedmutex.requirements]/3）。
                    self.require(
                        state,
                        z3.BoolVal(False),
                        "unguarded-access",
                        f"`{cell.name}` へ書き込んでいるが、`{lock_name}` を"
                        "読み取りロックでしか保持していない。書き込みには"
                        "排他ロックが要る",
                        op.header.strip(),
                    )
        if place.is_null:
            self.require(
                state,
                z3.BoolVal(False),
                "null-dereference",
                f"null ポインタの{what}",
                op.header.strip(),
            )
            return False
        if place.cell in state.dead:
            cell = self.cells[place.cell]
            if cell.heap:
                self.require(
                    state,
                    z3.BoolVal(False),
                    "use-after-free",
                    f"解放済みの `{cell.name}` への{what}",
                    op.header.strip(),
                )
            else:
                self.require(
                    state,
                    z3.BoolVal(False),
                    "dangling",
                    f"寿命が尽きた `{cell.name}` への{what}",
                    op.header.strip(),
                )
            return False
        return True

    def element_count(self, state: State, cell: int):
        """その記憶域の要素数。分からなければ None。

        ローカル配列のように静的に分かるものと、契約に `size p` と書いて宣言した
        ものの両方を見る。ポインタで渡された領域は後者でしか分からない。
        """
        info = self.cells.get(cell)
        if info is not None and info.count is not None:
            return z3.BitVecVal(info.count, 64), str(info.count)
        key = (cell, "size")
        if key in state.counters:
            return self._offset_of(state.counters[key]), "契約の `size`"
        return None

    # `!cir.struct<"S" {data !s32i, data !s8i}>` の本体。
    _RECORD_HEAD_RE = re.compile(
        r'^!cir\.(struct|union)<(?:"(?:[^"]*)"\s*)?(packed\s*)?(\{.*)>$'
    )

    def _record_parts(
        self, text: str
    ) -> tuple[bool, bool, list[str], list[str]] | None:
        """記録型の綴りを (共用体か, packed か, 要素, 詰め物) に分ける。

        `!cir.union<"X" {}, padding = {!u8i}>` のように、本体のあとに詰め物が
        続く綴りがある。釣り合った括弧で切らないと本体に `}` が紛れ込む。
        """
        m = self._RECORD_HEAD_RE.match(text)
        if m is None:
            return None
        rest = m.group(3)
        depth = 0
        end = -1
        for index, ch in enumerate(rest):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = index
                    break
        if end < 0:
            return None
        members = _split_record_members(rest[1:end])
        tail = rest[end + 1 :]
        padding: list[str] = []
        pad = re.search(r"padding\s*=\s*\{(.*)\}\s*$", tail)
        if pad is not None:
            padding = _split_record_members(pad.group(1))
        return m.group(1) == "union", bool(m.group(2)), members, padding

    def _record_bytes(self, ty) -> int | None:
        """クラス・構造体のバイト数。分からなければ None。

        CIR の構造体の本体は詰め物を省いているので、整列の規則で復元する。
        `packed` と印が付いているものは詰め物が明示されているので、そのまま
        足す。ビットフィールドは置き場所の型の大きさで数える。
        数えられない要素が1つでもあれば None を返す。知らない大きさを小さめに
        見積もると、収まっているものが「範囲外」と報告される。
        The body of a CIR struct omits padding, which is recovered with the
        alignment rules; a body marked `packed` has its padding spelled out and
        is summed as is. None is returned if any member cannot be sized: an
        under-estimate reports what fits as out of bounds.
        """
        text = str(ty)
        if text.startswith("!rec_") or not text.startswith("!cir.struct<"):
            text = self.module.aliases.get(text, text)
        parts = self._record_parts(text.strip())
        if parts is None:
            return None
        is_union, packed, members, padding = parts
        offset = 0
        max_align = 1
        for member in members:
            size, align = self._member_bytes(member)
            if size is None:
                return None
            if not packed:
                max_align = max(max_align, align)
            if is_union:
                offset = max(offset, size)
                continue
            if not packed:
                offset = -(-offset // align) * align
            offset += size
        for member in padding:
            size, _ = self._member_bytes(member)
            if size is None:
                return None
            offset += size
        if not packed:
            offset = -(-offset // max_align) * max_align
        return offset

    def _member_bytes(self, member: str) -> tuple[int | None, int]:
        """構造体の要素1つの (大きさ, 整列). 分からなければ (None, 1)。"""
        member = member.strip()
        for prefix in ("data ", "pad ", "bitfield "):
            if member.startswith(prefix):
                member = member[len(prefix) :].strip()
                break
        if member.startswith("!cir.bitfield<"):
            inner = member[len("!cir.bitfield<") :].split(",", 1)[0].strip()
            size = self._element_bytes(self.ty(inner))
            return size, size
        if member == "!cir.vptr":
            return 8, 8
        if (
            member.startswith("!cir.struct<")
            or member.startswith("!cir.union<")
            or member.startswith("!rec_")
        ):
            size = self._record_bytes(member)
            if size is None:
                return None, 1
            return size, self._record_align(member)
        try:
            ty = self.ty(member)
        except ValueError:
            # 読めない綴り。大きさは分からないとして返す（落とさない）。
            return None, 1
        if isinstance(ty, ArrayType):
            inner, align = self._member_bytes(str(ty.element))
            if inner is None:
                return None, 1
            return inner * ty.count, align
        if isinstance(ty, OpaqueType):
            return None, 1
        size = self._element_bytes(ty)
        return size, size

    def _record_align(self, ty) -> int:
        """クラス・構造体の整列。要素の整列のうち最大のもの。"""
        text = str(ty)
        if text.startswith("!rec_") or not text.startswith("!cir.struct<"):
            text = self.module.aliases.get(text, text)
        parts = self._record_parts(text.strip())
        if parts is None:
            return 1
        align = 1
        for member in parts[2]:
            _, member_align = self._member_bytes(member)
            align = max(align, member_align)
        return align

    def _region_bytes(self, state: State, place: Place):
        """その記憶域が何バイトあるか。分からなければ上限なしとして大きな値。

        `memcpy` の長さはバイトで数えるので、要素数（`size`）のままでは収まるか
        どうかを言えない。要素の幅を掛けて揃える。
        """
        if place.is_null or place.cell not in self.cells:
            return z3.BitVecVal(0, self.spec_width)
        stated = self._cell_bytes.get(place.cell)
        if stated is not None:
            return z3.BitVecVal(stated, self.spec_width)
        info = self.cells[place.cell]
        width = self._region_element_bytes(info.elem_ty)
        if width is None:
            return None
        count = self.element_count(state, place.cell)
        if count is None:
            # 大きさが分からない。収まることを示せないよう、0 として扱う
            # （契約に `size p` を書けば数えられる）。
            return z3.BitVecVal(0, self.spec_width)
        bv = count[0]
        if bv.size() < self.spec_width:
            bv = z3.ZeroExt(self.spec_width - bv.size(), bv)
        elif bv.size() > self.spec_width:
            bv = z3.Extract(self.spec_width - 1, 0, bv)
        return bv * z3.BitVecVal(width, self.spec_width)

    def _region_element_bytes(self, ty) -> int | None:
        """領域の大きさを数えるための要素1つの大きさ。

        クラス・構造体は `_element_bytes` が 1 と数えてしまうので、ここでは
        実寸を計算する。計算できないときは None を返し、呼び出し側が
        「大きさが分からない」として報告する。
        """
        if isinstance(ty, OpaqueType):
            return self._record_bytes(ty)
        if isinstance(ty, ArrayType) and isinstance(ty.element, OpaqueType):
            inner = self._record_bytes(ty.element)
            return None if inner is None else inner * ty.count
        return self._element_bytes(ty)

    def _offset_is_zero(self, state: State, place: Place) -> bool:
        """その場所が記憶域の先頭だと決まっているか。

        先頭だけなら、指す先が有効であることは呼び出し側の義務で足りる。
        0 でないかもしれないときは、大きさを知らないと収まるかを言えない。
        """
        off = place.offset
        if z3.is_bv_value(off):
            return off.as_long() == 0
        solver = z3.Solver()
        solver.set("timeout", 2000)
        solver.add(state.pc)
        solver.add(off != z3.BitVecVal(0, off.size()))
        return solver.check() == z3.unsat

    def check_bounds(
        self, state: State, place: Place, op: Op, access: Type | None = None
    ) -> None:
        cell = self.cells[place.cell]
        # 内側の配列の大きさは型に書いてある。記憶域ぜんたいの大きさが分から
        # なくても、その行に収まっているかどうかは言える。大きさ不明として
        # 先に返してしまうと、ここが検査できなくなる。
        if place.extent is not None:
            # 多次元配列の中にいる。平らにした記憶域の端ではなく、いまいる行の
            # 外へ出た時点で未定義動作になる（[expr.add]/4）。
            start, count = place.extent
            inside = z3.And(
                z3.UGE(place.offset, z3.BitVecVal(start, 64)),
                z3.ULT(place.offset, z3.BitVecVal(start + count, 64)),
            )
            self.require(
                state,
                inside,
                "out-of-bounds",
                f"`{cell.name}` の内側の配列（要素数 {count}）の外を読み書きして"
                "いる（平らに見れば記憶域の中でも、その配列の外である）",
                op.header.strip(),
            )
            return
        limit = self.element_count(state, place.cell)
        if limit is None:
            # 大きさが分からない。契約に `size p` を書けば検査できる。
            #
            # 先頭を読むだけなら、指す先が有効であることは呼び出し側の義務
            # （参照や `p ≢ nullptr`）で足りる。添字が 0 でないかもしれない
            # ときは、収まっているかを確かめていないので、そう言う。黙って
            # 通すと「未定義動作が起きず」と報告してしまう。
            if not self._offset_is_zero(state, place):
                note = (
                    f"`{cell.name}` は大きさが分からないので、添字が収まって"
                    "いるかどうかを確かめていない"
                    "（契約に `size p` を書くと確かめられる。`bytes_of p` は大きさを"
                "読むだけで、決めない）"
                )
                if note not in self.gaps:
                    self.gaps.append(note)
            return
        bound, described = limit
        # バイト列として覗いているなら、添字はバイトを数えている。オブジェクトは
        # その大きさだけのバイトの並びとして触れてよいので（[basic.types]/4）、
        # 要素数で区切ると正しいコードを咎めることになる。
        #
        # 刻み（`place.unit`）が要素の大きさと違うときも同じである。`char*` に
        # 読み替えてから進めると添字はバイトで数えるので、要素数のままの上限と
        # 比べると、正しいコードに「範囲外」と出る。`int a[2]` の 4 バイト先
        # （2 つめの要素）がそれで咎められていた。
        elem_bytes = self._element_bytes(cell.elem_ty)
        scaled = False
        if isinstance(access, IntType) and access.width == 8:
            if elem_bytes > 1:
                bound = bound * z3.BitVecVal(elem_bytes, 64)
                described = f"{described} × {elem_bytes} バイト"
                scaled = True
        if not scaled and place.unit is not None and place.unit != elem_bytes:
            if elem_bytes > 0:
                bound = bound * z3.BitVecVal(elem_bytes // max(place.unit, 1), 64)
                described = f"{described} × {elem_bytes // max(place.unit, 1)}"
        off = place.offset
        in_range = z3.And(z3.UGE(off, z3.BitVecVal(0, 64)), z3.ULT(off, bound))
        self.require(
            state,
            in_range,
            "out-of-bounds",
            f"`{cell.name}` の範囲外アクセス（要素数 {described}）",
            op.header.strip(),
        )

    # -- 式の評価（CIR の値） ----------------------------------------------

    def value_of(self, state: State, name: str) -> Value:
        if name not in state.vals:
            raise UnsupportedConstruct(f"未定義の SSA 値 {name}")
        return state.vals[name]

    def as_bool(self, value: Value):
        if isinstance(value.ty, BoolType):
            return value.expr
        if isinstance(value.ty, IntType):
            return value.expr != 0
        raise UnsupportedConstruct(f"真偽値にできない型: {value.ty}")

    # -- 関数の検証 --------------------------------------------------------

    def run_function(self, func: Func, fspec: spec_mod.FunctionSpec | None) -> FunctionResult:
        self.obligations = []
        self.warnings = []
        self.hints = []
        self.assumed_calls = []
        self.unchecked_calls = []
        self._concept_fns = {}
        self.concept_axioms = []
        self._concept_facts = []
        self.virtual_calls = []
        self._vptr_static = {}
        self._virtual_targets = set()
        self.stdlib_used = []
        self.loop_count = 0
        self.loops_with_measure = 0
        self.gaps = []
        self._sat_cache = {}
        self._scalar_refs = self._scalar_reference_params(fspec)
        self.current_symbol = func.symbol
        self.entry_measures = []
        self.recursive_calls = 0
        # この関数が「例外を投げない」と宣言しているか。
        self.no_throw = bool(
            fspec
            and any(
                isinstance(c.expr, spec_mod.Ref) and c.expr.name == "false"
                for c in fspec.of_kind("throws")
            )
        )
        self.cells = {}
        self.global_cells = {}
        self.untracked_resources = set()
        self._assumed_resources = set()
        self.thread_args = {}
        self.member_cells = {}
        self.member_layout = dict(self._module_member_layout)
        self.lock_edges = set()
        self.lock_decls = {}
        self.lock_summary = set()
        self.call_sites = []
        self._counter = 0
        self._loop_counter = 0
        self.scope_depth = 0
        self._result_names = {"result"}

        state = State()
        # 証明の済んだ補題を仮定として置く。
        for _, formula in self.axioms:
            state.pc.append(formula)
        # 仕様で使う引数名から、その SSA 値への対応。値はパスごとに変わりうる
        # （ポインタ引数は null の場合と有効な場合に分かれる）ので、名前だけを持つ。
        self.entry_ssa: dict[str, str] = {}

        # 引数を記号値として用意する。仕様ファイルに引数名が無い場合は、CIR の
        # alloca 名（ソースの変数名が残っている）から引数名を復元する。
        param_names = [n for n in (fspec.param_names if fspec else []) if n]
        inferred = self._infer_param_names(func)
        pointer_params: list[tuple[str, PtrType, str]] = []
        param_order: dict[str, int] = {}
        for index, (ssa, tytext) in enumerate(func.params):
            ty = self.ty(tytext)
            if index < len(param_names):
                pname = param_names[index]
            else:
                pname = inferred.get(ssa) or f"arg{index}"
            self.entry_ssa[pname] = ssa
            # `argN` という綴りも常に通す。ヘッダの宣言に書いた契約は、本体の
            # ある翻訳単位でしか仮引数名を復元できない。呼び出し側は `argN` で
            # 読むので、両側で同じ綴りが使えないとヘッダに契約を書けない。
            self.entry_ssa.setdefault(f"arg{index}", ssa)
            if isinstance(ty, IntType):
                state.vals[ssa] = Value(ty, z3.BitVec(f"{pname}", ty.width))
                if not ty.signed:
                    self.unsigned_symbols.add(pname)
            elif isinstance(ty, FloatType):
                state.vals[ssa] = Value(ty, z3.FP(f"{pname}", self.fp_sort(ty)))
            elif isinstance(ty, BoolType):
                state.vals[ssa] = Value(ty, z3.Bool(f"{pname}"))
            elif isinstance(ty, PtrType):
                pointer_params.append((ssa, ty, pname))
                param_order[ssa] = index
            elif isinstance(ty, (OpaqueType, ArrayType)):
                # クラスや構造体。中身は追わず、場所としてだけ扱う。
                state.vals[ssa] = Value(ty, Opaque())
                if self._record_name(str(ty)) is not None:
                    # 値渡しのクラス。本体の入口で局所変数へ写されるので、その
                    # 写した先に型の不変条件を課す（`_assume_param_invariant`）。
                    self._record_params[ssa] = str(ty)
            else:
                raise UnsupportedConstruct(f"引数の型 {ty} には対応していない")

        self.fspec = fspec

        # 本体で使われるグローバル変数の記憶域を用意する。
        for gname, gtype in self._collect_globals(func.body):
            ptr_ty = self.ty(gtype)
            pointee = ptr_ty.pointee if isinstance(ptr_ty, PtrType) else ptr_ty
            if isinstance(pointee, ArrayType):
                element, count = self._flatten_array(pointee)
                cell = self.new_cell(gname, element, count, external=True, is_array=True)
            else:
                cell = self.new_cell(gname, pointee, 1, external=True)
            declared = self.module.globals.get(gname)
            if declared is not None and declared.constant:
                self.cells[cell].read_only = True
            self.global_cells[gname] = cell
            self.alloc_state_cell(state, cell, initialized=True)
            # 定数の初期値が読めるなら、中身をそのまま入れておく。文字列リテラル
            # が代表で、中身が分からないままだと `s[0]` が何かも、NUL 終端が
            # どこかも言えない。
            if declared is not None and declared.constant:
                self._fill_constant_cell(state, cell, declared.init_text)

            # 変数に付けた `guarded_by` の注釈を読む。
            info = self.module.globals.get(gname)
            if info is not None:
                for annotation in info.annotations:
                    head, _, rest = annotation.partition(":")
                    if head.strip() == "guarded_by":
                        self.cells[cell].guarded_by = rest.strip()

        # ポインタ引数が指す記憶域は、関数ごとに1つだけ作る。別名のパスを作る
        # ときに、2つの引数で同じ記憶域を共有させるためである。
        param_cells: dict[str, int] = {}
        for ssa, ty, pname in pointer_params:
            param_cells[ssa] = self.new_cell(pname, ty.pointee, None, external=True)
            self.cells[param_cells[ssa]].param_index = param_order[ssa]

        # ポインタ引数は、呼び出し元が null を渡しうる。有効な記憶域を指す場合と
        # null の場合に分けて、どちらでも問題が起きないことを確かめる。
        # 事前条件に `p != nullptr` と書けば、null のパスはそこで落ちる。
        # 参照からできた引数には llvm.nonnull が付くので、その場合は分けない。
        used_pointers = self._used_pointer_params(func)
        states = [state]
        for ssa, ty, pname in pointer_params:
            branched: list[State] = []
            for st in states:
                valid = st.fork()
                self.alloc_state_cell(valid, param_cells[ssa], initialized=True)
                valid.vals[ssa] = Value(ty, Place(param_cells[ssa], _zero_offset()))
                branched.append(valid)

                if ssa in func.nonnull_params or ssa not in used_pointers:
                    # 参照もされない引数で場合分けしても、得られるものがない。
                    continue

                as_null = st.fork()
                as_null.vals[ssa] = Value(ty, null_place())
                # どの引数が null のパスなのかを反例に出すための印。
                as_null.pc.append(z3.Bool(f"null.{pname}"))
                branched.append(as_null)
            states = branched

        # 同じ型を指すポインタ引数には、呼び出し元が同じオブジェクトを渡せる。
        # 別名のパスを作らないと、`p == q` が起こらない前提で証明してしまう。
        same_type: dict[str, list[tuple[str, Type, str]]] = {}
        for ssa, ty, pname in pointer_params:
            same_type.setdefault(str(ty.pointee), []).append((ssa, ty, pname))

        for group in same_type.values():
            if len(group) < 2:
                continue
            if len(group) > self.alias_limit:
                self.gaps.append(
                    f"同じ型を指すポインタ引数が {len(group)} 個あり、別名の"
                    f"組み合わせを調べきれていない（いまの上限は {self.alias_limit} 個。"
                    "`--alias-limit` で増やせるが、分け方の数は急に増える）"
                )
                continue
            # どの引数どうしが同じオブジェクトを指しうるか。分け方（集合の分割）
            # をすべて並べる。2 つなら「別々」と「同じ」の 2 通り、3 つなら
            # 5 通りになる。
            extra: list[State] = []
            for partition in _partitions(list(range(len(group))))[1:]:
                for st in states:
                    aliased = self._alias_state(st, group, partition)
                    if aliased is not None:
                        extra.append(aliased)
            states.extend(extra)

        # 手放すと宣言したものは、入口で持っているものとして仮定する。
        # `frees` や `releases` を宣言するのは「呼び出し側が持っていること」を
        # 求めることであり、その義務は呼び出し側で確かめる。これがないと、
        # 引数を解放するだけの関数が単体では必ず二重解放に見えてしまう。
        if fspec:
            for st in states:
                self._assume_entry_resources(st, func, fspec)

        # 型の不変条件を入口で仮定する。private メンバは外から壊せないので、
        # 公開メンバ関数を一通り検証すれば保たれる、という論証の前半にあたる。
        # メンバを守るロックは、`this` だけでなく引数で渡されたオブジェクトにも
        # 効く。`transfer(Account& to)` が `to.balance` を触るなら、`to.guard` を
        # 保持しているかが問われる。
        for st in states:
            self._apply_param_guards(st)
        for st in states:
            for place, tspec, record_text in self._invariant_targets(st, func):
                binds = self._type_invariant_bindings(st, place, record_text)
                for clause in tspec.of_kind("invariant"):
                    try:
                        cond = self.eval_spec(
                            clause.expr, st, None, bindings=binds, local_scope=False
                        )
                    except UnsupportedConstruct as exc:
                        # 仮定として置けなかった不変条件。置かないほうが安全側
                        # だが、書いた本人には効いているように見える。
                        self._note_ignored_clause(clause, tspec.name, str(exc))
                        continue
                    st.pc.append(self._to_bool(cond))

        # 値渡しの構造体は、本体の先頭で局所変数へ写される。写す前に事前条件を
        # 評価すると、写し先がまだ無いので `q.a` と書けない。前置き（alloca と
        # 引数の格納だけ）をここで流してから事前条件を仮定する。前置きには
        # 証明義務が無いので、仮定を置く位置を後ろへずらしても穴は開かない。
        prologue = self._prologue_length(func)
        if prologue:
            states = self.exec_body(func.body[:prologue], states)

        # 事前条件を仮定する。
        if fspec:
            kept: list[State] = []
            for st in states:
                # 前の節で矛盾したパスでは、後続の節を評価しない。`p != nullptr`
                # を書いておけば、そのあとの `*p` は有効なパスでだけ評価される。
                for clause in fspec.of_kind("requires") + fspec.of_kind("assume"):
                    if not self._satisfiable(st.pc):
                        break
                    st.pc.append(self.eval_spec(clause.expr, st, None))
                if self._satisfiable(st.pc):
                    kept.append(st)
            if not kept:
                self.gaps.append(
                    "事前条件を同時に満たす入力が無い（契約が矛盾しているため、"
                    "この関数については何も確かめられていない）。"
                    "`requires` を 1 つずつ外して、どれが矛盾しているかを見ること"
                )
            states = kept

        # `modifies` を確かめるために、外から見える記憶域の入口での中身を控える。
        for st in states:
            st.entry_data = {
                cell: st.data[cell]
                for cell in st.data
                if self._externally_visible(cell)
            }
            st.entry_ptr_data = {k: dict(v) for k, v in st.ptr_data.items()}
            st.entry_counters = dict(st.counters)

        # 再帰の停止性のために、入口での測度を控えておく。ループ本体の変数を
        # 参照している測度は入口では評価できないので、ループ用とみなして飛ばす。
        if fspec and states:
            for clause in fspec.of_kind("decreases"):
                if clause.label is not None:
                    continue
                try:
                    value = self.eval_spec(clause.expr, states[0], None)
                except UnsupportedConstruct:
                    continue
                self.entry_measures.append((clause, value))

        for st in states:
            st.entry_pc = list(st.pc)
        finals = self.exec_body(func.body[prologue:], states)

        # `modifies` に挙げていない記憶域が変わっていないかを確かめる。契約を
        # 持つ関数の本体は、宣言した範囲の外を書き換えてはならない。
        #
        # 本体から読み取っただけの契約には、この検査をかけない。書き換える先を
        # 推論しているわけではないので、「宣言していないから変わらない」とは
        # 言えない。宣言は人が書いたものだけが宣言である。
        if fspec and any(c.origin != "inferred" for c in fspec.clauses):
            allowed = self._declared_modifies(fspec, states)
            for st in finals:
                for cell, before in st.entry_data.items():
                    if cell in allowed or cell not in st.data:
                        continue
                    info = self.cells.get(cell)
                    if info is not None and info.read_only:
                        # 書き換えてはいけない記憶域（文字列リテラルなど）は、
                        # 何をしても変わらない。契約の無い関数へ渡したあとに
                        # 知識を捨てた分まで「変わった」と言わない。
                        continue
                    name = info.name if info is not None else str(cell)
                    self.obligations.append(
                        Obligation(
                            kind="frame",
                            message=f"`{name}` は `modifies` に挙がっていないので、"
                            "この関数では変わらない",
                            condition=st.data[cell] == before,
                            path=st.path,
                        )
                    )

        # 関数を抜けるときにロックが残っていないかを調べる。自分で `acquires` を
        # 宣言している関数は、その分を持ったまま返ってよい。
        declared: set[str] = set()
        if fspec:
            # 引数の並びと名前を渡す。渡さないと `acquires { m }` も
            # `acquires { arg0 }` も解決できず、黙って落ちていた。宣言したのに
            # 「手放していない」と報告されるので、グローバルにしか書けない節に
            # なっていた。
            spec_args, spec_bindings = self._own_arguments(fspec, states)
            for kind in ("acquires", "allocates"):
                for clause in fspec.of_kind(kind):
                    if isinstance(clause.expr, spec_mod.Ref) and clause.expr.name == "result":
                        # 戻り値として渡すものは、返したかどうかで判断する。
                        continue
                    try:
                        declared.add(
                            self._resource_target(clause, spec_args, spec_bindings)
                        )
                    except UnsupportedConstruct as exc:
                        if clause.origin != "inferred":
                            self._note_ignored_clause(clause, fspec.name, str(exc))
        for st in finals:
            # 戻り値として持ち出した記憶域は、呼び出し元の持ち物になる。
            returned = set()
            if st.retval is not None and isinstance(st.retval.expr, Place):
                if not st.retval.expr.is_null:
                    returned.add(self.cells[st.retval.expr.cell].name)
                    self._note_returned(st, st.retval.expr)

            # 残っている資源を、呼び名ごとにまとめて報告する。
            leftover: dict[tuple[str, str], list[str]] = {}
            for name, kind in st.held.items():
                if name in declared:
                    continue
                family = "lock" if kind.startswith("lock") else "memory"
                if family == "memory" and name in returned:
                    continue
                label = kind[len(family) :]
                leftover.setdefault((family, label), []).append(name)

            for (family, label), names in sorted(leftover.items()):
                what = RESOURCE_LABELS.get(
                    label, label.strip("[]") if label else ""
                ) or ("ロック" if family == "lock" else "記憶域")
                if family == "lock":
                    message = f"関数を抜けるときに{what}を手放していない: " + "、".join(sorted(names))
                    kind_name = "lock-leak"
                else:
                    message = f"確保した{what}を解放しないまま関数を抜けている: " + "、".join(
                        sorted(names)
                    )
                    kind_name = "memory-leak"
                self.require(
                    st, z3.BoolVal(False), kind_name, message, "", loc=st.exit_loc
                )

        # 型の不変条件を出口で確かめる。private メンバは外から壊せないので、
        # 公開メンバ関数を一通りこれで検証すれば、その型を使う側は不変条件を
        # 仮定できる。Rust の `unsafe` が担う「安全な抽象」の論証と同じ構造。
        for st in finals:
            for place, tspec, record_text in self._invariant_targets(st, func):
                binds = self._type_invariant_bindings(st, place, record_text)
                for clause in tspec.of_kind("invariant"):
                    try:
                        cond = self.eval_spec(
                            clause.expr, st, None, bindings=binds, local_scope=False
                        )
                    except UnsupportedConstruct as exc:
                        self.gaps.append(
                            f"型 `{tspec.name}` の不変条件 `{clause.source}` を"
                            f"出口で確かめられなかった: {exc}"
                        )
                        continue
                    self.obligations.append(
                        Obligation(
                            kind="type-invariant",
                            message=f"型 `{tspec.name}` の不変条件 `{clause.source}`"
                            "が関数を抜けるときにも成り立つ",
                            condition=self._to_bool(cond),
                            path=st.path,
                        )
                    )

        # 事後条件を各パスで確かめる。`throw` で抜けた経路には課さない。戻り値が
        # 無いので `result` を評価できず、そもそも事後条件は正常に戻ったときの
        # 約束である（投げうることは `throws` の条件のほうで言う）。
        if fspec:
            for st in finals:
                if st.threw:
                    continue
                for clause in fspec.of_kind("ensures"):
                    self._result_names = {"result"}
                    if clause.result_name:
                        self._result_names.add(clause.result_name)
                    self._old_allowed = True
                    try:
                        cond = self.eval_spec(clause.expr, st, st.retval)
                    finally:
                        self._old_allowed = False
                    self.obligations.append(
                        Obligation(
                            kind="ensures",
                            message=f"事後条件 `{clause.source}`",
                            condition=cond,
                            path=self._path_with_axioms(st),
                            detail=f"{clause.line} 行目",
                        )
                    )

        # `decreases` を書いたのに、測度が一度も義務として立たなかった場合。
        # 自己再帰でない相互再帰がこれにあたり、`ping` が `pong` を呼んで
        # `pong` が `ping` を呼ぶ形では、どちらも測度を見ていなかった。判定は
        # 部分正当性のままなので嘘にはならないが、書いた節が何もしていない。
        if (
            fspec
            and self.loops_with_measure == 0
            and self.recursive_calls == 0
        ):
            for clause in fspec.of_kind("decreases"):
                if clause.origin == "inferred":
                    continue
                self._note_ignored_clause(
                    clause,
                    fspec.name,
                    "測度を見る場所が無い（ループも自分自身の呼び出しも無い。"
                    "相互再帰の停止性は見ていない）",
                )

        return FunctionResult(
            func=func,
            states=finals,
            obligations=list(self.obligations),
            warnings=list(self.warnings),
            hints=list(self.hints),
            assumed_calls=sorted(set(self.assumed_calls)),
            concept_axioms=sorted(set(self.concept_axioms)),
            virtual_calls=sorted(set(self.virtual_calls)),
            stdlib_used=sorted(set(self.stdlib_used)),
            loop_count=self.loop_count,
            loops_with_measure=self.loops_with_measure,
            recursive_calls=self.recursive_calls,
            gaps=sorted(set(self.gaps)),
            unchecked_calls=sorted(set(self.unchecked_calls)),
            lock_edges=set(self.lock_edges),
            lock_summary=set(self.lock_summary),
            call_sites=list(self.call_sites),
            inferred=self._common_effects(func, finals),
            unsigned_symbols=set(self.unsigned_symbols),
            writes_nothing=self._writes_nothing(finals),
        )

    def prove_lemma(
        self, lemma: spec_mod.LemmaSpec
    ) -> tuple[list[Obligation], object | None]:
        """補題の証明義務と、通ったときに仮定してよい式を組み立てる。

        補題は `requires → ensures` を引数について全称量化した命題である。
        `by induction n` を付けると、SMT ソルバが自分では使えない帰納法を、
        基底（n = 0）と段階（n → n + 1）の 2 つの問いに割って渡す。

        補題と公理は数学の整数として読む。プログラムの値はビットベクタで扱って
        いるが、ビットベクタの非線形算術はソルバがほぼ解けず、`2 * sum_to n ≡
        n * (n + 1)` のような数学の命題がすべて「不明」になるためである。折り返し
        のない整数の上では、0 から 1 ずつ上がる帰納法がそのまま使える。
        """
        self.obligations = []
        self.warnings = []
        self.gaps = []
        self._sat_cache = {}
        self.cells = {}
        self.member_cells = {}
        self._counter = 0
        state = State()
        for _, formula in self.axioms:
            state.pc.append(formula)
        symbols = {
            pname: z3.Int(f"lemma.{lemma.name}.{pname}") for _, pname in lemma.params
        }
        self._int_mode = True

        def part(kind: str, env) -> object:
            parts = [
                self._to_bool(self.eval_spec(c.expr, state, None, env=env, local_scope=False))
                for c in lemma.of_kind(kind)
            ]
            if not parts:
                return z3.BoolVal(True)
            return z3.And(*parts) if len(parts) > 1 else parts[0]

        requires_text = "、".join(c.source for c in lemma.of_kind("requires"))  # noqa: RUF001
        ensures_text = "、".join(c.source for c in lemma.of_kind("ensures"))
        quantified = [symbols[pname] for _, pname in lemma.params]

        if lemma.induction_var is None:
            condition = z3.Implies(part("requires", symbols), part("ensures", symbols))
            self.obligations.append(
                Obligation(
                    kind="lemma",
                    message=f"補題 `{lemma.name}`: `{requires_text or 'true'}` ならば "
                    f"`{ensures_text}`",
                    condition=condition,
                    path=state.path,
                    detail=f"{lemma.line} 行目",
                )
            )
            fact = z3.ForAll(quantified, condition) if quantified else condition
            self._int_mode = False
            return list(self.obligations), fact

        var = symbols[lemma.induction_var]
        zero = z3.IntVal(0)
        base_env = {**symbols, lemma.induction_var: zero}
        self.obligations.append(
            Obligation(
                kind="lemma-base",
                message=f"補題 `{lemma.name}` の基底 ({lemma.induction_var} = 0)",
                condition=z3.Implies(part("requires", base_env), part("ensures", base_env)),
                path=state.path,
                detail=f"{lemma.line} 行目",
            )
        )
        next_env = {**symbols, lemma.induction_var: var + 1}
        hypothesis = z3.And(
            var >= zero,
            z3.Implies(part("requires", symbols), part("ensures", symbols)),
            part("requires", next_env),
        )
        self.obligations.append(
            Obligation(
                kind="lemma-step",
                message=f"補題 `{lemma.name}` の段階 "
                f"({lemma.induction_var} → {lemma.induction_var} + 1)",
                condition=z3.Implies(hypothesis, part("ensures", next_env)),
                path=state.path,
                detail=f"{lemma.line} 行目",
            )
        )
        conclusion = z3.Implies(
            z3.And(var >= zero, part("requires", symbols)), part("ensures", symbols)
        )
        self._int_mode = False
        return list(self.obligations), z3.ForAll(quantified, conclusion)

    def _writes_nothing(self, finals: list[State]) -> bool:
        """外から届く記憶域に、この関数が何も書かなかったか。

        書かないと分かっていれば、呼び出し側はこの関数を通り越して記憶域の
        中身を覚えていられる。`int get() const { return n_; }` のような関数の
        あとで `n_` の値が分からなくなると、構築子の事後条件がその場で消え、
        呼び出し側はほとんど何も証明できなくなる。

        行き先の分からない書き込みがあった関数では、記憶域の記号がまるごと
        置き換わっているので、ここで食い違いとして出る。安全側に倒れる。
        """
        if not finals:
            return False
        watched = self._reachable_cells()
        for st in finals:
            if st.touched & watched:
                return False
            for key, value in st.counters.items():
                if key[0] not in watched:
                    continue
                before = st.entry_counters.get(key)
                if before is None or not value.eq(before):
                    return False
        return True

    # -- 演算列の実行 ------------------------------------------------------

    def exec_ops(self, ops: list[Op], states: list[State]) -> list[State]:
        for op in ops:
            next_states: list[State] = []
            for st in states:
                if st.status != "run":
                    next_states.append(st)
                    continue
                next_states.extend(self.exec_op(op, st))
            states = next_states
        return states

    def _prologue_length(self, func: Func) -> int:
        """本体の先頭にある「前置き」の演算の数。

        `cir.alloca` と、引数をその場所へ写す `cir.store` だけを数える。
        値渡しの構造体はここで局所変数へ写されるので、事前条件を評価する前に
        流しておかないと、写し先のメンバを契約から名指しできない。

        証明義務を生む演算（読み書き、算術、呼び出し）が来たら、そこで止める。
        仮定を置く位置を後ろへずらしてよいのは、前置きに義務が無いからである。
        """
        entry_ssa = set(self.entry_ssa.values())
        count = 0
        stored: set[str] = set()
        for op in func.body:
            if op.name == "cir.alloca":
                count += 1
                continue
            if op.name == "cir.store" and op.operands and op.operands[0] in entry_ssa:
                stored.add(op.operands[0])
                count += 1
                continue
            break
        # 格納まで含んでいなければ、分けない。alloca だけ先に流すと、契約に
        # 書いた引数名が「中身の無い写し先」に当たり、入口の値とつながらなく
        # なる。例外を投げうる関数では格納が `cir.try` の中に入るので、この
        # 形になる。
        if stored != entry_ssa:
            return 0
        return count

    def exec_body(self, ops: list[Op], states: list[State]) -> list[State]:
        """関数の本体を実行する。

        `goto` のある関数では、本体が複数の基本ブロックに分かれ、跳び先が
        前にも後ろにもなりうる。演算を順に流すだけでは足りないので、ラベルで
        段に切り、跳躍を追って回す。ラベルが一つも無ければ、これまでどおり
        上から順に流す。
        """
        if not any(op.name in ("cir.label", "cir.block.label") for op in ops):
            return self.exec_ops(ops, states)
        return self._exec_segments(ops, states)

    def _split_segments(self, ops: list[Op]) -> list[tuple[set[str], list[Op]]]:
        """本体の演算列を、ラベルの位置で段に切る。

        `^bb1:` と `cir.label "loop"` は続けて現れる。同じ位置を指す名前は
        一つの段にまとめ、どちらの名前で跳んできても同じ段に入るようにする。
        """
        segments: list[tuple[set[str], list[Op]]] = [(set(), [])]
        for op in ops:
            name: str | None = None
            if op.name == "cir.block.label":
                name = op.header.strip()
            elif op.name == "cir.label":
                found = re.search(r'cir\.label\s+"([^"]*)"', op.header)
                name = found.group(1) if found else None
            if name is None:
                segments[-1][1].append(op)
                continue
            if segments[-1][1]:
                segments.append((set(), []))
            segments[-1][0].add(name)
        return segments

    def _exec_segments(self, ops: list[Op], states: list[State]) -> list[State]:
        segments = self._split_segments(ops)
        index_of: dict[str, int] = {}
        for i, (names, _) in enumerate(segments):
            for name in names:
                index_of[name] = i

        # 不変条件を書いたラベルは証明の切れ目になる。そこへ戻ってきた経路は
        # 不変条件を示して閉じ、代わりに「任意の周回」を表す状態から先を見る。
        cuts: dict[str, tuple[list, list]] = {}
        if self.fspec:
            for name in index_of:
                inv = self.fspec.invariants_for_label(name)
                meas = self.fspec.decreases_for_label(name)
                if inv or meas:
                    cuts[name] = (inv, meas)
                if meas:
                    # ラベルで切った繰り返しも、測度を見る場所である。goto で
                    # 作ったループがこれにあたる。数えておかないと、書いた節が
                    # 効いていないと誤って報告してしまう。
                    self.loops_with_measure += 1

        limit = (
            self.fspec.unroll
            if self.fspec and self.fspec.unroll is not None
            else self.default_unroll
        )
        seeded: set[str] = set()
        before_measures: dict[str, list] = {}
        finals: list[State] = []
        work: list[tuple[int, State]] = []

        def arrive(i: int, st: State) -> None:
            if i >= len(segments):
                finals.append(st)
                return
            names = segments[i][0]
            cut = next((n for n in sorted(names) if n in cuts), None)
            if cut is None:
                count = st.visits.get(i, 0) + 1
                if count > limit:
                    label = next(iter(sorted(names)), str(i))
                    self.gaps.append(
                        f"ラベル `{label}` へ {limit} 回戻っても終わらない経路がある。"
                        "`invariant` と `decreases` を与えるか、`unroll` を増やすこと"
                    )
                    return
                st.visits = dict(st.visits)
                st.visits[i] = count
                work.append((i, st))
                return

            invariants, measures = cuts[cut]
            back = cut in st.cut_origin
            for clause in invariants:
                self.obligations.append(
                    Obligation(
                        kind="invariant-preserved" if back else "invariant-entry",
                        message=f"ラベル `{cut}` の不変条件 `{clause.source}` が"
                        + ("一周して戻ったときに保たれる" if back else "初回到達時に成立する"),
                        condition=self.eval_spec(clause.expr, st, None),
                        path=st.path,
                        detail=f"{clause.line} 行目",
                    )
                )
            if back:
                for clause, value in before_measures.get(cut, []):
                    after = self.eval_spec(clause.expr, st, None)
                    self.obligations.append(
                        Obligation(
                            kind="decreases",
                            message=f"ラベル `{cut}` の測度 `{clause.source}` が一周で減る",
                            condition=self._to_bv(after) < self._to_bv(value),
                            path=st.path,
                            detail=f"{clause.line} 行目",
                        )
                    )
                return
            if cut in seeded:
                return
            seeded.add(cut)
            reachable = self._ops_reachable_from(segments, index_of, i)
            arbitrary = self._arbitrary_at_cut(st, reachable, cut, invariants)
            before_measures[cut] = []
            for clause in measures:
                value = self.eval_spec(clause.expr, arbitrary, None)
                self.obligations.append(
                    Obligation(
                        kind="decreases-bound",
                        message=f"ラベル `{cut}` の測度 `{clause.source}` が 0 以上である",
                        condition=self._to_bv(value) >= 0,
                        path=arbitrary.path,
                        detail=f"{clause.line} 行目",
                    )
                )
                before_measures[cut].append((clause, value))
            work.append((i, arbitrary))

        for st in states:
            arrive(0, st)

        while work:
            i, st = work.pop(0)
            for result in self.exec_ops(segments[i][1], [st]):
                if result.status == "goto":
                    target = result.goto_label
                    result.status = "run"
                    result.goto_label = None
                    if target not in index_of:
                        raise UnsupportedConstruct(f"跳び先 `{target}` が見つからない")
                    arrive(index_of[target], result)
                elif result.status == "run":
                    arrive(i + 1, result)
                else:
                    finals.append(result)
        return finals

    def _ops_reachable_from(
        self,
        segments: list[tuple[set[str], list[Op]]],
        index_of: dict[str, int],
        start: int,
    ) -> list[Op]:
        """その段から先に実行されうる演算を集める。

        切れ目で未知に戻す記憶域を決めるために使う。本体をまるごと見ると、
        入口で引数を控える書き込みまで含まれてしまい、引数の指す先が分から
        なくなる。段のつながりを辿って、戻ってきうる範囲だけを見る。
        """
        seen: set[int] = set()
        stack = [start]
        while stack:
            i = stack.pop()
            if i in seen or i >= len(segments):
                continue
            seen.add(i)
            ops = segments[i][1]
            for target in _jump_targets(ops):
                if target in index_of:
                    stack.append(index_of[target])
            if not ops or not _is_terminator(ops[-1]):
                stack.append(i + 1)
        out: list[Op] = []
        for i in sorted(seen):
            out.extend(segments[i][1])
        return out

    def _arbitrary_at_cut(
        self, state: State, ops: list[Op], label: str, invariants: list
    ) -> State:
        """ラベルの位置で「任意の周回」を表す状態を作る。

        本体のどこかで書き換わる記憶域を未知の値に置き、不変条件だけを仮定
        する。跳び先がどこからでも来るので、書き換えの範囲はループ本体に
        絞らず本体全体で見る。パス条件は、そこまでの枝ではなく関数の入口の
        ものに戻す。
        """
        stored, called = self._collect_assigned_cells(ops, state)
        assigned = self.with_members(stored | called)
        called = self.with_members(called)
        arbitrary = state.fork()
        arbitrary.pc = list(state.entry_pc)
        arbitrary.cut_origin = set(state.cut_origin) | {label}
        for cell in assigned:
            info = self.cells.get(cell)
            if info is None:
                continue
            try:
                sort = self.bv_sort(info.elem_ty)
            except UnsupportedConstruct:
                sort = None
            if sort is not None:
                arbitrary.data[cell] = z3.Array(
                    self.fresh(f"goto.{label}.{info.name}"), IDX, sort
                )
            arbitrary.init[cell] = z3.K(IDX, z3.BoolVal(True))
            if cell in arbitrary.ptr_data:
                arbitrary.ptr_data[cell] = {}
            if cell in arbitrary.fn_data:
                arbitrary.fn_data[cell] = {}
            if cell not in called:
                continue
            arbitrary.counters = {
                k: v for k, v in arbitrary.counters.items() if k[0] != cell
            }
            arbitrary.flags = {k: v for k, v in arbitrary.flags.items() if k[0] != cell}
            arbitrary.members.pop(cell, None)
            arbitrary.elements.pop(cell, None)
        if self._calls_without_contract(ops):
            self.forget_reachable(arbitrary, [])
        saved_old = self._old_allowed
        self._old_allowed = True
        try:
            for clause in invariants:
                arbitrary.pc.append(self.eval_spec(clause.expr, arbitrary, None))
        finally:
            self._old_allowed = saved_old
        return arbitrary

    def _alias_state(
        self,
        state: State,
        group: list[tuple[str, Type, str]],
        partition: list[list[int]],
    ) -> State | None:
        """同じ記憶域を指す引数の分け方を 1 つ選んだ状態。作れなければ None。

        分け方の各組について、先頭の引数が指す記憶域を、同じ組のほかの引数にも
        指させる。null のパスや、まだ場所を持たない引数が混じっていれば作らない。
        """
        aliased = state.fork()
        notes: list[str] = []
        for block in partition:
            if len(block) < 2:
                continue
            head = state.vals.get(group[block[0]][0])
            if head is None or not isinstance(head.expr, Place) or head.expr.is_null:
                return None
            for index in block[1:]:
                ssa, ty, _ = group[index]
                value = state.vals.get(ssa)
                if (
                    value is None
                    or not isinstance(value.expr, Place)
                    or value.expr.is_null
                ):
                    return None
                aliased.vals[ssa] = Value(ty, head.expr)
            notes.append(
                " と ".join(group[index][2] for index in block) + " が同じ"
            )
        if not notes:
            return None
        aliased.pc.append(z3.Bool("alias." + " / ".join(notes)))
        return aliased

    def _ctor_touched_members(self, ops: list[Op]) -> tuple[set[str], list[str]]:
        """構築子の本体が触れたメンバの名前と、`this` を渡した呼び出しの行き先。

        2 つめが空でなければ、そこで何が初期化されたかはこの本体だけでは分から
        ない。完全なオブジェクトの構築子（C1）は基底部分の構築子（C2）を呼ぶ
        だけなので、呼び先まで辿れるかどうかで決まる。
        """
        names: set[str] = set()
        members: set[str] = set()
        calls: list[str] = []

        def walk(op_list: list[Op]) -> None:
            for op in op_list:
                if op.name == "cir.get_member":
                    m = re.search(r'\{name = "([^"]*)"\}', op.header)
                    if m is not None:
                        names.add(m.group(1))
                        if op.results:
                            members.add(op.results[0])
                elif op.name in (
                    "cir.copy",
                    "cir.memcpy",
                    "cir.libc.memcpy",
                    "cir.memmove",
                    "cir.libc.memmove",
                    "cir.libc.memset",
                ):
                    # 丸ごと写したり埋めたりしている。どのメンバが初期化された
                    # かはここでは決めない。
                    calls.append("")
                elif op.name == "cir.call":
                    first = op.operands[0] if op.operands else None
                    if first in members:
                        # メンバそのものを受け取る呼び出し（メンバの構築子）。
                        continue
                    m = re.search(r'cir\.call\s+@("[^"]*"|[\w.$]+)\(', op.header)
                    calls.append(_normalise_symbol(m.group(1)) if m else "")
                for region in op.regions:
                    walk(region.ops)

        walk(ops)
        return names, calls

    def _members_left_uninitialised(self, callee, depth: int = 0) -> set[str]:
        """構築子が初期化しなかったメンバの名前。

        読み切れなければ空集合を返す。「初期化したものとして扱う」側に倒す。
        """
        if not callee.params:
            return set()
        ptr = self.ty(callee.params[0][1])
        if not isinstance(ptr, PtrType):
            return set()
        record = str(ptr.pointee)
        known = {name for (owner, name) in self.member_layout if owner == record}
        if not known:
            return set()
        touched = self._ctor_touched(callee, record, depth)
        if touched is None:
            return set()
        return known - touched

    def _ctor_touched(self, callee, record: str, depth: int) -> set[str] | None:
        """この構築子が触れたメンバ。決めきれなければ None。

        同じクラスの別の構築子を呼んでいるだけなら、その先まで辿る。完全な
        オブジェクトの構築子は基底部分の構築子を呼ぶ形で現れるので、ここを
        辿らないと何も分からない。
        """
        if depth > 4:
            return None
        names, calls = self._ctor_touched_members(callee.body)
        for symbol in calls:
            inner = self.module.funcs.get(symbol) if symbol else None
            if inner is None or not inner.special.endswith("ctor") or not inner.body:
                return None
            if not inner.params:
                return None
            inner_ptr = self.ty(inner.params[0][1])
            if not isinstance(inner_ptr, PtrType) or str(inner_ptr.pointee) != record:
                return None
            deeper = self._ctor_touched(inner, record, depth + 1)
            if deeper is None:
                return None
            names |= deeper
        return names

    def _note_ctor_members(self, op: Op, states: list[State]) -> None:
        """構築子の呼び出しのあと、初期化されなかったメンバに印を付ける。

        呼び出しは契約で置き換えられるので、既定では「呼び出し先が書いた」もの
        として初期化済みになる。構築子については本体が見えているので、書いて
        いないメンバを未初期化のまま残せる。初期化し忘れたメンバを読めば、
        不定値の読み出しとして捕まる。
        """
        m = re.search(r'cir\.call\s+@("[^"]*"|[\w.$]+)\(', op.header)
        if m is None or not op.operands:
            return
        callee = self.module.funcs.get(_normalise_symbol(m.group(1)))
        if callee is None or not callee.special.endswith("ctor") or not callee.body:
            return
        missing = self._members_left_uninitialised(callee)
        if not missing:
            return
        for st in states:
            value = st.vals.get(op.operands[0])
            if value is None or not isinstance(value.expr, Place):
                continue
            if value.expr.is_null:
                continue
            for name in sorted(missing):
                cell = self.member_cell_for(st, value.expr, name)
                if cell is not None:
                    st.init[cell] = z3.K(IDX, z3.BoolVal(False))

    def _member_reads(self, callee) -> set[str]:
        """この関数が読み出すメンバの名前。

        初期化し忘れたメンバを、呼び出し側で捕まえるために使う。読んでいる
        のが `this` のメンバか、引数で渡された同じ型のメンバかはここでは
        区別しない。どちらもそのクラスのメンバであり、初期化されていなければ
        読んだ時点で未定義動作になる（[basic.indet]/2）。
        """
        cached = self._member_read_cache.get(callee.symbol)
        if cached is not None:
            return cached
        names: dict[str, str] = {}
        reads: set[str] = set()

        def walk(op_list: list[Op]) -> None:
            for op in op_list:
                if op.name == "cir.get_member" and op.results:
                    m = re.search(r'\{name = "([^"]*)"\}', op.header)
                    if m is not None:
                        names[op.results[0]] = m.group(1)
                elif op.name == "cir.load" and op.operands:
                    found = names.get(op.operands[0])
                    if found is not None:
                        reads.add(found)
                for region in op.regions:
                    walk(region.ops)

        walk(callee.body)
        self._member_read_cache[callee.symbol] = reads
        return reads

    def _check_callee_member_reads(self, op: Op, state: State) -> None:
        """呼び出し先が読むメンバが、初期化されているかを確かめる。

        構築子が初期化し忘れたメンバは、そのクラスのメンバ関数の中で読まれる
        ことが多い。呼び出し先の本体が見えていれば、どのメンバを読むかは
        分かるので、呼び出し側で確かめられる。
        """
        m = re.search(r'cir\.call\s+@("[^"]*"|[\w.$]+)\(', op.header)
        if m is None or not op.operands:
            return
        callee = self.module.funcs.get(_normalise_symbol(m.group(1)))
        if callee is None or not callee.body:
            return
        value = state.vals.get(op.operands[0])
        if value is None or not isinstance(value.expr, Place) or value.expr.is_null:
            return
        place = value.expr
        if place.cell not in state.init:
            return
        for name in sorted(self._member_reads(callee)):
            cell = self.member_cell_for(state, place, name)
            if cell is None or cell not in state.init:
                continue
            owner = self.cells.get(cell)
            label = owner.name if owner is not None else name
            self.require(
                state,
                z3.Select(state.init[cell], _zero_offset()),
                self._uninitialized_kind(owner),
                f"未初期化の `{label}` を `{demangle(callee.symbol)}` が読み出している",
                op.header.strip(),
            )

    def exec_op(self, op: Op, state: State) -> list[State]:
        # いま実行している演算を控えておく。`require` が反例にソースの位置を
        # 載せるために使う。演算を回すのはここ 1 か所なので、各ハンドラに
        # 位置を配って回らずに済む。
        self.current_op = op
        if op.name == "cir.call":
            self._check_callee_member_reads(op, state)
        handler = getattr(self, "op_" + op.name.replace(".", "_"), None)
        if handler is None:
            raise UnsupportedConstruct(f"未対応の演算 `{op.name}`: {op.header.strip()}")
        result = handler(op, state)
        if result is None:
            states = [state]
        elif isinstance(result, State):
            states = [result]
        else:
            states = result
        if op.name == "cir.call":
            self._note_ctor_members(op, states)
        return states

    # ---- 記憶域 ----------------------------------------------------------

    def op_cir_alloca(self, op: Op, state: State):

        m = re.search(r'cir\.alloca\s+"([^"]*)"', op.header)
        name = m.group(1) if m else self.fresh("tmp")
        tym = re.search(r":\s*(!cir\.ptr<.*?>)\s*$", op.header.strip())
        if tym is None:
            tym = re.search(r":\s*(!cir\.ptr<.*>)", op.header)
        ptr_ty = self.ty(tym.group(1))
        assert isinstance(ptr_ty, PtrType)
        pointee = ptr_ty.pointee

        if isinstance(pointee, ArrayType):
            element, count = self._flatten_array(pointee)
            cell = self.new_cell(name, element, count, is_array=True)
        else:
            cell = self.new_cell(name, pointee, 1)

        # `init` が付いていれば、この後すぐ初期化されることが保証されている。
        initialized = bool(__import__("re").search(r"\binit\b", op.header))
        self.alloc_state_cell(state, cell, initialized=initialized)
        # 局所の `const`。初期化の 1 回だけを通し、以後の書き込みを捕まえる。
        if re.search(r"\bconst\b", op.header):
            self.cells[cell].const_local = True

        state.names[name] = cell
        state.vals[op.results[0]] = Value(PtrType(pointee), Place(cell, _zero_offset()))
        return None

    def op_cir_store(self, op: Op, state: State):
        value = self.value_of(state, op.operands[0])
        ptr = self.value_of(state, op.operands[1])
        assert isinstance(ptr.expr, Place)
        place = ptr.expr
        if not self.check_access(state, place, op, "書き込み", writing=True):
            return None
        self.check_bounds(state, place, op)

        # 型を読み替えた書き込み。何が入ったかは分からないので、その記憶域に
        # ついて知っていたことを捨てる。
        if not isinstance(value.expr, (Place, FunctionRef, ConstRecord, Opaque)):
            declared = (
                self.cells[place.cell].elem_ty
                if not place.is_null and place.cell in self.cells
                else None
            )
            if not self._check_type_punning(state, place, value.ty, op, "書き込んでいる"):
                self.reset_storage(state, Place(place.cell, _zero_offset()))
                return None
            if not self._same_access(declared, value.ty):
                # 許されるが、中身を追えない書き込み。
                self.gaps.append(
                    f"`{self.cells[place.cell].name}`（`{declared}`）へ "
                    f"`{value.ty}` として書き込んでいる。規格上は許されるが、"
                    "書いたあとの中身は追っていない"
                )
                self.reset_storage(state, Place(place.cell, _zero_offset()))
                return None

        # 値で返ってきたイテレータが、変数に入るところで由来を移す。
        tag = state.pending_derive.pop(op.operands[0], None)
        if tag is not None and not place.is_null:
            state.derived[place.cell] = tag

        # 値で返ってきたオブジェクトの旗も、入れ物に移す。
        for name, carried in state.pending_values.pop(op.operands[0], []):
            if not place.is_null:
                state.counters[(place.cell, name)] = carried

        for flag, truth in state.pending_flags.pop(op.operands[0], []):
            if not place.is_null:
                state.flags[(place.cell, flag)] = (
                    truth if isinstance(truth, z3.BoolRef) else z3.BoolVal(bool(truth))
                )

        if isinstance(value.expr, ConstRecord):
            # 定数の集成体を書き込む。中身をそのまま覚えておく。
            state.const_record[place.cell] = value.expr.fields
            state.init[place.cell] = z3.K(IDX, z3.BoolVal(True))
            state.touched.add(place.cell)
            return None

        if isinstance(value.expr, FunctionRef):
            # 関数ポインタを書き込む。行き先は Z3 の値ではないので別に持つ。
            key = self._offset_key(place.offset)
            if key is None:
                raise UnsupportedConstruct(
                    "添字が記号の関数ポインタ配列への書き込みには対応していない"
                )
            state.fn_data.setdefault(place.cell, {})[key] = value.expr.symbol
            state.init[place.cell] = z3.Store(
                state.init[place.cell], place.offset, z3.BoolVal(True)
            )
            state.touched.add(place.cell)
            return None

        if isinstance(value.expr, Place):
            # ポインタを書き込む。
            key = self._offset_key(place.offset)
            if key is None:
                raise UnsupportedConstruct("添字が記号のポインタ配列への書き込みには対応していない")
            state.ptr_data.setdefault(place.cell, {})[key] = value.expr
            state.init[place.cell] = z3.Store(state.init[place.cell], place.offset, z3.BoolVal(True))
            self._note_union_write(state, place)

            # 局所変数のアドレスを、関数より長く生きるところへ入れている。
            # 関数を抜けた時点で、そのポインタは宙に浮く（[basic.life]/5）。
            if (
                not value.expr.is_null
                and self._is_local(value.expr.cell)
                and self._outlives_function(place.cell)
            ):
                target = self.cells[value.expr.cell]
                self.require(
                    state,
                    z3.BoolVal(False),
                    "dangling-store",
                    f"局所変数 `{target.name}` のアドレスを、関数より長く生きる "
                    f"`{self.resource_label(place)}` へ入れている",
                    op.header.strip(),
                )

            # 引数で受け取ったポインタを、関数より長く生きるところへ入れている。
            # この関数自体は正しいが、呼び出し側が局所変数のアドレスを渡すと
            # 宙に浮く。呼び出し側で確かめられるよう、効果として控える。
            if not value.expr.is_null and self._outlives_function(place.cell):
                self._note_inferred(state, "escapes", value.expr)

            # 確保した記憶域をメンバやグローバルへ移すと、その先は追跡できない。
            # 黙って「解放忘れ」と言わず、追跡が届かないことを記録する。
            if self._escapes_tracking(place.cell) and not value.expr.is_null:
                owner = self.cells.get(value.expr.cell)
                if owner is not None and owner.name in state.held:
                    del state.held[owner.name]
                    state.lock_depth.pop(owner.name, None)
                    self.untracked_resources.add(owner.name)
                    self.gaps.append(
                        f"`{owner.name}` の所有権が、追跡の届かない場所"
                        f"（`{self.cells[place.cell].name}`）へ移った。"
                        "解放されるかどうかは、この関数だけでは分からない"
                    )
            return None

        self.store_mem(state, place, value)
        # 列から取り出した参照へ書いたら、その列の要素の値は当てにできない。
        # どの添字へ書いたのかまでは追えないので、まとめて捨てる。捨てないと
        # 「`v[0] = 999999` のあとも要素はすべて [-10, 10] の中」という嘘を
        # 証明できてしまう（実際に作り込んだ）。
        if place.origin is not None:
            state.elements.pop(place.origin, None)
        self._note_union_write(state, place)

        # 値渡しのクラス引数が、入口で局所変数へ写されたところ。呼び出し側が
        # 不変条件を満たすものとして作ったオブジェクトなので、ここから先はそれを
        # 前提にしてよい。`at(fin<4> i)` のように添字の範囲を型に持たせる書き方
        # は、これがないと関数の中で範囲が分からない。
        record_text = self._record_params.get(op.operands[0])
        if record_text is not None and not place.is_null:
            # 呼び出し側が構築したオブジェクトなので、中身は初期化済みである。
            state.init[place.cell] = z3.K(IDX, z3.BoolVal(True))
            self._assume_type_invariant(state, place, record_text)
            # 引数の名前が、写した先のオブジェクトを指すようにする。契約に
            # `a.data_[2]` と書いたとき、本体が触っているのと同じオブジェクトを
            # 見ていなければ、呼び出し先の事後条件と結びつかない。
            state.vals[op.operands[0]] = Value(value.ty, place)
        return None

    def _note_union_write(self, state: State, place: Place) -> None:
        """共用体のメンバへ書いたら、そのメンバが活性になる（[class.union]/2）。"""
        info = self.cells.get(place.cell)
        if info is None or info.union_member is None:
            return
        parent, index, _ = info.union_member
        state.union_active[parent] = index

    def _check_union_read(self, state: State, place: Place, op: Op) -> None:
        """活性でないメンバの読み出しを見つける。

        どのメンバが活性か分からないとき（共用体を丸ごと写した、引数で受け取った）
        は何も言わない。そこを言い当てるには記憶域の中身をバイト単位で持つ必要が
        あり、いまの持ち方では分からないためである。初期化されていない共用体の
        読み出しは、不定値の読み出しとして別に捕まる。
        """
        info = self.cells.get(place.cell)
        if info is None or info.union_member is None:
            return
        parent, index, name = info.union_member
        active = state.union_active.get(parent)
        if active == _UNION_UNKNOWN:
            # 契約の無い関数を通したあとなど、活性が分からなくなっている。
            # 黙って通すと、別のメンバを書かれていても気づけない。
            self.gaps.append(
                f"`{self.cells[parent].name}` は、どのメンバが活性か分からなく"
                f"なっている。`{name}` の読み出しが活性なメンバかどうかを"
                "確かめていない"
            )
            return
        if active is None or active == index:
            return
        other = next(
            (
                cell.union_member[2]
                for cell in self.cells.values()
                if cell.union_member is not None
                and cell.union_member[0] == parent
                and cell.union_member[1] == active
            ),
            f"{active} 番目",
        )
        owner = self.cells[parent].name
        self.require(
            state,
            z3.BoolVal(False),
            "inactive-union-member",
            f"共用体 `{owner}` の活性でないメンバ `{name}` を読み出している"
            f"（いま値が入っているのは `{other}`）",
            op.header.strip(),
        )

    def _assume_type_invariant(self, state: State, place: Place, record_text: str) -> None:
        """その場所にあるオブジェクトの型の不変条件を、仮定としてパスに加える。"""
        name = self._record_name(record_text)
        tspec = self.type_spec_for(name)
        if tspec is None:
            return
        binds = self._type_invariant_bindings(state, place, record_text)
        for clause in tspec.of_kind("invariant"):
            try:
                cond = self.eval_spec(
                    clause.expr, state, None, bindings=binds, local_scope=False
                )
            except UnsupportedConstruct:
                continue
            state.pc.append(self._to_bool(cond))

    def op_cir_load(self, op: Op, state: State):
        # 仮想基底までの差。この検証器は基底の部分オブジェクトを、同じ記憶域の
        # 同じ場所として扱う（`cir.base_class_addr` と同じ扱い）。メンバは名前で
        # 引いていてバイトの位置は使わないので、差は 0 としてよい。
        if op.operands and op.results and op.operands[0] in self._vtable_data:
            state.vals[op.results[0]] = Value(
                IntType(True, 64), z3.BitVecVal(0, 64)
            )
            return None

        # vptr と、仮想関数表から引いた行き先は、値として持たずに運んでいる。
        # 読み出しの形で現れるが、記憶域から読むものではないので素通しする。
        if op.operands and op.results:
            carried = self._vptr_static.get(op.operands[0])
            if carried is not None:
                self._vptr_static[op.results[0]] = carried
                state.vals[op.results[0]] = Value(OpaqueType("!cir.vptr"), Opaque())
                return None
            held = state.vals.get(op.operands[0])
            if held is not None and isinstance(held.expr, FunctionRef):
                state.vals[op.results[0]] = held
                if op.operands[0] in self._virtual_targets:
                    self._virtual_targets.add(op.results[0])
                return None

        ptr = self.value_of(state, op.operands[0])
        if isinstance(ptr.expr, Opaque):
            # どこを指しているか分からないポインタからの読み出し。行き先の引けない
            # 仮想呼び出しがこの形になる。読めた値も分からないものとして置き、
            # 呼び出しの側で「契約の無い関数」として扱わせる。
            tail = re.search(r",\s*(\S+)\s*$", op.header.strip())
            dst = self.ty(tail.group(1)) if tail else OpaqueType("!cir.void")
            state.vals[op.results[0]] = Value(dst, Opaque())
            return None
        assert isinstance(ptr.expr, Place), f"ポインタでない値から読み出している: {op.header}"
        place = ptr.expr
        if not self.check_access(state, place, op, "読み出し"):
            # 続行できないので、未知の値を置いて先へ進む。
            self._put_unknown(op, state)
            return None
        cell = self.cells[place.cell]

        # 型を読み替えた読み出し。読めたことにすると、以後の計算が別の型の値を
        # 持ち回ることになるので、未知の値を置いて先へ進む。
        m = re.search(r",\s*(\S+)\s*$", op.header.strip())
        access = self.ty(m.group(1)) if m is not None else None
        self.check_bounds(state, place, op, access)
        if access is not None and not self._check_type_punning(
            state, place, access, op, "読み出している"
        ):
            self._put_unknown(op, state)
            return None
        if access is not None and not self._same_access(cell.elem_ty, access):
            # 許されるが、同じ型としては読めないアクセス。`unsigned char` で
            # 覗く形がこれにあたる。先頭のバイトなら値が決まるので、取り出す。
            byte = self._byte_of(state, place, cell, access, op)
            if byte is not None:
                state.vals[op.results[0]] = byte
                return None
            self.gaps.append(
                f"`{cell.name}`（`{cell.elem_ty}`）を `{access}` として読み出して"
                "いる。規格上は許されるが、読めた値までは追っていない"
            )
            self._put_unknown(op, state)
            return None

        ty = cell.elem_ty
        key = self._offset_key(place.offset)
        # オブジェクトの先頭からポインタを読み出している。多相なクラスなら、
        # そこにあるのは vptr である（Itanium ABI）。仮想関数を指すメンバ関数
        # ポインタは、この読み出しを通って表を辿る形になる。
        if key == 0 and op.results:
            record = self._polymorphic_record(cell)
            if record is not None and self._loads_pointer(op):
                state.vals[op.results[0]] = Value(
                    PtrType(OpaqueType("!cir.vptr")), Opaque()
                )
                self._vptr_static[op.results[0]] = record
                return None
        if key == 0 and place.cell in state.const_record:
            state.vals[op.results[0]] = Value(
                ty, ConstRecord(state.const_record[place.cell])
            )
            return None
        if key is not None and key in state.fn_data.get(place.cell, {}):
            symbol = state.fn_data[place.cell][key]
            state.vals[op.results[0]] = Value(
                OpaqueType(f"!cir.ptr<!cir.func<{symbol}>>"), FunctionRef(symbol)
            )
            return None
        if isinstance(ty, PtrType):
            if key is None:
                raise UnsupportedConstruct("添字が記号のポインタ配列の読み出しには対応していない")
            table = state.ptr_data.get(place.cell, {})
            if key not in table:
                self.require(
                    state,
                    z3.BoolVal(False),
                    self._uninitialized_kind(cell),
                    f"未初期化のポインタ `{cell.name}` を読み出している",
                    op.header.strip(),
                )
                state.vals[op.results[0]] = Value(ty, null_place())
                return None
            got = table[key]
            if self._escapes_tracking(place.cell) and not got.is_null:
                owner = self.cells.get(got.cell)
                if owner is not None:
                    self.untracked_resources.add(owner.name)
            state.vals[op.results[0]] = Value(ty, got)
            return None

        # 不定値の読み出しを検出する。静的記憶域はゼロ初期化されるので対象外。
        # レコード型を丸ごと読む場合は、メンバごとに追っているので親は見ない。
        if isinstance(ty, (OpaqueType, ArrayType)):
            pass
        elif not cell.external or cell.heap:
            self.require(
                state,
                z3.Select(state.init[place.cell], place.offset),
                self._uninitialized_kind(cell),
                f"未初期化の `{cell.name}` を読み出している",
                op.header.strip(),
            )

        self._check_union_read(state, place, op)

        loaded = self.load_mem(state, place, ty)
        if isinstance(ty, OpaqueType) and isinstance(loaded.expr, Opaque):
            # クラスを丸ごと読み出している。中身は値として表せないので、どの
            # オブジェクトを読んだのかを場所として運ぶ。値渡しの実引数がこの形
            # で現れるので、これがないと呼び出し先の契約が実引数のメンバを読め
            # ない（`at(fin<4> i)` の `i.i_` など）。
            # 写しではなく元のオブジェクトを指すことになるので、呼び出し先が
            # 自分の写しを書き換える契約を持つ場合は、その書き換えが呼び出し側の
            # オブジェクトにも及んだものとして読まれる。値渡しの引数を書き換える
            # 契約は想定していない。
            loaded = Value(ty, place)
        state.vals[op.results[0]] = loaded
        return None

    def _compatible_access(self, declared: Type | None, access: Type | None) -> bool:
        """その型で読み書きしてよい記憶域か（[basic.lval]/11）。

        オブジェクトの動的な型、符号だけ違う同じ型、そしてバイトとしての
        アクセスは許される。それ以外の型で読み書きすれば未定義動作になる。

        バイト列（`char` の配列）に置いたオブジェクトへのアクセスは許す側に
        倒してある。placement new で組み立てたものがここに入るので、報告すると
        正しいコードを咎めることになる。
        """
        if declared is None or access is None:
            return True
        if str(declared) == str(access):
            return True
        scalar = (IntType, FloatType, BoolType)
        if not isinstance(declared, scalar) or not isinstance(access, scalar):
            # クラス・配列・ポインタは別の機構で追っている。
            return True
        for ty in (declared, access):
            if isinstance(ty, BoolType) or (
                isinstance(ty, IntType) and ty.width == 8
            ):
                # char / unsigned char / std::byte としての読み書きと、バイト列
                # に置いたオブジェクトへの読み書き。
                return True
        if isinstance(declared, IntType) and isinstance(access, IntType):
            # 符号だけ違う同じ幅の整数。
            return declared.width == access.width
        return False

    @staticmethod
    def _same_access(declared: Type | None, access: Type | None) -> bool:
        """同じ型としてのアクセスか。中身を追えるかどうかの判断に使う。"""
        if declared is None or access is None:
            return True
        if str(declared) == str(access):
            return True
        scalar = (IntType, FloatType, BoolType)
        if not isinstance(declared, scalar) or not isinstance(access, scalar):
            # 配列の要素を要素の型で読むなど、別の機構で追っているもの。
            return True
        # 符号だけ違う同じ幅の整数は、ビットベクタとして同じものである。
        return (
            isinstance(declared, IntType)
            and isinstance(access, IntType)
            and declared.width == access.width
        )

    def _check_type_punning(
        self, state: State, place: Place, access: Type | None, op: Op, what: str
    ) -> bool:
        """型を読み替えたアクセスでないか。続行してよければ True。"""
        if place.is_null or place.cell not in self.cells:
            return True
        if not self._check_alignment(state, place, access, op, what):
            return False
        declared = self.cells[place.cell].elem_ty
        if self._compatible_access(declared, access):
            return True
        self.require(
            state,
            z3.BoolVal(False),
            "strict-aliasing",
            f"`{self.cells[place.cell].name}` は `{declared}` のオブジェクトだが、"
            f"`{access}` として{what}（[basic.lval]/11）",
            op.header.strip(),
        )
        return False

    def _check_alignment(
        self, state: State, place: Place, access: Type | None, op: Op, what: str
    ) -> bool:
        """配置の境界に乗ったアクセスか（[basic.align]/1）。続行してよければ True。

        `char*` に読み替えてから進めたポインタは、要素の境界に乗っていない位置を
        指せる。そこを要素の型として読み書きすると未定義動作になる。1 バイトとして
        読み書きするぶんには、どの位置でも構わない。
        """
        if place.unit is None or access is None:
            return True
        try:
            want = self._element_bytes(access)
        except (UnsupportedConstruct, AttributeError, TypeError):
            return True
        if want <= 1 or want == place.unit:
            return True
        step = z3.BitVecVal(place.unit, 64)
        size = z3.BitVecVal(want, 64)
        aligned = z3.URem(place.offset * step, size) == z3.BitVecVal(0, 64)
        self.require(
            state,
            aligned,
            "alignment",
            f"`{self.cells[place.cell].name}` を {place.unit} バイト刻みで進めた"
            f"位置から `{access}`（{want} バイトの境界が要る）として{what}"
            "（[basic.align]/1）",
            op.header.strip(),
        )
        return True

    def _polymorphic_record(self, cell: Cell) -> str | None:
        """その記憶域が、仮想関数表を持つクラスのオブジェクトなら、その名前。"""
        for text in (cell.declared_ty, str(cell.elem_ty)):
            record = self._record_name(text) if text else None
            if record is not None and record in self.vtables:
                return record
        return None

    @staticmethod
    def _loads_pointer(op: Op) -> bool:
        """この読み出しが、バイトを指すポインタを取り出しているか。

        vptr はどのクラスでも同じ位置にあるが、ClangIR 上では `!cir.ptr<!s8i>`
        や `!cir.ptr<!void>` として読まれる。
        """
        m = re.search(r",\s*(\S.*)$", op.header.strip())
        if m is None:
            return False
        text = m.group(1).strip()
        return text in (
            "!cir.ptr<!s8i>",
            "!cir.ptr<!u8i>",
            "!cir.ptr<!void>",
            "!cir.vptr",
        )

    def _byte_of(
        self, state: State, place: Place, cell: Cell, access: Type, op: Op
    ) -> Value | None:
        """オブジェクトを `unsigned char` で覗いた値。読めなければ None。

        バイトで覗いているときの添字はバイトを数えている。要素の幅で割れば
        どの要素の何バイト目かが決まるので、その要素の値から該当するビットを
        取り出す。下位バイトがどちらの端にあるかはエンディアンで決まる。

        添字が記号のままでも、割り算と桁送りで同じことが書ける。どの要素かは
        記憶域の添字として、どのビットかは桁送りの量として、式のまま残す。
        """
        if not isinstance(access, IntType) or access.width != 8:
            return None
        if not isinstance(cell.elem_ty, (IntType, BoolType)):
            # 浮動小数点はビット列として取り出す経路がまだない。
            return None
        width_bytes = self._element_bytes(cell.elem_ty)
        if width_bytes < 1:
            return None
        byte_index = self._offset_key(place.offset)
        if byte_index is not None and byte_index < 0:
            return None

        size = z3.BitVecVal(width_bytes, 64)
        if byte_index is None:
            element = z3.UDiv(place.offset, size)
            inside = z3.URem(place.offset, size)
        else:
            quotient, remainder = divmod(byte_index, width_bytes)
            element = z3.BitVecVal(quotient, 64)
            inside = z3.BitVecVal(remainder, 64)

        value = self.load_mem(state, replace(place, offset=element), cell.elem_ty)
        raw = value.expr
        if isinstance(raw, z3.BoolRef) or not z3.is_bv(raw):
            return None
        width = raw.size()
        if width != width_bytes * 8:
            return None
        if width < 8:
            return None

        # 桁送りの量は、送る相手と同じ幅にそろえる。
        shift = inside * z3.BitVecVal(8, 64)
        if width > 64:
            shift = z3.ZeroExt(width - 64, shift)
        elif width < 64:
            shift = z3.Extract(width - 1, 0, shift)
        if self.env.target.endianness != "little":
            shift = z3.BitVecVal(width - 8, width) - shift
        return Value(access, z3.Extract(7, 0, z3.LShR(raw, shift)))

    def _uninitialized_kind(self, cell: Cell | None = None) -> str:
        """不定値の読み出しをどう呼ぶか。

        C++26 がエラー性動作に格下げしたのは自動記憶域のオブジェクトだけで、
        動的記憶域のものは不定値のままである（[basic.indet]/1、P2795R5）。
        """
        if cell is not None and cell.heap:
            return "uninitialized-read"
        return (
            "uninitialized-read"
            if self.env.language.uninitialized_read_is_ub
            else "erroneous-read"
        )

    def _put_unknown(self, op: Op, state: State) -> None:
        """検査に失敗した読み出しの結果に、未知の値を置いて先へ進む。"""
        if not op.results:
            return
        m = re.search(r",\s*(\S+)\s*$", op.header.strip())
        ty = self.ty(m.group(1)) if m else None
        if isinstance(ty, IntType):
            state.vals[op.results[0]] = Value(ty, z3.BitVec(self.fresh("unknown"), ty.width))
        elif isinstance(ty, PtrType):
            state.vals[op.results[0]] = Value(ty, null_place())
        else:
            state.vals[op.results[0]] = Value(BoolType(), z3.Bool(self.fresh("unknown")))

    def op_cir_libc_memcpy(self, op: Op, state: State):
        """`cir.libc.memcpy %n bytes from %src to %dst`。

        ISO C 7.26.2.1 は、領域が重なる場合を未定義としている。重なってよいのは
        `memmove` だけ（7.26.2.2）なので、ここでは重ならないことを義務にする。
        """
        return self._libc_copy(op, state, overlap_allowed=False)

    def op_cir_memcpy(self, op: Op, state: State):
        return self._libc_copy(op, state, overlap_allowed=False)

    def op_cir_libc_memmove(self, op: Op, state: State):
        """`cir.libc.memmove`。領域が重なっていてもよい。"""
        return self._libc_copy(op, state, overlap_allowed=True)

    def op_cir_memmove(self, op: Op, state: State):
        return self._libc_copy(op, state, overlap_allowed=True)

    def _track_thread(self, state: State, symbol: str, args: list[Value], op: Op) -> None:
        """スレッドへ渡した記憶域を覚え、切り離すときに寿命を調べる。

        切り離したスレッドはこの関数を抜けたあとも動き続けるので、関数ローカルの
        アドレスを渡していると、そのスレッドは死んだフレームを読み書きする。Rust
        が `thread::spawn` のクロージャに `'static` 境界を課して防いでいる誤り。
        """
        entry = stdlib.find(symbol)
        if entry is None or not args or not isinstance(args[0].expr, Place):
            return
        owner = args[0].expr.cell
        # 項目の名前ではなく、契約表に付けた目印で見る。名前を両側に書くと、
        # 綴りがずれたときに無言で効かなくなる（要素の値の扱いで実際に踏んだ）。
        if entry.clauses and any(k == "starts_thread" for k, _ in entry.clauses):
            # 第2引数以降が、スレッドの本体へ渡される。
            passed = [a.expr for a in args[1:] if isinstance(a.expr, Place) and not a.expr.is_null]
            if passed:
                self.thread_args[owner] = passed
            return
        if entry.qualifier != "[デタッチ]":
            return
        for passed in self.thread_args.get(owner, []):
            # 引数は一時オブジェクト（`ref.tmp0`）に入れてから渡される。その中身を
            # 辿らないと、一時そのものを見てしまう。
            place = self._thread_arg_target(state, passed)
            target = self.cells.get(place.cell)
            if target is None or target.external or target.heap:
                continue
            if place.cell in self.global_cells.values():
                continue
            self.require(
                state,
                z3.BoolVal(False),
                "escaped-local",
                f"切り離したスレッドへ、この関数のローカルである `{target.name}` を"
                "渡している。関数を抜けると、そのスレッドは死んだ記憶域を読み書きする",
                op.header.strip(),
            )

    def _thread_arg_target(self, state: State, place: Place) -> Place:
        """スレッドへ渡した引数が、最終的に指している記憶域。

        CIR は引数をいったん `ref.tmp0` のような一時に入れてから渡すので、ポインタ
        を格納している記憶域なら、その中身を辿る。
        """
        cell = self.cells.get(place.cell)
        if cell is None or not isinstance(cell.elem_ty, PtrType):
            return place
        table = state.ptr_data.get(place.cell, {})
        key = self._offset_key(place.offset)
        if key is not None and key in table and not table[key].is_null:
            return table[key]
        return place

    def _this_place(self, state: State, func: Func) -> Place | None:
        """メンバ関数の `this` が指している記憶域。"""
        if not func.params:
            return None
        value = state.vals.get(func.params[0][0])
        if value is None or not isinstance(value.expr, Place) or value.expr.is_null:
            return None
        return value.expr

    def _invariant_targets(
        self, state: State, func: Func
    ) -> list[tuple[Place, spec_mod.TypeSpec, str]]:
        """不変条件を課すオブジェクトを、引数のなかから集める。

        `this` だけでは足りない。`merge(Buffer& other)` が `other` を壊せば、
        壊れた `Buffer` が外に残る。引数で渡された同じ型のオブジェクトにも、
        入口で仮定し出口で確かめる。

        値渡しのクラス引数も同じである。`at(fin<4> i)` の `i` は、呼び出し側が
        不変条件を満たすものとして作ったオブジェクトであり、関数の中でもそれを
        前提にしてよい。添字の範囲を型に持たせる書き方は、これがないと成り立た
        ない。
        """
        if not self.type_specs:
            return []
        out: list[tuple[Place, spec_mod.TypeSpec, str]] = []
        seen: set[int] = set()
        for ssa, tytext in func.params:
            value = state.vals.get(ssa)
            if value is None or not isinstance(value.expr, Place) or value.expr.is_null:
                continue
            if value.expr.cell in seen:
                continue
            try:
                param_ty = self.ty(tytext)
            except Exception:
                continue
            if isinstance(param_ty, PtrType):
                text = str(param_ty.pointee)
            elif self._record_name(str(param_ty)) is not None:
                # 値渡しのクラス。記憶域そのものが引数として渡っている。
                text = str(param_ty)
            else:
                continue
            name = self._record_name(text)
            if name is None:
                continue
            spec = self.type_spec_for(name)
            if spec is None:
                continue
            seen.add(value.expr.cell)
            out.append((value.expr, spec, text))
        return out

    def _this_type_spec(self, func: Func) -> tuple[spec_mod.TypeSpec | None, str]:
        """メンバ関数なら、`this` が指す型の不変条件を引く。"""
        if not self.type_specs or not func.params:
            return None, ""
        try:
            ptr_ty = self.ty(func.params[0][1])
        except Exception:
            return None, ""
        if not isinstance(ptr_ty, PtrType):
            return None, ""
        text = str(ptr_ty.pointee)
        # `!cir.struct<class "Buffer" {...}>` のように、種別が名前の前に入る。
        m = re.search(r'(?:struct|record)<(?:class|struct|union)?\s*"([^"]+)"', text)
        if m is None:
            return None, ""
        return self.type_spec_for(m.group(1)), text

    def _type_invariant_bindings(
        self, state: State, place: Place, record_text: str
    ) -> dict[str, Value]:
        """型の不変条件のなかで、メンバを名前で参照できるようにする。

        `type Buffer { invariant { len ≤ cap } }` のように、`this.` を前置せずに
        書けるほうが読みやすい。Rattle の ghost フィールドと同じ書き味。
        """
        bindings: dict[str, Value] = {}
        members = {
            member for (owner_text, member) in self.member_layout if owner_text == record_text
        }
        # 契約に並びを書いたメンバも名前で参照できるようにする。ClangIR に名前が
        # 現れないメンバは、こちらにしか出てこない。
        record = self._record_name(record_text)
        if record is not None:
            keys = set(self._record_keys(record))
            members |= {
                member for (owner, member) in self.declared_members if owner in keys
            }
        for member in sorted(members):
            ident = self.member_cell_for(state, place, member)
            if ident is None:
                continue
            cell = self.cells[ident]
            spot = Place(ident, _zero_offset())
            if isinstance(cell.elem_ty, PtrType):
                table = state.ptr_data.get(ident, {})
                key = self._offset_key(spot.offset)
                if key is not None and key in table:
                    bindings[member] = Value(cell.elem_ty, table[key])
                # 行き先を追えないポインタは束縛しない。値として入れても仕様の
                # 側で `≢ nullptr` と比べられないので、当てられなかったことを
                # 報告するだけにする（README の限界に書いてある）。
                # A pointer whose target is not tracked is left unbound: as a
                # value the spec layer cannot compare it with nullptr, so the
                # clause is reported as not applied instead.
                continue
            bindings[member] = self.load_mem(state, spot, cell.elem_ty)
        return bindings

    def _mark_moved(self, state: State, callee: Func | None, args: list[Value]) -> None:
        """move コンストラクタと move 代入のあと、移動元に印をつける。

        CIR が `func_info<#cir.cxx_ctor<T, move>>` として持っているので、マングル
        名を推測せずに move か copy かが分かる。宣言だけの関数にも付く。移動元は
        規格上「有効だが未規定の状態」になり、事前条件が課されている操作
        （`unique_ptr::operator*` など）は未定義動作になる。
        """
        if callee is None or callee.special not in ("move-ctor", "move-assign"):
            return
        if len(args) < 2 or not isinstance(args[1].expr, Place) or args[1].expr.is_null:
            return
        source = args[1].expr.cell
        state.flags[(source, "moved")] = z3.BoolVal(True)
        # 持っていた資源や個数は移動先へ渡る。移動元については分からなくなる。
        state.counters = {k: v for k, v in state.counters.items() if k[0] != source}
        for name in ("engaged", "valid"):
            state.flags[(source, name)] = z3.BoolVal(False)
        if isinstance(args[0].expr, Place) and not args[0].expr.is_null:
            state.flags[(args[0].expr.cell, "moved")] = z3.BoolVal(False)

    def _libc_copy(self, op: Op, state: State, overlap_allowed: bool):
        header = op.header.strip()
        m = re.search(
            r"cir\.(?:libc\.)?mem(?:cpy|move)\s+(%[\w.]+)\s+bytes\s+from\s+(%[\w.]+)"
            r"(?:\s+align\(\d+\))?\s+to\s+(%[\w.]+)",
            header,
        )
        if m is None:
            raise UnsupportedConstruct(f"読み取れない memcpy: {header}")
        count = self.value_of(state, m.group(1))
        src = self.value_of(state, m.group(2))
        dst = self.value_of(state, m.group(3))
        if not (isinstance(src.expr, Place) and isinstance(dst.expr, Place)):
            raise UnsupportedConstruct("memcpy の引数が記憶域を指していない")

        # ClangIR は memcpy / memmove を呼び出しではなく専用の演算として出すので、
        # マングル名の照合には現れない。報告では契約表と同じ扱いにする。
        name = "memmove" if overlap_allowed else "memcpy"
        self.stdlib_used.append(name)
        # null・寿命・範囲は、ふつうのアクセスと同じ検査にかける。
        for place, role in ((dst.expr, "コピー先"), (src.expr, "コピー元")):
            if not self.check_access(
                state, place, op, f"{name} の{role}", writing=(role == "コピー先")
            ):
                return None
        # コピーする長さは、両方の領域に収まっていなければならない
        # （ISO C 7.26.2.1 / 7.26.2.2）。要素数ではなくバイトで数える。
        length = self._to_offset(self._value_to_bv(count))
        for place, role in ((dst.expr, "コピー先"), (src.expr, "コピー元")):
            limit = self._region_bytes(state, place)
            if limit is None:
                note = (
                    f"memcpy の{role}の大きさ（その型のバイト数）が分からないため、"
                    "長さが収まるかどうかを確かめていない（その型が、この翻訳"
                    "単位で定義されていないことが多い）"
                )
                if note not in self.gaps:
                    self.gaps.append(note)
                continue
            if limit.size() != length.size():
                limit = (
                    z3.Extract(length.size() - 1, 0, limit)
                    if limit.size() > length.size()
                    else z3.ZeroExt(length.size() - limit.size(), limit)
                )
            info = self.cells.get(place.cell)
            if info is None or (info.count is None and (place.cell, "size") not in state.counters):
                # 大きさが分からない領域。契約に `size p` を書けば数えられる。
                self.gaps.append(
                    f"{name} の{role}の大きさが分からないため、"
                    f"長さが収まるかどうかを確かめていない"
                    "（契約に `size p` を書くと確かめられる。`bytes_of p` は大きさを"
                "読むだけで、決めない）"
                )
                continue
            self.require(
                state,
                z3.ULE(length + self._to_offset(place.offset), limit),
                "out-of-bounds",
                f"{name} の長さ（{role}は `{info.name}`）がその領域に収まっている",
                header,
            )

        if not overlap_allowed:
            bytes_ = length
            dst_span = self._bytes_span(dst.expr, bytes_)
            src_span = self._bytes_span(src.expr, bytes_)
            self.require(
                state,
                self._spans_disjoint(dst_span, src_span),
                "overlapping-copy",
                "memcpy のコピー元とコピー先が重なっていない"
                "（重なってよいのは memmove だけ）",
                header,
            )
        # 書き込んだ先の中身は、保守的に分からないことにする。
        target = self.cell_of(dst.expr)
        if target is not None:
            self.forget_cell(state, dst.expr.cell)
            state.init[dst.expr.cell] = z3.K(
                state.init[dst.expr.cell].sort().domain(), z3.BoolVal(True)
            )
        if op.results:
            state.vals[op.results[0]] = dst
        return None

    def _bytes_span(self, place: Place, count):
        """ポインタと、そこからのバイト数を (記憶域, 先頭, 末尾) にほどく。"""
        cell = self.cells.get(place.cell)
        size = self._element_bytes(cell.elem_ty) if cell is not None else 1
        width = count.size()
        elems = z3.UDiv(count + z3.BitVecVal(size - 1, width), z3.BitVecVal(size, width))
        return (place, place.offset, place.offset + elems - z3.BitVecVal(1, width))

    def op_cir_const(self, op: Op, state: State):

        header = op.header
        # 定数の集成体を先に見る。中に `#cir.int<...>` が並ぶので、整数の定数と
        # して読んでしまわないようにする。
        if "#cir.const_record<" in header:
            fields = self._record_fields(header)
            if fields is None:
                raise UnsupportedConstruct(f"読めない定数の集成体: {header.strip()}")
            state.vals[op.results[0]] = Value(
                self.ty(header.rsplit(" : ", 1)[-1].strip()), ConstRecord(fields)
            )
            return None

        m = re.search(r"#cir\.int<(-?\d+)>\s*:\s*(\S+)", header)
        if m:
            ty = self.ty(m.group(2))
            assert isinstance(ty, IntType)
            state.vals[op.results[0]] = Value(ty, z3.BitVecVal(int(m.group(1)), ty.width))
            return None
        if "#true" in header or "#cir.bool<true>" in header:
            state.vals[op.results[0]] = Value(BoolType(), z3.BoolVal(True))
            return None
        if "#false" in header or "#cir.bool<false>" in header:
            state.vals[op.results[0]] = Value(BoolType(), z3.BoolVal(False))
            return None
        m = re.search(r"#cir\.fp<([^>]+)>\s*:\s*(\S+)", header)
        if m:
            ty = self.ty(m.group(2))
            if not isinstance(ty, FloatType):
                raise UnsupportedConstruct(f"浮動小数点定数の型が読めない: {header.strip()}")
            text = m.group(1).strip()
            sort = self.fp_sort(ty)
            if text.lower().startswith("0x"):
                # 大きな値はビットパターンで出る。
                bits = z3.BitVecVal(int(text, 16), ty.width)
                state.vals[op.results[0]] = Value(ty, z3.fpBVToFP(bits, sort))
            else:
                state.vals[op.results[0]] = Value(ty, z3.FPVal(float(text), sort))
            return None
        m = re.search(r"#cir\.ptr<null>\s*:\s*(.+)$", header)
        if m:
            # 関数ポインタの型には空白が入る（`!cir.func<(!s32i) -> !s32i>`）ので、
            # 空白までで切らずに行末まで取る。
            state.vals[op.results[0]] = Value(self.ty(m.group(1).strip()), null_place())
            return None
        raise UnsupportedConstruct(f"未対応の定数: {header.strip()}")

    # ---- 算術 ------------------------------------------------------------

    def _int_operands(self, op: Op, state: State) -> tuple[Value, Value, IntType]:
        a = self.value_of(state, op.operands[0])
        b = self.value_of(state, op.operands[1])
        ty = a.ty
        if not isinstance(ty, IntType):
            raise UnsupportedConstruct(f"整数でない被演算子: {ty}")
        return a, b, ty

    def _arith(self, op: Op, state: State, kind: str):
        a, b, ty = self._int_operands(op, state)
        has_nsw = " nsw" in op.header
        has_nuw = " nuw" in op.header

        x, y = a.expr, b.expr
        if kind == "add":
            result = x + y
            no_over = z3.And(z3.BVAddNoOverflow(x, y, True), z3.BVAddNoUnderflow(x, y))
        elif kind == "sub":
            result = x - y
            no_over = z3.And(z3.BVSubNoOverflow(x, y), z3.BVSubNoUnderflow(x, y, True))
        elif kind == "mul":
            result = x * y
            no_over = z3.And(z3.BVMulNoOverflow(x, y, True), z3.BVMulNoUnderflow(x, y))
        else:  # pragma: no cover
            raise UnsupportedConstruct(kind)

        if ty.signed and has_nsw and self.env.language.signed_overflow_is_ub:
            jp = {"add": "加算", "sub": "減算", "mul": "乗算"}[kind]
            self.require(
                state,
                no_over,
                "signed-overflow",
                f"符号付き整数の{jp}によるオーバーフロー（{ty}）",
                op.header.strip(),
            )
            if self.axioms:
                # 仕様のなかだけで使う関数（数学の整数の上にある）と、この演算の
                # 結果を突き合わせるには、機械の語での計算が数の計算と一致する
                # ことが要る。折り返さないことは、いま証明義務として立てた。
                # 義務が通らなければその関数は反例として報告されるので、通った
                # ときだけ効く仮定として置いてよい（`assert` を仮定に使うのと
                # 同じ扱い）。公理を置かない関数では式を重くしないよう、公理の
                # あるときだけ足す。
                bridge = {
                    "add": lambda p, q: p + q,
                    "sub": lambda p, q: p - q,
                    "mul": lambda p, q: p * q,
                }[kind]
                state.pc.append(
                    z3.BV2Int(result, is_signed=True)
                    == bridge(
                        z3.BV2Int(x, is_signed=True), z3.BV2Int(y, is_signed=True)
                    )
                )
        elif not ty.signed and has_nuw:
            no_u = {
                "add": z3.BVAddNoOverflow(x, y, False),
                "sub": z3.BVSubNoUnderflow(x, y, False),
                "mul": z3.BVMulNoOverflow(x, y, False),
            }[kind]
            self.require(state, no_u, "unsigned-overflow", f"符号なし整数演算 `{kind}` の桁あふれ", op.header.strip())

        state.vals[op.results[0]] = Value(ty, result)
        return None

    def op_cir_add(self, op: Op, state: State):
        return self._arith(op, state, "add")

    def op_cir_sub(self, op: Op, state: State):
        return self._arith(op, state, "sub")

    def op_cir_mul(self, op: Op, state: State):
        return self._arith(op, state, "mul")

    # ---- 浮動小数点 ------------------------------------------------------

    def _fp_operands(self, op: Op, state: State) -> tuple[Value, Value, FloatType]:
        a = self.value_of(state, op.operands[0])
        b = self.value_of(state, op.operands[1])
        if not isinstance(a.ty, FloatType):
            raise UnsupportedConstruct(f"浮動小数点でない被演算子: {a.ty}")
        return a, b, a.ty

    def _fp_arith(self, op: Op, state: State, kind: str):
        a, b, ty = self._fp_operands(op, state)
        rne = z3.RNE()  # 最近接偶数への丸め
        table = {
            "add": lambda: z3.fpAdd(rne, a.expr, b.expr),
            "sub": lambda: z3.fpSub(rne, a.expr, b.expr),
            "mul": lambda: z3.fpMul(rne, a.expr, b.expr),
            "div": lambda: z3.fpDiv(rne, a.expr, b.expr),
            "rem": lambda: z3.fpRem(a.expr, b.expr),
        }
        result = table[kind]()

        if self.check_nan:
            # NaN は未定義動作ではないが、意図しない NaN は誤りであることが多い。
            jp = {
                "add": "加算",
                "sub": "減算",
                "mul": "乗算",
                "div": "除算",
                "rem": "剰余算",
            }[kind]
            self.require(
                state,
                z3.Not(z3.fpIsNaN(result)),
                "nan",
                f"浮動小数点の{jp}の結果が NaN になる",
                op.header.strip(),
            )
            self.require(
                state,
                z3.Not(z3.fpIsInf(result)),
                "fp-overflow",
                "浮動小数点の演算結果が無限大になる",
                op.header.strip(),
            )

        state.vals[op.results[0]] = Value(ty, result)
        return None

    def op_cir_fadd(self, op: Op, state: State):
        return self._fp_arith(op, state, "add")

    def op_cir_fsub(self, op: Op, state: State):
        return self._fp_arith(op, state, "sub")

    def op_cir_fmul(self, op: Op, state: State):
        return self._fp_arith(op, state, "mul")

    def op_cir_fdiv(self, op: Op, state: State):
        return self._fp_arith(op, state, "div")

    def op_cir_frem(self, op: Op, state: State):
        return self._fp_arith(op, state, "rem")

    def op_cir_fneg(self, op: Op, state: State):
        a = self.value_of(state, op.operands[0])
        state.vals[op.results[0]] = Value(a.ty, -a.expr)
        return None

    def _div_like(self, op: Op, state: State, kind: str):
        a, b, ty = self._int_operands(op, state)
        x, y = a.expr, b.expr

        symbol = "/" if kind == "div" else "%"
        self.require(
            state, y != 0, "division-by-zero", f"0 による{'除算' if kind == 'div' else '剰余算'}", op.header.strip()
        )
        if ty.signed:
            self.require(
                state,
                z3.Not(z3.And(x == z3.BitVecVal(ty.min_value, ty.width), y == z3.BitVecVal(-1, ty.width))),
                "signed-overflow",
                f"`{ty.min_value} {symbol} -1` は {ty} で表現できない",
                op.header.strip(),
            )
            result = x / y if kind == "div" else z3.SRem(x, y)
        else:
            result = z3.UDiv(x, y) if kind == "div" else z3.URem(x, y)
        state.vals[op.results[0]] = Value(ty, result)
        return None

    def op_cir_div(self, op: Op, state: State):
        return self._div_like(op, state, "div")

    def op_cir_rem(self, op: Op, state: State):
        return self._div_like(op, state, "rem")

    def op_cir_minus(self, op: Op, state: State):
        a = self.value_of(state, op.operands[0])
        ty = a.ty
        if not isinstance(ty, IntType):
            raise UnsupportedConstruct(f"単項 - の被演算子が整数でない: {ty}")
        if ty.signed and " nsw" in op.header:
            self.require(
                state,
                a.expr != z3.BitVecVal(ty.min_value, ty.width),
                "signed-overflow",
                f"`-({ty.min_value})` は {ty} で表現できない",
                op.header.strip(),
            )
        state.vals[op.results[0]] = Value(ty, -a.expr)
        return None

    def op_cir_plus(self, op: Op, state: State):
        state.vals[op.results[0]] = self.value_of(state, op.operands[0])
        return None

    def _step(self, op: Op, state: State, delta: int):
        a = self.value_of(state, op.operands[0])
        ty = a.ty
        assert isinstance(ty, IntType)
        one = z3.BitVecVal(delta, ty.width)
        if ty.signed and " nsw" in op.header:
            if delta > 0:
                cond = z3.BVAddNoOverflow(a.expr, one, True)
            else:
                cond = z3.BVAddNoUnderflow(a.expr, one)
            self.require(
                state,
                cond,
                "signed-overflow",
                f"{'インクリメント' if delta > 0 else 'デクリメント'}による符号付きオーバーフロー（{ty}）",
                op.header.strip(),
            )
        state.vals[op.results[0]] = Value(ty, a.expr + one)
        return None

    def op_cir_inc(self, op: Op, state: State):
        return self._step(op, state, 1)

    def op_cir_dec(self, op: Op, state: State):
        return self._step(op, state, -1)

    # ---- ビット演算・シフト ----------------------------------------------

    def op_cir_and(self, op: Op, state: State):
        a, b, ty = self._int_operands(op, state)
        state.vals[op.results[0]] = Value(ty, a.expr & b.expr)
        return None

    def op_cir_or(self, op: Op, state: State):
        a, b, ty = self._int_operands(op, state)
        state.vals[op.results[0]] = Value(ty, a.expr | b.expr)
        return None

    def op_cir_xor(self, op: Op, state: State):
        a, b, ty = self._int_operands(op, state)
        state.vals[op.results[0]] = Value(ty, a.expr ^ b.expr)
        return None

    def op_cir_not(self, op: Op, state: State):
        a = self.value_of(state, op.operands[0])
        if isinstance(a.ty, BoolType):
            state.vals[op.results[0]] = Value(BoolType(), z3.Not(self.as_bool(a)))
        else:
            state.vals[op.results[0]] = Value(a.ty, ~a.expr)
        return None

    def op_cir_shift(self, op: Op, state: State):
        left = "left" in op.header.split("(", 1)[1].split(",", 1)[0]
        a = self.value_of(state, op.operands[0])
        b = self.value_of(state, op.operands[1])
        ty = a.ty
        assert isinstance(ty, IntType) and isinstance(b.ty, IntType)

        width = ty.width
        raw = b.expr

        # シフト量の範囲は、幅を揃える前の値で判定する。`int x << (long long)n` で
        # 上位を切り落としてから見ると、2^32 のような値が 0 に化けてしまう。
        if b.ty.signed:
            self.require(
                state, raw >= 0, "shift-amount", "シフト量が負である", op.header.strip()
            )
        self.require(
            state,
            z3.ULT(raw, z3.BitVecVal(width, b.ty.width)),
            "shift-amount",
            f"シフト量が型の幅 {width} 以上である",
            op.header.strip(),
        )

        # 検査のあとで、左辺の幅に合わせる。
        amount = raw
        if b.ty.width < width:
            amount = (
                z3.SignExt(width - b.ty.width, raw)
                if b.ty.signed
                else z3.ZeroExt(width - b.ty.width, raw)
            )
        elif b.ty.width > width:
            amount = z3.Extract(width - 1, 0, raw)

        if left:
            if ty.signed and self.env.language.left_shift_of_negative_is_ub:
                self.require(
                    state,
                    a.expr >= 0,
                    "shift-negative",
                    f"負の値の左シフト（{self.env.language.std} では未定義動作）",
                    op.header.strip(),
                )
            limit = self.env.language.left_shift_overflow_limit
            if ty.signed and limit is not None:
                # a * 2^n が収まるべき範囲。C++11 までは結果の型、C++14 と C++17 は
                # 対応する符号なし型（CWG 1457）、C++20 以降は法 2^N で制限なし。
                wide = z3.SignExt(width, a.expr)
                shifted = wide << z3.SignExt(width, amount)
                if limit == "unsigned":
                    bound = z3.BitVecVal((1 << width) - 1, width * 2)
                    condition = z3.And(shifted >= 0, z3.ULE(shifted, bound))
                    note = f"対応する符号なし型で表現できない（{self.env.language.std}）"
                else:
                    condition = z3.And(
                        shifted <= z3.BitVecVal(ty.max_value, width * 2),
                        shifted >= z3.BitVecVal(ty.min_value, width * 2),
                    )
                    note = f"{ty} で表現できない（{self.env.language.std}）"
                self.require(
                    state,
                    condition,
                    "shift-overflow",
                    f"左シフトの結果が{note}",
                    op.header.strip(),
                )
            result = a.expr << amount
        else:
            result = a.expr >> amount if ty.signed else z3.LShR(a.expr, amount)

        state.vals[op.results[0]] = Value(ty, result)
        return None

    # ---- 比較・変換 ------------------------------------------------------

    def op_cir_cmp(self, op: Op, state: State):

        m = re.search(r"cir\.cmp\s+(\w+)", op.header)
        kind = m.group(1)
        a = self.value_of(state, op.operands[0])
        b = self.value_of(state, op.operands[1])

        if isinstance(a.ty, FloatType):
            x, y = a.expr, b.expr
            table = {
                "lt": z3.fpLT(x, y),
                "le": z3.fpLEQ(x, y),
                "gt": z3.fpGT(x, y),
                "ge": z3.fpGEQ(x, y),
                "eq": z3.fpEQ(x, y),
                "ne": z3.Not(z3.fpEQ(x, y)),
            }
        elif isinstance(a.ty, BoolType):
            x, y = self.as_bool(a), self.as_bool(b)
            table = {"eq": x == y, "ne": x != y}
        elif isinstance(a.ty, PtrType):
            x, y = a.expr, b.expr
            if not (isinstance(x, Place) and isinstance(y, Place)):
                raise UnsupportedConstruct("ポインタ比較の被演算子が場所でない")
            same = z3.BoolVal(x.cell == y.cell)
            table = {
                "eq": z3.And(same, x.offset == y.offset),
                "ne": z3.Or(z3.Not(same), x.offset != y.offset),
            }
        else:
            ty = a.ty
            assert isinstance(ty, IntType)
            x, y = a.expr, b.expr
            if ty.signed:
                table = {
                    "lt": x < y,
                    "le": x <= y,
                    "gt": x > y,
                    "ge": x >= y,
                    "eq": x == y,
                    "ne": x != y,
                }
            else:
                table = {
                    "lt": z3.ULT(x, y),
                    "le": z3.ULE(x, y),
                    "gt": z3.UGT(x, y),
                    "ge": z3.UGE(x, y),
                    "eq": x == y,
                    "ne": x != y,
                }
        if kind not in table:
            raise UnsupportedConstruct(f"未対応の比較 `{kind}`")
        state.vals[op.results[0]] = Value(BoolType(), table[kind])
        return None

    def _check_enum_range(self, op: Op, state: State, value: Value, src_ty: IntType):
        """列挙の値の範囲に収まっているかを確かめる（[expr.static.cast]/10）。

        下敷きの型を指定しない列挙は、列挙子から決まる範囲の外を入れると動作が
        未定義になる。その範囲は ClangIR に残っていないので、抽象構文木から拾って
        位置で突き合わせる（`cirproof/astinfo.py`）。拾えていない場所では、検査が
        増えないだけでいままでと同じになる。
        """
        for cast in self.enum_casts:
            if not cast.covers(op.loc):
                continue
            width = src_ty.width
            lo = z3.BitVecVal(cast.lo, width)
            hi = z3.BitVecVal(cast.hi, width)
            x = value.expr
            if not z3.is_bv(x):
                return
            in_range = (
                z3.And(lo <= x, x <= hi)
                if src_ty.signed
                else z3.And(z3.ULE(lo, x), z3.ULE(x, hi))
            )
            self.require(
                state,
                in_range,
                "enum-range",
                f"列挙 {cast.enum_name} の範囲 {cast.lo}..{cast.hi} の外の値を"
                f"入れている",
                op.header.strip(),
            )
            return

    def op_cir_cast(self, op: Op, state: State):

        m = re.search(
            r"cir\.cast\s+(\w+)\s+(%[\w.]+)\s*:\s*(.+?)\s*->\s*(.+?)\s*$", op.header.strip()
        )
        if m is None:
            raise UnsupportedConstruct(f"読み取れない cast: {op.header.strip()}")
        kind, _, src_text, dst_text = m.groups()
        src_ty = self.ty(src_text)
        dst_ty = self.ty(dst_text)
        value = self.value_of(state, op.operands[0])

        if kind == "int_to_ptr":
            # メンバ関数ポインタは、関数の番地を整数で持ったまま運ばれてくる。
            # 割り当てた番地と一致すれば、その関数への参照に引き戻す。
            simplified = z3.simplify(value.expr) if z3.is_bv(value.expr) else None
            if simplified is not None and z3.is_bv_value(simplified):
                address = simplified.as_long()
                if address == 0:
                    # null のメンバ関数ポインタ。呼べば未定義動作になる。
                    state.vals[op.results[0]] = Value(dst_ty, null_place())
                    return None
                symbol = self._address_fn.get(address)
                if symbol is not None:
                    state.vals[op.results[0]] = Value(dst_ty, FunctionRef(symbol))
                    return None
            raise UnsupportedConstruct(
                f"整数からポインタへの変換には対応していない: {op.header.strip()}"
            )

        if kind == "integral":
            assert isinstance(src_ty, IntType) and isinstance(dst_ty, IntType)
            x = value.expr
            if dst_ty.width > src_ty.width:
                x = z3.SignExt(dst_ty.width - src_ty.width, x) if src_ty.signed else z3.ZeroExt(dst_ty.width - src_ty.width, x)
            elif dst_ty.width < src_ty.width:
                x = z3.Extract(dst_ty.width - 1, 0, x)
            self._check_enum_range(op, state, value, src_ty)
            state.vals[op.results[0]] = Value(dst_ty, x)
            return None

        if kind == "floating":
            assert isinstance(dst_ty, FloatType)
            state.vals[op.results[0]] = Value(
                dst_ty, z3.fpFPToFP(z3.RNE(), value.expr, self.fp_sort(dst_ty))
            )
            return None

        if kind == "float_to_int":
            # 切り捨てた値が収まらなければ未定義動作（[conv.fpint]/1）。
            assert isinstance(src_ty, FloatType) and isinstance(dst_ty, IntType)
            x = value.expr
            self.require(
                state,
                z3.Not(z3.fpIsNaN(x)),
                "float-cast",
                f"NaN を {dst_ty} へ変換している",
                op.header.strip(),
            )
            self.require(
                state,
                z3.Not(z3.fpIsInf(x)),
                "float-cast",
                f"無限大を {dst_ty} へ変換している",
                op.header.strip(),
            )
            sort = self.fp_sort(src_ty)
            upper = z3.FPVal(float(dst_ty.max_value) + 1.0, sort)
            lower = z3.FPVal(float(dst_ty.min_value) - 1.0, sort)
            self.require(
                state,
                z3.Or(
                    z3.fpIsNaN(x),
                    z3.And(z3.fpGT(x, lower), z3.fpLT(x, upper)),
                ),
                "float-cast",
                f"{dst_ty} で表せない値を変換している",
                op.header.strip(),
            )
            converted = (
                z3.fpToSBV(z3.RTZ(), x, z3.BitVecSort(dst_ty.width))
                if dst_ty.signed
                else z3.fpToUBV(z3.RTZ(), x, z3.BitVecSort(dst_ty.width))
            )
            state.vals[op.results[0]] = Value(dst_ty, converted)
            return None

        if kind == "int_to_float":
            # 整数から浮動小数点への変換は未定義動作にならない（最近接への丸め）。
            assert isinstance(src_ty, IntType) and isinstance(dst_ty, FloatType)
            sort = self.fp_sort(dst_ty)
            converted = (
                z3.fpSignedToFP(z3.RNE(), value.expr, sort)
                if src_ty.signed
                else z3.fpUnsignedToFP(z3.RNE(), value.expr, sort)
            )
            state.vals[op.results[0]] = Value(dst_ty, converted)
            return None

        if kind == "float_to_bool":
            state.vals[op.results[0]] = Value(
                BoolType(), z3.Not(z3.fpIsZero(value.expr))
            )
            return None

        if kind == "bool_to_float":
            assert isinstance(dst_ty, FloatType)
            sort = self.fp_sort(dst_ty)
            state.vals[op.results[0]] = Value(
                dst_ty,
                z3.If(self.as_bool(value), z3.FPVal(1.0, sort), z3.FPVal(0.0, sort)),
            )
            return None

        if kind == "ptr_to_bool":
            # `if (p)` の形。null 検査のいちばん普通の書き方なので、これが
            # 通らないと「null を弾いてから使う」コードが検証できない。
            if not isinstance(value.expr, Place):
                raise UnsupportedConstruct("真偽値へ変換する先がポインタでない")
            state.vals[op.results[0]] = Value(
                BoolType(), z3.BoolVal(not value.expr.is_null)
            )
            return None

        if kind == "int_to_bool":
            state.vals[op.results[0]] = Value(BoolType(), value.expr != 0)
            return None

        if kind == "bool_to_int":
            assert isinstance(dst_ty, IntType)
            state.vals[op.results[0]] = Value(
                dst_ty,
                z3.If(self.as_bool(value), z3.BitVecVal(1, dst_ty.width), z3.BitVecVal(0, dst_ty.width)),
            )
            return None

        if kind in ("bitcast", "array_to_ptrdecay"):
            if (
                isinstance(value.expr, Place)
                and not value.expr.is_null
                and value.expr.cell in self.cells
                and isinstance(dst_ty, PtrType)
            ):
                # operator new は void* を返す。指す型が定まったところで、
                # その記憶域に値を置けるようにする。
                cell = self.cell_of(value.expr)
                if cell is None:
                    state.vals[op.results[0]] = Value(dst_ty, value.expr)
                    return None
                if isinstance(cell.elem_ty, (VoidType, OpaqueType)) and not isinstance(
                    dst_ty.pointee, (VoidType, OpaqueType)
                ):
                    cell.elem_ty = dst_ty.pointee
                    # `new T[n]` は確保するバイト数しか渡してこない。要素型が
                    # 定まったところで要素数に直すと、範囲外の添字を検査できる。
                    if cell.count is None and cell.alloc_bytes is not None:
                        width = self._element_bytes(cell.elem_ty)
                        if width > 0 and cell.alloc_bytes % width == 0:
                            cell.count = cell.alloc_bytes // width
                            cell.is_array = True
                if value.expr.cell not in state.data:
                    try:
                        sort = self.bv_sort(cell.elem_ty)
                    except UnsupportedConstruct:
                        sort = None
                    if sort is not None:
                        state.data[value.expr.cell] = z3.Array(
                            self.fresh(f"mem.{cell.name}"), IDX, sort
                        )
            state.vals[op.results[0]] = Value(dst_ty, value.expr)
            # 仮想呼び出しの印は、型を読み替えても消えない。
            if op.operands[0] in self._vtable_data:
                self._vtable_data.add(op.results[0])
            if op.operands[0] in self._virtual_targets:
                self._virtual_targets.add(op.results[0])
            if op.operands[0] in self._vptr_static:
                self._vptr_static[op.results[0]] = self._vptr_static[op.operands[0]]
            return None

        raise UnsupportedConstruct(f"未対応の cast 種別 `{kind}`")

    # ---- ポインタ --------------------------------------------------------

    @staticmethod
    def _elements_in(ty: Type) -> int:
        """その型が占める、いちばん内側の要素の個数。"""
        total = 1
        while isinstance(ty, ArrayType):
            total *= max(1, ty.count)
            ty = ty.element
        return total

    @staticmethod
    def _flatten_array(ty: Type) -> tuple[Type, int]:
        """入れ子の配列を平らにして、(いちばん内側の要素型, 総要素数) を返す。

        `int a[2][3]` は `!cir.array<!cir.array<!s32i x 3> x 2>` として現れる。
        外側の個数だけを記憶域の要素数にすると、内側の寸法が落ちて `a[1][2]`
        のような範囲内のアクセスまで範囲外と報告してしまう。
        """
        count = 1
        while isinstance(ty, ArrayType):
            count *= max(1, ty.count)
            ty = ty.element
        return ty, count

    def _strided_place(self, op: Op, state: State) -> tuple[Value, Place]:
        base = self.value_of(state, op.operands[0])
        idx = self.value_of(state, op.operands[1])
        place = base.expr
        if not isinstance(place, Place):
            if op.operands[0] in self._vptr_static or isinstance(base.expr, Opaque):
                # 仮想基底への変換は、仮想関数表に置かれた「基底までの差」を
                # 読んでから `this` に足す形になる。表の中身を記憶域として
                # 持っていないので、ここは追えない。
                raise UnsupportedConstruct(
                    "仮想基底の位置を仮想関数表から読む形には対応していない"
                )
            raise UnsupportedConstruct(
                f"ポインタでない値からポインタ演算をしている: {op.header.strip()}"
            )
        off = idx.expr
        if isinstance(idx.ty, IntType) and idx.ty.width < 64:
            off = (
                z3.SignExt(64 - idx.ty.width, off)
                if idx.ty.signed
                else z3.ZeroExt(64 - idx.ty.width, off)
            )
        # 入れ子の配列は平らな記憶域として持っているので、添字は要素型が
        # 占める要素数ぶんだけ進める。`a[i][j]` のオフセットは `i*3 + j`。
        if isinstance(base.ty, PtrType) and isinstance(base.ty.pointee, ArrayType):
            stride = self._elements_in(base.ty.pointee.element)
            if stride != 1:
                off = off * z3.BitVecVal(stride, 64)
        unit = self._stride_unit(base, place)
        return base, Place(
            place.cell,
            place.offset + off,
            place.origin,
            place.version,
            place.extent,
            unit,
        )

    def _stride_unit(self, base: Value, place: Place) -> int | None:
        """このポインタ演算の 1 歩が何バイトになるかを決める。

        指している型が記憶域の要素と同じ大きさなら、いままでどおり要素ひとつ分
        として数える。`char*` に読み替えてから進めた場合のように小さいときは、
        その大きさをバイト数として覚えておく。あとで要素の型として読み書きする
        ときに、境界に乗っているかを確かめられる。
        """
        if place.unit is not None:
            return place.unit
        cell = self.cells.get(place.cell)
        if cell is None or not isinstance(base.ty, PtrType):
            return None
        pointee = base.ty.pointee
        if isinstance(pointee, (ArrayType, OpaqueType)):
            return None
        try:
            pointee_bytes = self._element_bytes(pointee)
            cell_bytes = self._element_bytes(cell.elem_ty)
        except (UnsupportedConstruct, AttributeError, TypeError):
            return None
        if pointee_bytes < 1 or cell_bytes < 1 or pointee_bytes == cell_bytes:
            return None
        return pointee_bytes

    def op_cir_ptr_stride(self, op: Op, state: State):
        """ポインタ演算。

        規格では、配列の要素か、その末尾のひとつ先までしかポインタを作れない。
        その外側を作ること自体が未定義動作なので、参照外しを待たずに確かめる。
        """
        # vptr からの移動は、仮想関数表の中の位置を指している。仮想関数を指す
        # メンバ関数ポインタがこの形で現れるので、ここで行き先に直す。
        if len(op.operands) >= 2 and op.operands[0] in self._vptr_static:
            resolved = self._virtual_from_table(op, state)
            if resolved is not None:
                return resolved

        base, moved = self._strided_place(op, state)
        cell = self.cells.get(moved.cell)
        limit = None if moved.is_null else self.element_count(state, moved.cell)
        if cell is not None and limit is not None:
            bound, described = limit
            if moved.extent is not None:
                # 多次元配列の中で進めている。内側の配列の末尾のひとつ先までしか
                # ポインタを作れない。
                start, count = moved.extent
                self.require(
                    state,
                    z3.And(
                        z3.UGE(moved.offset, z3.BitVecVal(start, 64)),
                        z3.ULE(moved.offset, z3.BitVecVal(start + count, 64)),
                    ),
                    "pointer-range",
                    f"`{cell.name}` の内側の配列（要素数 {count}）の範囲を越えた"
                    "ポインタを作っている",
                    op.header.strip(),
                )
                state.vals[op.results[0]] = Value(base.ty, moved)
                return None
            # バイト列として進めているなら、添字はバイトを数えている。
            # オブジェクトはその大きさだけのバイトの並びとして触れてよい。
            pointee = base.ty.pointee if isinstance(base.ty, PtrType) else None
            if isinstance(pointee, IntType) and pointee.width == 8:
                size = self._element_bytes(cell.elem_ty)
                if size > 1:
                    bound = bound * z3.BitVecVal(size, 64)
                    described = f"{described} × {size} バイト"
            self.require(
                state,
                z3.And(z3.UGE(moved.offset, z3.BitVecVal(0, 64)), z3.ULE(moved.offset, bound)),
                "pointer-range",
                f"`{cell.name}`（要素数 {described}）の範囲を越えたポインタを作っている",
                op.header.strip(),
            )
        state.vals[op.results[0]] = Value(base.ty, moved)
        return None

    def _virtual_from_table(self, op: Op, state: State):
        """vptr と、表の中のバイト位置から、呼び出しの行き先を引く。

        行き先は静的な型の表から引く。動的な型は分からないので、**基底に
        書かれた契約**だけで呼び出しを要約する（仮想呼び出しと同じ扱い）。
        """
        record = self._vptr_static.get(op.operands[0])
        offset = self._vtable_byte_offset.get(op.operands[1])
        if offset is None:
            value = state.vals.get(op.operands[1])
            if value is None or not z3.is_bv(value.expr):
                return None
            simplified = z3.simplify(value.expr)
            if not z3.is_bv_value(simplified):
                return None
            # 表の手前を指す差は負の値で来る。ビットベクタをそのまま整数に
            # すると大きな正の値になるので、符号付きで読む。
            offset = simplified.as_signed_long()
        entries = self.vtables.get(record or "", [])
        width = self.env.target.pointer_width // 8
        if offset % width != 0 or not op.results:
            return None
        index = offset // width
        if index < 0:
            # 表の、呼び出し位置より手前。仮想基底までの差がここに置かれる
            # （Itanium ABI）。読み出したときに答えられるよう、印を付ける。
            self._vtable_data.add(op.results[0])
            state.vals[op.results[0]] = Value(
                PtrType(IntType(True, 64)), Opaque()
            )
            return [state]
        if index >= len(entries):
            return None
        state.vals[op.results[0]] = Value(
            PtrType(OpaqueType("!cir.func")), FunctionRef(entries[index])
        )
        self._virtual_targets.add(op.results[0])
        return [state]

    def op_cir_get_element(self, op: Op, state: State):
        # 添字アクセスの範囲は、読み書きのところで確かめる。
        base, moved = self._strided_place(op, state)
        result_ty = base.ty
        if isinstance(base.ty, PtrType) and isinstance(base.ty.pointee, ArrayType):
            # 次元ごとに添字を確かめる。平らにした記憶域の端だけを見ると、
            # `int a[2][3]` の `a[0][5]` のように、内側の寸法を越えて隣の行へ
            # はみ出すアクセスを見逃す。
            dimension = base.ty.pointee.count
            owner = None if moved.is_null else self.cells.get(moved.cell)
            if owner is not None:
                raw = self._offset_of(self.value_of(state, op.operands[1]).expr)
                self.require(
                    state,
                    z3.ULT(raw, z3.BitVecVal(dimension, 64)),
                    "out-of-bounds",
                    f"`{owner.name}` の添字が、この次元の"
                    f"要素数 {dimension} を越えている",
                    op.header.strip(),
                )
            result_ty = PtrType(base.ty.pointee.element)
            if not isinstance(base.ty.pointee.element, ArrayType):
                # いちばん内側の配列に入った。ここから進めるときは、この配列の
                # 中に収まっていなければならない。
                start = self._offset_key(base.expr.offset) if isinstance(base.expr, Place) else None
                if start is not None:
                    moved = replace(moved, extent=(start, dimension))
        state.vals[op.results[0]] = Value(result_ty, moved)
        return None

    def op_cir_copy(self, op: Op, state: State):
        """オブジェクトの一括コピー。

        集成体の初期化は、定数をグローバルに置いてそこからコピーする形で現れる。
        初期値が読めればそのまま写し、読めなければ中身を未知にして初期化済みと
        だけ記録する（安全側）。
        """
        m = re.search(
            r"cir\.copy\s+(%[\w.]+)(?:\s+align\(\d+\))?\s+to\s+(%[\w.]+)", op.header
        )
        if m is None:
            raise UnsupportedConstruct(f"読み取れない copy: {op.header.strip()}")
        source = self.value_of(state, m.group(1))
        target = self.value_of(state, m.group(2))
        if not isinstance(target.expr, Place) or target.expr.is_null:
            raise UnsupportedConstruct("コピー先がオブジェクトを指していない")
        if not self.check_access(state, target.expr, op, "コピー先", writing=True):
            return None
        self.check_bounds(state, target.expr, op)
        if isinstance(source.expr, Place) and not source.expr.is_null:
            if not self.check_access(state, source.expr, op, "コピー元"):
                return None
            self.check_bounds(state, source.expr, op)

        # 定数のグローバルから写したなら、その中身を控えておく。名前の無い
        # 集成体（メンバ関数ポインタ）は記憶域の側に並べても読み戻せない。
        if isinstance(source.expr, Place) and not source.expr.is_null:
            origin = self.cell_of(source.expr)
            declared = (
                self.module.globals.get(origin.name) if origin is not None else None
            )
            if declared is not None:
                fields = self._record_fields(declared.init_text)
                if fields is not None:
                    state.const_record[target.expr.cell] = fields

        members = self._constant_member_values(source)
        if members is not None:
            self._write_constant_members(state, target.expr, members)
            return None

        values = self._constant_initialiser(source)
        if values is None and isinstance(source.expr, Place) and not source.expr.is_null:
            # 定数ではなく、追えているオブジェクトどうしのコピー。値渡しの実引数
            # は、いったん一時オブジェクトへ写してから渡す形で現れるので、ここを
            # 写さないと呼び出し先の契約が実引数の中身を読めない。
            if self._copy_object(state, target.expr, source.expr):
                return None

        cell = self.cell_of(target.expr)
        if values is not None and cell is not None and target.expr.cell in state.data:
            array = state.data[target.expr.cell]
            for index, number in enumerate(values):
                array = z3.Store(
                    array,
                    z3.BitVecVal(index, 64),
                    z3.BitVecVal(number, self.bv_sort(cell.elem_ty).size()),
                )
            state.data[target.expr.cell] = array
            # 写した中身に 0 があれば、そこが C の文字列の終端である。`char
            # buf[8] = "abc"` のように、局所の配列をリテラルで初期化する形で要る。
            if isinstance(cell.elem_ty, IntType) and cell.elem_ty.width == 8:
                if 0 in values:
                    state.counters[(target.expr.cell, NUL_INDEX)] = z3.BitVecVal(
                        values.index(0), self.spec_width
                    )
                elif cell.count == len(values):
                    # 写した中身が列を埋め切っていて、そのどこにも 0 が無い。
                    # この列の中に終端は無いということである。捨ててしまうと、
                    # 終端まで読む関数へ渡しても何も言えない。
                    state.counters.pop((target.expr.cell, NUL_INDEX), None)
                    nul = self.object_counter(state, target.expr.cell, NUL_INDEX)
                    state.pc.append(
                        nul >= z3.BitVecVal(len(values), self.spec_width)
                    )
                else:
                    state.counters.pop((target.expr.cell, NUL_INDEX), None)
        elif target.expr.cell in state.data:
            cell_info = self.cells[target.expr.cell]
            state.data[target.expr.cell] = z3.Array(
                self.fresh(f"mem.{cell_info.name}"), IDX, state.data[target.expr.cell].range()
            )
        state.touched.add(target.expr.cell)
        state.init[target.expr.cell] = z3.K(IDX, z3.BoolVal(True))
        for member in self.with_members({target.expr.cell}) - {target.expr.cell}:
            state.init[member] = z3.K(IDX, z3.BoolVal(True))
        return None

    def op_cir_libc_memset(self, op: Op, state: State):
        """記憶域をひとつのバイトで埋める。

        `new T()` のような値初期化は、`cir.libc.memset` で 0 を書く形で現れる。
        0 で埋めたなら中身が分かるので、そのまま 0 を入れる。ほかの値なら
        要素の幅と一致しないことがあるので、中身を未知にして初期化済みとだけ
        記録する（安全側）。
        """
        m = re.search(
            r"cir\.libc\.memset\s+(%[\w.]+)\s+bytes\s+at\s+(%[\w.]+)"
            r"(?:\s+align\(\d+\))?\s+to\s+(%[\w.]+)",
            op.header,
        )
        if m is None:
            raise UnsupportedConstruct(f"読み取れない memset: {op.header.strip()}")
        target = self.value_of(state, m.group(2))
        if not isinstance(target.expr, Place) or target.expr.is_null:
            raise UnsupportedConstruct("memset の書き込み先がオブジェクトを指していない")
        self.check_access(state, target.expr, op, "書き込み", writing=True)

        # 埋める長さが領域に収まっていること。`check_access` が見るのは書き始め
        # の位置だけなので、長さを別に確かめないと `memset(a, 0, 100)` が 8 バイト
        # の配列で通ってしまう。memcpy と同じ数え方をする。
        length = self._to_offset(self._value_to_bv(self.value_of(state, m.group(1))))
        limit = self._region_bytes(state, target.expr)
        if limit is None:
            note = (
                "memset の書き込み先の大きさ（その型のバイト数）が分からないため、"
                "長さが収まるかどうかを確かめていない（その型が、この翻訳単位で"
                "定義されていないことが多い）"
            )
            if note not in self.gaps:
                self.gaps.append(note)
            return None
        if limit.size() != length.size():
            limit = (
                z3.Extract(length.size() - 1, 0, limit)
                if limit.size() > length.size()
                else z3.ZeroExt(length.size() - limit.size(), limit)
            )
        info = self.cells.get(target.expr.cell)
        if info is not None and (
            info.count is not None or (target.expr.cell, "size") in state.counters
        ):
            self.require(
                state,
                z3.ULE(length + self._to_offset(target.expr.offset), limit),
                "out-of-bounds",
                f"memset の長さが `{info.name}` の領域に収まっている",
                op.header.strip(),
            )
        else:
            note = (
                "memset の書き込み先の大きさが分からないため、長さが収まるか"
                "どうかを確かめていない（契約に `size p` を書くと確かめられる）"
            )
            if note not in self.gaps:
                self.gaps.append(note)

        filler = self.value_of(state, m.group(3))
        zeroed = (
            isinstance(filler.expr, z3.BitVecNumRef) and filler.expr.as_long() == 0
        )
        cell = target.expr.cell
        # 埋めたら、終端の位置は当てにできない。0 で埋めたなら埋めた先頭が終端に
        # なり、ほかの値ならその範囲に終端は無いが、範囲の先に残っているかも
        # しれない。どちらも「分からない」に倒すほうが安全である。
        state.counters.pop((cell, NUL_INDEX), None)
        if cell in state.data:
            range_sort = state.data[cell].range()
            if zeroed:
                state.data[cell] = z3.K(IDX, z3.BitVecVal(0, range_sort.size()))
            else:
                name = self.cells[cell].name if cell in self.cells else str(cell)
                state.data[cell] = z3.Array(
                    self.fresh(f"mem.{name}"), IDX, range_sort
                )
        for member in self.with_members({cell}):
            state.init[member] = z3.K(IDX, z3.BoolVal(True))
            state.touched.add(member)
            state.counters.pop((member, NUL_INDEX), None)
            if zeroed and member in state.data:
                state.data[member] = z3.K(
                    IDX, z3.BitVecVal(0, state.data[member].range().size())
                )
        return None

    def _write_constant_members(
        self, state: State, place: Place, values: list[list[int]]
    ) -> None:
        """集成体の定数初期値を、メンバの記憶域へ順に書き込む。

        メンバは親とは別の記憶域として持っているので、親の配列へ並べても読めない。
        並び順は控えてある並び（`member_layout`）から引く。メンバが配列なら、その
        記憶域の添字 0 から順に並べる。
        """
        parent = self.cells.get(place.cell)
        names: dict[int, str] = {}
        if parent is not None:
            for (record, name), (index, _) in self.member_layout.items():
                if record == str(parent.declared_ty or parent.elem_ty):
                    names[index] = name
        wrote_all = len(names) >= len(values)
        for index, numbers in enumerate(values):
            name = names.get(index)
            if name is None:
                wrote_all = False
                continue
            cell = self.member_cell_for(state, place, name)
            if cell is None:
                wrote_all = False
                continue
            info = self.cells[cell]
            try:
                sort = self.bv_sort(info.elem_ty)
            except UnsupportedConstruct:
                wrote_all = False
                continue
            if info.count is not None and len(numbers) > info.count:
                wrote_all = False
                continue
            if cell in state.data:
                array = state.data[cell]
                for at, number in enumerate(numbers):
                    array = z3.Store(
                        array,
                        z3.BitVecVal(at, 64),
                        z3.BitVecVal(number, sort.size()),
                    )
                state.data[cell] = array
                state.counters.pop((cell, NUL_INDEX), None)
            state.init[cell] = z3.K(IDX, z3.BoolVal(True))
            state.touched.add(cell)
        if not wrote_all:
            # 読み切れなかったメンバは未知のまま。初期化済みだとだけ記録する。
            for member in self.with_members({place.cell}):
                state.init[member] = z3.K(IDX, z3.BoolVal(True))
        state.init[place.cell] = z3.K(IDX, z3.BoolVal(True))

    def _fill_constant_cell(self, state: State, cell: int, init_text: str) -> None:
        """定数の初期値を記憶域へ書き入れる。読めなければ何もしない。"""
        values = self._constant_bytes(init_text)
        if not values:
            return
        info = self.cells.get(cell)
        if info is None or not isinstance(info.elem_ty, IntType):
            return
        if "trailing_zeros" in init_text and info.count is not None:
            # 残りは 0 で埋まる。文字列リテラルの NUL 終端がこれにあたる。
            # 初期値の表記には全体の大きさが入っていないので、記憶域の要素数を
            # そのまま使う。
            values = values + [0] * max(0, info.count - len(values))
        width = info.elem_ty.width
        for index, value in enumerate(values):
            if info.count is not None and index >= info.count:
                break
            self.store_mem(
                state,
                Place(cell, z3.BitVecVal(index, 64)),
                Value(info.elem_ty, z3.BitVecVal(value, width)),
            )
        # 最初の 0 の位置を控える。書き込みで捨てられるので、書き終えたあとに
        # 置く。C の文字列の長さは、この位置そのものである。
        if width == 8 and 0 in values:
            state.counters[(cell, NUL_INDEX)] = z3.BitVecVal(
                values.index(0), self.spec_width
            )
        elif width == 8 and values:
            info = self.cells.get(cell)
            if info is not None and info.count == len(values):
                # 初期値が列を埋め切っていて、そのどこにも 0 が無い。この列の
                # 中に終端は無いということである。控えておかないと、終端まで
                # 読む関数（`strlen` など）に渡しても何も言えない。
                nul = self.object_counter(state, cell, NUL_INDEX)
                state.pc.append(
                    nul >= z3.BitVecVal(len(values), self.spec_width)
                )

    @staticmethod
    def _constant_bytes(init_text: str) -> list[int]:
        """`#cir.const_array<…>` の中身を数の並びに直す。

        文字列リテラルは `#cir.const_array<"abc" : !cir.array<!s8i x 3>,
        trailing_zeros>` のように現れる。`trailing_zeros` は残りが 0 で埋まる
        ことを表すが、全体の大きさはこの表記に入っていないので、埋めるのは
        呼び出し元が記憶域の要素数を見て行う。数の並びは `#cir.int<N>` が並ぶ
        形になる。
        """
        if "const_array" not in init_text:
            return []
        text = re.search(r'const_array<"((?:[^"\\]|\\.)*)"', init_text)
        if text is not None:
            raw = text.group(1)
            body = raw.encode("utf-8", "surrogateescape").decode("unicode_escape")
            return [ord(ch) & 0xFF for ch in body]
        return [int(number) for number in re.findall(r"#cir\.int<(-?\d+)>", init_text)]

    def _constant_initialiser(self, source: Value) -> list[int] | None:
        """コピー元がグローバル定数なら、その初期値を並べて返す。

        文字列リテラルは `#cir.const_array<"abc" : …, trailing_zeros>` の形で、
        数の並びは `#cir.int<N>` が並ぶ形になる。どちらも同じ読み取りで扱う。
        `trailing_zeros` のぶんは、コピー元の要素数まで 0 で埋める。
        """
        if not isinstance(source.expr, Place):
            return None
        info = self.cell_of(source.expr)
        if info is None:
            return None
        declared = self.module.globals.get(info.name)
        if declared is None or "const_array" not in declared.init_text:
            return None
        values = self._constant_bytes(declared.init_text)
        if "trailing_zeros" in declared.init_text and info.count is not None:
            values = values + [0] * max(0, info.count - len(values))
        return values

    def _copy_object(self, state: State, target: Place, source: Place) -> bool:
        """オブジェクトを丸ごと写す。写せたら True。

        メンバは親とは別の記憶域として持っているので、メンバごとに名前で対応を
        とって写す。写せないメンバが 1 つでもあれば、中途半端な状態を残さない
        ように False を返し、呼び出し元が「中身は未知、初期化済み」として扱う。
        """
        info = self.cells.get(source.cell)
        if info is None or source.cell in state.dead:
            return False
        record = str(info.declared_ty or info.elem_ty)
        names = [name for (owner, name) in self.member_layout if owner == record]
        if not names:
            # メンバの並びが分からない。親の記憶域だけで表せるならそれを写す。
            if source.cell in state.data and target.cell in state.data:
                if state.data[source.cell].range() != state.data[target.cell].range():
                    return False
                state.data[target.cell] = state.data[source.cell]
                state.init[target.cell] = state.init[source.cell]
                state.touched.add(target.cell)
                return True
            return False
        for name in names:
            src = self.member_cell_for(state, source, name)
            dst = self.member_cell_for(state, target, name)
            if src is None or dst is None:
                return False
            if src in state.ptr_data:
                state.ptr_data[dst] = dict(state.ptr_data[src])
            if src in state.fn_data:
                state.fn_data[dst] = dict(state.fn_data[src])
            elif src in state.data and dst in state.data:
                if state.data[src].range() != state.data[dst].range():
                    return False
                state.data[dst] = state.data[src]
            else:
                return False
            state.init[dst] = state.init.get(src, z3.K(IDX, z3.BoolVal(True)))
            state.touched.add(dst)
        state.init[target.cell] = z3.K(IDX, z3.BoolVal(True))
        state.touched.add(target.cell)
        return True

    @staticmethod
    def _split_initialiser(text: str) -> list[str]:
        """集成体の定数の、メンバごとの表記に分ける。入れ子の深さを見る。"""
        out: list[str] = []
        depth = 0
        current = ""
        for ch in text:
            if ch in "<[{(":
                depth += 1
            elif ch in ">]})":
                depth -= 1
            if ch == "," and depth == 0:
                out.append(current.strip())
                current = ""
                continue
            current += ch
        if current.strip():
            out.append(current.strip())
        return out

    def _constant_member_values(self, source: Value) -> list[list[int]] | None:
        """コピー元が集成体の定数なら、メンバごとの初期値を構造のまま返す。

        配列のメンバを持つ集成体（`struct Box { int data_[4]; }`）では、メンバ 1 つ
        に値が並ぶ。整数を平らに並べて数えると、メンバの並びとずれる。
        """
        if not isinstance(source.expr, Place):
            return None
        info = self.cell_of(source.expr)
        if info is None:
            return None
        declared = self.module.globals.get(info.name)
        if declared is None:
            return None
        m = re.search(r"#cir\.const_record<\{(.*)\}>", declared.init_text, re.S)
        if m is None:
            return None
        out: list[list[int]] = []
        for piece in self._split_initialiser(m.group(1)):
            if "const_record" in piece:
                # 入れ子の集成体。メンバの記憶域も入れ子になるので、ここでは
                # 読まずに未知として扱う（安全側）。
                return None
            if "const_array" in piece:
                out.append([int(n) for n in re.findall(r"#cir\.int<(-?\d+)>", piece)])
                continue
            found = re.findall(r"#cir\.int<(-?\d+)>", piece)
            if len(found) == 1:
                out.append([int(found[0])])
            elif "#cir.zero" in piece or "#cir.int<0>" in piece:
                out.append([0])
            else:
                return None
        return out

    def function_address(self, symbol: str) -> int:
        """関数に整数の番地を割り当てる。関数の番地は偶数である。

        Itanium ABI のメンバ関数ポインタは、低い 1 ビットが立っていれば仮想
        関数の表の添字、立っていなければ関数そのものの番地を意味する。実際の
        関数の番地は 2 の倍数に整列しているので、偶数を割り当てる。
        """
        known = self._fn_address.get(symbol)
        if known is not None:
            return known
        address = 8 * (len(self._fn_address) + 1)
        self._fn_address[symbol] = address
        self._address_fn[address] = symbol
        return address

    def op_cir_extract_member(self, op: Op, state: State):
        """定数の集成体から、メンバの値を取り出す。

        メンバ関数ポインタがこの形で現れる。`&Counter::get` は {関数の番地, 0}
        という定数の組になり、AArch64 では調整の低い 1 ビットで仮想かどうかを
        振り分ける。
        """
        m = re.search(
            r"cir\.extract_member\s+(%[\w.]+)\[(\d+)\].*->\s*(.+?)\s*$",
            op.header.strip(),
        )
        if m is None:
            raise UnsupportedConstruct(f"読み取れない extract_member: {op.header.strip()}")
        index = int(m.group(2))
        ty = self.ty(m.group(3))
        fields = self._record_fields_of(state, state.vals.get(m.group(1)))
        if fields is None or index >= len(fields):
            raise UnsupportedConstruct(
                f"中身の分からない集成体からメンバを取り出している: {op.header.strip()}"
            )
        # 仮想関数を指すメンバ関数ポインタは、`this` から仮想関数表を生のバイト
        # 列として辿る形になる。番地ではなく表の中の位置が入っているので、
        # 取り出した値を「表の何バイト目か」として覚えておく。
        if len(fields) == 2 and isinstance(fields[1], int) and fields[1] % 2 == 1:
            if index == 0 and isinstance(fields[0], int):
                self._vtable_byte_offset[op.results[0]] = fields[0]
        value = fields[index]
        if isinstance(value, str):
            # 関数そのもの。番地として置き、`int_to_ptr` で引き戻す。
            value = self.function_address(value)
        if not isinstance(ty, IntType):
            raise UnsupportedConstruct(f"メンバの型が整数でない: {op.header.strip()}")
        state.vals[op.results[0]] = Value(ty, z3.BitVecVal(value, ty.width))
        return None

    def _record_fields(self, text: str) -> tuple | None:
        """`#cir.const_record<{...}>` のメンバごとの中身。

        整数はそのまま、関数への参照は記号名で返す。読めないものが 1 つでも
        あれば None を返し、中身の分からない集成体として扱う。
        """
        m = re.search(r"#cir\.const_record<\{(.*)\}>", text, re.S)
        if m is None:
            return None
        out: list[int | str] = []
        for piece in self._split_initialiser(m.group(1)):
            view = re.search(r"#cir\.global_view<@([\w.$]+)>", piece)
            if view is not None:
                if view.group(1) not in self.module.funcs:
                    return None
                out.append(view.group(1))
                continue
            found = re.findall(r"#cir\.int<(-?\d+)>", piece)
            if len(found) == 1:
                out.append(int(found[0]))
            elif "#cir.zero" in piece:
                out.append(0)
            else:
                return None
        return tuple(out)

    def _record_fields_of(self, state: State, value: Value | None) -> tuple | None:
        """値が定数の集成体なら、その中身を返す。"""
        if value is None:
            return None
        if isinstance(value.expr, ConstRecord):
            return value.expr.fields
        if isinstance(value.expr, Place) and not value.expr.is_null:
            return state.const_record.get(value.expr.cell)
        return None

    def op_cir_select(self, op: Op, state: State):
        """`cir.select if %c then %a else %b`。分岐せずに値を選ぶ。"""
        condition = self.as_bool(self.value_of(state, op.operands[0]))
        first = self.value_of(state, op.operands[1])
        second = self.value_of(state, op.operands[2])
        if any(
            isinstance(v.expr, (Place, FunctionRef, ConstRecord))
            for v in (first, second)
        ):
            # 場所や関数への参照は Z3 の値ではないので、`z3.If` で混ぜられない。
            # 条件で経路を分け、それぞれの枝で行き先を確定させる。
            out: list[State] = []
            for branch_cond, value in ((condition, first), (z3.Not(condition), second)):
                branch = state.fork()
                branch.pc.append(branch_cond)
                if not self._satisfiable(branch.pc):
                    continue
                branch.vals[op.results[0]] = value
                out.append(branch)
            return out
        state.vals[op.results[0]] = Value(first.ty, z3.If(condition, first.expr, second.expr))
        return None

    def op_cir_mul_overflow(self, op: Op, state: State):
        """桁あふれを検出する乗算。`new T[n]` の要素数とサイズの積に現れる。"""
        a, b, ty = self._int_operands(op, state)
        if ty.signed:
            no_overflow = z3.And(
                z3.BVMulNoOverflow(a.expr, b.expr, True),
                z3.BVMulNoUnderflow(a.expr, b.expr),
            )
        else:
            no_overflow = z3.BVMulNoOverflow(a.expr, b.expr, False)
        state.vals[op.results[0]] = Value(ty, a.expr * b.expr)
        if len(op.results) > 1:
            state.vals[op.results[1]] = Value(BoolType(), z3.Not(no_overflow))
        return None

    def op_cir_add_overflow(self, op: Op, state: State):
        a, b, ty = self._int_operands(op, state)
        if ty.signed:
            no_overflow = z3.And(
                z3.BVAddNoOverflow(a.expr, b.expr, True),
                z3.BVAddNoUnderflow(a.expr, b.expr),
            )
        else:
            no_overflow = z3.BVAddNoOverflow(a.expr, b.expr, False)
        state.vals[op.results[0]] = Value(ty, a.expr + b.expr)
        if len(op.results) > 1:
            state.vals[op.results[1]] = Value(BoolType(), z3.Not(no_overflow))
        return None

    # ---- ビットフィールド -------------------------------------------------
    #
    # `f.a` は `cir.get_member` で記憶域の単位を指すポインタを取り、そこから
    # `cir.get_bitfield` で切り出す形になる。幅と位置は `#cir.bitfield_info` に
    # 入っていて、演算からは `#bfi_a` のような名前で参照される。
    # 位置は記憶域の単位の下位ビットから数える（リトルエンディアンを前提とする。
    # ビットフィールドの割り付けは処理系定義であり [class.bit]/1、ここでは
    # ClangIR が出した位置をそのまま使う）。

    _BITFIELD_RE = re.compile(
        r"bitfield_info<name\s*=\s*\"(?P<name>[^\"]*)\",\s*"
        r"storage_type\s*=\s*(?P<storage>![\w.]+),\s*"
        r"size\s*=\s*(?P<size>\d+),\s*offset\s*=\s*(?P<offset>\d+),\s*"
        r"is_signed\s*=\s*(?P<signed>true|false)"
    )

    def _bitfield_info(self, text: str) -> tuple[str, int, int, int, bool]:
        """`#cir.bitfield_info<...>` を (名前, 記憶域の幅, 幅, 位置, 符号付き) に読む。"""
        body = text.strip()
        if not body.startswith("#cir."):
            body = self.module.attr_aliases.get(body, body)
        m = self._BITFIELD_RE.search(body)
        if m is None:
            raise UnsupportedConstruct(f"読み取れないビットフィールドの情報: {text}")
        storage = self.ty(m.group("storage"))
        if not isinstance(storage, IntType):
            raise UnsupportedConstruct(f"ビットフィールドの記憶域の型が読めない: {text}")
        return (
            m.group("name"),
            storage.width,
            int(m.group("size")),
            int(m.group("offset")),
            m.group("signed") == "true",
        )

    def _bitfield_storage(self, state: State, place: Place, width: int):
        """ビットフィールドが入っている記憶域の単位を、幅をそろえて読む。"""
        cell = self.cells[place.cell]
        value = self.load_mem(state, place, cell.elem_ty)
        raw = value.expr
        if not z3.is_bv(raw):
            raise UnsupportedConstruct("ビットフィールドの記憶域が値として読めない")
        if raw.size() < width:
            raw = z3.ZeroExt(width - raw.size(), raw)
        elif raw.size() > width:
            raw = z3.Extract(width - 1, 0, raw)
        return raw

    def op_cir_get_bitfield(self, op: Op, state: State):
        m = re.search(
            r"cir\.get_bitfield(?:\s+align\(\d+\))?\s*\(\s*(?P<info>#[^,]+),\s*"
            r"(?P<ptr>%[\w.]+)\s*:.*?->\s*(?P<result>![\w.<>, ]+?)\s*$",
            op.header.strip(),
        )
        if m is None:
            raise UnsupportedConstruct(f"読み取れない get_bitfield: {op.header.strip()}")
        name, storage_width, size, offset, _ = self._bitfield_info(m.group("info"))
        ptr = self.value_of(state, m.group("ptr"))
        if not isinstance(ptr.expr, Place) or ptr.expr.is_null:
            raise UnsupportedConstruct("ビットフィールドの読み出し先が記憶域を指していない")
        if not self.check_access(state, ptr.expr, op, "読み出し"):
            self._put_unknown(op, state)
            return None
        ty = self.ty(m.group("result"))
        if not isinstance(ty, IntType):
            raise UnsupportedConstruct(f"ビットフィールドの型が読めない: {op.header.strip()}")
        raw = self._bitfield_storage(state, ptr.expr, storage_width)
        field = z3.Extract(offset + size - 1, offset, raw)
        if ty.width > size:
            field = (
                z3.SignExt(ty.width - size, field)
                if ty.signed
                else z3.ZeroExt(ty.width - size, field)
            )
        elif ty.width < size:
            field = z3.Extract(ty.width - 1, 0, field)
        state.vals[op.results[0]] = Value(ty, z3.simplify(field))
        del name
        return None

    def op_cir_set_bitfield(self, op: Op, state: State):
        m = re.search(
            r"cir\.set_bitfield(?:\s+align\(\d+\))?\s*\(\s*(?P<info>#[^,]+),\s*"
            r"(?P<ptr>%[\w.]+)\s*:[^,]+,\s*(?P<value>%[\w.]+)\s*:.*?"
            r"->\s*(?P<result>![\w.<>, ]+?)\s*$",
            op.header.strip(),
        )
        if m is None:
            raise UnsupportedConstruct(f"読み取れない set_bitfield: {op.header.strip()}")
        _, storage_width, size, offset, is_signed = self._bitfield_info(m.group("info"))
        ptr = self.value_of(state, m.group("ptr"))
        if not isinstance(ptr.expr, Place) or ptr.expr.is_null:
            raise UnsupportedConstruct("ビットフィールドの書き込み先が記憶域を指していない")
        if not self.check_access(state, ptr.expr, op, "書き込み", writing=True):
            return None
        written = self.value_of(state, m.group("value"))
        if not z3.is_bv(written.expr):
            raise UnsupportedConstruct("ビットフィールドへ書く値が読めない")

        raw = self._bitfield_storage(state, ptr.expr, storage_width)
        narrow = written.expr
        if narrow.size() > size:
            narrow = z3.Extract(size - 1, 0, narrow)
        elif narrow.size() < size:
            narrow = z3.ZeroExt(size - narrow.size(), narrow)
        # 入る幅だけを残して、記憶域の単位のその位置へ置き直す。幅に収まらない
        # 値は切り捨てられる（C++20 以降は符号付きでも 2 の補数での切り捨て、
        # [conv.integral]/3）。未定義動作ではないので、そのまま写す。
        mask = ((1 << size) - 1) << offset
        keep = raw & z3.BitVecVal(~mask & ((1 << storage_width) - 1), storage_width)
        placed = z3.ZeroExt(storage_width - size, narrow) << offset
        cell = self.cells[ptr.expr.cell]
        updated = keep | placed
        elem_width = self.bv_sort(cell.elem_ty).size()
        if elem_width < storage_width:
            updated = z3.Extract(elem_width - 1, 0, updated)
        elif elem_width > storage_width:
            updated = z3.ZeroExt(elem_width - storage_width, updated)
        self.store_mem(state, ptr.expr, Value(cell.elem_ty, z3.simplify(updated)))

        if op.results:
            ty = self.ty(m.group("result"))
            if not isinstance(ty, IntType):
                raise UnsupportedConstruct(f"ビットフィールドの型が読めない: {op.header.strip()}")
            back = narrow
            if ty.width > size:
                back = (
                    z3.SignExt(ty.width - size, back)
                    if is_signed
                    else z3.ZeroExt(ty.width - size, back)
                )
            elif ty.width < size:
                back = z3.Extract(ty.width - 1, 0, back)
            state.vals[op.results[0]] = Value(ty, z3.simplify(back))
        return None

    def op_cir_get_member(self, op: Op, state: State):
        """構造体のメンバを指すポインタ。

        メンバごとに別の記憶域として扱う。こうすると、どのメンバが初期化済みか、
        どのメンバが書き換えられたかを個別に追える。
        """
        m = re.search(
            r'cir\.get_member\s+(%[\w.]+)\[(\d+)\]\s*\{name = "([^"]*)"\}'
            r".*->\s*(!cir\.ptr<.*?)\s*$",
            op.header.strip(),
        )
        if m is None:
            raise UnsupportedConstruct(f"読み取れない get_member: {op.header.strip()}")
        index = int(m.group(2))
        name = m.group(3)
        ptr_ty = self.ty(m.group(4))
        if not isinstance(ptr_ty, PtrType):
            raise UnsupportedConstruct(f"メンバの型が読めない: {op.header.strip()}")

        base = self.value_of(state, op.operands[0])
        # 共用体はメンバが記憶域を共有する。メンバごとに別の記憶域として扱うが、
        # どのメンバが活性かを覚えておき、活性でないメンバの読み出しを未定義動作
        # として報告する（[class.union]/2）。前に書いた値が別のメンバとして残って
        # いるように見えるのは、その読み出しを許すときだけなので、検査を通った
        # プログラムについては食い違わない。型の別名を展開した綴りで見ないと、
        # `!rec_U` のままでは共用体だと分からない。
        is_union = "union<" in str(base.ty)
        if not isinstance(base.expr, Place):
            raise UnsupportedConstruct("メンバを取り出す先がオブジェクトでない")
        if not self.check_access(state, base.expr, op, "メンバへのアクセス"):
            state.vals[op.results[0]] = Value(ptr_ty, null_place())
            return None
        # メンバを取り出す先が、そのオブジェクトの範囲に入っていること。
        # メンバごとに別の記憶域として扱うので、ここで見ないと範囲外の位置が
        # 先頭 0 の記憶域に化けて、以後どこでも捕まらない。
        # `S* p = a; (p + 4)->a` が通っていた。
        self.check_bounds(state, base.expr, op)
        parent = self.cell_of(base.expr)
        if parent is None:
            raise UnsupportedConstruct("メンバを取り出す先の記憶域が分からない")

        key = (base.expr.cell, index)
        cell = self.member_cells.get(key)
        if cell is None:
            pointee = ptr_ty.pointee
            if isinstance(pointee, ArrayType):
                cell = self.new_cell(
                    f"{parent.name}.{name}",
                    pointee.element,
                    pointee.count,
                    external=parent.external,
                )
            else:
                cell = self.new_cell(
                    f"{parent.name}.{name}", pointee, 1, external=parent.external
                )
            self.member_cells[key] = cell
            # 親が初期化済みとして扱われているなら、メンバもそれに従う。
            initialized = parent.external or bool(
                z3.is_true(z3.simplify(z3.Select(state.init[base.expr.cell], base.expr.offset)))
            )
            self.alloc_state_cell(state, cell, initialized=initialized)
            # 親の寿命に従う。
            self.cells[cell].scope_depth = parent.scope_depth
            if base.expr.cell in state.dead:
                state.dead.add(cell)
        elif cell not in state.data and cell not in state.ptr_data:
            self.alloc_state_cell(state, cell, initialized=parent.external)

        # 親の寿命が尽きていれば、メンバもそうである。
        if base.expr.cell in state.dead:
            state.dead.add(cell)

        if is_union:
            self.cells[cell].union_member = (base.expr.cell, index, name)

        state.vals[op.results[0]] = Value(
            ptr_ty, Place(cell, _zero_offset(), base.expr.origin, base.expr.version)
        )
        return None

    def op_cir_base_class_addr(self, op: Op, state: State):
        """基底クラスの部分オブジェクトを指すポインタ。

        中身は追わないので、同じ記憶域を指すものとして扱う。オブジェクトの状態
        （`std::optional` が値を持つか、など）は記憶域に紐づくため、基底を経由
        した呼び出しでも同じ状態が見える。
        """
        value = self.value_of(state, op.operands[0])
        m = re.search(r"->\s*(!cir\.ptr<.*>)\s*$", op.header.strip())
        ty = self.ty(m.group(1)) if m else value.ty
        state.vals[op.results[0]] = Value(ty, value.expr)
        return None

    def op_cir_derived_class_addr(self, op: Op, state: State):
        return self.op_cir_base_class_addr(op, state)

    # ---- グローバル変数 --------------------------------------------------

    def _collect_globals(self, ops: list[Op]) -> list[tuple[str, str]]:
        """本体に現れる `cir.get_global` を集める。関数を指すものは除く。"""
        found: list[tuple[str, str]] = []
        seen: set[str] = set()

        def walk(op_list: list[Op]) -> None:
            for op in op_list:
                if op.name == "cir.get_global":
                    m = re.search(r'cir\.get_global\s+@("[^"]*"|[\w.$]+)\s*:\s*(.+?)\s*$', op.header)
                    if m and m.group(1) not in seen and "cir.func<" not in m.group(2):
                        seen.add(m.group(1))
                        found.append((m.group(1).strip('"'), m.group(2)))
                for region in op.regions:
                    walk(region.ops)

        walk(ops)
        return found

    def op_cir_get_global(self, op: Op, state: State):
        m = re.search(r'cir\.get_global\s+@("[^"]*"|[\w.$]+)\s*:\s*(.+?)\s*$', op.header)
        if m is None:
            raise UnsupportedConstruct(f"読み取れない get_global: {op.header.strip()}")
        name = m.group(1).strip('"')
        text = m.group(2)
        if "cir.func<" in text:
            # 関数を指している。macOS では libc の関数が asm ラベル (`\01_fopen`)
            # 付きのグローバルとして現れ、間接呼び出しになる。
            state.vals[op.results[0]] = Value(
                OpaqueType(text), FunctionRef(_normalise_symbol(name))
            )
            return None
        ptr_ty = self.ty(text)
        assert isinstance(ptr_ty, PtrType)
        cell = self.global_cells[name]
        state.vals[op.results[0]] = Value(ptr_ty, Place(cell, _zero_offset()))
        return None

    # ---- ロックの状態 ----------------------------------------------------

    def _assume_pointer_member(
        self, state: State, node, bindings: dict[str, Value], result: Value | None
    ) -> bool:
        """`ensures { this.p ≡ q }` の形で、ポインタのメンバに値を入れる。

        ポインタは Z3 の値ではなく「場所」なので、等式として仮定に積めない。
        構築子が受け取ったポインタを控えたことを呼び出し側が知るには、その場所を
        メンバの記憶域へ入れるほかない。入れたら True を返す。

        右辺が場所として読めないときや、メンバに既に値が入っているときは、この
        扱いをせずに普通の等式として読ませる。
        """
        if not isinstance(node, spec_mod.Binary) or node.op != "≡":
            return False
        if not isinstance(node.lhs, spec_mod.Member):
            return False
        base = self._spec_place(node.lhs.base, state, bindings)
        if base is None or base.is_null:
            return False
        ident = self.member_cell_for(state, base, node.lhs.name)
        if ident is None or not isinstance(self.cells[ident].elem_ty, PtrType):
            return False
        key = self._offset_key(_zero_offset())
        if key is None or key in state.ptr_data.get(ident, {}):
            return False
        try:
            target = self.eval_spec(
                node.rhs, state, result, bindings=bindings, local_scope=False
            )
        except UnsupportedConstruct:
            return False
        if not (isinstance(target, Value) and isinstance(target.expr, Place)):
            return False
        state.ptr_data.setdefault(ident, {})[key] = target.expr
        state.init[ident] = z3.K(IDX, z3.BoolVal(True))
        state.touched.add(ident)
        return True

    def _spec_place(self, expr, state: State, bindings: dict[str, Value]) -> Place | None:
        """仕様の式が指している場所を求める。"""
        value = self.eval_spec(expr, state, None, bindings=bindings, local_scope=False)
        if isinstance(value, Value) and isinstance(value.expr, Place):
            return value.expr
        return None

    @staticmethod
    def _offset_of(value):
        """仕様の式の値を、記憶域の添字（64 ビット）に合わせる。"""
        if z3.is_bool(value):
            raise UnsupportedConstruct("添字に真偽値は書けない")
        width = value.size()
        if width > 64:
            return z3.Extract(63, 0, value)
        if width < 64:
            return z3.SignExt(64 - width, value)
        return value

    def _named_argument(
        self,
        name: str,
        args: list[Value],
        bindings: dict[str, Value],
        result: Value | None,
    ) -> Value:
        """`arg0` や仮引数の名前から、その実引数を引く。"""
        if name == "this":
            if not args:
                raise UnsupportedConstruct("`this` を指定したが引数がない")
            return args[0]
        if name == "result":
            if result is None:
                raise UnsupportedConstruct("`result` を指定したが戻り値がない")
            return result
        m = re.fullmatch(r"arg(\d+)", name)
        if m is not None:
            index = int(m.group(1))
            if index >= len(args):
                raise UnsupportedConstruct(f"`{name}` に対応する引数がない")
            return args[index]
        if name in bindings:
            return bindings[name]
        raise UnsupportedConstruct(f"`{name}` を解決できない")

    def _resource_target(
        self,
        clause: spec_mod.Clause,
        args: list[Value],
        bindings: dict[str, Value],
        result: Value | None = None,
        *,
        with_place: bool = False,
    ):
        """`acquires(this)` や `frees(b)` が指している資源の名前を求める。"""
        expr = clause.expr
        if not isinstance(expr, spec_mod.Ref):
            raise UnsupportedConstruct("資源の指定は変数名か this、result で書くこと")

        index_match = re.fullmatch(r"arg(\d+)", expr.name)
        if expr.name in self.global_cells:
            cell = self.global_cells[expr.name]
            place = Place(cell, _zero_offset())
            self.lock_decls[expr.name] = expr.name
            return (expr.name, place) if with_place else expr.name
        if expr.name == "this":
            if not args:
                raise UnsupportedConstruct("`this` を指定したが引数がない")
            value = args[0]
        elif expr.name == "result":
            if result is None:
                raise UnsupportedConstruct("`result` を指定したが戻り値がない")
            value = result
        elif index_match:
            index = int(index_match.group(1))
            if index >= len(args):
                raise UnsupportedConstruct(f"`{expr.name}` に対応する引数がない")
            value = args[index]
        elif expr.name in bindings:
            value = bindings[expr.name]
        elif len(args) == 1:
            # 宣言だけの関数では仮引数名が CIR に残らない。引数が1つなら、
            # 名前はそれを指しているものとして読む。
            value = args[0]
        else:
            raise UnsupportedConstruct(
                f"資源の指定 `{expr.name}` を解決できない"
                "（this / result / arg0 のいずれかで書くこと）"
            )

        if not isinstance(value.expr, Place):
            raise UnsupportedConstruct("資源の指定がオブジェクトを指していない")
        info = self.cell_of(value.expr)
        if info is None:
            # null を解放するのは定義された動作（[expr.delete]/2）。何も起きない。
            raise UnsupportedConstruct("資源の指定が null を指している")
        viewed = value.ty.pointee if isinstance(value.ty, PtrType) else None
        label = self.resource_label(value.expr, viewed)
        self.lock_decls[label] = self.lock_declaration(value.expr, viewed) or label
        return (label, value.expr) if with_place else label

    def _apply_param_guards(self, state: State) -> None:
        """引数で渡されたオブジェクトのメンバに、守るロックを結びつける。"""
        for ident, cell in list(self.cells.items()):
            if cell.param_index is None:
                continue
            record = self._record_name(cell.declared_ty)
            if record is None:
                continue
            tspec = self.type_spec_for(record)
            if tspec is None:
                continue
            self._apply_member_guards(state, Place(ident, _zero_offset()), tspec)

    def _guard_labels(self, owner: Cell, member: str) -> tuple[str, str | None]:
        """ロックのメンバを指す綴りを、主と別の 2 つ返す。

        先頭のメンバは、中に触れるものがあれば `this.m`、無ければ `this+0` と
        呼ばれる。`std::mutex` は中に触れるので前者、宣言だけの Mutex は後者に
        なる。片方しか見ていなかったため、`std::mutex` で守ったメンバへの
        アクセスが、ロックを取っていても競合として報告されていた。
        """
        dotted = f"{owner.name}.{member}"
        for (record, offset), name in self.member_names.items():
            if record == owner.declared_ty and name == member:
                return (dotted, f"{owner.name}+{offset}")
        return (f"{owner.name}+0", dotted)

    def _guard_label(self, owner: Cell, member: str) -> str:
        """ロックのメンバを、保持集合に入るのと同じ綴りで指す。

        名前が分かっているメンバは `this.guard` の形になる。先頭のメンバだけは
        名前が読めず `this+0` になるので、名前の表に無ければそこだとみなす。
        先頭以外のメンバはアクセスのたびにオフセットの計算が出て、そこから名前が
        読めるため、名前の表に無いということは先頭だということである。
        """
        for (record, offset), name in self.member_names.items():
            if record == owner.declared_ty and name == member:
                return f"{owner.name}.{member}" if offset else f"{owner.name}+{offset}"
        return f"{owner.name}+0"

    def _apply_member_guards(
        self, state: State, place: Place, tspec: spec_mod.TypeSpec
    ) -> None:
        """`guarded_by` を宣言したメンバに、守るロックを結びつける。

        メンバへの属性は ClangIR がまだ扱えない（`emitLValueForField: AnnotateAttr`
        が未実装）ため、宣言は仕様ファイルの型の節に書く。
        """
        owner = self.cell_of(place)
        if owner is None:
            return
        for clause in tspec.of_kind("guarded_by"):
            if not isinstance(clause.expr, spec_mod.Ref):
                continue
            ident = self.member_cell_for(state, place, clause.expr.name)
            if ident is None:
                # 翻訳単位のどの関数もこのメンバに触れていないと、並び順が
                # 分からず記憶域を作れない。触れていなければ競合も起きない。
                continue
            main, alt = self._guard_labels(owner, clause.qualifier)
            self.cells[ident].guarded_by = main
            self.cells[ident].guarded_alt = alt
            self.cells[ident].guarded_name = f"{owner.name}.{clause.qualifier}"

    def _assume_entry_resources(
        self, state: State, func: Func, fspec: spec_mod.FunctionSpec
    ) -> None:
        """`frees` / `releases` が指すものを、入口で持っているものとして置く。"""
        # `arg0` のような綴りが引数の位置で引けるよう、並び順のまま渡す。
        args = [state.vals[ssa] for ssa, _ in func.params if ssa in state.vals]
        for kind, family in (("frees", "memory"), ("releases", "lock")):
            for clause in fspec.of_kind(kind):
                if isinstance(clause.expr, spec_mod.Ref) and clause.expr.name == "owned":
                    self._assume_owned_resource(state, args, clause, family)
                    continue
                try:
                    target, place = self._resource_target(
                        clause, args, {}, None, with_place=True
                    )
                except UnsupportedConstruct:
                    continue
                if place.is_null or target in state.held:
                    continue
                state.held[target] = f"{family}{clause.qualifier}"
                if family == "memory":
                    self.cells[place.cell].heap = True
                elif clause.qualifier == "[再帰]":
                    state.lock_depth[target] = 1

    def _assume_owned_resource(
        self,
        state: State,
        args: list[Value],
        clause: spec_mod.Clause,
        family: str,
    ) -> None:
        """`frees(owned)` と書いたデストラクタの入口で、握っているものを置く。

        デストラクタを単体で検証するとき、`this` は外から来たオブジェクトなので、
        メンバが指している資源の出どころは分からない。宣言どおり「このオブジェクト
        が握っている」ものとして置くと、本体が本当に手放しているかを確かめられる。
        手放さずに抜ければ、解放忘れとして出る。

        どのメンバが資源なのかは書かれていないので、ポインタのメンバがちょうど
        1 つのときだけ置く。2 つ以上あると、握っていないものまで手放せと言う
        ことになる。
        """
        if not args or not isinstance(args[0].expr, Place) or args[0].expr.is_null:
            return
        this = args[0].expr
        parent = self.cells.get(this.cell)
        if parent is None:
            return
        record = str(parent.elem_ty)
        pointers = [
            name
            for (owner, name), (_, ptr_text) in sorted(self.member_layout.items())
            if owner == record
            and isinstance(self.ty(ptr_text), PtrType)
            and isinstance(self.ty(ptr_text).pointee, PtrType)
        ]
        if len(pointers) != 1:
            return
        cell = self.member_cell_for(state, this, pointers[0])
        if cell is None:
            return
        held = state.ptr_data.get(cell, {}).get(0)
        if held is None or held.is_null:
            return
        owner = self.cells.get(held.cell)
        if owner is None or owner.name in state.held:
            return
        state.held[owner.name] = f"{family}{clause.qualifier}"
        if family == "memory":
            owner.heap = True
        state.owns[this.cell] = owner.name
        self.untracked_resources.discard(owner.name)
        self._assumed_resources.add(owner.name)

    def _note_returned(self, state: State, place: Place) -> None:
        """戻り値として持ち出したものから、呼び出し側へ渡す効果を読み取る。

        確保した記憶域を返すなら、解放の義務は呼び出し元に移る。引数から
        取り出した参照を返すなら、呼び出し元ではその引数が変更されたときに
        無効になる。どちらも契約に書かなければ呼び出し側からは見えない。
        """
        cell = self.cells.get(place.cell)
        if cell is not None and cell.heap:
            kind = str(state.held.get(cell.name, "memory"))
            state.inferred.add(("allocates", "result", kind[len("memory") :]))
        if place.origin is not None:
            origin = self.cells.get(place.origin)
            if origin is not None and origin.param_index is not None:
                state.inferred.add(("derives", f"arg{origin.param_index}", ""))

    def _effect_place(
        self,
        clause: spec_mod.Clause,
        args: list[Value],
        bindings: dict[str, Value],
        result: Value | None,
    ) -> Place | None:
        """`invalidates` や `derives` が指している場所。

        対象を書いていない条項は第1引数（メンバ関数なら `this`）を指す。
        標準ライブラリの契約はこの形で書かれている。
        """
        try:
            _, place = self._resource_target(clause, args, bindings, result, with_place=True)
        except UnsupportedConstruct:
            place = None
        if place is None or place.is_null:
            if args and isinstance(args[0].expr, Place) and not args[0].expr.is_null:
                return args[0].expr
            return None
        return place

    def _param_ref(self, place: Place) -> str | None:
        """場所が引数そのものを指していれば `arg0` のような綴りを返す。

        メンバやオフセットの先は対象外。呼び出し側へ渡せるのは、実引数に
        そのまま置き換えられる形だけである。
        """
        cell = self.cell_of(place)
        if cell is None or cell.param_index is None:
            return None
        if self._offset_key(place.offset):
            return None
        return f"arg{cell.param_index}"

    def _common_effects(
        self, func: Func, finals: list[State]
    ) -> set[tuple[str, str, str]]:
        """全パスに共通の効果だけを残す。

        片方の枝でしか起きない効果を無条件の節にすると、呼び出し側が起きて
        いない効果を前提に証明してしまう。ただし、引数が null のパスは外す。
        null を解放するのは何もしないのと同じで、効果が現れないのは当然で
        あり、そのパスがあるからといって宣言を取り下げる理由にはならない。
        """
        if not finals:
            return set()
        candidates: set[tuple[str, str, str]] = set()
        for st in finals:
            candidates |= st.inferred

        def absent(st: State, ref: str) -> bool:
            """このパスで、その指し先が null だったか。"""
            if ref == "result":
                value = st.retval
            else:
                m = re.fullmatch(r"arg(\d+)", ref)
                if m is None or int(m.group(1)) >= len(func.params):
                    return False
                value = st.vals.get(func.params[int(m.group(1))][0])
            return (
                value is not None
                and isinstance(value.expr, Place)
                and value.expr.is_null
            )

        return {
            effect
            for effect in candidates
            if all(
                effect in st.inferred or absent(st, effect[1])
                for st in finals
            )
        }

    def _note_inferred(
        self, state: State, kind: str, place: Place, qualifier: str = ""
    ) -> None:
        """本体から読み取った効果を、引数を指す形で控える。"""
        ref = self._param_ref(place)
        if ref is not None:
            state.inferred.add((kind, ref, qualifier))

    def _record_call_site(self, state: State, symbol: str, args: list[Value]) -> None:
        """呼び出しの時点で保持しているロックと、実引数のロックを控える。

        呼び出し先が内部で取るロックは、呼び出し側の保持集合には現れない。
        あとで呼び出し先の要約と突き合わせて、順序の辺を足すために使う。
        """
        actuals: list[str | None] = []
        for arg in args:
            if isinstance(arg.expr, Place) and not arg.expr.is_null:
                viewed = arg.ty.pointee if isinstance(arg.ty, PtrType) else None
                actuals.append(self.lock_declaration(arg.expr, viewed))
            else:
                actuals.append(None)
        self.call_sites.append(
            (frozenset(self._held_declarations(state)), symbol, tuple(actuals))
        )

    def _held_declarations(self, state: State) -> set[str]:
        """いま保持しているロックを、宣言の呼び名の集合で返す。"""
        return {
            self.lock_decls.get(name, name)
            for name, kind in state.held.items()
            if kind.startswith("lock")
        }

    def _record_order(self, state: State, target: str) -> None:
        """いま保持しているロックより後に `target` を取る、という順序を記録する。"""
        after = self.lock_decls.get(target, target)
        self.lock_summary.add(after)
        for before in self._held_declarations(state):
            self.lock_edges.add((before, after))

    def _apply_resource_effects(
        self,
        op: Op,
        state: State,
        callee_spec: spec_mod.FunctionSpec,
        args: list[Value],
        bindings: dict[str, Value],
        result: Value | None,
    ) -> None:
        """`acquires` / `releases` / `allocates` / `frees` を状態に反映する。"""
        for clause in callee_spec.of_kind("acquires"):
            if isinstance(clause.expr, spec_mod.Ref) and clause.expr.name == "owned":
                # ガードが握っている資源を、いま取得する（unique_lock::lock など）。
                if not args or not isinstance(args[0].expr, Place):
                    continue
                owned = state.owns.get(args[0].expr.cell)
                if owned is None:
                    continue
                state.held[owned] = f"lock{clause.qualifier}"
                self.lock_summary.add(self.lock_decls.get(owned, owned))
                continue
            target = self._resource_target(clause, args, bindings, result)
            if target in state.held:
                if clause.qualifier == "[再帰]":
                    # 再帰ミューテックスは段数を増やせる（[thread.mutex.recursive]/2）。
                    state.lock_depth[target] = state.lock_depth.get(target, 1) + 1
                    self.lock_summary.add(self.lock_decls.get(target, target))
                    continue
                self.require(
                    state,
                    z3.BoolVal(False),
                    "double-lock",
                    f"すでに保持している `{target}` を再び取得している（自己デッドロック）",
                    op.header.strip(),
                )
                continue
            # いま保持しているロックより後に取る、という順序を記録する。
            # 順序を見るのはロックどうしだけで、スレッドなどは対象外。
            if not clause.qualifier:
                self._record_order(state, target)
            state.held[target] = f"lock{clause.qualifier}"
            if clause.qualifier == "[再帰]":
                state.lock_depth[target] = 1

        for clause in callee_spec.of_kind("releases"):
            if isinstance(clause.expr, spec_mod.Ref) and clause.expr.name == "owned":
                # ガードが握っている資源を解放する（デストラクタ）。
                if not args or not isinstance(args[0].expr, Place):
                    continue
                owned = state.owns.pop(args[0].expr.cell, None)
                if owned is None:
                    continue
                if owned in state.held:
                    del state.held[owned]
                continue
            target = self._resource_target(clause, args, bindings, result)
            kind = state.held.get(target)
            if kind is None or not kind.startswith("lock"):
                self.require(
                    state,
                    z3.BoolVal(False),
                    "bad-unlock",
                    f"保持していない `{target}` を解放している",
                    op.header.strip(),
                )
                continue
            depth = state.lock_depth.get(target)
            if depth is not None and depth > 1:
                # 再帰ミューテックスは、取得した段数だけ解放が要る。
                state.lock_depth[target] = depth - 1
                continue
            state.lock_depth.pop(target, None)
            del state.held[target]

        # 要素数の増減が分かっている操作は、新しい要素数をここで計算しておく。
        # `invalidates` が要素数を忘れてしまう前に、呼び出し前の値で評価する。
        resized: list[tuple[int, object]] = []
        for clause in callee_spec.of_kind("resizes"):
            if not (args and isinstance(args[0].expr, Place)) or args[0].expr.is_null:
                continue
            resized.append(
                (
                    args[0].expr.cell,
                    self.eval_spec(
                        clause.expr, state, result, bindings=bindings, local_scope=False
                    ),
                )
            )

        # 列が変更され、取り出してあった参照やイテレータが無効になる。
        for clause in callee_spec.of_kind("invalidates"):
            target = self._effect_place(clause, args, bindings, result)
            if target is None:
                continue
            current = self.object_counter(state, target.cell, "version")
            state.counters[(target.cell, "version")] = current + 1
            # 要素数も変わりうるので、分からなくなったことにする。
            state.counters.pop((target.cell, "size"), None)
            # 呼び出し側から見れば、この関数も無効化する関数である。
            self._note_inferred(state, "invalidates", target)

        # 分かっている増減を、忘れたあとの要素数として置き直す。要素数は
        # 符号なしなので、増やした結果も 0 以上として扱う。
        for cell, value in resized:
            state.counters[(cell, "size")] = value
            state.pc.append(value >= 0)

        # イテレータの代入とコピー。入れ替え先が、もとの由来を引き継ぐ。
        # これがないと、取り直したイテレータの追跡がそこで切れてしまう。
        for clause in callee_spec.of_kind("rederives"):
            if not (args and isinstance(args[0].expr, Place)) or args[0].expr.is_null:
                continue
            try:
                _, source = self._resource_target(
                    clause, args, bindings, result, with_place=True
                )
            except UnsupportedConstruct:
                continue
            inherited = None if source.is_null else state.derived.get(source.cell)
            if inherited is None:
                state.derived.pop(args[0].expr.cell, None)
            else:
                state.derived[args[0].expr.cell] = inherited
            # 旗も引き継ぐ。`it = v.begin()` のように取り直したとき、終端かどうか
            # が古いままだと、取り直した意味がなくなる。
            if not source.is_null:
                for flag in _ITERATOR_FLAGS:
                    carried = state.flags.get((source.cell, flag))
                    if carried is None:
                        state.flags.pop((args[0].expr.cell, flag), None)
                    else:
                        state.flags[(args[0].expr.cell, flag)] = carried

        # 列から参照やイテレータを取り出す。いまの世代を覚えておく。
        for clause in callee_spec.of_kind("derives"):
            if result is None:
                continue
            source = self._effect_place(clause, args, bindings, result)
            if source is None:
                continue
            # 取り出し元がすでに何かから取り出されたものなら（イテレータの
            # 参照外しなど）、その由来をそのまま引き継ぐ。イテレータ自身の
            # 世代ではなく、もとの列の世代を見なければ無効化に気づけない。
            inherited = state.derived.get(source.cell)
            if inherited is not None:
                origin, version = inherited
            else:
                origin = source.cell
                version = self.object_counter(state, origin, "version")
            if isinstance(result.expr, Place):
                tagged = Place(result.expr.cell, result.expr.offset, origin, version)
                result = Value(result.ty, tagged)
                if op.results:
                    state.vals[op.results[0]] = result
            elif op.results:
                # 値で返ってきた（`vector::begin` のイテレータなど）。場所が
                # 無いので印を付けられない。書き込まれる先に移すまで控える。
                state.pending_derive[op.results[0]] = (origin, version)

        # 戻り値のオブジェクトに立てる旗。`make_unique` のように、オブジェクトを
        # 値で返す関数に使う。戻り値には場所がないので、書き込まれる先に移すまで
        # 控えておく。
        for kind, value in (("sets_result", True), ("clears_result", False)):
            for clause in callee_spec.of_kind(kind):
                if not isinstance(clause.expr, spec_mod.Ref) or not op.results:
                    continue
                state.pending_flags.setdefault(op.results[0], []).append(
                    (clause.expr.name, value)
                )

        # 戻り値の旗を、分からないものとして置く。`std::find` が終端を返すかは
        # 見つかったかどうかであり、こちらからは言えない。下ろしたことにすると
        # 守らない参照外しを見逃すので、未知の真偽値を置く。
        for clause in callee_spec.of_kind("sets_result_unknown"):
            if not (isinstance(clause.expr, spec_mod.Ref) and op.results):
                continue
            state.pending_flags.setdefault(op.results[0], []).append(
                (clause.expr.name, z3.Bool(self.fresh(f"flag.{clause.expr.name}")))
            )
            # 生のポインタを返す場合、その旗は参照外しのところで見られない。
            # 読み出しが `operator*` の呼び出しではなくただの読み出しになる
            # ためで、`*std::find(a, a + 4, x)` は確かめなくても通る（78-found）。
            # 判定が通るので、手がかりではなく注意として出す。
            returns_raw_pointer = (
                result is not None
                and isinstance(result.ty, PtrType)
                and self._record_name(str(result.ty.pointee)) is None
            )
            if clause.expr.name == "past_end" and returns_raw_pointer:
                self.warnings.append(
                    f"`{callee_spec.name}` は終端を返しうるが、戻り値が生の"
                    "ポインタなので、参照外しのところで終端かどうかを見られない"
                    "（末尾と比べてから使うこと）"
                )

        # 戻り値の旗を、条件そのものとして置く。`m.find(k)` が終端を返すのは
        # 「その鍵を持っていないとき」であり、立てるか下ろすかでは言えない。
        for clause in callee_spec.of_kind("sets_result_pred"):
            expr = clause.expr
            if not (
                isinstance(expr, spec_mod.Binary)
                and expr.op == "≡"
                and isinstance(expr.lhs, spec_mod.Ref)
                and op.results
            ):
                continue
            try:
                condition = self.eval_spec(
                    expr.rhs, state, result, bindings=bindings, local_scope=False
                )
            except UnsupportedConstruct:
                continue
            state.pending_flags.setdefault(op.results[0], []).append(
                (expr.lhs.name, self._to_bool(condition))
            )

        # 旗を、条件そのものとして置く。等号で結ぶのではなく代入として扱うので、
        # 前の状態との間で矛盾が起きない。`reset()` と `reset(q)` はマングル名が
        # 同じで、渡したポインタが null かどうかでしか見分けられない。
        for clause in callee_spec.of_kind("sets_pred"):
            expr = clause.expr
            if not (
                isinstance(expr, spec_mod.Binary)
                and expr.op == "≡"
                and isinstance(expr.lhs, spec_mod.Ref)
                and args
                and isinstance(args[0].expr, Place)
                and not args[0].expr.is_null
            ):
                continue
            try:
                condition = self.eval_spec(
                    expr.rhs, state, result, bindings=bindings, local_scope=False
                )
            except UnsupportedConstruct:
                continue
            state.flags[(args[0].expr.cell, expr.lhs.name)] = self._to_bool(condition)

        # 値で返ってきたオブジェクトが持っている値を置く。`make_unique` は
        # unique_ptr を値で返すので、`this` ではなく戻り値に付ける。
        for clause in callee_spec.of_kind("sets_result_value"):
            if not op.results:
                continue
            try:
                carried = self.eval_spec(
                    clause.expr, state, result, bindings=bindings, local_scope=False
                )
            except UnsupportedConstruct:
                continue
            if isinstance(carried, Value):
                try:
                    carried = self._value_to_bv(carried)
                except UnsupportedConstruct:
                    continue
            state.pending_values.setdefault(op.results[0], []).append(
                (HELD_VALUE, carried)
            )

        # 先頭と末尾のイテレータが、同じ列の正しい並びであること。
        for clause in callee_spec.of_kind("same_range"):
            source = (clause.source or "").strip()
            pair = re.findall(r"arg(\d+)", source)
            first, second = (
                (int(pair[0]), int(pair[1])) if len(pair) >= 2 else (0, 1)
            )
            if len(args) <= max(first, second):
                self._note_ignored_clause(
                    clause, callee_spec.name, "その番号の引数が無い"
                )
                continue
            self._check_range_pair(
                state, args[first], args[second], op, callee_spec.name
            )

        # 連想コンテナが鍵を持つようになる／持たなくなる。
        # 戻り値が、その状態そのものを表す（has_value など）。
        for clause in callee_spec.of_kind("returns"):
            if result is None:
                continue
            if not isinstance(clause.expr, spec_mod.Ref):
                self._note_ignored_clause(
                    clause, callee_spec.name, "状態の名前を 1 つ書くこと"
                )
                continue
            if not (args and isinstance(args[0].expr, Place)):
                self._note_ignored_clause(
                    clause, callee_spec.name, "第1引数がオブジェクトでない"
                )
                continue
            flag = self.object_flag(state, args[0].expr.cell, clause.expr.name)
            state.pc.append(self.as_bool(result) == flag)

        # 戻り値が、ある条件の真偽を表す（empty が size ≡ 0 を返すなど）。
        # 独立した旗にすると要素数と食い違うので、条件そのものに結びつける。
        for clause in callee_spec.of_kind("returns_pred"):
            if result is None:
                continue
            condition = self.eval_spec(
                clause.expr, state, result, bindings=bindings, local_scope=False
            )
            state.pc.append(self.as_bool(result) == self._to_bool(condition))

        # 戻り値が、その個数そのものを表す（size など）。
        for clause in callee_spec.of_kind("counts"):
            if result is None:
                continue
            if not isinstance(clause.expr, spec_mod.Ref):
                self._note_ignored_clause(
                    clause, callee_spec.name, "数える状態の名前を 1 つ書くこと"
                )
                continue
            if not (args and isinstance(args[0].expr, Place)):
                self._note_ignored_clause(
                    clause, callee_spec.name, "第1引数がオブジェクトでない"
                )
                continue
            counter = self.object_counter(state, args[0].expr.cell, clause.expr.name)
            state.pc.append(counter == self._value_to_bv(result))

        # RAII のガードが資源を握る。デストラクタはここに記録した名前を解放する。
        for clause in callee_spec.of_kind("owns"):
            target = self._resource_target(clause, args, bindings, result)
            if args and isinstance(args[0].expr, Place):
                state.owns[args[0].expr.cell] = target

        for clause in callee_spec.of_kind("allocates"):
            target = self._resource_target(clause, args, bindings, result)
            state.held[target] = f"memory{clause.qualifier}"

        for clause in callee_spec.of_kind("frees"):
            if isinstance(clause.expr, spec_mod.Ref) and clause.expr.name != "owned":
                # null を解放するのは定義された動作なので、何もせず次へ。
                try:
                    probe = self._resource_target(clause, args, bindings, result)
                except UnsupportedConstruct as exc:
                    if "null" in str(exc):
                        continue
                    raise
                del probe
            if isinstance(clause.expr, spec_mod.Ref) and clause.expr.name == "owned":
                if not args or not isinstance(args[0].expr, Place):
                    continue
                owned = state.owns.pop(args[0].expr.cell, None)
                if owned is not None and str(state.held.get(owned, "")).startswith("memory"):
                    del state.held[owned]
                    for ident, cell in self.cells.items():
                        if cell.name == owned:
                            state.dead.add(ident)
                continue
            target, place = self._resource_target(clause, args, bindings, result, with_place=True)
            # 呼び出し側から見れば、この関数も解放する関数である。
            self._note_inferred(state, "frees", place, clause.qualifier)
            kind = state.held.get(target)
            if (
                kind is None
                and target in self.untracked_resources
                and target not in self._assumed_resources
            ):
                # 追跡の届かない場所から来た記憶域。解放してよいかは分からない。
                self.gaps.append(
                    f"`{target}` は追跡の届かない場所から来ているため、"
                    "解放してよいかどうかを確かめていない"
                )
                continue
            if kind is None or not kind.startswith("memory"):
                self.require(
                    state,
                    z3.BoolVal(False),
                    "double-free",
                    f"確保されていない `{target}` を解放している（二重解放のおそれ）",
                    op.header.strip(),
                )
                continue
            got = kind[len("memory") :]
            if (
                clause.qualifier
                and got
                and kind != f"memory{clause.qualifier}"
                and target not in self._assumed_resources
            ):
                # new[] を delete で、あるいはその逆で解放している。
                self.require(
                    state,
                    z3.BoolVal(False),
                    "mismatched-free",
                    f"`{target}` は {got} として確保されたが、"
                    f"{clause.qualifier or '[単体]'} として解放している",
                    op.header.strip(),
                )
            elif (
                clause.qualifier
                and not got
                and target not in self._assumed_resources
            ):
                # どう確保されたかが分からない記憶域。引数で渡されたものが
                # これにあたる。種別が分からないだけなので、食い違っていると
                # は言えない。言ってしまうと、受け取ったものを解放するだけの
                # 関数（`dispose(p) { delete p; }`）が、どう書いても証明でき
                # なくなる。しかも報告は「[単体] として確保されたが [単体] と
                # して解放している」と、同じ種別を並べて見せていた。
                note = (
                    f"`{target}` がどう確保されたかは分からないので、"
                    f"{clause.qualifier} として解放してよいかどうかを"
                    "確かめていない"
                )
                if note not in self.gaps:
                    self.gaps.append(note)
            del state.held[target]
            if place is not None and not place.is_null:
                # 解放したので、以降この記憶域に触るのは未定義動作。
                state.dead.add(place.cell)

    # ---- 制御フロー ------------------------------------------------------

    def op_cir_scope(self, op: Op, state: State):
        saved = dict(state.names)
        self.scope_depth += 1
        depth = self.scope_depth
        try:
            states = self.exec_ops(op.region(0), [state])
        finally:
            self.scope_depth -= 1

        # このスコープで作られた記憶域は、ここで寿命が尽きる。
        expired = {
            ident
            for ident, cell in self.cells.items()
            if cell.scope_depth >= depth and not cell.external
        }
        # メンバの記憶域も、親と同じスコープで寿命が尽きる。
        expired |= {
            member
            for (parent, _), member in self.member_cells.items()
            if parent in expired
        }
        for st in states:
            # スコープを抜けたら、内側で宣言された名前は見えなくなる。
            st.names = {k: v for k, v in st.names.items() if k in saved}
            st.names.update(saved)
            st.dead |= expired
        return states

    def op_cir_try(self, op: Op, state: State):
        """例外を捕まえるスコープ。

        noexcept の関数は本体がまるごと `cir.try` で包まれ、その catch は
        `cir.eh.terminate` を呼ぶ。これは例外を捕まえるのではなく、飛んできたら
        終了するという意味なので、捕まえたことにはしない。

        ソースに書かれた try のほうは、本体を実行する。catch の中も実行するが、
        例外がどの時点で飛んだかは分からないので、try の本体が書き換える記憶域は
        未知に戻してから入る。
        """
        catches = any(
            o.name == "cir.eh.terminate" for r in op.regions[1:] for o in r.ops
        )
        if catches:
            # noexcept による暗黙の try。例外はここで捕まらない。
            return self.exec_ops(op.region(0), [state])

        handlers = [region for region in op.regions[1:] if region.ops]

        self._throw_points.append([])
        state.in_try += 1
        # `catch (...)` は飛んできた例外をすべて捕まえる。CIR では
        # `} catch all (...) {` と綴られ、型を並べた `} catch [type ...] {`
        # と見分けられる。
        self._try_catches_all.append("catch all" in op.header)
        self._try_catch_types.append(set(_CATCH_TYPE_RE.findall(op.header)))
        self._try_escapes.append(False)
        try:
            states = self.exec_ops(op.region(0), [state])
        finally:
            state.in_try -= 1
            self._try_catches_all.pop()
            self._try_catch_types.pop()
            escapes = self._try_escapes.pop()
            points = self._throw_points.pop()
        for st in states:
            st.in_try = max(0, st.in_try - 1)

        if not handlers or not points:
            return states

        # 例外が飛んできた経路。投げうる呼び出しの直前まで進んだ状態から catch
        # の中へ入るので、確保の途中だった資源もその時点のものが見える。
        # 呼び出し先が何をしてから投げたかは契約に書かれていないので、その
        # 呼び出しの効果は起きなかったものとして扱う。
        if not escapes:
            # 捕まえ先が確かなので、後始末だけして外へ流す経路（`cir.resume` で
            # 終わるリージョン）は通らない。
            handlers = [
                h for h in handlers if not (h.ops and h.ops[-1].name == "cir.resume")
            ]
        for handler in handlers:
            for thrown in points:
                entering = thrown.fork()
                entering.in_try = max(0, entering.in_try - 1)
                states.extend(self.exec_ops(handler.ops, [entering]))
        return states

    def _forget_on_throw(
        self,
        state: State,
        callee_spec: spec_mod.FunctionSpec | None,
        args: list[Value],
    ) -> None:
        """例外が飛んだ経路で、呼び出し先が書き換えたかもしれない先を未知に戻す。

        契約に `modifies` が書いてあればその範囲だけ、無ければ届く範囲をまるごと
        捨てる。資源の持ち主（確保したか、手放したか）は捨てない。そこは投げる
        前後で引き継がれるべきもので、解放忘れを見るための手掛かりである。
        """
        if callee_spec is None:
            self.forget_reachable(state, args, invalidate=False)
            return
        targets = self._declared_modifies(callee_spec, [state])
        for cell in targets:
            self.forget_cell(state, cell)

    def op_cir_eh_terminate(self, op: Op, state: State):
        # 例外がここへ飛んでくれば std::terminate が呼ばれる。到達するかどうかは
        # 呼び出し側の `throws` の義務で見ているので、ここでは何もしない。
        state.status = "return"
        return None

    def op_cir_begin_catch(self, op: Op, state: State):
        # 捕まえた例外の印と、その中身を指すポインタ。中身は分からないので、
        # 外から来た記憶域として置く。
        for index, name in enumerate(op.results):
            if index == 0:
                state.vals[name] = Value(OpaqueType("!cir.catch_token"), Opaque())
                continue
            cell = self.new_cell(f"例外 {name}", IntType(False, 8), None, external=True)
            self.alloc_state_cell(state, cell, initialized=True)
            state.vals[name] = Value(
                PtrType(IntType(False, 8)), Place(cell, _zero_offset())
            )
        return None

    def op_cir_resume(self, op: Op, state: State):
        """捕まえなかった例外を、そのまま外へ流す。

        `catch` の型に当たらなかったときや、後始末だけして投げ直すときにこの形で
        現れる。この経路は正常には戻らないので、`throw` と同じく止める。

        ここで「投げないと宣言したのに出ていく」とは報告しない。どの `catch` が
        当たるかを見ていないので、この経路に到達するかどうかが分からないため
        である。報告すれば `try { f(); } catch (const std::exception&) { }` の
        ように正しく捕まえている形まで反例になる。到達するかどうかを確かめて
        いないことだけを伝える。
        """
        self.gaps.append(
            "どの catch が当たるかを見ていないため、捕まえなかった例外が"
            "出ていく経路に到達するかどうかを確かめていない"
        )
        state.status = "return"
        state.threw = True
        state.exit_loc = getattr(op, "loc", None)
        return [state]

    def op_cir_init_catch_param(self, op: Op, state: State):
        """捕まえた例外を、catch 節の引数に結び付ける。

        `catch (const std::exception& e)` はこの形で現れる。例外オブジェクトの
        中身は分からないので、引数の記憶域は「初期化済みで中身は未知」として
        置く。参照で受けるなら、例外の記憶域を指すポインタを入れる。

        中身を未知にしておけば、`e.what()` のような呼び出しは契約の無い関数と
        して扱われ、捕まえたあとの処理そのものは検証できる。
        """
        m = re.search(
            r"cir\.init_catch_param\s+(\w+)?\s*(%[\w.]+)\s+to\s+(%[\w.]+)",
            op.header,
        )
        if m is None:
            raise UnsupportedConstruct(
                f"読み取れない init_catch_param: {op.header.strip()}"
            )
        kind, source_name, target_name = m.groups()
        target = self.value_of(state, target_name)
        if not isinstance(target.expr, Place) or target.expr.is_null:
            raise UnsupportedConstruct("catch の引数がオブジェクトを指していない")
        source = self.value_of(state, source_name)
        if kind == "reference" and isinstance(source.expr, Place):
            # 参照で受ける形。例外の記憶域を指すポインタをそのまま入れる。
            key = self._offset_key(target.expr.offset)
            if key is None:
                raise UnsupportedConstruct("catch の引数の位置が記号になっている")
            state.ptr_data.setdefault(target.expr.cell, {})[key] = source.expr
        else:
            # 値で受ける形。中身は分からないが、初期化はされている。
            self.reset_storage(state, target.expr)
        state.init[target.expr.cell] = z3.K(IDX, z3.BoolVal(True))
        state.touched.add(target.expr.cell)
        return None

    def op_cir_end_catch(self, op: Op, state: State):
        return None

    def op_cir_switch(self, op: Op, state: State):
        """switch 文。

        CIR では `cir.case` が並び、各 case の本体が `cir.break` で終われば
        switch を抜け、`cir.yield` で終われば次の case へ続く（フォールスルー）。
        case ごとにパスを分け、選ばれた case からフォールスルーを追う。
        """
        value = self.value_of(state, op.operands[0])
        if not isinstance(value.ty, IntType):
            raise UnsupportedConstruct(f"switch の条件が整数でない: {value.ty}")

        cases = [o for o in op.region(0) if o.name == "cir.case"]
        if not cases:
            return [state]

        infos = [self._case_info(case, value.ty) for case in cases]
        matched = [
            z3.Or(*[value.expr == v for v in values]) if values else None
            for _, values in infos
        ]
        explicit = [c for c in matched if c is not None]
        none_matched = (
            z3.And(*[z3.Not(c) for c in explicit]) if explicit else z3.BoolVal(True)
        )

        out: list[State] = []
        for index, (kind, _) in enumerate(infos):
            condition = none_matched if kind == "default" else matched[index]
            if condition is None:
                continue
            entry = state.fork()
            entry.pc.append(condition)
            if not self._satisfiable(entry.pc):
                continue

            # 選ばれた case から、break に出会うまで順に実行する。
            actives = [entry]
            for following in range(index, len(cases)):
                if not actives:
                    break
                next_actives: list[State] = []
                for st in actives:
                    for result in self.exec_ops(cases[following].region(0), [st]):
                        if result.status == "break":
                            result.status = "run"
                            out.append(result)
                        elif result.status in ("return", "goto"):
                            out.append(result)
                        else:
                            next_actives.append(result)
                actives = next_actives
            # 最後の case を抜けても break が無ければ、switch を抜ける。
            out.extend(actives)

        # default が無く、どの case にも当たらない場合。
        if not any(kind == "default" for kind, _ in infos):
            skipped = state.fork()
            skipped.pc.append(none_matched)
            if self._satisfiable(skipped.pc):
                out.append(skipped)

        return out

    def _case_info(self, case: Op, ty: IntType) -> tuple[str, list]:
        """`cir.case(equal, [#cir.int<1> : !s32i])` から種別と値を取り出す。"""
        m = re.search(r"cir\.case\((\w+),\s*\[(.*?)\]\)", case.header, re.DOTALL)
        if m is None:
            raise UnsupportedConstruct(f"読み取れない case: {case.header.strip()}")
        kind = m.group(1)
        values = [
            z3.BitVecVal(int(number), ty.width)
            for number in re.findall(r"#cir\.int<(-?\d+)>", m.group(2))
        ]
        if kind not in ("equal", "default", "anyof"):
            raise UnsupportedConstruct(f"未対応の case 種別 `{kind}`")
        return kind, values

    def op_cir_case(self, op: Op, state: State):
        # case は switch 側で扱う。ここへ来るのは想定外。
        raise UnsupportedConstruct("`cir.case` が `cir.switch` の外に現れた")

    def op_cir_cleanup_scope(self, op: Op, state: State):
        """デストラクタのためのスコープ。

        本体を抜けるときに `cleanup` のリージョンが走る。`cir.return` で抜ける
        場合も、戻る前にデストラクタが呼ばれるので、状態を保ってから cleanup を
        実行し、元の終了状態に戻す。
        """
        body = op.region(0)
        # `cleanup all` と `cleanup normal` は常に走る。`cleanup eh` は例外が
        # 飛んだときだけなので、例外を追跡していない現状では実行しない。
        # `delete[]` の解放呼び出しは normal のほうに入るので、これを歩かないと
        # 正しく解放しているコードが解放漏れに見える。
        cleanup = op.region("all") or op.region("normal")

        out: list[State] = []
        for st in self.exec_ops(body, [state]):
            if not cleanup:
                out.append(st)
                continue
            status, retval = st.status, st.retval
            st.status = "run"
            for cst in self.exec_ops(cleanup, [st]):
                cst.status = status
                cst.retval = retval
                out.append(cst)
        return out

    def op_cir_if(self, op: Op, state: State):
        cond = self.as_bool(self.value_of(state, op.operands[0]))
        out: list[State] = []

        then_state = state.fork()
        then_state.pc.append(cond)
        if self._satisfiable(then_state.pc):
            out.extend(self.exec_ops(op.region(0), [then_state]))

        else_ops = op.region("else") if op.has_region("else") else []
        else_state = state.fork()
        else_state.pc.append(z3.Not(cond))
        if self._satisfiable(else_state.pc):
            out.extend(self.exec_ops(else_ops, [else_state]) if else_ops else [else_state])
        return out

    def op_cir_ternary(self, op: Op, state: State):
        cond = self.as_bool(self.value_of(state, op.operands[0]))
        out: list[State] = []
        for branch_cond, region in ((cond, "true"), (z3.Not(cond), "false")):
            st = state.fork()
            st.pc.append(branch_cond)
            if not self._satisfiable(st.pc):
                continue
            ops = op.region(region)
            # 枝が返すのが仮想呼び出しの行き先なら、その印を結果へ引き継ぐ。
            # 仮想関数を指すメンバ関数ポインタが、この形で行き先を運んでくる。
            yielded = [
                o.operands[0] for o in ops if o.name == "cir.yield" and o.operands
            ]
            results = self.exec_ops(ops, [st])
            for r in results:
                # cir.yield が結果を `__yield__` に残す。
                if "__yield__" in r.vals and op.results:
                    r.vals[op.results[0]] = r.vals.pop("__yield__")
                    if any(name in self._virtual_targets for name in yielded):
                        self._virtual_targets.add(op.results[0])
                out.append(r)
        return out

    def op_cir_yield(self, op: Op, state: State):
        if op.operands:
            state.vals["__yield__"] = self.value_of(state, op.operands[0])
        return None

    def op_cir_condition(self, op: Op, state: State):
        state.vals["__condition__"] = self.value_of(state, op.operands[0])
        return None

    def op_cir_break(self, op: Op, state: State):
        state.status = "break"
        return None

    def op_cir_continue(self, op: Op, state: State):
        state.status = "continue"
        return None

    # -- 構造化されていない制御フロー（goto） ------------------------------

    def op_cir_block_label(self, op: Op, state: State):
        # 基本ブロックの見出し。段に切るのは `exec_body` の役目で、実行の
        # 時点では何も起きない。
        return None

    def op_cir_label(self, op: Op, state: State):
        return None

    def op_cir_br(self, op: Op, state: State):
        target = _br_target(op.header)
        if target is None:
            raise UnsupportedConstruct(f"読み取れない分岐: {op.header.strip()}")
        state.status = "goto"
        state.goto_label = target
        return None

    def op_cir_goto(self, op: Op, state: State):
        found = _GOTO_RE.search(op.header)
        if found is None:
            raise UnsupportedConstruct(f"読み取れない goto: {op.header.strip()}")
        state.status = "goto"
        state.goto_label = found.group(1)
        return None

    def op_cir_return(self, op: Op, state: State):
        state.status = "return"
        state.exit_loc = getattr(op, "loc", None)
        if op.operands:
            state.retval = self.value_of(state, op.operands[0])
            place = state.retval.expr
            # 宙に浮くのは「ポインタを返した」場合だけである。クラスを値で返す
            # 関数も、戻り値の置き場（`__retval`）を指す場所として現れるが、
            # それは中身が呼び出し元へ写されるのであって、ポインタではない。
            returns_pointer = isinstance(state.retval.ty, PtrType)
            if returns_pointer and isinstance(place, Place) and not place.is_null:
                cell = self.cells[place.cell]
                if not cell.external:
                    self.require(
                        state,
                        z3.BoolVal(False),
                        "dangling-return",
                        f"関数内の `{cell.name}` を指すポインタを返している"
                        "（呼び出し元では寿命が尽きている）",
                        op.header.strip(),
                    )
        return None

    def op_cir_trap(self, op: Op, state: State):
        if "implicit" in op.header:
            # 値を返すはずの関数が、返さずに終わりに達している。
            self.require(
                state,
                z3.BoolVal(False),
                "missing-return",
                "値を返さずに関数の終わりに達している",
                op.header.strip(),
            )
        else:
            self.require(
                state,
                z3.BoolVal(False),
                "unreachable",
                "到達してはいけない箇所に到達した",
                op.header.strip(),
            )
        state.status = "return"
        return None

    def op_cir_vtable_address_point(self, op: Op, state: State):
        """仮想関数表の位置。構築子が vptr に書き込む値。

        中身は追わない。場所としてだけ置いておけば、多相クラスの構築子を
        最後まで読める。仮想呼び出しそのものは、行き先が分からないので別途
        打ち切られる。
        The address of a vtable, which a constructor writes into the vptr. Its
        contents are not followed; holding it as an opaque value is enough to
        read a polymorphic class's constructor to the end. A virtual call
        itself stops elsewhere, since its target is not known.
        """
        if op.results:
            state.vals[op.results[0]] = Value(OpaqueType("!cir.vptr"), Opaque())
        return None

    def op_cir_vtable_get_vptr(self, op: Op, state: State):
        """オブジェクトの vptr を指す場所。

        構築子はここへ仮想関数表の位置を書き込む。中身は追わないが、書き込み先
        として場所が要るので、オブジェクトごとに記憶域を1つ用意する。
        """
        base = self.value_of(state, op.operands[0]) if op.operands else None
        if base is None or not isinstance(base.expr, Place):
            raise UnsupportedConstruct(f"読み取れない get_vptr: {op.header.strip()}")
        if not base.expr.is_null:
            self.check_bounds(state, base.expr, op)
        if base.expr.is_null or not self.check_access(
            state, base.expr, op, "仮想呼び出し（vptr の読み出し）"
        ):
            # null のオブジェクトに対する仮想呼び出し。未定義動作として報告済み
            # なので、このパスは場所を持たないまま進める。
            if base.expr.is_null:
                self.require(
                    state,
                    z3.BoolVal(False),
                    "null-dereference",
                    "null のオブジェクトに対して仮想関数を呼んでいる",
                    op.header.strip(),
                )
            if op.results:
                state.vals[op.results[0]] = Value(
                    PtrType(OpaqueType("!cir.vptr")), null_place()
                )
            return None
        parent = self.cells[base.expr.cell]
        cell = self._vptr_cells.get(base.expr.cell)
        if cell is None:
            cell = self.new_cell(f"{parent.name}.vptr", PtrType(OpaqueType("!void")), 1)
            self._vptr_cells[base.expr.cell] = cell
        if cell not in state.data and cell not in state.ptr_data:
            self.alloc_state_cell(state, cell, initialized=True)
        if op.results:
            state.vals[op.results[0]] = Value(
                PtrType(OpaqueType("!cir.vptr")), Place(cell, _zero_offset())
            )
            # どのクラスの表を見ているか。呼び出しの行き先は「静的な型の表の、
            # この位置」という形でしか決まらないので、静的な型を運んでおく。
            m = re.search(r":\s*(!cir\.ptr<[^>]*>)\s*->", op.header)
            record = None
            if m is not None:
                try:
                    ptr_ty = self.ty(m.group(1))
                except Exception:
                    ptr_ty = None
                if isinstance(ptr_ty, PtrType):
                    record = self._record_name(str(ptr_ty.pointee))
            if record is None:
                record = self._record_name(parent.declared_ty) or self._record_name(
                    str(parent.elem_ty)
                )
            if record is not None:
                self._vptr_static[op.results[0]] = record
        return None

    def op_cir_vtable_get_virtual_fn_addr(self, op: Op, state: State):
        """仮想関数の実体の番地。

        行き先は静的な型の表から引く。これは「基底の実装を呼ぶ」という意味では
        ない。動的な型は分からないので、**基底に書かれた契約**だけを使って呼び
        出しを要約し、派生の実装がその契約を満たすことは別に確かめる（派生の
        契約が基底の契約を満たすかの検査）。基底の実装の本体は使わない。
        """
        m = re.search(
            r"get_virtual_fn_addr\s+(%[\w.]+)\[(\d+)\]", op.header.strip()
        )
        if m is None:
            raise UnsupportedConstruct(
                f"読み取れない get_virtual_fn_addr: {op.header.strip()}"
            )
        record = self._vptr_static.get(m.group(1))
        entries = self.vtables.get(record or "", [])
        index = int(m.group(2))
        if record is None or index >= len(entries):
            # 行き先が引けない。抽象基底の参照を通した呼び出しや、この翻訳単位に
            # 仮想関数表が無いクラスがこれにあたる。関数ごと諦めるのではなく、
            # 契約の無い関数を呼んだのと同じ扱いにして先へ進む。呼び出しの側で
            # 届く記憶域を捨てるので、知らないものを知っていることにはならない。
            self.gaps.append(
                "仮想呼び出しの行き先が引けないため、呼び出し先では何も確かめて"
                f"いない（クラス {record or '不明'}、{index} 番目）"
            )
            if op.results:
                state.vals[op.results[0]] = Value(
                    PtrType(OpaqueType("!cir.func")), Opaque()
                )
            return None
        symbol = entries[index]
        if op.results:
            ty = PtrType(OpaqueType("!cir.func"))
            state.vals[op.results[0]] = Value(ty, FunctionRef(symbol))
            self._virtual_targets.add(op.results[0])
        return None

    def op_cir_alloc_exception(self, op: Op, state: State):
        """投げる例外オブジェクトの置き場所。

        中身は追わない。`cir.throw` までのあいだに構築子が走るので、場所として
        だけ用意しておく。
        """
        tym = re.search(r"->\s*(!cir\.ptr<.*?)\s*$", op.header.strip())
        ty = self.ty(tym.group(1)) if tym else PtrType(OpaqueType("!void"))
        pointee = ty.pointee if isinstance(ty, PtrType) else OpaqueType("!void")
        cell = self.new_cell("例外オブジェクト", pointee, 1)
        # `cir.alloc.exception 8` の 8 は、その型のバイト数である。
        sizem = re.search(r"cir\.alloc\.exception\s+(\d+)", op.header)
        if sizem:
            self._cell_bytes[cell] = int(sizem.group(1))
        self.alloc_state_cell(state, cell, initialized=True)
        if op.results:
            state.vals[op.results[0]] = Value(ty, Place(cell, _zero_offset()))
        return None

    def _type_and_public_bases(self, type_id: str) -> list[str]:
        """型と、その公開の単一基底を根までたどった並び。

        `catch (const Base&)` が `Derived` を捕まえるのは、基底が公開で
        曖昧でないときである。`__si_class_type_info` はその場合にだけ使われる
        ので、たどってよい。
        The type and its public single bases up to the root. A `catch (const
        Base&)` catches a `Derived` when the base is public and unambiguous,
        which is exactly when `__si_class_type_info` is used.
        """
        chain = [type_id]
        seen = {type_id}
        current = type_id
        while True:
            info = self.module.globals.get(current)
            if info is None or not _SI_CLASS_RE.search(info.init_text):
                break
            refs = [
                name
                for name in _TYPEINFO_REF_RE.findall(info.init_text)
                if name != current
            ]
            if not refs or refs[0] in seen:
                break
            current = refs[0]
            seen.add(current)
            chain.append(current)
        return chain

    def op_cir_throw(self, op: Op, state: State):
        """例外を投げる。このパスは正常には戻らない。

        投げた先を追わないので、`throws { false }` と宣言した関数からの送出は
        捕まえられない。ここで止めるのは「投げる関数の正常系は検証できる」ように
        するためで、`throw` が本体にあるだけで関数まるごと検証できないのを避ける。
        An exception leaves on this path. Where it lands is not followed, so a
        throw out of a function declared `throws { false }` is not caught here.
        Stopping the path lets the normal paths of a throwing function be
        verified instead of giving up on the whole function.
        """
        if self.no_throw and state.in_try == 0:
            self.require(
                state,
                z3.BoolVal(False),
                "throws",
                "投げないと宣言した関数が `throw` に達している",
                op.header.strip(),
            )
        thrown_type = _THROW_TYPE_RE.search(op.header)
        caught_by_type = False
        if thrown_type is not None and self._try_catch_types:
            listed = self._try_catch_types[-1]
            caught_by_type = any(
                name in listed for name in self._type_and_public_bases(thrown_type.group(1))
            )
        surely_caught = state.in_try > 0 and (
            (bool(self._try_catches_all) and self._try_catches_all[-1]) or caught_by_type
        )
        if self._throw_points and state.in_try > 0:
            self._throw_points[-1].append(state.fork())
        if state.in_try > 0 and self._try_escapes and not surely_caught:
            self._try_escapes[-1] = True
        if not surely_caught:
            self.gaps.append(
                "`throw` から先（例外が飛んだあと）は検証していない"
            )
        state.status = "return"
        state.threw = True
        # この経路は `throw` で抜ける。出口で分かる誤り（解放忘れなど）は、
        # `return` ではなくここを指す。
        state.exit_loc = getattr(op, "loc", None)
        return [state]

    def op_cir_eh_typeid(self, op: Op, state: State):
        """例外の型 id。捕まえる側の照合に使うだけなので、値は追わない。"""
        if op.results:
            state.vals[op.results[0]] = Value(OpaqueType("!u32i"), Opaque())
        return None

    def op_cir_unreachable(self, op: Op, state: State):
        return self.op_cir_trap(op, state)

    # ---- 関数呼び出し ----------------------------------------------------

    @staticmethod
    def _call_arg_notes(header: str) -> list[str]:
        """呼び出しの型注釈を、引数ごとに切り出す。

        ClangIR は引数の型に `llvm.nonnull` や `llvm.dereferenceable` を付ける。
        参照引数と、非 static メンバ関数の `this` がこれにあたる。どちらも
        参照外しできる場所を指していることが呼び出し側の義務である。
        """
        head = header.strip()
        start = head.find(" : (")
        if start < 0:
            return []
        i = start + len(" : (")
        depth = 0
        notes: list[str] = []
        current: list[str] = []
        while i < len(head):
            ch = head[i]
            if ch in "<({[":
                depth += 1
            elif ch in ">)}]":
                if depth == 0:
                    notes.append("".join(current))
                    break
                depth -= 1
            elif ch == "," and depth == 0:
                notes.append("".join(current))
                current = []
                i += 1
                continue
            current.append(ch)
            i += 1
        return [note.strip() for note in notes if note.strip()]

    def op_cir_call(self, op: Op, state: State):
        m = re.search(r'cir\.call\s+@("[^"]*"|[\w.$]+)\(', op.header)
        if m is not None:
            symbol = _normalise_symbol(m.group(1))
            operands = op.operands
            virtual = False
        else:
            # 関数ポインタ経由の呼び出し。行き先を値から引く。
            indirect = re.search(r"cir\.call\s+(%[\w.]+)\(", op.header)
            target = (
                state.vals.get(indirect.group(1)) if indirect is not None else None
            )
            if indirect is None:
                raise UnsupportedConstruct(f"読み取れない呼び出し: {op.header.strip()}")
            operands = [name for name in op.operands if name != indirect.group(1)]
            virtual = indirect.group(1) in self._virtual_targets
            if target is not None and isinstance(target.expr, FunctionRef):
                symbol = target.expr.symbol
            else:
                # 行き先の分からない関数ポインタ。null を呼べば未定義動作で、
                # そうでなくても何をするかは分からないので、契約の無い呼び出し
                # として扱う（届く記憶域についての知識を捨てる）。
                definitely_null = (
                    target is not None
                    and isinstance(target.expr, Place)
                    and target.expr.is_null
                )
                if target is not None and isinstance(target.expr, Place):
                    self.require(
                        state,
                        z3.Not(z3.BoolVal(target.expr.is_null)),
                        "null-dereference",
                        "null の関数ポインタを呼び出している",
                        op.header.strip(),
                    )
                symbol = "(関数ポインタ)"
                if not definitely_null:
                    self.gaps.append(
                        "行き先の分からない関数ポインタを呼んでいる。"
                        "呼び出し先が何をするか分からないので、届く記憶域について"
                        "知っていたことを捨てた"
                    )

        # 戻り値の型を呼び出しの型注釈から取る。
        ret_ty: Type | None = None
        rm = RETURN_TYPE_RE.search(op.header.strip())
        if rm:
            ret_ty = self.ty(rm.group(1))

        args = [self.value_of(state, name) for name in operands]
        self._record_call_site(state, symbol, args)
        # try の中にいるなら、ここで例外が飛びうる。飛んだときに catch が見る
        # 状態は、この呼び出しの効果が入る前のものである。ただし「何も起きて
        # いない」とは言えない。呼び出し先は、投げるまでに書き換えているかも
        # しれないからである。書き換えうる先は、下で未知に戻す。
        throw_point: State | None = None
        if self._throw_points and state.in_try > 0:
            throw_point = state.fork()
            self._throw_points[-1].append(throw_point)
            if self._try_escapes:
                self._try_escapes[-1] = True
        # 呼び出しの直前の状態。事後条件の `old(...)` はここで読む。
        before_call = state.fork()

        # 参照外しできる場所を渡しているか。非 static メンバ関数の `this` と
        # 参照引数には、ClangIR が `llvm.nonnull` を付ける。これを見ないと、
        # null や解放済みのオブジェクトに対するメンバ関数の呼び出しが素通りする。
        # メンバに直に触れば捕まるのに、関数を1枚はさむと消える、という食い違いに
        # なっていた。
        for index, note in enumerate(self._call_arg_notes(op.header)):
            if "llvm.nonnull" not in note or index >= len(args):
                continue
            target = args[index].expr
            if isinstance(target, Place):
                self.check_access(state, target, op, "受け渡し（呼び出し先が参照外しする引数）")

        callee = self.module.funcs.get(symbol)
        # スレッドへ渡した記憶域を覚えておく。thread_args は検証器側に持つので、
        # 呼び出しのあとに記憶域を忘れても消えない。
        self._track_thread(state, symbol, args, op)


        # 移動元のオブジェクトを使っていないか。規格は moved-from を「有効だが
        # 未規定の状態」としているので、読むこと自体は未定義動作ではない。事前
        # 条件が課されている操作（unique_ptr::operator* など）は上の engaged で
        # 捕まるので、ここでは値が当てにならないことだけを報告する。
        if (
            callee is not None
            and callee.special not in ("move-ctor", "move-assign", "dtor")
            and args
            and isinstance(args[0].expr, Place)
            and not args[0].expr.is_null
        ):
            moved = state.flags.get((args[0].expr.cell, "moved"))
            if moved is not None and self._satisfiable([*state.pc, moved]):
                owner = self.cells.get(args[0].expr.cell)
                label = owner.name if owner is not None else "そのオブジェクト"
                self.gaps.append(
                    f"`{label}` は move したあとのオブジェクトで、"
                    f"`{demangle(symbol)}` がその値を使っている。"
                    "規格違反ではないが、値は未規定である"
                )

        # 戻らない関数。`assert(cond)` は「cond が偽なら __assert_rtn を呼ぶ」
        # という形で現れるので、ここでパスを打ち切ると、残るパスには cond が
        # 成り立っていることになる。既存のコードが `<cassert>` で守っている
        # 箇所を、書き換えずに検証できる。
        # A function that does not return. `assert(cond)` appears as "call
        # __assert_rtn if cond is false", so cutting the path here leaves cond
        # holding on the paths that remain, and existing code guarded with
        # `<cassert>` can be verified as written.
        if symbol in _NORETURN_SYMBOLS:
            state.status = "return"
            self.assumed_calls.append(f"{demangle(symbol)}（戻らない関数）")
            return [state]

        # 本体の途中に置かれた表明と仮定。C++26 の contract_assert は文なので
        # 属性では表せず、本体の無い関数の呼び出しとして残してある。
        if symbol in ("proof_assert", "proof_assume") and len(args) == 1:
            cond = self._to_bool(self._value_to_bv(args[0]))
            if symbol == "proof_assert":
                self.require(
                    state, cond, "assert", "本体に書かれた表明が成り立つ", op.header.strip()
                )
            else:
                state.pc.append(cond)
                self.gaps.append(
                    "本体に書かれた `proof_assume` を、証明せずに仮定として使った"
                )
            return None
        callee_spec = self.specs.get(symbol)
        if virtual and callee_spec is not None:
            # 仮想呼び出しでは、基底の**書かれた**契約だけを使う。本体から読み
            # 取った効果は基底の実装のものなので、派生がそれより多くを書き換えて
            # いれば成り立たない。書かれた契約が無ければ、契約の無い呼び出しと
            # して扱う（呼び出し先が何を書き換えたか分からない、という扱い）。
            written = [c for c in callee_spec.clauses if c.origin != "inferred"]
            if written:
                callee_spec = replace(callee_spec, clauses=written)
                self.virtual_calls.append(symbol)
            else:
                callee_spec = None
                self.virtual_calls.append(f"{symbol}（契約なし）")
        callee = self.module.funcs.get(symbol)
        if callee_spec is None:
            # C++ 標準ライブラリは、あらかじめ契約が付いているものとして扱う。
            reason = stdlib.unsupported_reason(symbol)
            if reason is not None:
                raise UnsupportedConstruct(reason)
            callee_spec = stdlib.lookup(symbol)
            if callee_spec is not None:
                self.stdlib_used.append(symbol)



        # 例外が飛んだ経路では、呼び出し先が投げるまでに何を書き換えたかが
        # 分からない。宣言があればその範囲を、無ければ届く範囲をまるごと未知に
        # 戻す。戻さずに「呼び出し前のまま」としてしまうと、書き換えられたのに
        # 変わっていないことにして証明してしまう。
        if throw_point is not None:
            self._forget_on_throw(throw_point, callee_spec, args)

        # 戻り値は未知の値として置く。
        result: Value | None = None
        if ret_ty is not None and not isinstance(ret_ty, VoidType) and op.results:
            if isinstance(ret_ty, IntType):
                result = Value(ret_ty, z3.BitVec(self.fresh(f"call.{symbol}"), ret_ty.width))
            elif isinstance(ret_ty, BoolType):
                result = Value(ret_ty, z3.Bool(self.fresh(f"call.{symbol}")))
            elif isinstance(ret_ty, PtrType):
                # 返ってきたポインタの指す先を、新しい記憶域として用意する。
                # 呼び出しごとに別の記憶域になる（確保関数は毎回別の領域を返す）。
                label = stdlib.result_label(symbol) or f"{demangle(symbol)}() の戻り値"
                if any(c.name == label for c in self.cells.values()):
                    label = f"{label}#{1 + sum(1 for c in self.cells.values() if c.name.startswith(label))}"
                allocating = callee_spec is not None and bool(
                    callee_spec.of_kind("allocates")
                )
                cell = self.new_cell(label, ret_ty.pointee, None, external=True)
                # 確保したばかりの記憶域は不定値を持つ（[basic.indet]）。
                self.alloc_state_cell(state, cell, initialized=not allocating)
                if allocating:
                    self.cells[cell].heap = True
                    # 確保した大きさが定数なら控える。要素型が定まったところで
                    # 要素数に直す（`op_cir_cast` の bitcast）。
                    if args and not isinstance(args[0].expr, (Place, Opaque)):
                        simplified = z3.simplify(args[0].expr)
                        if z3.is_bv_value(simplified):
                            self.cells[cell].alloc_bytes = simplified.as_long()
                result = Value(ret_ty, Place(cell, _zero_offset()))
            else:
                result = Value(ret_ty, Opaque())
            # コンセプトで縛った関数オブジェクトなら、規格がそのコンセプトに
            # 課す要件を仮定する。戻り値は「引数が同じなら同じ値」になる。
            # 仮定を置かないと、同じ値どうしの比較が呼ぶたびに違う答えを返す
            # ことになり、並べ替えについて何も言えない。
            concept = self._constrained_callable(symbol)
            if concept is not None and isinstance(ret_ty, (IntType, BoolType)):
                replaced = self._assume_concept_axioms(
                    symbol, concept, args, result, state
                )
                if replaced is not None:
                    result = replaced
            state.vals[op.results[0]] = result

        if callee_spec is None and re.match(r"^_Z(?:nw|na|dl|da)", symbol):
            # 確保・解放の関数に見えるのに、既知のどの形にも当たらない。
            # 黙って外部関数として扱うと、解放漏れの検査が消えてしまう。
            self.gaps.append(
                f"`{symbol}` は確保または解放の関数に見えるが、既知の形に当たらない"
                "（資源の検査が行われていない）。契約に `allocates` や `frees` を"
                "書けば検査できる"
            )

        if callee_spec is None:
            # 契約が無い関数。呼び出し先が何を書き換えたか分からないので、外から
            # 触れる記憶域はすべて未知に戻す。グローバル変数と、渡したポインタの
            # 指す先がそれにあたる。戻り値も未知のままにしておけば健全だが、
            # 呼び出し先で未定義動作が起きないことは何も言えない。
            #
            # ただし、コンセプトで縛った述語・関係は引数を書き換えない。規格が
            # そう課している（[concept.predicate]、[concept.relation]）。ここで
            # 忘れると、`comp(a, b) && comp(b, a)` の 2 回目が別の値についての
            # 比較になり、非対称性の公理が繋がらない。実際それで証明できなかった。
            # 縛られているかは、純粋性の判定を外して見る。`_constrained_callable`
            # は純粋でないものに None を返すので、そのままでは「縛られていない」
            # と区別が付かず、理由を報告できない。
            impure = self._body_breaks_concept(symbol)
            bound = bool(
                self.current_symbol
                and constraining_concepts(self.current_symbol)
                and _CALL_OPERATOR_RE.search(symbol)
            )
            if not bound or impure is not None:
                self.forget_reachable(state, args)
                if impure is not None and bound:
                    # コンセプトは純粋であることを課すが、本体がそれを満たして
                    # いない。仮定を使うと偽の証明になるので、使わない。
                    self.gaps.append(
                        f"`{demangle(symbol)}` はコンセプトで縛られているが、"
                        f"{impure}。コンセプトが課す要件（引数を書き換えない）を"
                        "満たしていないので、公理を仮定に使わなかった"
                    )
            else:
                self.assumed_calls.append(
                    f"{demangle(symbol)}（コンセプトが課す通り、引数を書き換えないものとして扱う）"
                )
            # 印づけは忘却のあとに行う。先に立てると、ここで消えてしまう。
            self._mark_moved(state, callee, args)
            self.unchecked_calls.append((symbol, callee is None or not callee.body))
            return None

        # 仮引数名が要るのは、事前・事後条件や modifies を評価するときだけ。
        # 資源の指定は this / result / argN でも書けるので、名前が分からなくても進める。
        needs_bindings = bool(
            callee_spec.of_kind("requires")
            or callee_spec.of_kind("ensures")
            or callee_spec.of_kind("modifies")
            or callee_spec.of_kind("returns_pred")
        )
        try:
            bindings = self._callee_bindings(symbol, callee, callee_spec, args)
        except UnsupportedConstruct:
            if needs_bindings:
                raise
            bindings = {}

        # 自分自身を呼んでいるなら、測度が減ることを確かめる。これで再帰が
        # 有限で終わることが言える。
        if symbol == self.current_symbol and self.entry_measures:
            self.recursive_calls += 1
            call_bindings = bindings or self._callee_bindings(
                symbol, callee, callee_spec, args
            )
            for clause, entry_value in self.entry_measures:
                here = self.eval_spec(
                    clause.expr, state, None, bindings=call_bindings, local_scope=False
                )
                self.obligations.append(
                    Obligation(
                        kind="decreases-bound",
                        message=f"再帰の測度 `{clause.source}` が 0 以上である",
                        condition=self._to_bv(entry_value) >= 0,
                        path=state.path,
                        detail=f"{clause.line} 行目",
                    )
                )
                self.obligations.append(
                    Obligation(
                        kind="decreases",
                        message=f"再帰呼び出しで測度 `{clause.source}` が減る",
                        condition=self._to_bv(here) < self._to_bv(entry_value),
                        path=state.path,
                        detail=f"{clause.line} 行目",
                    )
                )

        # 渡したポインタを、呼び出し先が関数より長く生きるところへ入れる。
        # 局所変数のアドレスを渡すと、この関数を抜けた時点で宙に浮く。
        for clause in callee_spec.of_kind("escapes"):
            try:
                _, place = self._resource_target(
                    clause, args, bindings, result, with_place=True
                )
            except UnsupportedConstruct as exc:
                # 黙って飛ばすと、局所変数のアドレスが外へ出る検査が行われない
                # まま通る。書いた本人は効いているつもりのままになる。
                self._note_ignored_clause(clause, callee_spec.name, str(exc))
                continue
            if place.is_null or not self._is_local(place.cell):
                continue
            self.require(
                state,
                z3.BoolVal(False),
                "dangling-store",
                f"局所変数 `{self.cells[place.cell].name}` のアドレスを "
                f"`{callee_spec.name}` へ渡している。呼び出し先はこれを関数より"
                "長く生きるところへ入れる",
                op.header.strip(),
            )

        # 呼び出し側の義務: 呼び出し先の事前条件を満たすこと。
        for clause in callee_spec.of_kind("requires"):
            self.obligations.append(
                Obligation(
                    kind="call-precondition",
                    message=f"`{callee_spec.name}` の事前条件 `{clause.source}` を呼び出し前に満たす",
                    condition=self.eval_spec(clause.expr, state, None, bindings=bindings, local_scope=False),
                    path=state.path,
                    detail=op.header.strip(),
                    loc=op.loc,
                )
            )

        # 本体を読み切った関数。効果の一覧は完全だが、どの記憶域を書き換えるかは
        # 推論していないので、中身は未知に戻す。無効化は推論したとおりに扱うので、
        # 取り出してあったイテレータは、無効にすると分かったときだけ無効になる。
        # 効果を反映する前に行う。あとで行うと、いま立てた状態まで消えてしまう。
        if (
            callee_spec.of_kind("summarized")
            and not callee_spec.of_kind("modifies")
            and not callee_spec.of_kind("readonly")
        ):
            self.forget_reachable(state, args, invalidate=False)
        elif (
            callee_spec.clauses
            and all(c.origin == "inferred" for c in callee_spec.clauses)
            and not callee_spec.of_kind("modifies")
        ):
            # 効果は読み取れたが、本体の中に契約の無い呼び出しが残っていて
            # 読み切れていない。読み取れた効果のほかに何をするか分からないので、
            # 契約の無い関数と同じく、届く記憶域をすべて捨てる。効果が1つでも
            # 付いたとたんに検査が消える、という向きの誤りを防ぐ。
            self.forget_reachable(state, args, invalidate=True)

        # 資源の取得・解放を状態に反映する。
        self._apply_resource_effects(op, state, callee_spec, args, bindings, result)

        # 呼び出し先が書き換える記憶域の内容を、未知の値に戻す。`modifies` に
        # 挙がっていないものは変わらないので、呼び出し元の知識をそのまま保てる。
        # `swaps` が入れ替える状態を、忘却より前に控える。`modifies { a }` は
        # 「a については何も分からなくなる」という意味なので、先に忘れられると
        # 入れ替える値そのものが消えてしまう。控えておけば、同じ契約に
        # `modifies` と `swaps` を並べて書ける。
        swap_saved: list[tuple[int, int, str, object, object]] = []
        for clause in callee_spec.of_kind("swaps"):
            if not isinstance(clause.expr, spec_mod.Ref) or len(args) < 2:
                self._note_ignored_clause(
                    clause, callee_spec.name, "状態の名前と、入れ替える 2 つの引数が要る"
                )
                continue
            left, right = args[0].expr, args[1].expr
            if not (isinstance(left, Place) and isinstance(right, Place)):
                self._note_ignored_clause(
                    clause, callee_spec.name, "引数がオブジェクトでない"
                )
                continue
            if left.is_null or right.is_null or left.cell == right.cell:
                continue
            name = clause.expr.name
            if name in _COUNTER_STATE:
                for cell in (left.cell, right.cell):
                    if name == HELD_VALUE:
                        self.object_counter(state, cell, HELD_VALUE, nonneg=False)
                    else:
                        self.object_counter(state, cell, name)
                store = state.counters
            else:
                store = state.flags
                self.object_flag(state, left.cell, name)
                self.object_flag(state, right.cell, name)
            swap_saved.append(
                (
                    left.cell,
                    right.cell,
                    name,
                    store.get((left.cell, name)),
                    store.get((right.cell, name)),
                )
            )

        for clause in callee_spec.of_kind("modifies"):
            expr = clause.expr
            if isinstance(expr, (spec_mod.Range, spec_mod.Index)):
                target = self._spec_place(expr.base, state, bindings)
                if target is None:
                    continue
                if isinstance(expr, spec_mod.Index):
                    low = high = self._offset_of(
                        self.eval_spec(
                            expr.index, state, result, bindings=bindings, local_scope=False
                        )
                    )
                else:
                    low = self._offset_of(
                        self.eval_spec(
                            expr.low, state, result, bindings=bindings, local_scope=False
                        )
                    )
                    high = self._offset_of(
                        self.eval_spec(
                            expr.high, state, result, bindings=bindings, local_scope=False
                        )
                    )
                self.reset_range(state, target, target.offset + low, target.offset + high)
                continue
            # `modifies { *this.data_ }` のように、資源の指定では書けない形も
            # 書き換え先として指せる。まず式の指す場所として読み、だめなら
            # 資源の指定として読む。
            place = None
            # `*p` は「p の指す先」なので、場所としては `p` の値を読む。
            inner = clause.expr
            if isinstance(inner, spec_mod.Unary) and inner.op == "*":
                inner = inner.operand
            try:
                place = self._spec_place(inner, state, bindings)
            except UnsupportedConstruct:
                place = None
            if place is None:
                # 指す先まで辿れないときは、その式の根にあるオブジェクトを
                # まるごと未知にする。狭く当てられないなら広く当てるほうが
                # 安全側になる。
                base = clause.expr
                while True:
                    if isinstance(base, spec_mod.Unary):
                        base = base.operand
                    elif isinstance(base, spec_mod.Member):
                        base = base.base
                    elif isinstance(base, (spec_mod.Index, spec_mod.Range)):
                        base = base.base
                    else:
                        break
                try:
                    place = self._spec_place(base, state, bindings)
                except UnsupportedConstruct:
                    place = None
            if place is None:
                _, place = self._resource_target(
                    clause, args, bindings, result, with_place=True
                )
            if not place.is_null:
                for cell in self.with_members({place.cell}):
                    self.forget_cell(state, cell)

        # ロックを保持したまま、待つ操作を呼んでいないか。他のスレッドはその
        # あいだロックを取れないので、待ち時間が呼び出し先の都合で決まる。
        if callee_spec.of_kind("blocking"):
            # 待つあいだ手放されるロックは数えない。`condition_variable::wait` は
            # 渡したロックを保持して呼ぶことが規格の事前条件なので
            # （[thread.condition.condvar]/7）、これを数えると正しい用法が
            # すべて誤りになる。
            released = set()
            for arg in args[1:]:
                if not isinstance(arg.expr, Place):
                    continue
                owned = state.owns.get(arg.expr.cell)
                if owned:
                    released.add(owned)
                guard = self.cells.get(arg.expr.cell)
                if guard is not None:
                    released.add(guard.name)
            holding = sorted(
                name
                for name, kind in state.held.items()
                if kind.startswith("lock") and name not in released
            )
            if holding:
                self.require(
                    state,
                    z3.BoolVal(False),
                    "blocking-while-locked",
                    f"`{callee_spec.name}` は待つ操作だが、"
                    + "、".join(holding)
                    + " を保持したまま呼んでいる",
                    op.header.strip(),
                )

        # 例外が飛びうる呼び出し。自分が「投げない」と宣言していて、try の外なら、
        # その例外は関数の外へ出てしまう。
        if self.no_throw and state.in_try == 0:
            for clause in callee_spec.of_kind("throws"):
                condition = self.eval_spec(
                    clause.expr, state, result, bindings=bindings, local_scope=False
                )
                self.obligations.append(
                    Obligation(
                        kind="throws",
                        message=f"`{callee_spec.name}` が例外を投げる条件 "
                        f"`{clause.source}` が成り立たない",
                        condition=z3.Not(self._to_bool(condition)),
                        path=state.path,
                        detail=op.header.strip(),
                        loc=op.loc,
                    )
                )

        # 持っている値は、この呼び出しでいったん捨てる。置き直すのは、そのための
        # 契約（`held this ≡ …`）を持つ呼び出しだけである。覆い漏らした操作が
        # あっても「分からない」側に倒れるので、古い値が残って偽の証明が通ること
        # はない。契約の無い呼び出しは、もともと記憶域ごと忘れる。
        # 中身を変えうる呼び出しでは、持っている値をいったん捨てる。置き直すのは
        # そのための契約（`held this ≡ …`）だけである。捨てずに新しい値と等号で
        # 結ぶと、古い値との間で矛盾が起き、そこから何でも証明できてしまう
        # （実際に `o = 3; o = 7;` で起きた）。読むだけの呼び出しでは捨てない。
        mutating = any(c.kind in MUTATING_CLAUSES for c in callee_spec.clauses)
        if mutating and args and isinstance(args[0].expr, Place):
            # 自分自身への代入では捨てない。`o = o` で中身が分からなくなるのは
            # 行き過ぎで、相手から受け取るものが自分の持ち物だからである。
            same = (
                len(args) >= 2
                and isinstance(args[1].expr, Place)
                and args[1].expr.cell == args[0].expr.cell
            )
            if not args[0].expr.is_null and not same:
                state.counters.pop((args[0].expr.cell, HELD_VALUE), None)
                # 要素の値も捨てる。どの添字がどう変わるかまでは追えないので、
                # 中身を変えうる操作ではまとめて捨てる。捨てないと
                # `assign(3, 999999)` のあとも要素が元の範囲にある、という嘘を
                # 証明できてしまう（実際に作り込んだ）。
                #
                # 「末尾に足すだけなら覚えていてよい」と例外を作りかけたが、
                # 契約表の項目名を symexec の側にも書くことになり、綴りがずれて
                # 無言で効かなくなった。同じものを 2 か所に置かない。
                state.elements.pop(args[0].expr.cell, None)

        # 列を書き換えるアルゴリズム。イテレータの由来にある列の要素を捨てる。
        # 捨てないと「並べ替えたあとも 0 番目は 3 のまま」という嘘を証明できて
        # しまう（実際に作り込んだ）。
        # 引数のオブジェクトに旗を立てる。`regex_search` が `match_results` を
        # 使える状態にする、といった形に要る。
        for clause in callee_spec.of_kind("sets_arg"):
            names = (
                clause.expr.name
                if isinstance(clause.expr, spec_mod.Ref)
                else clause.source
            ).split()
            if len(names) != 2:
                self._note_ignored_clause(
                    clause, callee_spec.name, "引数と旗の 2 つを書くこと"
                )
                continue
            which, flag = names
            try:
                target = self._named_argument(which, args, bindings, result)
            except UnsupportedConstruct as exc:
                self._note_ignored_clause(clause, callee_spec.name, str(exc))
                continue
            if not isinstance(target.expr, Place) or target.expr.is_null:
                continue
            state.flags[(target.expr.cell, flag)] = z3.BoolVal(True)

        # 先頭と個数で表す範囲。大きさの分かる領域でだけ、その個数が収まって
        # いることを確かめる。分からない領域では、確かめていないことを報告する。
        for clause in callee_spec.of_kind("counted_range"):
            parts = clause.expr if isinstance(clause.expr, spec_mod.Ref) else None
            names = (parts.name if parts else clause.source).split()
            if len(names) != 2:
                self._note_ignored_clause(
                    clause, callee_spec.name, "先頭と個数の 2 つを書くこと"
                )
                continue
            where, how_many = names
            try:
                place_arg = self._named_argument(where, args, bindings, result)
                count_arg = self._named_argument(how_many, args, bindings, result)
            except UnsupportedConstruct as exc:
                self._note_ignored_clause(clause, callee_spec.name, str(exc))
                continue
            place = place_arg.expr
            if not isinstance(place, Place) or place.is_null:
                continue
            if place.cell not in self.cells:
                continue
            derived = state.derived.get(place.cell)
            if derived is not None:
                origin = derived[0]
                if origin in self.cells:
                    place = Place(origin, _zero_offset())
            info = self.cells[place.cell]
            known = self.element_count(state, place.cell)
            if known is None:
                note = (
                    f"`{info.name}` の大きさが分からないので、"
                    f"{callee_spec.name} が触る個数が収まっているかどうかを"
                    "確かめていない（契約に `size p` を書くと確かめられる）"
                )
                if note not in self.gaps:
                    self.gaps.append(note)
                continue
            bound = known[0]
            if bound.size() != 64:
                bound = (
                    z3.ZeroExt(64 - bound.size(), bound)
                    if bound.size() < 64
                    else z3.Extract(63, 0, bound)
                )
            how = self._to_offset(self._value_to_bv(count_arg))
            self.require(
                state,
                z3.ULE(how + self._to_offset(place.offset), bound),
                "out-of-bounds",
                f"{callee_spec.name} が触る個数が `{info.name}` に収まっている",
                op.header.strip(),
            )

        # 終端まで読む文字列。大きさの分かる領域でだけ、終端がその中にあること
        # を確かめる。分からない領域で言うと、`strlen(p)` が `const char*` の
        # 引数では必ず落ちる。呼び出し側がそれを示す手立ては無いので、事前条件
        # としては書けない。
        for clause in callee_spec.of_kind("nul_terminated"):
            try:
                _, place = self._resource_target(
                    clause, args, bindings, result, with_place=True
                )
            except UnsupportedConstruct as exc:
                self._note_ignored_clause(clause, callee_spec.name, str(exc))
                continue
            if place.is_null or place.cell not in self.cells:
                continue
            info = self.cells[place.cell]
            count = self.element_count(state, place.cell)
            if count is None:
                continue
            width = self._element_bytes(info.elem_ty)
            bound = count[0]
            if bound.size() != 64:
                bound = (
                    z3.ZeroExt(64 - bound.size(), bound)
                    if bound.size() < 64
                    else z3.Extract(63, 0, bound)
                )
            if width > 1:
                bound = bound * z3.BitVecVal(width, 64)
            nul = self._to_offset(self.object_counter(state, place.cell, NUL_INDEX))
            inside = z3.ULT(nul + self._to_offset(place.offset), bound)
            # 終端の位置が分からないだけのときに咎めない。書き込みのあとは位置を
            # 捨てるので、`char buf[8] = "abc"; buf[3] = 'd';` のように終端が
            # 確かに中にある列まで落ちてしまう。確実に外にあると言えるときだけ
            # 報告する。
            probe = z3.Solver()
            probe.set("timeout", 2000)
            probe.add(state.pc)
            probe.add(inside)
            if probe.check() != z3.unsat:
                continue
            self.require(
                state,
                inside,
                "out-of-bounds",
                f"`{info.name}` の終端がその領域の中にある"
                f"（{callee_spec.name} は終端まで読む）",
                op.header.strip(),
            )

        if callee_spec.of_kind("writes_elements"):
            for arg in args:
                place = arg.expr
                if not isinstance(place, Place):
                    continue
                # 参照として渡された場合は `origin`、イテレータのように値で
                # 返ってきたものを入れた記憶域なら `derived` に由来がある。
                if place.origin is not None:
                    state.elements.pop(place.origin, None)
                found = state.derived.get(place.cell)
                if found is not None:
                    state.elements.pop(found[0], None)

        # 所有だけを手放し、解放はしない（`unique_ptr::release`）。握っていた資源は
        # 生きたままなので、返したポインタがその資源を指すようにする。こうすると、
        # 受け取った側が `delete` すれば対応が取れ、しなければ漏れとして残る。
        # 追跡できていない資源のときは、確かめていないものとして印を付ける。
        for _clause in callee_spec.of_kind("hands_over"):
            if not (args and isinstance(args[0].expr, Place)) or args[0].expr.is_null:
                continue
            guard = args[0].expr.cell
            owned = state.owns.pop(guard, None)
            if op.results and result is not None:
                if owned is not None:
                    for ident, cell in self.cells.items():
                        if cell.name == owned:
                            state.vals[op.results[0]] = Value(
                                result.ty, Place(ident, z3.BitVecVal(0, 64))
                            )
                            break
                elif isinstance(result.expr, Place) and not result.expr.is_null:
                    # どこから来た記憶域か分からない。解放してよいかどうかも、
                    # 解放されずに残るかどうかも確かめられない。黙って通すと
                    # 漏れを見逃したまま「証明できた」と言ってしまう。
                    self.untracked_resources.add(self.cells[result.expr.cell].name)
                    self.gaps.append(
                        f"`{callee_spec.name}` が返した記憶域の出どころを追えて"
                        "いないため、解放されるかどうかを確かめていない"
                    )

        # 相手と状態を入れ替える（`swap`）。入れ替えだけなので、どちらも
        # 分からなくなることはない。契約が無いと、`a.swap(b)` のあとに
        # `*a` が使えるかどうかさえ言えなくなる。
        # 鍵の在否を書き換える。これも `modifies` の忘却より後に置く。
        # 前に置くと、`modifies { s }` が同じ契約の `removes { k }` を
        # 打ち消してしまう。
        for kind, value in (("inserts", True), ("removes", False)):
            for clause in callee_spec.of_kind(kind):
                if not (args and isinstance(args[0].expr, Place)):
                    self._note_ignored_clause(
                        clause, callee_spec.name, "第1引数が入れ物でない"
                    )
                    continue
                try:
                    key = self.eval_spec(
                        clause.expr, state, result, bindings=bindings, local_scope=False
                    )
                except UnsupportedConstruct as exc:
                    self._note_ignored_clause(clause, callee_spec.name, str(exc))
                    continue
                raw = self._key_value(state, key)
                if raw is None:
                    self._note_ignored_clause(
                        clause, callee_spec.name, "鍵が整数として読めない"
                    )
                    continue
                raw = self._member_key(raw)
                table = self.object_members(state, args[0].expr.cell, raw.sort())
                state.members[args[0].expr.cell] = z3.Store(
                    table, raw, z3.BoolVal(value)
                )

        # 第1引数のその状態を、分からなくする。`clears`（偽にする）と違い、
        # 真偽のどちらとも言わない。イテレータを動かしたあと、終端かどうかが
        # 分からなくなるのがこれにあたる。偽にすると「終端ではない」と断じる
        # ことになり、最後の要素から進めた形で嘘になる。
        for clause in callee_spec.of_kind("forgets"):
            if not isinstance(clause.expr, spec_mod.Ref):
                self._note_ignored_clause(
                    clause, callee_spec.name, "状態の名前を 1 つ書くこと"
                )
                continue
            if args and isinstance(args[0].expr, Place):
                cell = args[0].expr.cell
                name = clause.expr.name
                # 消すだけでは足りない。`past_end` のように既定が偽の旗は、
                # 消すと「偽である」に戻ってしまい、断じたのと同じになる。
                # 新しい未知の値を置いて、どちらとも言わない状態にする。
                label = self.cells[cell].name if cell in self.cells else str(cell)
                if (cell, name) in state.flags or name in self._DEFAULT_FALSE_FLAGS:
                    state.flags[(cell, name)] = z3.Bool(
                        self.fresh(f"flag.{label}.{name}#{cell}")
                    )
                else:
                    state.flags.pop((cell, name), None)
                state.counters.pop((cell, name), None)

        # オブジェクトの状態を書き換える（std::optional が値を持つかなど）。
        # `modifies` による忘却より後に置く。前に置くと、同じ契約に書いた
        # `modifies { b }` が、その契約自身の `clears { engaged }` を
        # 打ち消してしまう。
        for kind, value in (("sets", True), ("clears", False)):
            for clause in callee_spec.of_kind(kind):
                if not isinstance(clause.expr, spec_mod.Ref):
                    self._note_ignored_clause(
                        clause, callee_spec.name, "状態の名前を 1 つ書くこと"
                    )
                    continue
                if not (args and isinstance(args[0].expr, Place)):
                    self._note_ignored_clause(
                        clause, callee_spec.name, "第1引数がオブジェクトでない"
                    )
                if args and isinstance(args[0].expr, Place):
                    state.flags[(args[0].expr.cell, clause.expr.name)] = z3.BoolVal(value)
                    # 呼び出し側から見れば、この関数も状態を変える関数である。
                    # `std::optional` に値を入れる関数を呼んだあとで、値を
                    # 持っていることが分からなくなるのを防ぐ。
                    if self._param_ref(args[0].expr) == "arg0":
                        state.inferred.add((kind, clause.expr.name, ""))

        # 控えておいた値で入れ替える。読んでいない状態でも先に記号を置いて
        # あるので、入れ替える前と後が別々の未知になることはない。
        for left_cell, right_cell, name, a, b in swap_saved:
            store = state.counters if name in _COUNTER_STATE else state.flags
            for cell, value in ((left_cell, b), (right_cell, a)):
                if value is None:
                    store.pop((cell, name), None)
                else:
                    store[(cell, name)] = value

        # 相手の状態をそのまま受け取る（コピー代入・ムーブ代入）。等号で結ぶと、
        # 古い状態との間で矛盾が起き、そこから何でも証明できてしまう。代入として
        # 扱えばその心配がない。相手が分からない状態なら、こちらも分からなく
        # なる。
        for clause in callee_spec.of_kind("copies"):
            if not isinstance(clause.expr, spec_mod.Ref):
                continue
            if len(args) < 2:
                continue
            dst, src = args[0].expr, args[1].expr
            if not (isinstance(dst, Place) and isinstance(src, Place)):
                continue
            if dst.is_null or src.is_null:
                continue
            name = clause.expr.name
            # 相手の状態が分かっていなくても、同じ記号で結ぶ。捨てて別々の未知に
            # すると、受け取ったほうが真で相手が偽、という組み合わせを解が選べて
            # しまう（`ensures { engaged dst ≡ engaged src }` に偽の反例が出た）。
            if name in _COUNTER_STATE:
                # 中身の値だけは負にもなるので、0 以上とは仮定しない。
                if name == HELD_VALUE:
                    carried = self.object_counter(
                        state, src.cell, HELD_VALUE, nonneg=False
                    )
                else:
                    carried = self.object_counter(state, src.cell, name)
                state.counters[(dst.cell, name)] = carried
            else:
                carried = self.object_flag(state, src.cell, name)
                state.flags[(dst.cell, name)] = carried
                # 呼び出し側から見れば、この関数も状態を変える関数である。相手の
                # 状態が分かっているときだけ、立てた・下ろしたとして伝える。
                # 分からないときは何も言わない。
                if self._param_ref(dst) == "arg0":
                    decided = z3.simplify(carried)
                    if z3.is_true(decided):
                        state.inferred.add(("sets", name, ""))
                    elif z3.is_false(decided):
                        state.inferred.add(("clears", name, ""))

        # 呼び出し側の仮定: 呼び出し先の事後条件。`old(...)` は、この呼び出しの
        # 直前の状態で読む。
        self._old_state = before_call
        for clause in callee_spec.of_kind("ensures"):
            names = {"result"}
            if clause.result_name:
                names.add(clause.result_name)
            saved = self._result_names
            self._result_names = names
            self._old_allowed = True
            try:
                if self._assume_pointer_member(state, clause.expr, bindings, result):
                    continue
                state.pc.append(
                    self.eval_spec(clause.expr, state, result, bindings=bindings, local_scope=False)
                )
            finally:
                self._result_names = saved
                self._old_allowed = False
        self._old_state = None

        # 呼び出し先がメンバ関数なら、戻ってきた時点でそのオブジェクトの型の
        # 不変条件が成り立っている。公開メンバ関数の出口で証明義務にしているので
        # 仮定してよい。これがないと、局所で構築したオブジェクトについて呼び出し
        # 側が不変条件を使えず、`full()` で確かめた直後の `push()` すら通らない。
        if args and isinstance(args[0].expr, Place) and not args[0].expr.is_null:
            place = args[0].expr
            info = self.cells.get(place.cell)
            record = self._record_name(info.declared_ty) if info is not None else None
            tspec = self.type_spec_for(record)
            if tspec is not None:
                record_text = info.declared_ty if info is not None else ""
                binds = self._type_invariant_bindings(state, place, record_text)
                for clause in tspec.of_kind("invariant"):
                    try:
                        state.pc.append(
                            self.eval_spec(
                                clause.expr, state, None, bindings=binds, local_scope=False
                            )
                        )
                    except UnsupportedConstruct as exc:
                        # 仮定として置けなかった不変条件。置かないほうが安全側
                        # だが、書いた本人には効いているように見える。
                        self._note_ignored_clause(clause, tspec.name, str(exc))
                        continue

        self.assumed_calls.append(callee_spec.name)

        # イテレータの参照外し。取り出した値は、元の列の要素の値と結びつかない。
        # 位置を追っていないためで、`∀ j. elem v j ≤ 1000` と書いても範囲 for の
        # 中では使えない。添字で書けば（`v[i]`）結びつく。落ちたときだけ出す。
        wants_elements = bool(self.fspec) and any(
            "elem " in (clause.source or "") for clause in self.fspec.clauses
        )
        if (
            wants_elements
            and callee_spec.name.startswith("イテレータの参照外し")
            and args
        ):
            place = args[0].expr
            if isinstance(place, Place):
                origin = place.origin
                derived = state.derived.get(place.cell)
                holder = origin if origin is not None else (
                    derived[0] if derived else None
                )
                if holder is not None and holder in state.elements:
                    name = (
                        self.cells[holder].name if holder in self.cells else str(holder)
                    )
                    self.hints.append(
                        f"イテレータから取り出した値は、`{name}` の要素の値と"
                        "結びつかない（位置を追っていないため）。"
                        "添字で書けば（`v[i]`）結びつく"
                    )

        # 本体から効果だけを読み取った構築。どこを書き換えたかは分かるが、書いた
        # 値は分からない。既定のメンバ初期化子がこれにあたり、`p.a + p.b` が
        # 桁あふれしうると報告される理由がここにある。判定は下げず、注意として
        # 伝える（契約を書けば値まで使える）。
        if (
            callee_spec.clauses
            and all(c.origin == "inferred" for c in callee_spec.clauses)
        ) and re.search(
            r"C[12](?:B\d+[0-9a-z_]+)?(?:I.*)?E", symbol
        ):
            self.hints.append(
                f"`{callee_spec.name}` からは効果（どこを書き換えたか）だけを"
                "読み取っている。書いた値は分からないので、既定のメンバ初期化子の"
                "値は使えない（構築に契約を書けば使える）"
            )

        # ラムダの本体。効果は読めるが、戻り値が何になるかは読まない。黙って
        # 任意の値にすると、反例にマングル名だけが出て、理由が分からない。
        # 契約は書ける。名前を持たないのでマングル名で指し、閉包が第 1 引数に
        # 来る（54-lambda を参照）。そのマングル名をそのまま出して、書き写せる
        # ようにする。
        if result is not None and _LAMBDA_CALL_RE.search(symbol):
            self.hints.append(
                "ラムダの戻り値は任意の値として扱う。本体からは効果（どこを"
                "書き換えたか）だけを読み、戻り値が何になるかは読まない。"
                "戻り値について言いたければ、ラムダ自身に契約を書くこと。"
                f"名前を持たないのでマングル名で指す: "
                f"`fn {symbol} (self : closure, ...) -> ...`"
            )

        # 取れたかどうかが戻り値で決まる操作（try_lock）。取れた道と取れなかった
        # 道の両方を作る。どちらか一方に決めてしまうと、続く unlock を誤って
        # 咎めるか、取れていないのに握っていることにしてしまう。
        tries = callee_spec.of_kind("tries_acquire")
        if tries and op.results and result is not None:
            taken = state
            missed = state.fork()
            for clause in tries:
                try:
                    target = self._resource_target(clause, args, bindings, result)
                except UnsupportedConstruct as exc:
                    # 黙って飛ばすと、取れた側で握ったことにならない。あとの
                    # unlock を誤って咎めたり、二重の取得を見逃したりする。
                    self._note_ignored_clause(clause, callee_spec.name, str(exc))
                    target = None
                if target is None:
                    continue
                if target in taken.held:
                    # すでに握っているものを try_lock すると、再帰でなければ
                    # 動作は未定義である（[thread.mutex.requirements.mutex]）。
                    self.require(
                        taken,
                        z3.BoolVal(False),
                        "double-lock",
                        f"`{self.lock_decls.get(target, target)}` をすでに握った"
                        "まま try_lock している",
                        op.header.strip(),
                    )
                else:
                    taken.held[target] = f"lock{clause.qualifier}"
                    self.lock_summary.add(self.lock_decls.get(target, target))
            taken.vals[op.results[0]] = Value(result.ty, z3.BoolVal(True))
            missed.vals[op.results[0]] = Value(result.ty, z3.BoolVal(False))
            return [taken, missed]

        # 戻り値を持たない形（`unique_lock` を try_to_lock で構築する）。取れた
        # かどうかは `owns_lock()` で分かるので、旗に残しておく。
        if tries and args and isinstance(args[0].expr, Place):
            taken = state
            missed = state.fork()
            guard = args[0].expr.cell
            for clause in tries:
                try:
                    target = self._resource_target(clause, args, bindings, result)
                except UnsupportedConstruct as exc:
                    # 黙って飛ばすと、取れた側で握ったことにならない。あとの
                    # unlock を誤って咎めたり、二重の取得を見逃したりする。
                    self._note_ignored_clause(clause, callee_spec.name, str(exc))
                    target = None
                if target is None:
                    continue
                if target not in taken.held:
                    taken.held[target] = f"lock{clause.qualifier}"
                    self.lock_summary.add(self.lock_decls.get(target, target))
            taken.flags[(guard, "locked")] = z3.BoolVal(True)
            missed.flags[(guard, "locked")] = z3.BoolVal(False)
            # 取れなかった道では、このガードは何も握っていない。
            missed.owns.pop(guard, None)
            return [taken, missed]

        # 失敗して null を返しうる関数（malloc、fopen など）。呼び出し元が
        # 戻り値を確かめているかどうかを見るため、null のパスも作る。
        if (
            callee_spec.of_kind("may_return_null")
            and result is not None
            and isinstance(result.expr, Place)
            and not result.expr.is_null
            and op.results
        ):
            failed = state.fork()
            failed.vals[op.results[0]] = Value(result.ty, null_place())
            label = self.cells[result.expr.cell].name
            failed.pc.append(z3.Bool(f"null.{callee_spec.name}() の戻り値"))
            # 失敗したのだから、資源は確保されていない。
            failed.held.pop(label, None)
            # 失敗したのだから、元の記憶域も解放されていない（realloc）。
            # 成功したときだけ解放する、という形をここで表す。
            for clause in callee_spec.of_kind("frees"):
                try:
                    target, place = self._resource_target(
                        clause, args, bindings, result, with_place=True
                    )
                except UnsupportedConstruct:
                    continue
                if target in before_call.held:
                    failed.held[target] = before_call.held[target]
                if place is not None and not place.is_null:
                    failed.dead.discard(place.cell)
            return [state, failed]

        return None

    def _callee_bindings(
        self,
        symbol: str,
        callee: Func | None,
        callee_spec: spec_mod.FunctionSpec,
        args: list[Value],
    ) -> dict[str, Value]:
        """呼び出し先の仮引数名と実引数を対応づける。"""
        # メンバ関数の契約では `this` でレシーバを、`argN` で各実引数を指せる。
        base = {f"arg{i}": value for i, value in enumerate(args)}
        if args:
            base["this"] = args[0]
        names = [n for n in callee_spec.param_names if n]
        if len(names) < len(args) and callee is not None:
            inferred = self._infer_param_names(callee)
            names = [inferred.get(ssa, f"arg{i}") for i, (ssa, _) in enumerate(callee.params)]
        if len(names) < len(args):
            if base:
                return base
            raise UnsupportedConstruct(f"`{symbol}` の仮引数名が分からないため契約を適用できない")
        return {**base, **dict(zip(names, args, strict=False))}

    # ---- ループ ----------------------------------------------------------

    def _loop_regions(self, op: Op) -> tuple[list[Op], list[Op], list[Op]]:
        """ループ演算から (条件, 本体, 更新) のリージョンを取り出す。"""
        if op.name == "cir.for":
            return op.region("cond"), op.region("body"), op.region("step")
        if op.name == "cir.while":
            return op.region(0), op.region(1), []
        if op.name == "cir.do":
            return op.region(1), op.region(0), []
        raise UnsupportedConstruct(f"未対応のループ `{op.name}`")

    def op_cir_for(self, op: Op, state: State):
        return self._exec_loop(op, state)

    def op_cir_while(self, op: Op, state: State):
        return self._exec_loop(op, state)

    def op_cir_do(self, op: Op, state: State):
        return self._exec_loop(op, state, do_while=True)

    def _exec_loop(self, op: Op, state: State, *, do_while: bool = False) -> list[State]:
        index = self._loop_counter
        self._loop_counter += 1
        self.loop_count += 1
        invariants = self.fspec.invariants_for(index) if self.fspec else []
        measures = self.fspec.decreases_for(index) if self.fspec else []
        if measures:
            self.loops_with_measure += 1

        # ロックを保持したままのループが止まる保証がなければ、他のスレッドは
        # そのあいだ待たされ続ける。測度を与えれば止まることを証明できる。
        holding = sorted(
            name for name, kind in state.held.items() if kind.startswith("lock")
        )
        if holding and not measures:
            self.gaps.append(
                "ロック（" + "、".join(holding) + "）を保持したままのループに"
                "停止性の測度が無い。止まる保証がないと、ほかのスレッドが"
                "待たされ続ける。`decreases` を書けば止まることを示せる"
            )
        if invariants or measures:
            # ループ不変条件でも `old` を使えるようにする。入口からどう変わったか
            # を述べるには要る（SPARK の 'Loop_Entry に当たる）。
            saved_old = self._old_allowed
            self._old_allowed = True
            try:
                return self._loop_with_invariant(
                    op, state, invariants, measures, index, do_while=do_while
                )
            finally:
                self._old_allowed = saved_old
        return self._loop_unrolled(op, state, do_while=do_while)

    def _eval_cond_region(self, cond_ops: list[Op], states: list[State]) -> list[tuple[State, z3.BoolRef]]:
        out = []
        for st in self.exec_ops(cond_ops, states):
            value = st.vals.get("__condition__")
            if value is None:
                raise UnsupportedConstruct("ループ条件 (`cir.condition`) が見つからない")
            out.append((st, self.as_bool(value)))
        return out

    def _loop_unrolled(self, op: Op, state: State, *, do_while: bool) -> list[State]:
        cond_ops, body_ops, step_ops = self._loop_regions(op)
        limit = (self.fspec.unroll if self.fspec and self.fspec.unroll is not None else self.default_unroll)

        exits: list[State] = []
        actives = [state]
        for iteration in range(limit):
            next_actives: list[State] = []
            for st in actives:
                if do_while and iteration == 0:
                    pairs = [(st, z3.BoolVal(True))]
                else:
                    pairs = self._eval_cond_region(cond_ops, [st.fork()])
                for cst, cond in pairs:
                    exit_state = cst.fork()
                    exit_state.pc.append(z3.Not(cond))
                    if self._satisfiable(exit_state.pc):
                        exits.append(exit_state)

                    enter = cst.fork()
                    enter.pc.append(cond)
                    if not self._satisfiable(enter.pc):
                        continue
                    for bst in self.exec_ops(body_ops, [enter]):
                        if bst.status in ("return", "goto"):
                            exits.append(bst)
                            continue
                        if bst.status == "break":
                            bst.status = "run"
                            exits.append(bst)
                            continue
                        bst.status = "run"
                        for sst in self.exec_ops(step_ops, [bst]) if step_ops else [bst]:
                            if sst.status in ("return", "goto"):
                                exits.append(sst)
                            else:
                                sst.status = "run"
                                next_actives.append(sst)
            actives = next_actives
            if not actives:
                break

        if actives:
            self.gaps.append(
                f"`{op.name}` を {limit} 回展開しても終わらないパスがある。"
                "`invariant` と `decreases` を与えるか、`unroll` を増やすこと"
            )
        return exits

    def _externally_visible(self, cell: int) -> bool:
        """その記憶域が、関数の外から見えるか。

        引数が指す先、グローバル変数、確保した記憶域がこれにあたる。局所変数は
        関数を抜ければ消えるので、`modifies` の対象にならない。
        """
        info = self.cells.get(cell)
        if info is None:
            return False
        return info.external or info.heap

    def _own_arguments(
        self, fspec: spec_mod.FunctionSpec, states: list[State]
    ) -> tuple[list[Value], dict[str, Value]]:
        """自分の引数を、契約の資源指定から引ける形にする。

        `arg0` のような位置での指定と、契約に書いた仮引数名の両方で引けるように
        しておく。呼び出し側の契約は実引数から作るが、自分の契約は引数の記憶域
        から作る。
        """
        if not states:
            return [], {}
        ordered: list[tuple[int, Value]] = []
        for ident, cell in self.cells.items():
            if cell.param_index is None:
                continue
            ordered.append(
                (
                    cell.param_index,
                    Value(PtrType(cell.elem_ty), Place(ident, _zero_offset())),
                )
            )
        ordered.sort(key=lambda pair: pair[0])
        args = [value for _, value in ordered]
        bindings: dict[str, Value] = {}
        names = [n for n in (fspec.param_names or []) if n]
        for index, name in enumerate(names):
            if index < len(args):
                bindings[name] = args[index]
        return args, bindings

    def _declared_modifies(
        self, fspec: spec_mod.FunctionSpec, states: list[State]
    ) -> set[int]:
        """`modifies` に挙げられた記憶域。"""
        allowed: set[int] = set()
        if not states:
            return allowed
        state = states[0]
        for clause in fspec.of_kind("modifies"):
            expr = clause.expr
            base = expr.base if isinstance(expr, (spec_mod.Index, spec_mod.Range)) else expr
            place = self._entry_place(base, state)
            if place is not None and not place.is_null:
                allowed |= self.with_members({place.cell})
            elif clause.origin != "inferred":
                # 指す先が分からなかった。黙って落とすと、枠を狭めたつもりの
                # ままになる。`modifies { p->x }` のようにメンバだけを挙げた
                # 場合がこれにあたり、呼び出し側では未対応として止まるのに、
                # 本体のほうは何事もなく通っていた。
                self._note_ignored_clause(
                    clause, fspec.name, "書き換える先を特定できない"
                )
        return allowed

    def _entry_place(self, expr, state: State) -> Place | None:
        """契約に書かれた名前が、入口の時点で指していた場所。

        同名の局所変数ではなく引数のほうを見る。`modifies { p }` の `p` は、
        関数に入ってきたときのポインタを指す。
        """
        # `modifies { *this.data }` のように、メンバが指す先も挙げられる。
        if isinstance(expr, spec_mod.Member):
            base = self._entry_place(expr.base, state)
            if base is None:
                return None
            ident = self.member_cell_for(state, base, expr.name)
            return None if ident is None else Place(ident, _zero_offset())
        if isinstance(expr, spec_mod.Unary) and expr.op == "*":
            inner = self._entry_place(expr.operand, state)
            if inner is None or inner.is_null:
                return None
            table = state.ptr_data.get(inner.cell, {})
            key = self._offset_key(inner.offset)
            if key is not None and key in table and not table[key].is_null:
                return table[key]
            return None
        if not isinstance(expr, spec_mod.Ref):
            return None
        if expr.name in self.entry_ssa:
            value = state.vals.get(self.entry_ssa[expr.name])
            if value is not None and isinstance(value.expr, Place):
                return value.expr
            return None
        if expr.name in self.global_cells:
            return Place(self.global_cells[expr.name], _zero_offset())
        return None

    def _calls_without_contract(self, ops: list[Op]) -> bool:
        """このリージョンに、契約の無い関数の呼び出しがあるか。"""
        found = False

        def walk(op_list: list[Op]) -> None:
            nonlocal found
            for op in op_list:
                if op.name == "cir.call":
                    m = re.search(r'cir\.call\s+@("[^"]*"|[\w.$]+)\(', op.header)
                    symbol = _normalise_symbol(m.group(1)) if m else None
                    if symbol is None or (
                        symbol not in self.specs and stdlib.lookup(symbol) is None
                    ):
                        found = True
                for region in op.regions:
                    walk(region.ops)

        walk(ops)
        return found

    def _collect_assigned_cells(
        self, ops: list[Op], state: State
    ) -> tuple[set[int], set[int]]:
        """リージョン内で書き換えられる記憶域セルを集める。

        2 つに分けて返す。前者は書き込みで中身が変わるもの、後者は呼び出しに
        渡すことで中身も状態（要素数・世代・旗）も変わりうるもの。
        書き込みは中身を変えるだけで、領域の大きさは変えない。`size p` と宣言
        した領域の大きさまで落とすと、`check_bounds` が大きさを引けなくなり、
        境界の検査が黙って行われなくなる。

        ループに入る前の時点では、本体の中で作られるポインタ（`p[k]` など）の
        行き先までは分からない。その場合は、外から触れる記憶域をすべて書き換え
        られうるものとして扱う。局所の変数は追えるので、不変条件は使える。
        """
        stored: set[int] = set()
        called: set[int] = set()
        unresolved = False
        # ループの中で宣言した変数。反復ごとに作り直されるので、入る前の知識を
        # 捨てる必要はない。これを「行き先が分からない書き込み」に数えると、
        # 読むだけのポインタ引数に偽のフレーム条件違反が出る。
        local_slots: set[str] = set()

        def walk(op_list: list[Op]) -> None:
            nonlocal unresolved
            for op in op_list:
                if op.name == "cir.alloca" and op.results:
                    local_slots.add(op.results[0])
                elif op.name == "cir.store":
                    target = op.operands[1] if len(op.operands) > 1 else None
                    value = state.vals.get(target) if target else None
                    if value is not None and isinstance(value.expr, Place):
                        stored.add(value.expr.cell)
                    elif target not in local_slots:
                        unresolved = True
                elif op.name == "cir.call":
                    # 呼び出しも記憶域を書き換える。`v.pop_back()` は `cir.store`
                    # を出さないが、要素数も世代も変える。渡したオブジェクトを
                    # 書き換えられうるものとして扱わないと、ループに入る前に
                    # 分かっていた要素数が、任意の反復でもそのまま使えてしまう。
                    for operand in op.operands:
                        value = state.vals.get(operand)
                        if value is not None and isinstance(value.expr, Place):
                            if not value.expr.is_null:
                                called.add(value.expr.cell)
                        elif operand not in state.vals and operand not in local_slots:
                            # ループの中で作られた引数。行き先が分からない。
                            unresolved = True
                            called.update(self._reachable_cells())
                for region in op.regions:
                    walk(region.ops)

        walk(ops)

        if unresolved:
            # 安全側に倒して、ポインタ経由で届く記憶域をまとめて未知にする。
            stored |= self._reachable_cells()
        return stored, called

    def _reachable_cells(self) -> set[int]:
        """外から触れうる記憶域をまとめて指す。"""
        found = {
            ident for ident, cell in self.cells.items() if cell.external or cell.heap
        }
        found |= set(self.global_cells.values())
        found |= set(self.member_cells.values())
        return found

    def _loop_with_invariant(
        self,
        op: Op,
        state: State,
        invariants: list[spec_mod.Clause],
        measures: list[spec_mod.Clause],
        index: int,
        *,
        do_while: bool,
    ) -> list[State]:
        cond_ops, body_ops, step_ops = self._loop_regions(op)

        # (1) ループ開始時に不変条件が成り立つこと。
        for clause in invariants:
            self.obligations.append(
                Obligation(
                    kind="invariant-entry",
                    message=f"ループ {index} の不変条件 `{clause.source}` が初回到達時に成立する",
                    condition=self.eval_spec(clause.expr, state, None),
                    path=state.path,
                    detail=f"{clause.line} 行目",
                )
            )

        # (2) 任意の反復の先頭を表す状態を作る。書き換えられるセルを未知の値に置く。
        stored, called = self._collect_assigned_cells(body_ops + step_ops, state)
        assigned = self.with_members(stored | called)
        called = self.with_members(called)
        arbitrary = state.fork()
        arbitrary.pc = list(state.pc)
        for cell in assigned:
            c = self.cells.get(cell)
            if c is None:
                continue
            try:
                sort = self.bv_sort(c.elem_ty)
            except UnsupportedConstruct:
                sort = None
            if sort is not None:
                arbitrary.data[cell] = z3.Array(
                    self.fresh(f"loop{index}.{c.name}"), IDX, sort
                )
            arbitrary.init[cell] = z3.K(IDX, z3.BoolVal(True))
            if cell in arbitrary.ptr_data:
                arbitrary.ptr_data[cell] = {}
            if cell in arbitrary.fn_data:
                arbitrary.fn_data[cell] = {}
            if cell not in called:
                continue
            # 呼び出しに渡したものは、個数と状態も変わりうる。書き込みだけなら
            # 中身が変わるだけなので、領域の大きさはそのまま残す。
            arbitrary.counters = {
                k: v for k, v in arbitrary.counters.items() if k[0] != cell
            }
            arbitrary.flags = {k: v for k, v in arbitrary.flags.items() if k[0] != cell}
            arbitrary.members.pop(cell, None)

        # 本体に契約の無い呼び出しがあるなら、外から届く記憶域もすべて捨てる。
        if self._calls_without_contract(body_ops + step_ops):
            self.forget_reachable(arbitrary, [])
        for clause in invariants:
            arbitrary.pc.append(self.eval_spec(clause.expr, arbitrary, None))

        exits: list[State] = []
        for cst, cond in self._eval_cond_region(cond_ops, [arbitrary]):
            # 条件が偽ならループを抜ける。
            exit_state = cst.fork()
            exit_state.pc.append(z3.Not(cond))
            if self._satisfiable(exit_state.pc):
                exits.append(exit_state)

            enter = cst.fork()
            enter.pc.append(cond)
            if not self._satisfiable(enter.pc):
                continue

            # 停止性を示す測度。反復に入る前の値を控えておく。
            before = [self.eval_spec(clause.expr, enter, None) for clause in measures]
            for clause, value in zip(measures, before, strict=True):
                self.obligations.append(
                    Obligation(
                        kind="decreases-bound",
                        message=f"ループ {index} の測度 `{clause.source}` が 0 以上である",
                        condition=self._to_bv(value) >= 0,
                        path=enter.path,
                        detail=f"{clause.line} 行目",
                    )
                )

            for bst in self.exec_ops(body_ops, [enter]):
                if bst.status in ("return", "goto"):
                    exits.append(bst)
                    continue
                if bst.status == "break":
                    bst.status = "run"
                    exits.append(bst)
                    continue
                bst.status = "run"
                for sst in self.exec_ops(step_ops, [bst]) if step_ops else [bst]:
                    if sst.status in ("return", "goto"):
                        exits.append(sst)
                        continue
                    sst.status = "run"
                    # (3) 1反復回したあとも不変条件が保たれること。
                    for clause in invariants:
                        self.obligations.append(
                            Obligation(
                                kind="invariant-preserved",
                                message=f"ループ {index} の不変条件 `{clause.source}` が反復で保たれる",
                                condition=self.eval_spec(clause.expr, sst, None),
                                path=sst.path,
                                detail=f"{clause.line} 行目",
                            )
                        )
                    # (4) 測度が真に減ること。これで停止性が言える。
                    for clause, value in zip(measures, before, strict=True):
                        after = self.eval_spec(clause.expr, sst, None)
                        self.obligations.append(
                            Obligation(
                                kind="decreases",
                                message=f"ループ {index} の測度 `{clause.source}` が反復で減る",
                                condition=self._to_bv(after) < self._to_bv(value),
                                path=sst.path,
                                detail=f"{clause.line} 行目",
                            )
                        )
        return exits

    # -- 充足可能性の簡易判定 ----------------------------------------------

    def _satisfiable(self, constraints: list) -> bool:
        """そのパス条件を満たす入力があるか。

        分岐のたびに呼ぶので、まず簡約で片が付くかを見る（展開後の条件は定数に
        なることが多い）。残ったものは結果を覚えておき、同じ条件を解き直さない。
        判定できなかった場合は到達可能として扱い、その旨を記録する。
        """
        if not constraints:
            return True
        combined = z3.simplify(z3.And(*constraints))
        if z3.is_true(combined):
            return True
        if z3.is_false(combined):
            return False

        key = combined.sexpr()
        cached = self._sat_cache.get(key)
        if cached is not None:
            return cached

        solver = z3.Solver()
        # 量化子を含む仮定があると、充足可能性（モデルがあること）の判定はまず
        # 決まらない。決まらなくても到達するものとして進むので、ここに長い時間を
        # かけても得るものがない。
        solver.set("timeout", min(self.timeout_ms, 2000) if self.axioms else self.timeout_ms)
        solver.add(combined)
        outcome = solver.check()
        if outcome == z3.unknown:
            # 到達できるかどうかが決まらなかったときは、到達するものとして進む。
            # 証明義務はこのパスについても立てるので、取りこぼしにはならない。
            # 本当は到達しないパスを抱えるだけなので、未検証ではなく注意として
            # 報告する。量化子を含む仮定（仕様のなかだけで使う関数の公理など）が
            # あると、充足可能性の判定はほぼ決まらない。
            self.warnings.append(
                "パスに到達できるかどうかは判定できなかったので、"
                "到達するものとして検証した"
            )
        result = outcome != z3.unsat
        self._sat_cache[key] = result
        return result

    # -- 仕様の式を Z3 式に変換 --------------------------------------------

    def eval_spec(
        self,
        expr: spec_mod.Expr,
        state: State,
        retval: Value | None,
        *,
        bindings: dict[str, Value] | None = None,
        local_scope: bool = True,
        env: dict[str, object] | None = None,
    ):
        """仕様の式を評価する。

        式中の整数は「桁あふれしない整数」として扱いたいので、CIR の値を
        SPEC_WIDTH ビットへ拡張したうえでビットベクタ算術で解釈する。数学的な
        整数（Z3 の Int）を使うとビット演算との混在で解けなくなるため、理論を
        ビットベクタに揃えている。
        """
        node = expr
        env = dict(env or {})
        def recur(e, extra=None):
            return self.eval_spec(
                e,
                state,
                retval,
                bindings=bindings,
                local_scope=local_scope,
                env={**env, **(extra or {})},
            )

        if isinstance(node, spec_mod.Lambda):
            # `ensures { λ r. ... }` の形。束縛する相手は戻り値。
            if retval is None:
                raise UnsupportedConstruct("λ を書けるのは、戻り値を束縛する事後条件だけ")
            return recur(node.body, {node.param: self._value_to_bv(retval)})

        if isinstance(node, spec_mod.Let):
            return recur(node.body, {node.name: recur(node.value)})

        if isinstance(node, spec_mod.Num):
            if self._int_mode:
                return z3.IntVal(node.value)
            return z3.BitVecVal(node.value, self.spec_width)

        if isinstance(node, spec_mod.Real):
            # 型は比べる相手に合わせるので、倍精度で持っておく。
            return Value(FloatType("double", 64), z3.FPVal(node.value, z3.FPSort(11, 53)))

        if isinstance(node, spec_mod.Ref):
            if node.name in env:
                return env[node.name]
            found = self._lookup_spec_name(node.name, state, retval, bindings, local_scope)
            if node.name in self._scalar_refs:
                # `int&` のような参照は、C++ では名前がそのまま対象を指す。
                # 場所のままにしておくと `a ≡ old b` が「同じ対象を指すか」に
                # なってしまい、値を比べたつもりの契約が必ず偽になる。
                return self._spec_deref(found, state)
            return found

        if isinstance(node, spec_mod.Unary):
            if node.op == "¬":
                return z3.Not(self._to_bool(recur(node.operand)))
            if node.op == "*":
                if (
                    isinstance(node.operand, spec_mod.Ref)
                    and node.operand.name in self._scalar_refs
                ):
                    # `int&` の引数は名前だけで対象を指すが、ポインタのつもりで
                    # `*a` と書いても同じものとして読む。どちらの書き方でも
                    # 通るほうが親切である。
                    return recur(node.operand)
                return self._spec_deref(recur(node.operand), state)
            inner = self._to_bv(recur(node.operand))
            return -inner if node.op == "-" else inner

        if isinstance(node, spec_mod.Binary):
            op = node.op
            if op in ("×", "∨", "→"):
                lhs = self._logical_operand(recur(node.lhs), op, node.lhs)
                # 右側が読めないときは、左側で話が尽きていないかを見る。C++ の
                # 短絡評価と同じで、`p ≢ nullptr × *p > 0` のように「確かめて
                # から使う」書き方をそのまま許すために要る。先に左を調べると
                # 節ごとに求解が増えるので、読めなかったときだけ調べる。
                # When the right side cannot be read, the left side may already
                # settle the matter, as C++ short-circuits, so that
                # `p ≢ nullptr × *p > 0` -- check first, then use -- can be
                # written as it reads. The check runs only on failure, so that
                # an ordinary clause costs no extra solving.
                try:
                    rhs = self._logical_operand(recur(node.rhs), op, node.rhs)
                except NotationError:
                    # 記法の取り違えは、左側で話が尽きていても知らせる。
                    raise
                except UnsupportedConstruct:
                    # 右側が読めなかった。左側で話が尽きているなら、読む必要も
                    # ない。求解を1回だけここで使う。
                    if op == "∨":
                        if not self._satisfiable([*state.pc, z3.Not(lhs)]):
                            return lhs
                    elif not self._satisfiable([*state.pc, lhs]):
                        return lhs if op == "×" else z3.BoolVal(True)
                    raise
                if op == "×":
                    return z3.And(lhs, rhs)
                if op == "∨":
                    return z3.Or(lhs, rhs)
                return z3.Implies(lhs, rhs)

            lhs = recur(node.lhs)
            rhs = recur(node.rhs)

            if self._is_fp(lhs) or self._is_fp(rhs):
                return self._fp_compare(op, lhs, rhs)

            if op in ("≡", "≢"):
                if isinstance(lhs, Value) or isinstance(rhs, Value):
                    # ポインタの比較。場所が同じかどうかで決まる。
                    same = self._places_equal(lhs, rhs)
                    return same if op == "≡" else z3.Not(same)
                if z3.is_bool(lhs) or z3.is_bool(rhs):
                    left, right = self._to_bool(lhs), self._to_bool(rhs)
                else:
                    left, right = self._align(self._to_bv(lhs), self._to_bv(rhs))
                return (left == right) if op == "≡" else (left != right)

            if op in ("<", "≤", ">", "≥") and (z3.is_bool(lhs) or z3.is_bool(rhs)):
                # 真偽値に大小はない。`0 ≤ k ≤ 1` を `(0 ≤ k) ≤ 1` と読んで
                # いたころの名残で、ここに真偽値が来ることがあった。いまは連鎖
                # として読むので、それでも来るのは書き間違いである。
                raise UnsupportedConstruct(
                    f"`{op}` の項に真偽値が来ている（`{spec_mod.unparse(node)}`）。"
                    "真偽値どうしは `≡` で比べ、大小は数どうしで書くこと"
                )
            left, right = self._align(self._to_bv(lhs), self._to_bv(rhs))
            table = {
                "+": lambda: left + right,
                "-": lambda: left - right,
                "*": lambda: left * right,
                "/": lambda: self._spec_div(left, right, "/", state),
                "%": lambda: self._spec_div(left, right, "%", state),
                "<<": lambda: left << right,
                ">>": lambda: left >> right,
                "<": lambda: left < right,
                "≤": lambda: left <= right,
                ">": lambda: left > right,
                "≥": lambda: left >= right,
            }
            if op not in table:
                raise UnsupportedConstruct(f"仕様で未対応の演算子 `{op}`")
            return table[op]()

        if isinstance(node, spec_mod.Index):
            base = recur(node.base)
            place = base.expr if isinstance(base, Value) else None
            if not isinstance(place, Place) or place.is_null:
                raise UnsupportedConstruct(f"`{node}` の添字を取る相手が記憶域を指していない")
            cell = self.cells.get(place.cell)
            if cell is None:
                raise UnsupportedConstruct(f"`{node}` の記憶域が分からない")
            if isinstance(cell.elem_ty, PtrType):
                raise UnsupportedConstruct(
                    f"`{node}` はポインタの配列で、仕様からはまだ読めない"
                )
            idx = self._to_offset(recur(node.index))
            spot = Place(place.cell, place.offset + idx)
            return self._value_to_bv(self.load_mem(state, spot, cell.elem_ty))

        if isinstance(node, spec_mod.Quant):
            # 有界量化は `∀ i. 0 ≤ i × i < n → …` の形で書く。束縛変数は仕様の
            # 幅のビットベクタにし、添字に使うときに記憶域の幅へ揃える。
            name = f"{node.kind}{node.var}#{self._quant_depth}"
            var = (
                z3.Int(name)
                if self._int_mode
                else z3.BitVec(name, self.spec_width)
            )
            self._quant_depth += 1
            try:
                body = self._to_bool(recur(node.body, {node.var: var}))
            finally:
                self._quant_depth -= 1
            return z3.ForAll([var], body) if node.kind == "∀" else z3.Exists([var], body)

        if isinstance(node, spec_mod.Member):
            base = recur(node.base)
            place = base.expr if isinstance(base, Value) else None
            if not isinstance(place, Place) or place.is_null:
                raise UnsupportedConstruct(
                    f"`{node}` のメンバを取り出す相手が、記憶域を指していない"
                )
            parent = self.cells.get(place.cell)
            if parent is None:
                raise UnsupportedConstruct(f"`{node}` の記憶域が分からない")
            ident = self.member_cell_for(state, place, node.name)
            if ident is None:
                raise UnsupportedConstruct(
                    f"`{node}` はこの関数が触れていないメンバなので、契約から参照できない"
                )
            member = self.cells[ident]
            spot = Place(ident, _zero_offset())
            if member.is_array or (member.count is not None and member.count > 1):
                # 配列のメンバ。値ではなく場所として返し、`a.data_[i]` の添字を
                # 取れるようにする。先頭要素を読んで返すと、添字を取る相手が
                # 値になってしまう。
                return Value(member.elem_ty, spot)
            if isinstance(member.elem_ty, PtrType):
                table = state.ptr_data.get(ident, {})
                key = self._offset_key(spot.offset)
                if key is not None and key in table:
                    return Value(member.elem_ty, table[key])
                raise UnsupportedConstruct(f"`{node}` にはまだ値が入っていない")
            return self._value_to_bv(self.load_mem(state, spot, member.elem_ty))

        if isinstance(node, spec_mod.Cond):
            return z3.If(
                self._to_bool(recur(node.cond)),
                recur(node.then),
                recur(node.otherwise),
            )

        if isinstance(node, spec_mod.Call) and node.name in self.ghosts:
            spec = self.ghosts[node.name]
            if len(node.args) != len(spec.params):
                raise UnsupportedConstruct(
                    f"`{node.name}` の引数は {len(spec.params)} 個"
                    f"（{len(node.args)} 個が渡された）"
                )
            # 数学の整数の上の関数として扱う。プログラムの値と比べるところで、
            # ビットベクタのほうを数へ持ち上げる（`_align`）。機械の語のほうへ
            # 下ろすと、非線形の式がビットベクタの乗算になり、ソルバが解けなく
            # なる。
            return self.ghost_decl(node.name)(
                *[self._as_int(self._to_bv(recur(arg))) for arg in node.args]
            )

        if isinstance(node, spec_mod.Call) and node.name in self.predicates:
            # ユーザー定義の述語。引数を束ねて本体を評価する。記憶域を引数に
            # 取れるのは、量化せずにその場で展開するからである。
            predicate = self.predicates[node.name]
            if len(node.args) != len(predicate.params):
                raise UnsupportedConstruct(
                    f"述語 `{node.name}` の引数は {len(predicate.params)} 個"
                    f"（{len(node.args)} 個が渡された）"
                )
            if node.name in self._expanding:
                raise UnsupportedConstruct(
                    f"述語 `{node.name}` が自分自身を使っている。"
                    "この論理では再帰的な定義を展開しきれない"
                )
            extra = {
                pname: recur(arg)
                for (_, pname), arg in zip(predicate.params, node.args, strict=True)
            }
            self._expanding.append(node.name)
            try:
                return self.eval_spec(
                    predicate.body,
                    state,
                    retval,
                    bindings=bindings,
                    local_scope=local_scope,
                    env={**env, **extra},
                )
            finally:
                self._expanding.pop()

        if isinstance(node, spec_mod.Call):
            if node.name == "separated" and len(node.args) >= 2:
                # 領域がどの 2 つを取っても重ならないこと（ACSL の \separated）。
                # memcpy や strcpy は重なりを未定義としているので、呼び出し側の
                # 証明義務になる。
                spans = [self._spec_span(a, state, bindings, local_scope, env) for a in node.args]
                parts = []
                for i in range(len(spans)):
                    for j in range(i + 1, len(spans)):
                        parts.append(self._spans_disjoint(spans[i], spans[j]))
                return z3.And(*parts) if len(parts) > 1 else parts[0]

            if node.name == "old" and len(node.args) == 1:
                # 関数に入ってきたときの値。事後条件で「1 増えた」のような
                # 相対的な性質を書くために使う。
                if not self._old_allowed:
                    raise UnsupportedConstruct(
                        "`old` は事後条件でだけ使える（事前条件では、その値がいまの値である）"
                    )
                return self.eval_spec(
                    node.args[0],
                    self._at_entry(state),
                    retval,
                    bindings=bindings,
                    local_scope=local_scope,
                    env=env,
                )
            args = [recur(a) for a in node.args]
            if node.name == "abs" and len(args) == 1:
                x = self._to_bv(args[0])
                return z3.If(x >= 0, x, -x)
            if node.name in ("min", "max") and len(args) == 2:
                a, b = self._to_bv(args[0]), self._to_bv(args[1])
                return z3.If(a < b, a, b) if node.name == "min" else z3.If(a < b, b, a)
            if node.name in ("isnan", "isinf", "isfinite") and len(args) == 1:
                target = args[0]
                if not self._is_fp(target):
                    raise UnsupportedConstruct(f"`{node.name}` は浮動小数点にだけ使える")
                x = target.expr
                if node.name == "isnan":
                    return z3.fpIsNaN(x)
                if node.name == "isinf":
                    return z3.fpIsInf(x)
                return z3.And(z3.Not(z3.fpIsNaN(x)), z3.Not(z3.fpIsInf(x)))
            if node.name == "cond" and len(args) == 3:
                return z3.If(self._to_bool(args[0]), args[1], args[2])
            if node.name == "elem" and len(node.args) == 2:
                # `elem v i`。列の i 番目の要素の値。要素数だけでは言えない
                # ことを書くためのもので、`∀ j. … → elem v j ≤ 1000` のように
                # 全要素を縛れる。
                target = recur(node.args[0])
                index = recur(node.args[1])
                if not (isinstance(target, Value) and isinstance(target.expr, Place)):
                    raise UnsupportedConstruct("`elem` の第1引数が入れ物でない")
                # 列では添字が値で来るが、連想コンテナでは鍵が `const K&` で
                # 来るので場所になる。`contains` と同じ読み方で整数にする。
                raw = self._key_value(state, index)
                if raw is None:
                    raise UnsupportedConstruct(
                        "`elem` の添字（連想コンテナなら鍵）が整数として読めない"
                    )
                table = self.object_elements(state, target.expr.cell)
                return z3.Select(table, self._member_key(raw))
            if node.name == "contains" and len(node.args) == 2:
                # `contains m k`。連想コンテナが鍵 k を持っているか。
                target = recur(node.args[0])
                key = recur(node.args[1])
                if not (isinstance(target, Value) and isinstance(target.expr, Place)):
                    raise UnsupportedConstruct("`contains` の第1引数が入れ物でない")
                raw = self._key_value(state, key)
                if raw is None:
                    raise UnsupportedConstruct(
                        "`contains` の鍵が整数でない（文字列の鍵はまだ扱えない）"
                    )
                raw = self._member_key(raw)
                table = self.object_members(state, target.expr.cell, raw.sort())
                return z3.Select(table, raw)
            if len(node.args) == 1:
                # `engaged this` や `size this` のように、オブジェクトの状態を問う。
                target = recur(node.args[0])
                if (
                    node.name == "bytes_of"
                    and isinstance(target, Value)
                    and isinstance(target.expr, Place)
                ):
                    # その領域が何バイトあるか。`memcpy` の長さはバイトで数える
                    # ので、要素数のままでは収まるかどうかを言えない。
                    return self._region_bytes(state, target.expr)
                if isinstance(target, Value) and isinstance(target.expr, Place):
                    if node.name in COUNTER_NAMES:
                        info = self.cells.get(target.expr.cell)
                        if (
                            info is not None
                            and info.is_array
                            and info.count is not None
                            and node.name != "capacity"
                        ):
                            # 配列として宣言されているなら、要素数は型に書いて
                            # ある。呼び出し側が `size a ≡ n` を満たせるように、
                            # 記号ではなくその値を返す。
                            return z3.BitVecVal(info.count, self.spec_width)
                        return self.object_counter(state, target.expr.cell, node.name)
                    if node.name == VARIANT_INDEX:
                        # いま活性な選択肢の番号。`std::variant::index` が
                        # `counts index` で置く数と同じものを読む。旗として
                        # 読むと、同じ名前で別のものを 2 つ持つことになる。
                        return self.object_counter(
                            state, target.expr.cell, VARIANT_INDEX
                        )
                    if node.name == HELD_VALUE:
                        # optional などが持っている値。負にもなるので 0 以上とは
                        # 仮定しない。呼び出しのたびに捨てられ、置く契約のある
                        # 呼び出しだけが置き直す。
                        return self.object_counter(
                            state, target.expr.cell, HELD_VALUE, nonneg=False
                        )
                    if node.name == NUL_INDEX:
                        # 最初の 0 バイトの位置。C の文字列の長さにあたる。
                        return self.object_counter(state, target.expr.cell, NUL_INDEX)
                    if node.name == "locked":
                        # 錠を持っているかどうかは、旗ではなく `held` に記録して
                        # いる。仕様の側だけ旗を読んでいると、`m.lock()` と契約の
                        # `locked m` が別々のものになり、つながらない。
                        info = self.cells.get(target.expr.cell)
                        if info is not None and info.name in state.held:
                            return z3.BoolVal(True)
                        if info is not None and (
                            info.name in self.global_cells or info.name in self.lock_decls
                        ):
                            return z3.BoolVal(False)
                    return self.object_flag(state, target.expr.cell, node.name)
            raise UnsupportedConstruct(f"仕様で未対応の関数 `{node.name}`")

        raise UnsupportedConstruct(f"仕様で未対応の式 {node}")

    def collect_member_layout(self, ops: list[Op]) -> None:
        """本体に現れる get_member から、メンバの名前と並び順を控える。"""
        for op in ops:
            m = re.search(
                r'cir\.get_member\s+%[\w.]+\[(\d+)\]\s*\{name = "([^"]*)"\}'
                r"\s*:\s*(!cir\.ptr<[^>]*>)\s*->\s*(!cir\.ptr<.*?)\s*$",
                op.header.strip(),
            )
            if m is not None:
                record = m.group(3)
                inner = record[len("!cir.ptr<") : -1].strip()
                # 型エイリアスを展開した綴りで引けるよう、揃えておく。
                try:
                    key = str(self.ty(inner))
                except Exception:
                    key = inner
                self.member_layout[(key, m.group(2))] = (int(m.group(1)), m.group(4))
            for region in op.regions:
                self.collect_member_layout(region.ops)

    def member_cell_for(self, state: State, place: Place, name: str) -> int | None:
        """親の記憶域からメンバの記憶域を引く。まだ無ければ作る。"""
        parent = self.cells.get(place.cell)
        if parent is None:
            return None
        wanted = f"{parent.name}.{name}"
        # 親が初期化済みとして扱われているなら、メンバもそれに従う。外部の記憶域
        # だけでなく、値渡しで受け取ったオブジェクトもここに入る。
        initialized = parent.external or bool(
            z3.is_true(
                z3.simplify(z3.Select(state.init[place.cell], place.offset))
            )
            if place.cell in state.init
            else False
        )
        for (owner, _), ident in self.member_cells.items():
            if owner == place.cell and self.cells[ident].name == wanted:
                # 別のパスで作った記憶域は、このパスではまだ中身を持たない。
                # 引数が複数あると null の場合分けでパスが分かれるので、
                # ここで用意しておかないと値が読めない。
                if ident not in state.data and ident not in state.ptr_data:
                    self.alloc_state_cell(state, ident, initialized=initialized)
                return ident
        # 本体を走る前でも参照できるよう、控えておいた並び順から作る。
        layout = self.member_layout.get((str(parent.elem_ty), name))
        if layout is None:
            # ClangIR に名前が現れないメンバは、契約に書いた並びから引く。
            record = self._record_name(parent.declared_ty) or self._record_name(
                str(parent.elem_ty)
            )
            if record is not None:
                layout = next(
                    (
                        found
                        for key in self._record_keys(record)
                        if (found := self.declared_members.get((key, name))) is not None
                    ),
                    None,
                )
        if layout is None:
            return None
        index, ptr_text = layout
        ptr_ty = self.ty(ptr_text)
        if not isinstance(ptr_ty, PtrType):
            return None
        pointee = ptr_ty.pointee
        if isinstance(pointee, ArrayType):
            element, count = self._flatten_array(pointee)
            cell = self.new_cell(
                wanted, element, count, external=parent.external, is_array=True
            )
        else:
            cell = self.new_cell(wanted, pointee, 1, external=parent.external)
        self.member_cells[(place.cell, index)] = cell
        self.alloc_state_cell(state, cell, initialized=initialized)
        self.cells[cell].scope_depth = parent.scope_depth
        return cell

    def _spec_span(self, node, state: State, bindings, local_scope, env):
        """仕様に書かれた領域を (記憶域, 先頭, 末尾) にほどく。

        `p` なら 1 要素分、`p[i]` なら 1 要素分、`p[a .. b]` ならその範囲。
        """
        if isinstance(node, spec_mod.Call) and node.name == "bytes" and len(node.args) == 2:
            # `bytes p n` は p から n バイト。要素の大きさで割って添字に直す。
            head = self.eval_spec(
                node.args[0], state, None, bindings=bindings, local_scope=local_scope, env=env
            )
            if not (isinstance(head, Value) and isinstance(head.expr, Place)):
                raise UnsupportedConstruct("`bytes` の第1引数は記憶域を指す式であること")
            place = head.expr
            count = self._to_offset(
                self.eval_spec(
                    node.args[1], state, None, bindings=bindings, local_scope=local_scope, env=env
                )
            )
            cell = self.cells.get(place.cell)
            size = self._element_bytes(cell.elem_ty) if cell is not None else 1
            width = count.size()
            elems = z3.UDiv(count + z3.BitVecVal(size - 1, width), z3.BitVecVal(size, width))
            return (place, place.offset, place.offset + elems - z3.BitVecVal(1, width))

        base = node.base if isinstance(node, (spec_mod.Index, spec_mod.Range)) else node
        value = self.eval_spec(
            base, state, None, bindings=bindings, local_scope=local_scope, env=env
        )
        if not (isinstance(value, Value) and isinstance(value.expr, Place)):
            raise UnsupportedConstruct("`separated` には記憶域を指す式を渡すこと")
        place = value.expr
        zero = _zero_offset()
        if isinstance(node, spec_mod.Range):
            lo = self._to_offset(
                self.eval_spec(
                    node.low, state, None, bindings=bindings, local_scope=local_scope, env=env
                )
            )
            hi = self._to_offset(
                self.eval_spec(
                    node.high, state, None, bindings=bindings, local_scope=local_scope, env=env
                )
            )
        elif isinstance(node, spec_mod.Index):
            lo = hi = self._to_offset(
                self.eval_spec(
                    node.index, state, None, bindings=bindings, local_scope=local_scope, env=env
                )
            )
        else:
            lo = hi = zero
        return (place, place.offset + lo, place.offset + hi)

    def _element_bytes(self, ty) -> int:
        """要素1つの大きさ。バイト単位の範囲を添字に直すのに使う。

        クラス・構造体は実寸を数える。1 と数えると、`S* p = a;` のあとの
        `(p + 4)->a` が 4 バイトしか進まず、32 バイトの領域に収まって
        見えてしまう。数えられないときだけ 1 に落とす。
        """
        if isinstance(ty, (IntType, FloatType)):
            return max(1, ty.width // 8)
        if isinstance(ty, BoolType):
            return 1
        if isinstance(ty, PtrType):
            return 8
        if isinstance(ty, ArrayType):
            return self._element_bytes(ty.element)
        if isinstance(ty, OpaqueType):
            size = self._record_bytes(ty)
            if size is not None:
                return size
        return 1

    def _spans_disjoint(self, a, b):
        """2 つの領域が重ならないこと。別の記憶域なら、それだけで重ならない。"""
        (pa, lo_a, hi_a), (pb, lo_b, hi_b) = a, b
        if pa.is_null or pb.is_null:
            return z3.BoolVal(True)
        if pa.cell != pb.cell:
            # 別の記憶域に属するものは、そもそも重なりようがない。
            return z3.BoolVal(True)
        return z3.Or(hi_a < lo_b, hi_b < lo_a)

    def _to_offset(self, value):
        """仕様の値を、記憶域の添字と同じ幅に揃える。"""
        bv = self._to_bv(value)
        if z3.is_int(bv):
            bv = z3.Int2BV(bv, self.spec_width)
        width = _zero_offset().size()
        if bv.size() > width:
            return z3.Extract(width - 1, 0, bv)
        if bv.size() < width:
            return z3.SignExt(width - bv.size(), bv)
        return bv

    def _at_entry(self, state: State) -> State:
        """`old(...)` を読む状態。

        呼び出し先の事後条件を仮定しているあいだは、その呼び出しの直前の状態。
        そうでなければ、検証している関数の入口の状態。呼び出しの直前を使わないと、
        `ensures { n ≡ old (n) + 1 }` が「いまの値 ≡ いまの値 + 1」になり、
        呼び出し側のパス条件が矛盾して、以降が何でも証明できてしまう。
        """
        if self._old_state is not None:
            return self._old_state
        snapshot = state.fork()
        snapshot.data = dict(state.data)
        snapshot.data.update(state.entry_data)
        snapshot.ptr_data = {k: dict(v) for k, v in state.entry_ptr_data.items()}
        snapshot.counters = dict(state.entry_counters)
        return snapshot

    @staticmethod
    def _is_fp(value) -> bool:
        return isinstance(value, Value) and isinstance(value.ty, FloatType)

    def _fp_compare(self, op: str, lhs, rhs):
        """仕様に書かれた浮動小数点の比較。"""
        def as_fp(value, other):
            if isinstance(value, Value) and isinstance(value.ty, FloatType):
                return value.expr
            # 整数リテラルは相手の形式に合わせる。
            sort = other.expr.sort() if isinstance(other, Value) else z3.FPSort(11, 53)
            if z3.is_bv(value):
                return z3.fpSignedToFP(z3.RNE(), value, sort)
            raise UnsupportedConstruct("浮動小数点と比べられない値")

        x = as_fp(lhs, rhs)
        y = as_fp(rhs, lhs)
        if x.sort() != y.sort():
            # 形式が違うときは、広いほうに合わせる。
            wide = x.sort() if x.sort().ebits() >= y.sort().ebits() else y.sort()
            x = z3.fpFPToFP(z3.RNE(), x, wide)
            y = z3.fpFPToFP(z3.RNE(), y, wide)
        table = {
            "≡": lambda: z3.fpEQ(x, y),
            "≢": lambda: z3.Not(z3.fpEQ(x, y)),
            "<": lambda: z3.fpLT(x, y),
            "≤": lambda: z3.fpLEQ(x, y),
            ">": lambda: z3.fpGT(x, y),
            "≥": lambda: z3.fpGEQ(x, y),
            "+": lambda: z3.fpAdd(z3.RNE(), x, y),
            "-": lambda: z3.fpSub(z3.RNE(), x, y),
            "*": lambda: z3.fpMul(z3.RNE(), x, y),
            "/": lambda: z3.fpDiv(z3.RNE(), x, y),
        }
        if op not in table:
            raise UnsupportedConstruct(f"浮動小数点に `{op}` は使えない")
        result = table[op]()
        if op in ("+", "-", "*", "/"):
            return Value(FloatType("double", 64), result)
        return result

    def _spec_deref(self, target, state: State):
        """仕様に書かれた `*p`。ポインタの指す先の値を読む。"""
        if not (isinstance(target, Value) and isinstance(target.expr, Place)):
            raise UnsupportedConstruct("`*` を書けるのはポインタに対してだけ")
        place = target.expr
        if place.is_null:
            raise UnsupportedConstruct(
                "仕様が null ポインタを参照外ししている"
                "（`p != nullptr` を先に書くこと）"
            )
        cell = self.cells[place.cell]
        if isinstance(cell.elem_ty, PtrType):
            key = self._offset_key(place.offset)
            table = state.ptr_data.get(place.cell, {})
            if key is None or key not in table:
                raise UnsupportedConstruct("仕様から読めないポインタの指す先")
            return Value(cell.elem_ty, table[key])
        return self._value_to_bv(self.load_mem(state, place, cell.elem_ty))

    # 値として持てる型。これらへの参照は、式のなかで対象の値として読む。
    _SCALAR_TYPE_NAMES = frozenset(
        {
            "bool",
            "char",
            "signed char",
            "unsigned char",
            "short",
            "unsigned short",
            "int",
            "unsigned",
            "unsigned int",
            "long",
            "unsigned long",
            "long long",
            "unsigned long long",
            "size_t",
            "ptrdiff_t",
            "float",
            "double",
            "long double",
            "int8_t",
            "int16_t",
            "int32_t",
            "int64_t",
            "uint8_t",
            "uint16_t",
            "uint32_t",
            "uint64_t",
        }
    )

    @classmethod
    def _scalar_reference_params(
        cls, fspec: spec_mod.FunctionSpec | None
    ) -> set[str]:
        """仕様で `int&` のように宣言された引数の名前を集める。

        クラスの参照は入れない。`size v` のように場所を取る関数へ渡すので、
        場所のままにしておく必要がある。
        """
        if fspec is None:
            return set()
        names: set[str] = set()
        for tytext, name in fspec.params:
            if "&" not in tytext or "*" in tytext:
                continue
            base = tytext.replace("&", " ").replace("const", " ")
            base = " ".join(base.split())
            if base in cls._SCALAR_TYPE_NAMES:
                names.add(name)
        return names

    @staticmethod
    def _places_equal(lhs, rhs):
        """仕様に書かれたポインタ比較を評価する。"""
        def as_place(value):
            if isinstance(value, Value) and isinstance(value.expr, Place):
                return value.expr
            raise UnsupportedConstruct(
                    "ポインタと比較できるのは、ポインタか nullptr だけ"
                    "（メンバを指すなら `p.m` と書く。`p->m` は含意の `→` として"
                    "読まれる）"
                )

        a, b = as_place(lhs), as_place(rhs)
        if a.cell != b.cell:
            return z3.BoolVal(False)
        return z3.simplify(a.offset == b.offset)

    def _spec_div(self, left, right, op: str, state: State):
        """仕様の除算・剰余。

        幅の広いビットベクタのまま除算すると SMT ソルバが解けなくなるため、
        被演算子を対象の型幅へ縮めてから除算する。縮めてよいこと（値がその幅に
        収まること）と、除数が 0 でないことは、そのまま証明義務として積む。

        ただし除数が定数であれば、幅を広げたままでもソルバが扱えるので縮めない
        （`(a + b) / 2` のように、桁あふれしない和を割る書き方を活かすため）。
        """
        if z3.is_bv_value(z3.simplify(right)):
            divisor = z3.simplify(right)
            self.require(state, divisor != 0, "spec-arith", "仕様に書かれた除算の除数が 0 でない")
            return left / divisor if op == "/" else z3.SRem(left, divisor)

        w = self.spec_width // 2
        ext = self.spec_width - w

        narrowed = []
        for role, value in (("被除数", left), ("除数", right)):
            self.require(
                state,
                z3.SignExt(ext, z3.Extract(w - 1, 0, value)) == value,
                "spec-arith",
                f"仕様に書かれた除算の{role}が {w} ビットの範囲に収まる",
            )
            narrowed.append(z3.Extract(w - 1, 0, value))
        x, y = narrowed

        self.require(state, y != 0, "spec-arith", "仕様に書かれた除算の除数が 0 でない")
        self.require(
            state,
            z3.Not(z3.And(x == z3.BitVecVal(-(1 << (w - 1)), w), y == z3.BitVecVal(-1, w))),
            "spec-arith",
            "仕様に書かれた除算がオーバーフローしない",
        )

        result = x / y if op == "/" else z3.SRem(x, y)
        return z3.SignExt(ext, result)

    def _lookup_spec_name(
        self,
        name: str,
        state: State,
        retval: Value | None,
        bindings: dict[str, Value] | None = None,
        local_scope: bool = True,
    ):
        consts = self.env.constants()
        if bindings and name in bindings:
            value = bindings[name]
            if isinstance(value.expr, Place):
                return value
            return self._value_to_bv(value)
        if name in self._result_names:
            if retval is None:
                raise UnsupportedConstruct("`result` は事後条件でのみ使える")
            if isinstance(retval.expr, Place):
                # 参照やポインタを返す関数では、`result` は場所である。数に
                # 直してしまうと `*result` と書けず、返した先の値について何も
                # 言えなくなる。ほかの名前と同じ扱いにする。
                return retval
            return self._value_to_bv(retval)
        if name in ("true", "false"):
            return z3.BoolVal(name == "true")
        if name in ("nullptr", "NULL"):
            return Value(PtrType(VoidType()), null_place())
        if name in consts:
            return z3.BitVecVal(consts[name], self.spec_width)

        # グローバル変数は、どこからでも名前で参照できる。
        if name in self.global_cells:
            cell = self.global_cells[name]
            info = self.cells[cell]
            place = Place(cell, _zero_offset())
            if isinstance(info.elem_ty, (ArrayType, OpaqueType)):
                return Value(PtrType(info.elem_ty), place)
            return self._value_to_bv(self.load_mem(state, place, info.elem_ty))

        # ループ不変条件などでは、現在見えている変数を参照できる。
        # 呼び出し先の契約を評価するときは、呼び出し元の変数は見えない。
        if local_scope and name in state.names:
            cell = state.names[name]
            c = self.cells[cell]
            place = Place(cell, _zero_offset())
            if isinstance(c.elem_ty, PtrType):
                # ポインタを入れてある変数。指している場所を返す。
                table = state.ptr_data.get(cell, {})
                key = self._offset_key(place.offset)
                if key is not None and key in table:
                    return Value(c.elem_ty, table[key])
            elif isinstance(c.elem_ty, (OpaqueType, ArrayType)):
                # クラスや配列そのものは値として持ち出せない。メンバや要素を
                # 取り出せるよう、場所のまま返す。局所変数のメンバを契約から
                # `r.len_` と書くのに要る。
                return Value(PtrType(c.elem_ty), place)
            else:
                return self._value_to_bv(self.load_mem(state, place, c.elem_ty))

        if local_scope and name in self.entry_ssa:
            ssa = self.entry_ssa[name]
            if ssa in state.vals:
                value = state.vals[ssa]
                if isinstance(value.expr, Place):
                    return value  # ポインタは場所のまま運ぶ
                return self._value_to_bv(value)

        if name in _STATE_PREDICATES:
            # 状態を問う述語を、対象を書かずに名前だけ書いた形。`engaged` と
            # 書きたくなるが、どのオブジェクトの話かを並べて書く。
            raise UnsupportedConstruct(
                f"`{name}` は状態を問う述語なので、対象を並べて書くこと"
                f"（`{name} o` のように）。識別子としては解決できない"
            )
        raise UnsupportedConstruct(
            f"仕様の識別子 `{name}` を解決できない"
            "（引数名か、この関数の局所変数か、`argN`、`this`、`result` を書くこと。"
            "メンバは `p.m` と書く。`->` は含意の `→` として読まれる）"
        )

    def _value_to_bv(self, value: Value):
        """CIR の値を、仕様で使う幅の広いビットベクタへ持ち上げる。"""
        if isinstance(value.ty, FloatType):
            return value  # 浮動小数点はそのまま運ぶ
        if isinstance(value.ty, BoolType):
            return self.as_bool(value)
        if isinstance(value.ty, IntType):
            extend = self.spec_width - value.ty.width
            if extend < 0:
                raise UnsupportedConstruct(f"{value.ty} は仕様の幅 {self.spec_width} を超える")
            if extend == 0:
                return value.expr
            return z3.SignExt(extend, value.expr) if value.ty.signed else z3.ZeroExt(extend, value.expr)
        raise UnsupportedConstruct(f"仕様で扱えない値の型: {value.ty}")

    def _to_bv(self, expr):
        if isinstance(expr, Value):
            raise UnsupportedConstruct(
                "ポインタやオブジェクトは算術に使えない"
                "（指す先は `*p`、null との比較は `≡ nullptr` と書くこと）"
            )
        if z3.is_bool(expr):
            if self._int_mode:
                return z3.If(expr, z3.IntVal(1), z3.IntVal(0))
            return z3.If(expr, z3.BitVecVal(1, self.spec_width), z3.BitVecVal(0, self.spec_width))
        return expr

    @staticmethod
    def _logical_operand(value, op: str, node):
        """論理演算の項。数として書かれていたら、`×` の取り違えとして知らせる。

        `×` は論理積である（`&&` と `∧` をこれに揃えている）。乗算のつもりで
        `result ≡ this.w × this.h` と書くと、`(result ≡ this.w) ∧ this.h` と
        読まれ、黙って別の意味になる。いちばん気づきにくい誤りなので、数が
        来たところで止める。
        """
        if not isinstance(value, Value) and not z3.is_bool(value):
            raise NotationError(
                f"`{op}` の項に数が来ている（`{spec_mod.unparse(node)}`）。"
                "`×` は論理積で、乗算は `*` と書く。"
                "真偽として使いたいなら `≢ 0` のように比較を書くこと"
            )
        return Verifier._to_bool(value)

    @staticmethod
    def _to_bool(expr):
        if isinstance(expr, Value):
            raise UnsupportedConstruct(
                "ポインタやオブジェクトは真偽値として使えない（`≢ nullptr` と書くこと）"
            )
        if z3.is_bool(expr):
            return expr
        return expr != 0


@dataclass
class FunctionResult:
    func: Func
    states: list[State]
    obligations: list[Obligation]
    warnings: list[str]
    # 証明できなかったときだけ出す手がかり。通ったときに出すと、ただの雑音に
    # なる（構築の値が分からないことは、通る関数には関係しない）。
    hints: list[str] = field(default_factory=list)
    assumed_calls: list[str] = field(default_factory=list)
    #: コンセプトから導いて仮定した公理。(呼び出し先, コンセプト, 規格の位置)。
    #: 証明ではなく仮定なので、何を置いたかを報告に出す。
    concept_axioms: list[tuple[str, str, str]] = field(default_factory=list)
    # 仮想呼び出しとして扱った行き先。静的な型の契約だけで要約している。
    virtual_calls: list[str] = field(default_factory=list)
    unchecked_calls: list[tuple[str, bool]] = field(default_factory=list)
    lock_edges: set[tuple[str, str]] = field(default_factory=set)
    # この関数が取得するロック（宣言の呼び名）。
    lock_summary: set[str] = field(default_factory=set)
    # (保持していたロック, 呼び先, 実引数の宣言の呼び名)。
    call_sites: list[tuple[frozenset[str], str, tuple[str | None, ...]]] = field(
        default_factory=list
    )
    # 本体から読み取った効果。(種別, 対象の綴り, 種別の修飾)。
    inferred: set[tuple[str, str, str]] = field(default_factory=set)
    # 符号なしの型として渡された引数の記号名。反例の表示に使う。
    unsigned_symbols: set[str] = field(default_factory=set)
    # 外から届く記憶域に何も書かなかったか。呼び出し側が中身を覚えていられる。
    writes_nothing: bool = False
    stdlib_used: list[str] = field(default_factory=list)
    loop_count: int = 0
    loops_with_measure: int = 0
    recursive_calls: int = 0
    gaps: list[str] = field(default_factory=list)
