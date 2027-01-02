"""検証の出発点。言語仕様と標準ライブラリについて、処理系が知っていること。

この検証器は「C++ の規則を知っている」ことを前提に動く。符号付き整数の桁あふれが
未定義動作であること、`short` 同士の加算が `int` へ昇格してから行われること、
`std::vector::operator[]` の添字が要素数未満でなければならないこと。これらは証明
するものではなく、規格に書いてあることとして置く公理である。

公理がコードのあちこちに埋まっていると、何を前提に証明したのかが読めない。ここに
一覧として持ち、`--list-axioms` で出せるようにしてある。各項には、規格のどこに
書いてあるかと、検証器のどの検査が対応するか（証明義務の種別）を添える。

The starting point of the verification: what the tool knows about the language
and the standard library. These are not proved but assumed, as the standard
states them. Keeping them in one list, printable with `--list-axioms`, is what
makes the premises of a proof readable; each carries its reference in the
standard and the kind of obligation that enforces it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import dependent, stdlib
from .target import Environment


@dataclass(frozen=True)
class Axiom:
    """処理系が前提として持っている規則 1 つ。"""

    ident: str  # 安定した呼び名。報告や公理の一覧で使う
    reference: str  # 規格のどこに書いてあるか
    statement: str  # 日本語の文
    statement_en: str  # 英語の文
    # この規則を守らせている証明義務の種別（KIND_LABEL の鍵）。規則が「検査」
    # ではなく「意味論」として効くものは空にする。
    kinds: tuple[str, ...] = field(default_factory=tuple)


# --- C++ 言語仕様 -----------------------------------------------------------

LANGUAGE_AXIOMS: tuple[Axiom, ...] = (
    Axiom(
        "signed-overflow-is-ub",
        "[expr.pre]/4",
        "符号付き整数の演算が表現できない結果になると、動作は未定義である。",
        "If the result of a signed integer operation is not representable, the"
        " behaviour is undefined.",
        ("signed-overflow",),
    ),
    Axiom(
        "unsigned-wraps",
        "[basic.fundamental]/2",
        "符号なし整数の演算は 2^N を法として定義される。桁あふれは未定義動作ではない。",
        "Unsigned integer arithmetic is defined modulo 2^N; wrapping is not"
        " undefined behaviour.",
        ("unsigned-overflow",),
    ),
    Axiom(
        "integral-promotion",
        "[conv.prom]/1",
        "整数変換ランクが int より小さい型の値は、int がその型のすべての値を表せるなら"
        " int へ、表せないなら unsigned int へ変換されてから演算される。",
        "A value of a type whose integer conversion rank is less than that of"
        " int is converted to int if int can represent all its values, and to"
        " unsigned int otherwise, before the operation.",
    ),
    Axiom(
        "division-by-zero",
        "[expr.mul]/4",
        "第 2 被演算子が 0 の / と % の動作は未定義である。",
        "The behaviour of / and % is undefined if the second operand is zero.",
        ("division-by-zero",),
    ),
    Axiom(
        "shift-amount",
        "[expr.shift]/1",
        "シフト量が負、または左被演算子の幅以上のとき、動作は未定義である。",
        "The behaviour is undefined if the shift amount is negative or is"
        " greater than or equal to the width of the left operand.",
        ("shift-amount", "shift-negative", "shift-overflow"),
    ),
    Axiom(
        "null-dereference",
        "[expr.unary.op]/1",
        "null ポインタの参照外しの動作は未定義である。",
        "Dereferencing a null pointer has undefined behaviour.",
        ("null-dereference",),
    ),
    Axiom(
        "out-of-bounds",
        "[expr.add]/4",
        "配列の要素またはその終端の1つ先以外を指すポインタを作ると、動作は未定義である。"
        "終端の1つ先は作れるが、参照外しはできない。",
        "Forming a pointer to anything but an element of an array or one past"
        " its end has undefined behaviour; one past the end may be formed but"
        " not dereferenced.",
        ("out-of-bounds", "pointer-range"),
    ),
    Axiom(
        "lifetime",
        "[basic.life]/5",
        "寿命の外にあるオブジェクトへのアクセスの動作は未定義である。",
        "Accessing an object outside its lifetime has undefined behaviour.",
        ("dangling", "dangling-return", "dangling-store", "use-after-free"),
    ),
    Axiom(
        "indeterminate-read",
        "[basic.indet]/2",
        "不定値の読み出しの動作は未定義である。C++26 ではエラー性動作になる。",
        "Reading an indeterminate value has undefined behaviour; in C++26 it is"
        " erroneous behaviour instead.",
        ("uninitialized-read", "erroneous-read"),
    ),
    Axiom(
        "valid-range",
        "[algorithms.requirements]/1",
        "アルゴリズムに渡す [first, last) は範囲でなければならない。first から"
        "last へ到達できること、つまり同じ列から取った、その並びのイテレータで"
        "あることが要る。そうでなければ動作は未定義である。",
        "A range [first, last) handed to an algorithm must be a range: last has"
        " to be reachable from first, which means both come from the same"
        " sequence and in that order. Otherwise the behaviour is undefined.",
        ("mixed-range",),
    ),
    Axiom(
        "strict-aliasing",
        "[basic.lval]/11",
        "オブジェクトの値には、その動的な型、符号だけ違う同じ型、そして "
        "char / unsigned char / std::byte のいずれかを通してしか触れられない。"
        "それ以外の型で読み書きすると、動作は未定義である。",
        "The value of an object may be accessed only through its dynamic type, the"
        " same type differing in signedness, or char, unsigned char or std::byte;"
        " reading or writing it through any other type has undefined behaviour.",
        ("strict-aliasing",),
    ),
    Axiom(
        "inactive-union-member",
        "[class.union]/2",
        "共用体のうち、いちどに値を持つのは 1 つのメンバだけである。活性でない"
        "メンバを読み出すと、動作は未定義である。",
        "At most one member of a union holds a value at a time; reading a member"
        " that is not the active one has undefined behaviour.",
        ("inactive-union-member",),
    ),
    Axiom(
        "const-write",
        "[dcl.type.cv]/4",
        "const オブジェクトへの書き込みの動作は未定義である。",
        "Writing to a const object has undefined behaviour.",
        ("const-write",),
    ),
    Axiom(
        "missing-return",
        "[stmt.return]/2",
        "値を返す関数の終わりに、値を返さずに達すると動作は未定義である。",
        "Flowing off the end of a value-returning function without returning a"
        " value has undefined behaviour.",
        ("missing-return",),
    ),
    Axiom(
        "unreachable",
        "[meta.const.eval]",
        "`std::unreachable()` に到達すると動作は未定義である。",
        "Reaching `std::unreachable()` has undefined behaviour.",
        ("unreachable",),
    ),
    Axiom(
        "float-to-int",
        "[conv.fpint]/1",
        "浮動小数点から整数への変換で、切り捨てた値が表現できないと動作は未定義である。",
        "A floating-point to integer conversion whose truncated value cannot be"
        " represented has undefined behaviour.",
        ("float-cast",),
    ),
    Axiom(
        "alignment",
        "[basic.align]/1",
        "オブジェクトの型には配置の境界があり、その境界に乗っていない番地を"
        "その型のオブジェクトとして読み書きすると、動作は未定義である。"
        "1 バイトとして読み書きするぶんには、どの位置でもよい。",
        "An object type carries an alignment requirement; reading or writing"
        " through an address not meeting it, as an object of that type, has"
        " undefined behaviour. Accessing it a byte at a time is fine anywhere.",
        ("alignment",),
    ),
    Axiom(
        "enum-range",
        "[expr.static.cast]/10",
        "下敷きの型を指定しない列挙の、値の範囲（[dcl.enum]/8）の外にある値を"
        "その列挙へ変換すると、動作は未定義である。範囲は列挙子をすべて表せる"
        "最小のビットフィールドのものになる。",
        "Converting to an unscoped enumeration with no fixed underlying type a"
        " value outside its range ([dcl.enum]/8) has undefined behaviour. The"
        " range is that of the smallest bit-field able to hold all enumerators.",
        ("enum-range",),
    ),
    Axiom(
        "data-race",
        "[intro.races]/21",
        "2 つのアクセスが競合し、どちらも原子的でなく、どちらかが書き込みで、"
        "happens-before の関係がないとき、データ競合となり動作は未定義である。",
        "Two conflicting accesses, neither atomic and at least one a write, with"
        " no happens-before between them, form a data race and the behaviour is"
        " undefined.",
        ("unguarded-access", "escaped-local"),
    ),
    Axiom(
        # 確保の失敗は経路として持たない。言語の規則ではなく、この検証器が
        # 置いている前提なので、検査の種別は持たない。
        "allocation-succeeds",
        "[basic.stc.dynamic.allocation]/3",
        "記憶域の確保は成功するものとして扱う。失敗すると `new` は "
        "`std::bad_alloc` を投げ、コンテナの操作もそれを伝えるが、その経路は"
        "持たない。したがって `push_back` を呼ぶ `noexcept` 関数は、"
        "「投げない」として扱われる。`malloc` が null を返す側は別に扱う。",
        "Allocation is taken to succeed. On failure `new` throws "
        "`std::bad_alloc` and a container operation passes it on, but that path "
        "is not carried, so a `noexcept` function calling `push_back` counts as "
        "not throwing. `malloc` returning null is handled separately.",
        (),
    ),
    Axiom(
        "mismatched-deallocation",
        "[expr.delete]/3",
        "確保と解放の形が合っていない（`new[]` を `delete` で解放するなど）とき、"
        "動作は未定義である。",
        "Deallocating with a form that does not match the allocation -- freeing"
        " `new[]` with `delete`, say -- has undefined behaviour.",
        ("mismatched-free", "double-free"),
    ),
    Axiom(
        "moved-from",
        "[lib.types.movedfrom]/1",
        "move したあとの標準ライブラリの型は、有効だが未規定の状態にある。読むこと"
        "自体は未定義動作ではなく、事前条件のある操作を呼ぶことが未定義動作である。",
        "A standard library type that has been moved from is in a valid but"
        " unspecified state: reading it is not undefined behaviour, calling an"
        " operation with a precondition on it is.",
    ),
    Axiom(
        "memcpy-overlap",
        "ISO C 7.26.2.1",
        "`memcpy` のコピー元とコピー先の領域が重なると、動作は未定義である。"
        "重なってよいのは `memmove` だけである (7.26.2.2)。",
        "If the source and destination of `memcpy` overlap, the behaviour is"
        " undefined; only `memmove` allows overlap (7.26.2.2).",
        ("overlapping-copy",),
    ),
    Axiom(
        "iterator-invalidation",
        "[container.reqmts]",
        "列を変更する操作は、そこから取り出した参照・ポインタ・イテレータを無効に"
        "しうる。無効になったものの使用の動作は未定義である。",
        "An operation that modifies a sequence may invalidate the references,"
        " pointers and iterators obtained from it; using an invalidated one has"
        " undefined behaviour.",
        ("invalidated",),
    ),
    Axiom(
        "mutex-ownership",
        "[thread.mutex.requirements.mutex]/8",
        "保持していないミューテックスを解放すると、動作は未定義である。再帰で"
        "ないミューテックスを二重に取得した場合も同じ。",
        "Unlocking a mutex that is not held has undefined behaviour, as does"
        " locking a non-recursive mutex that is already held.",
        ("bad-unlock", "double-lock"),
    ),
    Axiom(
        "thread-join",
        "[thread.thread.destr]/1",
        "join も detach もしていない `std::thread` を破棄すると `std::terminate`"
        " が呼ばれる。detach したスレッドは、渡した記憶域より長く生きうる。",
        "Destroying a `std::thread` that was neither joined nor detached calls"
        " `std::terminate`; a detached thread may outlive the storage handed to"
        " it.",
        ("escaped-local",),
    ),
)



# --- コンセプトが課す意味的な要件 -------------------------------------------
#
# C++ のコンセプトが縛るのは構文だけである。`std::strict_weak_order<C, T, T>`
# が言うのは「`bool` に変換できる呼び出しができる」ことまでで、狭義弱順序で
# あることは規格の散文に書かれた事前条件である（[alg.sorting]/3、
# [concept.strictweakorder]）。満たさないものを渡せばコンパイルは通り、動作が
# 未定義になる。
#
# そこで、制約つきテンプレートに渡された関数オブジェクトについては、規格が
# そのコンセプトに課す要件を公理として置く。証明するのではなく、渡す側の責任
# として仮定する。何を仮定したかは報告に出す。
#
# 公理は「その実体の呼び出し演算子」という 1 つの未解釈関数についての一階の
# 命題である。述語を量化する必要はない。実体化後の比較子は 1 つに定まるので、
# その関数記号に性質を付ければよい。


@dataclass(frozen=True)
class ConceptRequirement:
    """コンセプト 1 つに対して、規格が課す意味的な要件。"""

    concept: str  # コンセプトの名前（`std::` を付けた綴り）
    reference: str  # 規格のどこに書いてあるか
    statement: str
    statement_en: str
    #: 公理の呼び名。`(呼び名, 引数の数)` で、symexec が論理式を組み立てる。
    properties: tuple[str, ...]


CONCEPT_REQUIREMENTS: tuple[ConceptRequirement, ...] = (
    ConceptRequirement(
        "std::strict_weak_order",
        "[concept.strictweakorder]/2",
        "狭義弱順序である。非反射的かつ推移的で、比較できない関係も推移的である。",
        "A strict weak ordering: irreflexive, transitive, and with transitive"
        " incomparability.",
        # 規格が挙げるのはこの 3 つである。非対称性はここから導けるので置かない
        # （冗長な公理は、外しても例が落ちないので置物になる）。
        ("irreflexive", "transitive", "incomparability-transitive"),
    ),
    ConceptRequirement(
        "std::equivalence_relation",
        "[concept.equiv]/2",
        "同値関係である。反射的・対称的・推移的である。",
        "An equivalence relation: reflexive, symmetric and transitive.",
        ("reflexive", "symmetric", "transitive"),
    ),
    ConceptRequirement(
        "std::relation",
        "[concept.relation]",
        "同じ関係を、どの引数の組でも同じように判定する。呼ぶたびに答えが変わらない。",
        "The same relation however its arguments are spelled; calling it twice"
        " gives the same answer.",
        ("deterministic",),
    ),
    ConceptRequirement(
        "std::predicate",
        "[concept.predicate]",
        "述語である。同じ引数に対して同じ答えを返し、引数を書き換えない。",
        "A predicate: the same arguments give the same answer, and it does not"
        " modify them.",
        ("deterministic",),
    ),
)

#: 呼び名ごとの、公理が言っていること。symexec が論理式にする。
PROPERTY_TEXT: dict[str, tuple[str, str]] = {
    "irreflexive": (
        "∀ a. ¬ (comp a a)",
        "no element compares less than itself",
    ),
    "asymmetric": (
        "∀ a b. comp a b → ¬ (comp b a)",
        "if one compares less, the other does not",
    ),
    "transitive": (
        "∀ a b c. comp a b × comp b c → comp a c",
        "the relation is transitive",
    ),
    "incomparability-transitive": (
        "∀ a b c. ¬(comp a b) × ¬(comp b a) × ¬(comp b c) × ¬(comp c b)"
        " → ¬(comp a c) × ¬(comp c a)",
        "incomparability is transitive",
    ),
    "reflexive": ("∀ a. comp a a", "every element relates to itself"),
    "symmetric": (
        "∀ a b. comp a b → comp b a",
        "the relation is symmetric",
    ),
    "deterministic": (
        "∀ a b. comp a b ≡ comp a b",
        "the same arguments give the same answer",
    ),
}


def requirements_for(concept: str) -> ConceptRequirement | None:
    """コンセプトの綴りから、規格が課す要件を引く。

    マングル名から取れる綴りはテンプレート実引数を含む
    （`std::strict_weak_order<int, int>`）ので、`<` の手前で比べる。
    """
    head = concept.split("<", 1)[0]
    for item in CONCEPT_REQUIREMENTS:
        if item.concept == head:
            return item
    return None


def language_axioms() -> tuple[Axiom, ...]:
    return LANGUAGE_AXIOMS


def target_axioms(env: Environment) -> list[str]:
    """ターゲット環境について前提として置いていること。"""
    return [*env.target.describe(), *env.language.describe()]


def stdlib_axioms() -> list[tuple[str, list[str]]]:
    """標準ライブラリについて、あらかじめ契約が付いているものとして扱う項目。"""
    out: list[tuple[str, list[str]]] = []
    for entry in stdlib.ENTRIES:
        clauses = [f"{kind} {text}".strip() for kind, text in entry.clauses]
        if entry.unsupported:
            clauses.append(f"（未対応: {entry.unsupported}）")
        out.append((entry.name, clauses))
    return out


def describe(env: Environment) -> list[str]:
    """公理の一覧を、人が読める行として返す。"""
    lines: list[str] = []
    lines.append("== ターゲット環境 / target environment ==")
    lines += ["  " + line for line in target_axioms(env)]
    lines.append("")
    lines.append("== C++ 言語仕様 / the C++ standard ==")
    for axiom in LANGUAGE_AXIOMS:
        lines.append(f"  [{axiom.ident}] {axiom.reference}")
        lines.append(f"    {axiom.statement}")
        lines.append(f"    {axiom.statement_en}")
        if axiom.kinds:
            lines.append("    検査 / checked as: " + "、".join(axiom.kinds))
    lines.append("")
    lines.append("== C++ 標準ライブラリ / the C++ standard library ==")
    for name, clauses in stdlib_axioms():
        lines.append(f"  {name}")
        for clause in clauses:
            lines.append(f"    {clause}")
    lines.append("")
    lines.append(
        "== 値に依存する型のライブラリ / the library of value-dependent types =="
    )
    lines.append(
        "  include/proof/dependent.hpp。実体ごとの契約は、翻訳単位に現れた実体から"
        "組み立てる"
    )
    lines.append(
        "  The contracts of each instantiation are written out from those present"
        " in the translation unit."
    )
    lines += dependent.describe_library()
    return lines


def premise_idents(env: Environment) -> list[str]:
    """証明の出発点を、安定した呼び名として並べる。

    証明の成果物（`--emit-proof`）に残して、「この証明が何を前提にしていたか」を
    あとから突き合わせられるようにするために使う。文面ではなく呼び名を残すのは、
    文面を書き直しても同じ前提だと分かるようにするためである。
    """
    out = [axiom.ident for axiom in LANGUAGE_AXIOMS]
    out += [f"target:{line}" for line in target_axioms(env)]
    out += [f"stdlib:{name}" for name, _ in stdlib_axioms()]
    return out
