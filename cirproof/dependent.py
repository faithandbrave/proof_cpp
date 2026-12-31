"""値に依存する型のライブラリ（`include/proof/dependent.hpp`）を、処理系として知っている。

`proof::ranged<int, 0, 100>` という型を見たら、「中身は 0 以上 100 以下である」と
いう不変条件と、それを保つメンバ関数の契約を、処理系の側が知っていてほしい。標準
ライブラリに契約が付いているものとして扱うのと同じ扱いである（`stdlib.py`）。

標準ライブラリと違うのは、実体化した型ごとに契約の文面が変わるところである。
`ranged<int, 0, 100>` と `ranged<int, -5, 5>` は別の型で、不変条件の境界も別になる
ので、表に書き並べることができない。そこで、翻訳単位に現れた実体を集めて、その
たびに仕様の文面を組み立てる。組み立てた文面は普通の仕様ファイルとして読ませる
ので、契約の意味づけは `.proof` に手で書いたものと変わらない。

利用側の `.proof` に同じ名前の節があれば、そちらを優先する。処理系が知っている
ことは出発点であって、上書きできないものではない。

The verifier's knowledge of the value-dependent types in
`include/proof/dependent.hpp`. Seeing the type `proof::ranged<int, 0, 100>`, it
should already know that the value inside lies between 0 and 100, and know the
contracts of the members that keep it so - the same standing the standard
library has in `stdlib.py`. What differs is that the wording depends on the
instantiation: `ranged<int, 0, 100>` and `ranged<int, -5, 5>` are different
types with different bounds, so no fixed table can hold them. The
instantiations present in the translation unit are collected instead and the
specification is written out for each, then read as an ordinary specification
file, so these contracts mean exactly what a hand-written `.proof` would mean.
A section of the same name in the user's own `.proof` wins: what the verifier
knows is a starting point, not something fixed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .parse import canonical_name

#: このライブラリの型が属する名前空間。
NAMESPACE = "proof"

#: 添字の型。`std::size_t` は 64 ビット環境では `unsigned long` に落ちる。
INDEX_TYPE = "unsigned long"


@dataclass(frozen=True)
class Instance:
    """翻訳単位に現れた、このライブラリの型の実体 1 つ。"""

    kind: str  # ranged / fin / vec / sized
    name: str  # `proof::ranged<int, 0, 100>` のような綴り
    args: tuple[str, ...]


_RECORD_RE = re.compile(r'(?:struct|record)<(?:class|struct|union)?\s*"([^"]+)"')


def _split_args(text: str) -> list[str]:
    """テンプレート実引数を、入れ子の深さを見ながら分ける。"""
    out: list[str] = []
    depth = 0
    current = ""
    for ch in text:
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(current.strip())
            current = ""
            continue
        current += ch
    if current.strip():
        out.append(current.strip())
    return out


def parse_instance(name: str) -> Instance | None:
    """クラスの名前から、このライブラリの型かどうかを見る。

    非型テンプレート引数の接尾辞（`4UL`）は落とす。CIR のクラス名と、関数名を
    デマングルした綴りとで、同じ型の書き方が食い違うためである。
    """
    m = re.fullmatch(
        rf"{NAMESPACE}::(ranged|fin|vec|sized|nonzero|not_null|non_empty)<(.*)>",
        name.strip(),
    )
    if m is None:
        return None
    kind = m.group(1)
    args = tuple(canonical_name(a) for a in _split_args(m.group(2)))
    counts = {
        "ranged": 3,
        "fin": 1,
        "vec": 2,
        "sized": 1,
        "nonzero": 1,
        "not_null": 1,
        "non_empty": 1,
    }
    if len(args) != counts[kind]:
        return None
    # 実引数を正規の綴りに揃えてから名前を組み直す。契約の照合はこの綴りで行う。
    spelled = f"{NAMESPACE}::{kind}<" + ", ".join(args) + ">"
    return Instance(kind, spelled, args)


def instances(records: list[str]) -> list[Instance]:
    """型の別名の並びから、このライブラリの実体を集める。"""
    found: dict[str, Instance] = {}
    for text in records:
        m = _RECORD_RE.search(text)
        name = m.group(1) if m is not None else text
        inst = parse_instance(name)
        if inst is not None:
            found.setdefault(inst.name, inst)
    return [found[key] for key in sorted(found)]


def _ranged(inst: Instance) -> list[str]:
    ty, lo, hi = inst.args
    name = inst.name
    return [
        f"-- 値が [{lo}, {hi}] に入っていることを型が持つ。",
        f"type {name} {{",
        f"    invariant {{ {lo} ≤ v_ × v_ ≤ {hi} }}",
        "}",
        "",
        f"fn {name}::{inst.kind} (this : {name}*) (v : {ty}) -> void {{",
        f"    requires {{ {lo} ≤ v × v ≤ {hi} }}",
        "    modifies { this }",
        "    ensures  { this.v_ ≡ v }",
        "}",
        "",
        f"fn {name}::get (this : {name}*) const -> {ty} {{",
        f"    ensures {{ result ≡ this.v_ × {lo} ≤ result × result ≤ {hi} }}",
        "}",
        "",
        f"fn {name}::add (this : {name}*) (delta : {ty}) -> void {{",
        f"    requires {{ {lo} ≤ this.v_ + delta × this.v_ + delta ≤ {hi} }}",
        "    modifies { this }",
        "    ensures  { this.v_ ≡ old (this.v_) + delta }",
        "}",
    ]


def _fin(inst: Instance) -> list[str]:
    (bound,) = inst.args
    name = inst.name
    return [
        f"-- {bound} 未満の添字であることを型が持つ。これを受け取る側は境界検査が要らない。",
        f"type {name} {{",
        f"    invariant {{ i_ < {bound} }}",
        "}",
        "",
        f"fn {name}::{inst.kind} (this : {name}*) (i : {INDEX_TYPE}) -> void {{",
        f"    requires {{ i < {bound} }}",
        "    modifies { this }",
        "    ensures  { this.i_ ≡ i }",
        "}",
        "",
        f"fn {name}::get (this : {name}*) const -> {INDEX_TYPE} {{",
        f"    ensures {{ result ≡ this.i_ × result < {bound} }}",
        "}",
    ]


def _vec(inst: Instance) -> list[str]:
    element, count = inst.args
    name = inst.name
    # 添字の型。長さが同じ `fin` だけを受け取るので、境界は型で決まる。
    index = f"{NAMESPACE}::fin<{count}>"
    # `at` に事前条件は要らない。添字が範囲内であることは `fin` の型が持って
    # いるので、境界は本体の中で証明できる。事後条件は、読み出した要素がその
    # 添字の要素であることを呼び出し側へ渡すために置く。
    return [
        f"-- 長さ {count} を型に持つ {element} の配列。",
        f"-- `at` は `fin<{count}>` を受け取るので事前条件が要らない。",
        f"fn {name}::at (this : {name}*) (i : {index}) const -> {element} {{",
        "    ensures { result ≡ this.data_[i.i_] }",
        "}",
        "",
        f"fn {name}::size () -> {INDEX_TYPE} {{",
        f"    ensures {{ result ≡ {count} }}",
        "}",
    ]


def _sized(inst: Instance) -> list[str]:
    (element,) = inst.args
    name = inst.name
    return [
        "-- 長さを実行時に持つ領域。長さと中身の組なので、依存対 (Σ 型) に当たる。",
        f"type {name} {{",
        "    invariant { 0 ≤ n_ }",
        "}",
        "",
        f"fn {name}::{inst.kind} (this : {name}*) (data : {element}*) (n : {INDEX_TYPE}) -> void {{",
        "    modifies { this }",
        "    ensures  { this.data_ ≡ data }",
        "    ensures  { this.n_ ≡ n }",
        "}",
        "",
        f"fn {name}::size (this : {name}*) const -> {INDEX_TYPE} {{",
        "    ensures { result ≡ this.n_ }",
        "}",
        "",
        f"fn {name}::at (this : {name}*) (i : {INDEX_TYPE}) const -> {element} {{",
        "    requires { i < this.n_ }",
        "    ensures  { result ≡ this.data_[i] }",
        "}",
        "",
        f"fn {name}::put (this : {name}*) (i : {INDEX_TYPE}) (v : {element}) -> void {{",
        "    requires { i < this.n_ }",
        "}",
    ]


def _nonzero(inst: Instance) -> list[str]:
    (ty,) = inst.args
    name = inst.name
    return [
        f"-- 0 でないことを型に持つ {ty}。除数に渡すところで条件を書かずに済む。",
        f"type {name} {{",
        "    invariant { v_ ≢ 0 }",
        "}",
        "",
        f"fn {name}::{inst.kind} (this : {name}*) (v : {ty}) -> void {{",
        "    requires { v ≢ 0 }",
        "    modifies { this }",
        "    ensures  { this.v_ ≡ v }",
        "}",
        "",
        f"fn {name}::get (this : {name}*) const -> {ty} {{",
        "    ensures { result ≡ this.v_ × result ≢ 0 }",
        "}",
    ]


def _not_null(inst: Instance) -> list[str]:
    (ty,) = inst.args
    name = inst.name
    return [
        f"-- null でないことを型に持つ {ty} へのポインタ。参照を外すところで確かめなくてよい。",
        f"type {name} {{",
        "    invariant { p_ ≢ nullptr }",
        "}",
        "",
        f"fn {name}::{inst.kind} (this : {name}*) (p : {ty}*) -> void {{",
        "    requires { p ≢ nullptr }",
        "    modifies { this }",
        "    ensures  { this.p_ ≡ p }",
        "}",
        "",
        f"fn {name}::get (this : {name}*) const -> {ty}* {{",
        "    ensures { result ≢ nullptr }",
        "}",
        "",
        "-- 参照を外す。null でないことを型が持っているので事前条件が要らない。",
        f"fn {name}::deref (this : {name}*) const -> {ty} {{",
        "    ensures { result ≡ *(this.p_) }",
        "}",
    ]


def _non_empty(inst: Instance) -> list[str]:
    (element,) = inst.args
    name = inst.name
    # `front` と `back` に事前条件は要らない。空でないことを型が持っているので、
    # 添字 0 も `n_ - 1` も、本体の中で範囲内だと証明できる。
    return [
        f"-- 空でないことを型に持つ {element} の列。`front` と `back` に事前条件が要らない。",
        f"type {name} {{",
        "    invariant { 1 ≤ n_ }",
        "}",
        "",
        f"fn {name}::{inst.kind} (this : {name}*) (data : {element}*)"
        f" (n : {INDEX_TYPE}) -> void {{",
        "    requires { 1 ≤ n }",
        "    modifies { this }",
        # 指しているポインタと長さは、別々の節に分けて書く。ポインタは記憶域の
        # 「場所」であって値ではないので、等式として積むのではなくメンバへ入れる
        # 形で扱う。連言の中に埋めるとその扱いにならない。
        "    ensures  { this.data_ ≡ data }",
        "    ensures  { this.n_ ≡ n }",
        "}",
        "",
        f"fn {name}::size (this : {name}*) const -> {INDEX_TYPE} {{",
        "    ensures { result ≡ this.n_ × 1 ≤ result }",
        "}",
        "",
        "-- 先頭と末尾。空でないことを型が持っているので事前条件が要らない。",
        f"fn {name}::front (this : {name}*) const -> {element} {{",
        "    ensures { result ≡ this.data_[0] }",
        "}",
        "",
        f"fn {name}::back (this : {name}*) const -> {element} {{",
        "    ensures { result ≡ this.data_[this.n_ - 1] }",
        "}",
        "",
        f"fn {name}::at (this : {name}*) (i : {INDEX_TYPE}) const -> {element} {{",
        "    requires { i < this.n_ }",
        "    ensures  { result ≡ this.data_[i] }",
        "}",
    ]


_WRITERS = {
    "ranged": _ranged,
    "fin": _fin,
    "vec": _vec,
    "sized": _sized,
    "nonzero": _nonzero,
    "not_null": _not_null,
    "non_empty": _non_empty,
}


def specification(found: list[Instance]) -> str:
    """実体の並びから、仕様ファイルの文面を組み立てる。"""
    if not found:
        return ""
    lines = [
        "-- proof_cpp が知っている、値に依存する型の契約。",
        "-- 翻訳単位に現れた実体から組み立てたもので、手で書く必要はない。",
        "-- Contracts of the value-dependent types, as the verifier knows them;",
        "-- written out from the instantiations present, not by hand.",
        "",
    ]
    for inst in found:
        lines += _WRITERS[inst.kind](inst)
        lines.append("")
    return "\n".join(lines)


def knowledge(records: list[str]) -> str:
    """型の別名の並びから、知っている契約の文面を返す。"""
    return specification(instances(records))


def describe(found: list[Instance]) -> list[str]:
    """`--list-axioms` に並べる行。何を前提として置いたかを読めるようにする。"""
    out: list[str] = []
    for inst in found:
        if inst.kind == "ranged":
            ty, lo, hi = inst.args
            out.append(f"  {inst.name}")
            out.append(f"    中身は {lo} 以上 {hi} 以下の {ty} である（構築のときに確かめる）")
            article = "an" if ty[:1].lower() in "aeiou" else "a"
            out.append(
                f"    the value inside is {article} {ty} between {lo} and {hi},"
                " checked where it is constructed"
            )
        elif inst.kind == "fin":
            (bound,) = inst.args
            out.append(f"  {inst.name}")
            out.append(f"    添字は {bound} 未満である（構築のときに確かめる）")
            out.append(
                f"    the index is below {bound}, checked where it is constructed"
            )
        elif inst.kind == "vec":
            element, count = inst.args
            out.append(f"  {inst.name}")
            out.append(f"    長さ {count} の {element} の配列。添字は型が範囲内であることを持つ")
            out.append(
                f"    an array of {count} {element}; the index type carries that it is in range"
            )
        elif inst.kind == "sized":
            (element,) = inst.args
            out.append(f"  {inst.name}")
            out.append(f"    長さを実行時に持つ {element} の領域（依存対）")
            out.append(
                f"    a region of {element} whose length is known at run time"
                " (a dependent pair)"
            )
        elif inst.kind == "nonzero":
            (ty,) = inst.args
            out.append(f"  {inst.name}")
            out.append(f"    中身は 0 でない {ty} である（構築のときに確かめる）")
            out.append(
                f"    the value inside is a {ty} that is not zero, checked where"
                " it is constructed"
            )
        elif inst.kind == "not_null":
            (ty,) = inst.args
            out.append(f"  {inst.name}")
            out.append(f"    {ty} への null でないポインタである（構築のときに確かめる）")
            out.append(
                f"    a pointer to {ty} that is not null, checked where it is"
                " constructed"
            )
        else:
            (element,) = inst.args
            out.append(f"  {inst.name}")
            out.append(f"    1 要素以上ある {element} の列。先頭と末尾は常に取れる")
            out.append(
                f"    a sequence of {element} with at least one element; the"
                " first and the last are always there"
            )
    return out


def describe_library() -> list[str]:
    """実体によらない、このライブラリについての前提。`--list-axioms` に並べる。"""
    return [
        "  proof::ranged<T, Lo, Hi>",
        "    中身は Lo 以上 Hi 以下である。構築のときに確かめ、以後は型が持つ",
        "    the value lies between Lo and Hi, checked at construction and"
        " carried by the type",
        "  proof::fin<N>",
        "    添字は N 未満である。これを受け取る側は境界検査が要らない",
        "    the index is below N, so whoever takes one needs no bound check",
        "  proof::vec<T, N>",
        "    長さ N の配列。`at` は `fin<N>` を受け取るので事前条件が要らない",
        "    an array of length N; `at` takes a `fin<N>` and needs no precondition",
        "  proof::nonzero<T>",
        "    中身は 0 でない。除数として渡すところで条件が要らない",
        "    the value is not zero, so a divisor needs no condition of its own",
        "  proof::not_null<T>",
        "    null でないポインタ。参照を外すところで確かめなくてよい",
        "    a pointer that is not null, so dereferencing checks nothing",
        "  proof::non_empty<T>",
        "    1 要素以上ある列。`front` と `back` に事前条件が要らない",
        "    a sequence with at least one element; `front` and `back` need no"
        " precondition",
        "  proof::sized<T>",
        "    長さを実行時に持つ領域（依存対）。添字が長さ未満であることは事前条件",
        "    a region whose length is known at run time (a dependent pair); the"
        " index being below it is a precondition",
    ]
