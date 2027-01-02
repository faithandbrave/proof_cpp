"""コマンドラインの入口。

C++ ソースを ClangIR まで降ろし、仕様ファイルおよびソース内の契約注釈と
突き合わせて検証条件を解く。
"""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import traceback
from dataclasses import dataclass
from pathlib import Path

import z3

from . import __version__ as cirproof_version
from . import astinfo, dependent, stdlib
from . import axioms as axioms_mod
from . import certificate as cert_mod
from . import spec as spec_mod
from .cirtypes import BoolType, FloatType, IntType, parse_type
from .parse import (
    Func,
    Module,
    Op,
    canonical_name,
    demangle,
    overrides,
    parse_module,
    strip_template_args,
    thunk_target,
)
from .symexec import _ALIAS_LIMIT as DEFAULT_ALIAS_LIMIT
from .symexec import Obligation, UnsupportedConstruct, Verifier
from .target import Environment, LanguageModel, TargetInfo


def _default_clang() -> str:
    """使う clang++ を決める。

    環境変数 PROOF_CPP_CLANG、リポジトリ直下の .env.local、`PATH` 上の clang++ の
    順に見る。.env.local はリポジトリに含めない手元用の設定ファイル。
    """
    from_env = os.environ.get("PROOF_CPP_CLANG")
    if from_env:
        return from_env

    local = Path(__file__).resolve().parent.parent / ".env.local"
    if local.exists():
        for line in local.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "PROOF_CPP_CLANG":
                return value.strip().strip("\"'")
    return "clang++"


# ClangIR を有効にしてビルドした clang++。環境変数か --clang で指定する。
DEFAULT_CLANG = _default_clang()

CONTRACT_HEADER = Path(__file__).resolve().parent.parent / "include" / "proof_cpp_contract.h"


# --- ClangIR の生成 --------------------------------------------------------


def instantiation_unit(source: Path, wanted: list[str], *, as_class: bool) -> str:
    """名指しされたテンプレートを実体化するだけの翻訳単位を組み立てる。

    ClangIR に現れるのは実体化されたものだけなので、ソースのどこにも使われて
    いないテンプレートは検証の対象にならない。ソースへ明示的実体化を書き足す
    代わりに、ソースを取り込んだうえで実体化だけを書いた翻訳単位を作る。報告に
    出る位置は取り込んだ先のものなので、ソースの行がそのまま指される。

    クラステンプレートは明示的実体化で全メンバを、関数テンプレートは外部結合の
    関数の中でアドレスを取ることで定義を要求する。
    """
    lines = [
        "// proof_cpp が検証のために組み立てた翻訳単位。",
        "// A translation unit the verifier assembled in order to verify.",
        f'#include "{source.resolve()}"',
        "",
    ]
    for index, name in enumerate(wanted):
        if as_class:
            lines.append(f"template class {name};")
        else:
            # 関数テンプレートは、外部結合の関数の中でアドレスを取って定義を
            # 要求する。名前空間スコープの `static` 変数に入れると、その変数
            # ごと出力から落ちることがあり、実体が CIR に現れない。
            lines.append(
                f"void proof_cpp_instantiate_{index}()"
                f" {{ (void)&{name}; }}"
            )
    return "\n".join(lines) + "\n"


def emit_cir_with_instantiations(
    source: Path,
    wanted: list[str],
    std: str,
    clang: str,
    extra_args: list[str] | None = None,
) -> tuple[str, str]:
    """名指しされたテンプレートを実体化したうえで ClangIR を得る。

    クラステンプレートと関数テンプレートで書き方が違い、名前だけではどちらか
    分からない。クラスとして試し、通らなければ関数として試す。どちらも通らな
    ければ、両方の誤りを添えて止める。
    """
    errors: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        for as_class in (True, False):
            unit = Path(tmp) / ("as_class.cpp" if as_class else "as_function.cpp")
            unit.write_text(
                instantiation_unit(source, wanted, as_class=as_class), encoding="utf-8"
            )
            try:
                text = emit_cir(unit, std, clang, extra_args)
            except SystemExit as exc:
                errors.append(f"{'クラス' if as_class else '関数'}として: {exc}")
                continue
            kind = "クラステンプレート" if as_class else "関数テンプレート"
            return text, kind
    plain = [name for name in wanted if "<" not in name]
    hint = ""
    if plain:
        # 関数テンプレートは、実引数まで書かないと実体化できない。`twice` では
        # どの型で実体化するかが決まらない。クラステンプレートも同じ。
        hint = (
            "\nテンプレート実引数まで書くこと（`"
            + "`、`".join(f"{name}<int>" for name in plain)
            + "` のように）。引数を書かずに名前だけを渡すと、どの型で実体化する"
            "かが決まらない。"
        )
    raise SystemExit(
        "名指しされたテンプレートを実体化できなかった: "
        + "、".join(wanted)
        + hint
        + "\n"
        + "\n".join(errors)
    )


def emit_cir(source: Path, std: str, clang: str, extra_args: list[str] | None = None) -> str:
    """C++ ソースから ClangIR のテキスト表現を得る。"""
    cmd = [
        clang,
        f"-std={std}",
        "-fclangir",
        "-emit-cir",
        "-Xclang",
        "-emit-cir",
        "-Wno-unused-command-line-argument",
        "-o",
        "-",
        str(source),
    ]
    if CONTRACT_HEADER.exists():
        cmd[1:1] = ["-include", str(CONTRACT_HEADER)]
    if extra_args:
        cmd[1:1] = extra_args
    proc = run_clang(cmd)
    if proc.returncode != 0:
        raise SystemExit(f"ClangIR の生成に失敗した:\n{proc.stderr}")
    return proc.stdout


# コンパイルデータベースから拾う引数。インクルードパスとマクロ定義、言語の
# 版と、意味づけを変えるもの（`-fno-exceptions` など）を取る。最適化や警告、
# 出力先はソースの意味を変えないので持ち込まない。
_COMPILE_DB_PREFIXES = ("-I", "-isystem", "-iquote", "-D", "-U", "-include", "-std=")
_COMPILE_DB_EXACT = ("-isystem", "-iquote", "-include", "-I", "-D", "-U")


def compile_db_args(db: Path, source: Path) -> list[str]:
    """`compile_commands.json` から、この翻訳単位のコンパイル引数を拾う。

    実プロジェクトはインクルードパスとマクロ定義が無いとコンパイルすら通らない。
    CMake が `CMAKE_EXPORT_COMPILE_COMMANDS=ON` で書き出すこの表を読めば、
    同じ引数をそのまま使える。
    """
    path = db / "compile_commands.json" if db.is_dir() else db
    if not path.exists():
        raise SystemExit(f"コンパイルデータベースが無い: {path}")
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"コンパイルデータベースを読めない: {path}: {exc}") from None

    wanted = source.resolve()
    chosen: dict | None = None
    for entry in entries:
        directory = Path(entry.get("directory", "."))
        listed = Path(entry.get("file", ""))
        if not listed.is_absolute():
            listed = directory / listed
        if listed.resolve() == wanted:
            chosen = entry
            break
    if chosen is None:
        raise SystemExit(
            f"コンパイルデータベース {path} に {source} の項目が無い。"
            "そのファイルを含むターゲットをビルドしてから書き出すこと"
        )

    directory = Path(chosen.get("directory", "."))
    if "arguments" in chosen:
        words = list(chosen["arguments"])[1:]
    else:
        words = shlex.split(chosen.get("command", ""))[1:]

    picked: list[str] = []
    index = 0
    while index < len(words):
        word = words[index]
        if word in _COMPILE_DB_EXACT and index + 1 < len(words):
            picked.extend([word, _absolute(words[index + 1], directory, word)])
            index += 2
            continue
        if word.startswith(_COMPILE_DB_PREFIXES):
            for prefix in ("-I", "-isystem", "-iquote"):
                if word.startswith(prefix) and len(word) > len(prefix):
                    picked.append(
                        prefix + _absolute(word[len(prefix) :], directory, prefix)
                    )
                    break
            else:
                picked.append(word)
            index += 1
            continue
        if word.startswith("-f") and ("exceptions" in word or "rtti" in word):
            picked.append(word)
        index += 1
    return picked


def _absolute(value: str, directory: Path, flag: str) -> str:
    """コンパイルデータベースの相対パスを、その項目の作業ディレクトリで解決する。"""
    if flag in ("-D", "-U"):
        return value
    candidate = Path(value)
    return str(candidate if candidate.is_absolute() else (directory / candidate))


def run_clang(cmd: list[str]) -> subprocess.CompletedProcess:
    """clang を起動する。見つからない場合と ClangIR 無効の場合を見分けて案内する。"""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        raise SystemExit(
            f"clang が見つからない: {cmd[0]}\n"
            "ClangIR を有効にしてビルドした clang++ のパスを、"
            "環境変数 PROOF_CPP_CLANG か --clang で指定すること。"
        ) from None
    disabled = ("clangir" in proc.stderr and "unknown argument" in proc.stderr) or (
        "action unknown not compiled in" in proc.stderr
    )
    if proc.returncode != 0 and disabled:
        raise SystemExit(
            f"この clang は ClangIR を無効にしてビルドされている: {cmd[0]}\n"
            "ClangIR は既定で無効なため、-DCLANG_ENABLE_CIR=ON を付けてビルドした "
            "clang++ が要る。\n"
            "その clang++ は `--clang` で渡すか、リポジトリの `.env.local` に "
            "`PROOF_CPP_CLANG=<その道筋>` と書く。\n"
            "The clang++ built with it is passed with `--clang`, or written in "
            "`.env.local` as `PROOF_CPP_CLANG=<path>`."
        )
    return proc


def emit_llvm_ir(source: Path, std: str, clang: str, out: Path, extra_args: list[str] | None = None) -> None:
    """検証を通した翻訳単位を、同じ ClangIR の経路で LLVM IR まで降ろす。"""
    cmd = [
        clang,
        f"-std={std}",
        "-fclangir",
        "-S",
        "-emit-llvm",
        "-Wno-unused-command-line-argument",
        "-o",
        str(out),
        str(source),
    ]
    if CONTRACT_HEADER.exists():
        cmd[1:1] = ["-include", str(CONTRACT_HEADER)]
    if extra_args:
        cmd[1:1] = extra_args
    proc = run_clang(cmd)
    if proc.returncode != 0:
        raise SystemExit(f"LLVM IR の生成に失敗した:\n{proc.stderr}")


# --- 名前の対応 ------------------------------------------------------------


_CTOR_VARIANT_RE = re.compile(r"(?P<head>_ZN.*?)(?P<tag>C[123]|D[012])(?P<tail>E.*)$")


def delegates_to_sibling(module: Module, func: Func) -> bool:
    """構築子・破棄子の、ほかの実体へ丸投げするだけの変種か。

    Itanium ABI は、同じ構築子を完全オブジェクト用 (C1) と基底オブジェクト用
    (C2) の 2 つの実体として出す。C1 は C2 を呼ぶだけであることが多い。両方を
    検証しても得るものはなく、丸投げする側では「C2 が何を書いたか」が契約に
    書かれた範囲でしか分からないので、型の不変条件が出口で示せないことがある。
    検証は中身のある側で行い、契約は呼び出し側のために両方へ当てる。
    """
    m = _CTOR_VARIANT_RE.match(func.symbol)
    if m is None or not func.body:
        return False
    siblings = {
        f"{m.group('head')}{tag}{m.group('tail')}"
        for tag in ("C1", "C2", "C3", "D0", "D1", "D2")
    } - {func.symbol}
    called: set[str] = set()

    def walk(ops: list[Op]) -> None:
        for op in ops:
            if op.name == "cir.call":
                found = re.search(r'cir\.call\s+@("[^"]*"|[\w.$]+)\(', op.header)
                if found is not None:
                    called.add(found.group(1).strip('"'))
            for region in op.regions:
                walk(region.ops)

    walk(func.body)
    return bool(called & siblings & set(module.funcs))


def match_functions(
    module: Module,
    name: str,
    arity: int | None,
    param_types: list[str] | None = None,
    is_const: bool | None = None,
) -> list[Func]:
    """契約に書かれた名前に当たる関数をすべて返す。

    構築子と破棄子は、同じ本体が C1/C2/C3、D0/D1/D2 と複数の実体として現れる。
    どれか 1 つに当てると、残りには契約が無いことになり、呼び出し側がどちらを
    呼ぶかで結果が変わってしまう。

    名前は `geo::clamp_to` のように名前空間やクラスを含められ、マングル名を
    そのまま書くこともできる。同じ名前が複数あるとき（オーバーロード）は、
    const 修飾、引数の個数、引数の型の順に絞る。
    """
    # テンプレートは実体化したものだけが ClangIR に現れる。契約に実引数まで
    # 書けば（`add<int>`）そのひとつに、書かなければ（`add`）実体化したものすべて
    # に当たる。あとの絞り込みで引数の型を見るので、型を書き分ければ実体ごとに
    # 別の契約を与えられる。
    wanted = canonical_name(name)
    candidates = [
        f
        for sym, f in module.funcs.items()
        if sym == name or canonical_name(demangle(sym)) == wanted
    ]
    if not candidates:
        candidates = [
            f
            for sym, f in module.funcs.items()
            if canonical_name(strip_template_args(demangle(sym))) == wanted
        ]
    if not candidates:
        return []
    if len(candidates) > 1 and is_const is not None:
        narrowed = [f for f in candidates if _is_const_member(f.symbol) == is_const]
        if narrowed:
            candidates = narrowed
    # 本体の無い宣言は、ClangIR に引数の一覧を持たない。署名では絞れないので
    # そのまま返す。契約は呼び出し側の仮定として使う。
    if not any(f.body for f in candidates):
        return candidates
    candidates = [f for f in candidates if f.body]

    # 引数の個数と型は、候補が1つでも照合する。合う候補が無いのに「たまたま
    # 最初のもの」を返すと、契約が別のオーバーロードに当たり、書いたつもりの
    # 関数が一度も検証されない。
    if arity is not None:
        narrowed = [f for f in candidates if len(f.params) == arity]
        if not narrowed:
            raise SignatureMismatch(name, candidates, f"引数の個数が {arity} ではない")
        candidates = narrowed
    if param_types:
        narrowed = [f for f in candidates if _types_agree(f, param_types, module)]
        if not narrowed:
            raise SignatureMismatch(
                name, candidates, f"引数の型が ({', '.join(param_types)}) と合わない"
            )
        candidates = narrowed
    return candidates


def _template_hint(name: str, module: Module) -> str:
    """テンプレートの契約が当たらなかったときの案内。

    実体化された関数しか ClangIR に現れない。呼び出すコードが同じ翻訳単位に
    ないテンプレートは、契約を書いても当たらない。
    """
    bare = canonical_name(strip_template_args(name))
    if "<" not in name and not any(
        canonical_name(strip_template_args(demangle(sym))) == bare for sym in module.funcs
    ):
        return ""
    return (
        "。テンプレートは実体化したものだけが ClangIR に現れる。"
        "呼び出すコードを同じ翻訳単位に置くか、"
        "`template class Box<int>;` のように明示的実体化を書くこと"
    )


class SignatureMismatch(Exception):
    """契約に書いた署名が、ClangIR のどの関数とも合わない。"""

    def __init__(self, name: str, candidates: list[Func], reason: str) -> None:
        self.name = name
        self.candidates = candidates
        self.reason = reason
        shapes = "、".join(
            f"`{demangle(f.symbol)}({', '.join(ty for _, ty in f.params)})`"
            for f in candidates
        )
        super().__init__(
            f"契約に書いた `{name}` の署名が ClangIR と合わない（{reason}）。"
            f"この翻訳単位にあるのは: {shapes}"
        )


def _is_const_member(symbol: str) -> bool:
    """const メンバ関数か。Itanium ABI では N のあとに K が付く。"""
    return symbol.startswith("_ZNK")


# 契約に書く型の綴りと、CIR の型の対応。同じ個数のオーバーロードを見分けるのに
# 使うので、種類と幅が合っていれば十分とする。
_TYPE_SHAPES: dict[str, tuple[str, int | None]] = {
    "bool": ("bool", None),
    "char": ("int", 8),
    "signed char": ("int", 8),
    "unsigned char": ("int", 8),
    "int8_t": ("int", 8),
    "uint8_t": ("int", 8),
    "short": ("int", 16),
    "unsigned short": ("int", 16),
    "int16_t": ("int", 16),
    "uint16_t": ("int", 16),
    "int": ("int", 32),
    "unsigned": ("int", 32),
    "unsigned int": ("int", 32),
    "int32_t": ("int", 32),
    "uint32_t": ("int", 32),
    "long": ("int", 64),
    "unsigned long": ("int", 64),
    "long long": ("int", 64),
    "unsigned long long": ("int", 64),
    "int64_t": ("int", 64),
    "uint64_t": ("int", 64),
    "size_t": ("int", 64),
    "ptrdiff_t": ("int", 64),
    "float": ("float", 32),
    "double": ("float", 64),
}


def _types_agree(func: Func, wanted: list[str], module: Module) -> bool:
    """CIR の引数型が、契約に書かれた型と食い違っていないか。"""
    if len(func.params) != len(wanted):
        return False
    for (_, cir_text), text in zip(func.params, wanted, strict=True):
        text = text.strip()
        if text.endswith("*") or text.endswith("&"):
            if "!cir.ptr" not in cir_text:
                return False
            continue
        # `unsigned long` のように複数語の綴りを先に見て、無ければ最後の語で引く
        # （`const int` のような修飾を落とすため）。
        plain = " ".join(word for word in text.split() if word != "const")
        shape = _TYPE_SHAPES.get(plain)
        if shape is None and plain.split():
            shape = _TYPE_SHAPES.get(plain.split()[-1])
        if shape is None:
            # `auto` と書けば、その引数の型は問わない。テンプレートの実体化を
            # まとめて指すための綴り。知らない型も同じく判断材料にしない。
            continue
        try:
            ty = parse_type(cir_text, module.aliases)
        except Exception:
            continue
        kind, width = shape
        if kind == "bool" and not isinstance(ty, BoolType):
            return False
        if kind == "int" and (not isinstance(ty, IntType) or ty.width != width):
            return False
        if kind == "float" and (not isinstance(ty, FloatType) or ty.width != width):
            return False
    return True


# --- 検証 ------------------------------------------------------------------


@dataclass
class CheckResult:
    obligation: Obligation
    status: str  # proved / refuted / unknown
    model: str = ""
    # unknown のとき、z3 が決められなかった理由。
    reason: str = ""


def _report_found_so_far(verifier, timeout_ms: int) -> None:
    """止まるまでに見つかっていた反例を出す。

    そこまでの経路は実際に実行しているので、反例は本物である。捨てると
    「未対応」の1行だけが出て、見つかっていた未定義動作が伝わらない。
    The paths reaching them were executed, so the counterexamples are real.
    Discarded, only the unsupported line is printed and the undefined behaviour
    already found is lost.
    """
    obligations = list(getattr(verifier, "obligations", []))
    if not obligations:
        return
    refuted = []
    for obligation in obligations:
        found = solve(obligation, timeout_ms)
        if found.status == "refuted":
            refuted.append((obligation, found))
    if not refuted:
        return
    print(
        f"         止まるまでに {len(obligations)} 件の検証条件を立てており、"
        f"そのうち {len(refuted)} 件は反例が見つかっている"
    )
    for obligation, found in refuted:
        print(f"  [反例] {obligation.message}")
        if found.model:
            print(f"         反例: {found.model}")


def solve(
    obligation: Obligation, timeout_ms: int, unsigned: set[str] | None = None
) -> CheckResult:
    solver = z3.Solver()
    solver.set("timeout", timeout_ms)
    solver.add(obligation.path)
    try:
        solver.add(z3.Not(obligation.condition))
    except z3.Z3Exception as exc:
        # 真偽値でないものが条件に来た。述語の本体に数を書いた場合などで、
        # 利用者の入力で起きる。そのまま投げると Python の traceback が出る
        # ので、契約の誤りとして報告する。
        raise spec_mod.SpecError(
            f"条件が真偽値になっていない（{obligation.message}）。"
            "数を真偽値の場所に書いていないか確かめること"
        ) from exc
    outcome = solver.check()
    if outcome == z3.unsat:
        return CheckResult(obligation, "proved")
    if outcome == z3.sat:
        return CheckResult(
            obligation, "refuted", model=format_model(solver.model(), unsigned)
        )
    # なぜ決まらなかったのかを控える。制限時間なら伸ばせば決まるかもしれないが、
    # 量化子で決められないなら伸ばしても無駄である。次の一手が変わる。
    return CheckResult(obligation, "unknown", reason=solver.reason_unknown())


def _unknown_hint(reason: str) -> str:
    """z3 が決められなかった理由を、次の一手つきで書く。"""
    text = reason.strip()
    if "timeout" in text or "canceled" in text:
        return f"{text}（制限時間。`--timeout` を増やすと決まるかもしれない）"
    if "quantifier" in text or "incomplete" in text:
        return (
            f"{text}（量化子を含む式を決めきれない。"
            "不変条件を補うか、`∀` の範囲を絞ること。制限時間を増やしても変わらない）"
        )
    return text


def format_float(value: z3.FPNumRef) -> str:
    """浮動小数点の値を読みやすく書く。"""
    if value.isNaN():
        return "NaN"
    if value.isInf():
        return "+∞" if value.isPositive() else "-∞"
    if value.isZero():
        return "-0.0" if value.isNegative() else "0.0"
    # Z3 は仮数と指数で持っているので、ふつうの小数に直す。
    try:
        mantissa = float(value.significand())
        # Z3 の既定は下駄を履いた指数なので、外して読む。下駄のままだと
        # 倍精度の上限あたりの値が 1e615 のような桁になって出る。
        exponent = value.exponent_as_long(biased=False)
    except Exception:  # pragma: no cover - 表示だけなので落とさない
        return str(value)
    sign = "-" if value.isNegative() else ""
    try:
        return f"{sign}{math.ldexp(mantissa, exponent):.6g}"
    except OverflowError:
        # double の範囲を超えるので、10 のべきで桁だけ示す。
        digits = exponent * math.log10(2) + math.log10(mantissa)
        return f"{sign}およそ 1e{int(digits)}"


_SOURCE_CACHE: dict[str, list[str] | None] = {}


def source_line(path: str, line_no: int) -> str | None:
    """反例の位置にあるソースの行。読めなければ None。"""
    if path not in _SOURCE_CACHE:
        try:
            _SOURCE_CACHE[path] = Path(path).read_text(encoding="utf-8").splitlines()
        except OSError:
            _SOURCE_CACHE[path] = None
    lines = _SOURCE_CACHE[path]
    if lines is None or not (1 <= line_no <= len(lines)):
        return None
    return lines[line_no - 1].rstrip()


def format_model(model: z3.ModelRef, unsigned: set[str] | None = None) -> str:
    """反例を人が読める形にする。記憶域の記号は省く。

    `unsigned` に挙げた名前は符号なしの型なので、符号付きの読みは出さない。
    `size_t` の引数に `-2` と出ては、読み手が値を取り違える。
    """
    items = []
    for decl in sorted(model.decls(), key=lambda d: d.name()):
        name = decl.name()
        if name.startswith("alias."):
            if z3.is_true(model[decl]):
                items.append(name[len("alias.") :])
            continue
        if name.startswith("count."):
            name = name[len("count.") :].split("#")[0]
        elif name.startswith("flag."):
            body = name[len("flag.") :].split("#")[0]
            items.append(f"{body} = {'真' if z3.is_true(model[decl]) else '偽'}")
            continue
        if name.startswith("null."):
            if z3.is_true(model[decl]):
                items.append(f"{name[len('null.'):]} = nullptr")
            continue
        if name.startswith("call."):
            # 外部関数の戻り値（＝外部から来た値）は反例として意味があるので出す。
            symbol = name[len("call.") :].split("!")[0]
            entry = stdlib.find(symbol)
            name = (entry.name if entry else demangle(symbol)) + "() の戻り値"
        elif name.startswith("mem.") or name.startswith("loop") or "!" in name:
            continue
        value = model[decl]
        if z3.is_fp_value(value):
            items.append(f"{name} = {format_float(value)}")
            continue
        if z3.is_bv_value(value):
            unsigned_value = value.as_long()
            width = value.size()
            as_signed = (
                unsigned_value - (1 << width)
                if unsigned_value >= (1 << (width - 1))
                else unsigned_value
            )
            if unsigned is not None and name in unsigned:
                items.append(f"{name} = {unsigned_value}")
            elif as_signed != unsigned_value:
                items.append(f"{name} = {as_signed} (符号なしでは {unsigned_value})")
            else:
                items.append(f"{name} = {as_signed}")
        else:
            items.append(f"{name} = {value}")
    return ", ".join(items) if items else "（引数の値に関わらず成り立たない）"


KIND_LABEL = {
    "lemma": "補題",
    # 置いた公理どうしが矛盾していないか。矛盾していると何でも証明できるので、
    # 成果物を書き出すときに確かめる（`--emit-proof` / `--recheck`）。
    "axiom-consistency": "公理の無矛盾性",

    "lemma-base": "補題の基底",
    "lemma-step": "補題の段階",
    "signed-overflow": "未定義動作: 符号付き整数のオーバーフロー",
    "unsigned-overflow": "桁あふれ: 符号なし整数",
    "division-by-zero": "未定義動作: 0 による除算",
    "shift-amount": "未定義動作: シフト量が範囲外",
    "shift-negative": "未定義動作: 負値の左シフト",
    "shift-overflow": "未定義動作: 左シフトの桁あふれ",
    "uninitialized-read": "未定義動作: 不定値の読み出し",
    "strict-aliasing": "未定義動作: 型を読み替えたアクセス",
    "inactive-union-member": "未定義動作: 活性でない共用体メンバの読み出し",
    "const-write": "未定義動作: const オブジェクトへの書き込み",
    "erroneous-read": "エラー性動作: 不定値の読み出し (C++26)",
    "out-of-bounds": "未定義動作: 範囲外アクセス",
    "null-dereference": "未定義動作: null ポインタの参照外し",
    "dangling": "未定義動作: 寿命が尽きたオブジェクトへのアクセス",
    "dangling-return": "未定義動作: 寿命が尽きるオブジェクトへのポインタを返している",
    "dangling-store": "未定義動作: 関数より長く生きる場所へ局所変数のアドレスを入れている",
    "unreachable": "未定義動作: 到達不能コードへの到達",
    "missing-return": "未定義動作: 値を返さずに関数の終わりに達する",
    "call-precondition": "呼び出し先の事前条件",
    "frame": "フレーム条件",
    "lock-leak": "資源の手放し忘れ",
    "double-lock": "ロックの二重取得",
    "bad-unlock": "保持していないロックの解放",
    "unguarded-access": "データ競合: ロックを持たない共有データへのアクセス",
    "blocking-while-locked": "待ち合わせ: ロックを保持したまま待つ操作を呼んでいる",
    "memory-leak": "資源の解放忘れ",
    "assert": "本体の表明",
    "type-invariant": "型の不変条件",
    "escaped-local": "スレッドへ渡したローカル",
    "overlapping-copy": "領域の重なり",
    "double-free": "二重解放",
    "mismatched-free": "未定義動作: 確保と解放の対応が違う",
    "pointer-range": "未定義動作: 配列の範囲を越えたポインタの作成",
    "invalidated": "未定義動作: 無効になった参照・イテレータの使用",
    "mixed-range": "未定義動作: 範囲にならないイテレータの対",
    "throws": "例外: 投げないと宣言した関数から例外が出ていく",
    "float-cast": "未定義動作: 浮動小数点から整数への変換が範囲外",
    "enum-range": "未定義動作: 列挙の値の範囲の外",
    "alignment": "未定義動作: 配置の境界に乗っていないアクセス",
    "nan": "浮動小数点: 結果が NaN になる",
    "fp-overflow": "浮動小数点: 結果が無限大になる",
    "use-after-free": "未定義動作: 解放済みの記憶域へのアクセス",
    "spec-arith": "仕様の式が意味を持つ条件",
    "ensures": "事後条件",
    "invariant-entry": "ループ不変条件（初回到達）",
    "invariant-preserved": "ループ不変条件（保存）",
    "decreases": "停止性（測度の減少）",
    "decreases-bound": "停止性（測度の下界）",
}


def verify_file(
    source: Path,
    spec_path: Path | list[Path] | None,
    *,
    std: str,
    clang: str,
    unroll: int,
    alias_limit: int = DEFAULT_ALIAS_LIMIT,
    timeout_ms: int,
    only: list[str] | None,
    show_cir: bool,
    show_env: bool,
    check_all: bool = False,
    check_nan: bool = False,
    extra_args: list[str] | None = None,
    strict_spec: bool = False,
    spec_is_default: bool = False,
    ignore_kinds: frozenset[str] = frozenset(),
    baseline: Path | None = None,
    write_baseline: Path | None = None,
    fail_on: str = "any",
    json_out: Path | None = None,
    certificate: cert_mod.Certificate | None = None,
    instantiate: list[str] | None = None,
) -> int:
    if instantiate:
        cir_text, kind = emit_cir_with_instantiations(
            source, instantiate, std, clang, extra_args
        )
        print(
            f"実体化して検証する（{kind}）: "
            + "、".join(f"`{name}`" for name in instantiate)
        )
        print()
    else:
        cir_text = emit_cir(source, std, clang, extra_args)

    # ClangIR に残らない情報を、抽象構文木からもう一度拾う。いまのところは
    # 下敷きの型を指定しない列挙の、値の範囲だけである。拾えなければ検査が
    # 増えないだけで、いままでと同じになる。
    enum_casts = astinfo.collect_enum_casts(
        source, clang, [f"-std={std}", *(extra_args or [])]
    )

    if show_cir:
        print(cir_text)

    module = parse_module(cir_text)
    env = Environment(
        target=TargetInfo.from_module_attributes(module.attributes),
        language=LanguageModel(std=std),
    )
    if certificate is not None:
        certificate.std = std
        certificate.target = env.target.triple or ""
        certificate.extra_args = list(extra_args or [])
        certificate.axiom_idents = axioms_mod.premise_idents(env)

    file_specs: list[spec_mod.FunctionSpec] = []
    type_specs: dict[str, spec_mod.TypeSpec] = {}
    predicates: dict[str, spec_mod.PredicateSpec] = {}
    ghosts: dict[str, spec_mod.GhostSpec] = {}
    lemmas: list[spec_mod.LemmaSpec] = []
    # ヘッダとソースに分かれた構成では、呼び出し先の契約が別のファイルにある。
    # 仕様ファイルは何枚でも受け取り、後から読んだものを足していく。
    spec_paths: list[Path] = []
    if isinstance(spec_path, Path):
        spec_paths = [spec_path]
    elif spec_path is not None:
        spec_paths = list(spec_path)
    for path in spec_paths:
        if not path.exists():
            print(f"仕様ファイルが無い: {path}", file=sys.stderr)
            return 2
        try:
            parsed = spec_mod.parse_spec_file(path.read_text(encoding="utf-8"))
        except spec_mod.SpecError as exc:
            print(f"仕様ファイル {path} の誤り: {exc}", file=sys.stderr)
            return 2
        for item in parsed:
            if isinstance(item, spec_mod.TypeSpec):
                type_specs[item.name] = item
            elif isinstance(item, spec_mod.PredicateSpec):
                predicates[item.name] = item
            elif isinstance(item, spec_mod.GhostSpec):
                ghosts[item.name] = item
            elif isinstance(item, spec_mod.LemmaSpec):
                lemmas.append(item)
            else:
                file_specs.append(item)

    # 値に依存する型のライブラリを、処理系として知っている。翻訳単位に現れた実体
    # から契約を組み立て、利用側が 1 行も書かずに型の知識を受け取れるようにする。
    # 同じ名前の節を利用側が書いていれば、そちらを優先する。
    found = dependent.instances(list(module.aliases.values()))
    if found:
        known = dependent.specification(found)
        try:
            parsed = spec_mod.parse_spec_file(known)
        except spec_mod.SpecError as exc:  # pragma: no cover - 自分で組み立てた文面
            print(f"内部エラー: 知っている契約を読めなかった: {exc}", file=sys.stderr)
            return 2
        in_module = {canonical_name(demangle(sym)) for sym in module.funcs}
        added: list[str] = []
        for item in parsed:
            if isinstance(item, spec_mod.TypeSpec):
                if item.name not in type_specs:
                    type_specs[item.name] = item
                    added.append(f"type {item.name}")
            elif isinstance(item, spec_mod.FunctionSpec):
                # この翻訳単位に無い関数の契約は置かない。実体化されていない
                # メンバまで契約を立てると、照合できない名前として報告される。
                if canonical_name(item.name) not in in_module:
                    continue
                if any(canonical_name(f.name) == canonical_name(item.name) for f in file_specs):
                    continue
                file_specs.append(item)
                added.append(f"fn {item.name}")
        if added:
            print("== 処理系が知っている、値に依存する型 ==")
            for line in dependent.describe(found):
                print(line)
            print()

    if show_env:
        print("== 証明器が前提とする環境 ==")
        for line in env.describe():
            print("  " + line)
        print()

    # 検証対象を決める。仕様ファイルに書かれた関数と、契約注釈を持つ関数。
    targets: list[tuple[Func, spec_mod.FunctionSpec | None]] = []
    used_symbols: set[str] = set()
    # シンボルごとの契約。呼び出し側の検証（事前条件の証明・事後条件の仮定）に使う。
    specs_by_symbol: dict[str, spec_mod.FunctionSpec] = {}

    assumed_externals: list[str] = []
    # 契約を書いたのに照合できなかった名前。綴りの誤りなら、その契約は一行も
    # 検証されないまま素通りする。いちばん危ない向きの誤りなので控えておく。
    unmatched: list[str] = []
    # 1 つの関数に 2 つの契約が当たった組。テンプレートに実引数を書いた契約と
    # 書かない契約を両方置くと起こる。どちらが効いたのか見出しからは分からない
    # ので、誤りとして報告する。
    conflicts: list[str] = []
    claimed: dict[str, spec_mod.FunctionSpec] = {}
    for fspec in file_specs:
        try:
            matched = match_functions(
                module,
                fspec.name,
                len(fspec.params),
                [ty for ty, _ in fspec.params],
                fspec.is_const,
            )
        except SignatureMismatch as exc:
            print(f"[警告] {exc}", file=sys.stderr)
            unmatched.append(fspec.name)
            continue
        if not matched:
            close = difflib.get_close_matches(
                fspec.name, sorted({demangle(sym) for sym in module.funcs}), n = 3
            )
            hint = f"。近い名前: {'、'.join(f'`{c}`' for c in close)}" if close else ""
            hint += _template_hint(fspec.name, module)
            unmatched.append(fspec.name)
            print(
                f"[警告] 仕様に書かれた関数 `{fspec.name}` が、この翻訳単位の "
                f"ClangIR に見つからない。この契約は使われていない{hint}",
                file=sys.stderr,
            )
            continue
        # 構築子と破棄子は、同じ本体が複数の実体として現れる。契約はそのすべてに
        # 当てる。
        for func in matched:
            if not func.body:
                # 本体がない（外部宣言）。検証はできないので、契約は仮定として
                # 使う。
                specs_by_symbol[func.symbol] = fspec
                used_symbols.add(func.symbol)
                if fspec.clauses:
                    assumed_externals.append(fspec.name)
                continue
            try:
                source_spec = spec_mod.parse_contract_annotations(
                    func.annotations, fspec.name, fspec.params
                )
            except spec_mod.SpecError as exc:
                print(f"ソース内の契約の誤り: {exc}", file=sys.stderr)
                return 2
            merged = spec_mod.merge_specs(fspec, source_spec)
            before = claimed.get(func.symbol)
            if before is not None and before is not fspec:
                conflicts.append(
                    f"`{demangle(func.symbol)}` に {before.line} 行目の "
                    f"`{before.name}` と {fspec.line} 行目の `{fspec.name}` の"
                    "両方が当たっている"
                )
                continue
            claimed[func.symbol] = fspec
            if not delegates_to_sibling(module, func):
                targets.append((func, merged))
            used_symbols.add(func.symbol)
            if merged is not None:
                specs_by_symbol[func.symbol] = merged

    for symbol, func in module.funcs.items():
        if symbol in used_symbols or not func.annotations:
            continue
        if not func.body:
            if stdlib.find(symbol) is not None:
                continue
            try:
                source_spec = spec_mod.parse_contract_annotations(
                    func.annotations, demangle(symbol), []
                )
            except spec_mod.SpecError as exc:
                print(f"ソース内の契約の誤り: {exc}", file=sys.stderr)
                return 2
            if source_spec is not None:
                specs_by_symbol[symbol] = source_spec
                assumed_externals.append(demangle(symbol))
            continue
        name = demangle(symbol)
        # 引数名は CIR の alloca 名から復元するので、ここでは与えない。
        try:
            source_spec = spec_mod.parse_contract_annotations(func.annotations, name, [])
        except spec_mod.SpecError as exc:
            print(f"ソース内の契約の誤り: {exc}", file=sys.stderr)
            return 2
        if source_spec is not None:
            targets.append((func, source_spec))
            specs_by_symbol[symbol] = source_spec

    # 上書きしている仮想関数は、基底に書かれた契約を引き継ぐ。
    #
    # 仮想呼び出しは静的な型の契約で要約するので、派生の実装がその契約を満たして
    # いなければ、その要約は嘘になる。基底の契約を派生の証明義務として課すことで、
    # 「基底の型を通して呼べば、基底に書いたとおりに振る舞う」ことを保証する
    # （振る舞いの部分型、いわゆるリスコフの置換原則）。
    #
    # 事前条件は基底のものだけを仮定する。派生が自分の事前条件を足して強めること
    # はできない（基底の型を通して呼ぶ側は、それを知りようがないため）。
    inherited: list[str] = []
    narrowed: list[str] = []
    for derived_sym, base_sym in overrides(module).items():
        base_spec = specs_by_symbol.get(base_sym)
        func = module.funcs.get(derived_sym)
        if base_spec is None or func is None or not func.body:
            continue
        written = [c for c in base_spec.clauses if c.origin != "inferred"]
        if not written:
            continue
        own = specs_by_symbol.get(derived_sym)
        own_clauses = list(own.clauses) if own is not None else []
        if any(c.kind == "requires" and c.origin != "inferred" for c in own_clauses):
            narrowed.append(demangle(derived_sym))
        kept = [
            c
            for c in own_clauses
            if c.kind not in ("requires", "modifies") or c.origin == "inferred"
        ]
        merged = spec_mod.FunctionSpec(
            name=own.name if own is not None else demangle(derived_sym),
            params=own.params if own is not None else [],
            return_type=own.return_type if own is not None else None,
            clauses=[dataclasses.replace(c, origin="base") for c in written] + kept,
            unroll=own.unroll if own is not None else None,
            line=own.line if own is not None else 0,
            is_const=own.is_const if own is not None else False,
        )
        specs_by_symbol[derived_sym] = merged
        targets = [(f, merged if f.symbol == derived_sym else s) for f, s in targets]
        if derived_sym not in {f.symbol for f, _ in targets}:
            targets.append((func, merged))
        inherited.append(f"{demangle(derived_sym)} ← {demangle(base_sym)}")

    if inherited:
        print(
            "基底に書かれた契約を引き継いで検証する（派生の実装がその契約を満たす"
            "ことを確かめる）: " + "、".join(sorted(inherited))
        )
        if narrowed:
            print(
                "  [注意] 派生に書かれた事前条件は使わない。基底の型を通して呼ぶ側"
                "には見えないので、事前条件を強めることはできない: "
                + "、".join(sorted(set(narrowed)))
            )
        print()

    forgotten = _owned_without_release(module, specs_by_symbol)
    for note in forgotten:
        print(f"  [注意] {note}")
    if forgotten:
        print()

    # 本体を持たない関数（外部宣言）の契約も、呼び出し側の検証に使えるようにする。
    for fspec in file_specs:
        try:
            matched = match_functions(
                module,
                fspec.name,
                len(fspec.params),
                [ty for ty, _ in fspec.params],
                fspec.is_const,
            )
        except SignatureMismatch:
            continue
        for func in matched:
            if func.symbol not in specs_by_symbol:
                specs_by_symbol[func.symbol] = fspec

    if check_all:
        # 契約が無い関数も、未定義動作の検査だけは行う。
        covered = {f.symbol for f, _ in targets}
        for symbol, func in module.funcs.items():
            if symbol in covered or not func.body:
                continue
            if stdlib.find(symbol) is not None or is_generated(symbol):
                continue
            if delegates_to_sibling(module, func):
                # 構築子・破棄子の、ほかの実体へ丸投げするだけの変種。
                continue
            targets.append((func, None))

    if only:
        targets = [
            (f, s)
            for f, s in targets
            if (s.name if s else demangle(f.symbol)) in only or f.symbol in only
        ]
        if not targets:
            available = sorted({demangle(f.symbol) for f in module.funcs.values() if f.body})
            print(
                "`--only` に当たる関数がない。この翻訳単位にあるのは: "
                + "、".join(available[:20])
                + ("、…" if len(available) > 20 else ""),
                file=sys.stderr,
            )
            return 2

    if assumed_externals:
        print(
            "本体の無い関数の契約は、検証せず仮定として使う（信頼の置きどころ）: "
            + "、".join(sorted(set(assumed_externals)))
        )
        print()

    if not targets:
        print("検証対象の関数がない（仕様ファイルかソース内の契約注釈が必要）", file=sys.stderr)
        return 2

    # 契約の書かれていない関数の効果を、本体から読み取って呼び出し側へ渡す。
    # 検証する関数から（呼び出しをたどって）届く関数だけを読む。翻訳単位の全関数を
    # 読むと、`--only` で 1 つに絞っても関数の数だけ記号実行が走る。
    inferred_names = infer_effect_specs(
        module,
        env,
        specs_by_symbol,
        type_specs,
        unroll=unroll,
        timeout_ms=timeout_ms,
        reachable=reachable_symbols(module, [f.symbol for f, _ in targets]),
    )
    if inferred_names:
        print(
            "本体から効果を読み取って呼び出し側に渡した関数: "
            + "、".join(sorted(inferred_names))
        )
        print()
    # 読み取った効果は、その関数自身の検証にも使う。解放すると宣言したものは
    # 入口で持っているものとして置くので、これがないと引数を解放するだけの
    # 関数が二重解放に見える。
    targets = [
        (func, fspec if fspec is not None else specs_by_symbol.get(func.symbol))
        for func, fspec in targets
    ]

    # この翻訳単位にあって、検証の対象にしなかった関数。`--only` で絞った分や、
    # 契約の無い分がここに入る。成果物が「このファイルを検証した」と読まれない
    # ように、見ていない範囲も残す。
    looked_at = {func.symbol for func, _ in targets}
    not_verified = sorted(
        demangle(symbol)
        for symbol, func in module.funcs.items()
        if func.body
        and symbol not in looked_at
        and stdlib.find(symbol) is None
        and not is_generated(symbol)
    )
    if certificate is not None:
        certificate.not_verified = list(not_verified)

    known = read_baseline(baseline) if baseline is not None else None
    report: list[dict] = []
    failures = 0
    facts: dict[str, LockFacts] = {}

    # 仕様のなかだけで使う関数の公理を集める。これは前提であって、証明の対象
    # ではない。矛盾していないかだけを確かめる。
    axioms: list[tuple[str, object]] = []
    if ghosts:
        collector = Verifier(
            module,
            env,
            default_unroll=unroll,
            alias_limit=alias_limit,
            type_specs=type_specs,
            predicates=predicates,
            ghosts=ghosts,
            timeout_ms=timeout_ms,
        )
        try:
            axioms = collector.ghost_axioms()
        except (UnsupportedConstruct, spec_mod.SpecError) as exc:
            print(f"公理を読めなかった: {exc}", file=sys.stderr)
            return 2
        solver = z3.Solver()
        solver.set("timeout", timeout_ms)
        solver.add([formula for _, formula in axioms])
        outcome = solver.check()
        print("== 前提として置いた公理 ==")
        for label, _ in axioms:
            print(f"  {label}")
        if outcome == z3.unsat:
            print(
                "公理が矛盾している。このまま進めると、どんな命題でも証明できて"
                "しまうので止める",
                file=sys.stderr,
            )
            return 2
        if outcome == z3.unknown:
            print("  [注意] 公理が矛盾していないかどうかを確かめきれなかった")
        if certificate is not None:
            certificate.record_axiom_consistency(axioms)
        print()

    # 仕様のなかだけで使う関数に触れない補題。どの関数にも置く。
    plain_axioms: list[tuple[str, object]] = []

    # 補題を先に証明する。通ったものだけを、以後の関数の仮定に加える。通らな
    # かった補題を仮定に入れると、そこから何でも証明できてしまう。
    for lemma in lemmas:
        bad, fact = prove_lemma(
            module,
            env,
            lemma,
            predicates=predicates,
            ghosts=ghosts,
            axioms=axioms,
            unroll=unroll,
            alias_limit=alias_limit,
            timeout_ms=timeout_ms,
            type_specs=type_specs,
            report=report,
            certificate=certificate,
        )
        failures += bad
        if fact is not None:
            axioms.append((lemma.name, fact))
            if not (spec_mod.names_used(lemma.clauses, predicates) & ghosts.keys()):
                # 仕様のなかだけで使う関数に触れない補題は、どの関数の仮定にも
                # 置いてよい。算術についての言明なので、関係する関数を名前から
                # 絞れないためである。
                plain_axioms.append((lemma.name, fact))
    # 契約に書いた型の節が、この翻訳単位のどの型にも当たらないとき。名前の
    # 打ち間違いがこれにあたり、黙って落とすと「不変条件を宣言したつもり」の
    # ままになる。型の名前は CIR の型定義に残っているので、突き合わせられる。
    if type_specs:
        from .symexec import Verifier as _V

        present = {
            name
            for name in re.findall(
                r'(?:struct|record)<(?:class |struct |union )?"([^"]+)"', cir_text
            )
        }
        keys = {k for name in present for k in _V._record_keys(name)}
        for name in sorted(type_specs):
            if name not in keys:
                print(
                    f"  [注意] 契約の型の節 `type {name}` が、この翻訳単位の"
                    f"どの型にも当たらない（ある型: {'、'.join(sorted(present)) or 'なし'}）。"
                    "綴りを確かめること"
                )

    for func, fspec in targets:
        # 公理と補題は、必要な関数にだけ置く。全称量化した式をどの関数の入口にも
        # 置くと、関係のない検証条件まで「不明」になる（量化子が入ると求解が一般
        # には決定不能になるため）。仕様のなかだけで使う関数を契約が使っていれば
        # その公理を、どの関数とも関係しない算術の補題は常に置く。
        for_this = _axioms_for(
            fspec, type_specs, predicates, ghosts, axioms, plain_axioms
        )
        bad, found = verify_function(
            module,
            env,
            func,
            fspec,
            unroll=unroll,
            alias_limit=alias_limit,
            timeout_ms=timeout_ms,
            specs=specs_by_symbol,
            type_specs=type_specs,
            predicates=predicates,
            ghosts=ghosts,
            axioms=for_this,
            check_nan=check_nan,
            show_cir=show_cir,
            enum_casts=enum_casts,
            ignore_kinds=ignore_kinds,
            baseline=known,
            fail_on=fail_on,
            report=report,
            certificate=certificate,
        )
        failures += bad
        if found is not None:
            facts[func.symbol] = found

    failures += report_lock_order(facts)

    # 照合できなかった契約の扱い。ソースの隣の `.proof` は、この翻訳単位の
    # 関数だけを書く場所なので、照合できない名前は綴りの誤りとみなして失敗に
    # する。`-s` で明示したものは、ライブラリ全体の契約を渡す使い方があるので
    # 警告にとどめる（`--strict-spec` で失敗にできる）。
    if conflicts:
        print(
            "同じ関数に契約が 2 つ当たっている: "
            + "、".join(conflicts)
            + "。テンプレートの実引数を書くか書かないかを、どちらかに揃えること",
            file=sys.stderr,
        )
        failures += len(conflicts)

    if unmatched and (spec_is_default or strict_spec):
        print(
            "契約を書いたのに照合できなかった関数がある: "
            + "、".join(f"`{name}`" for name in unmatched)
            + "。これらの契約は一行も検証されていない",
            file=sys.stderr,
        )
        failures += len(unmatched)

    if json_out is not None:
        json_out.write_text(
            json.dumps(
                {
                    "source": str(source),
                    "std": std,
                    "target": env.target.triple or "unknown",
                    # 検査を緩めたなら、その内容。CI が読むのはこの出力なので、
                    # 残さないと「失敗なし」としか見えない。
                    "relaxed": _relaxed_note(ignore_kinds, baseline, fail_on),
                    # 検証の出発点として置いた公理と、見ていない関数。成果物に
                    # は残していたが、JSON には入っていなかった。CI から「何の
                    # 上に立った証明か」「どこを見ていないか」を読めるようにする。
                    "premises": [a.ident for a in axioms_mod.LANGUAGE_AXIOMS],
                    "not_verified_functions": list(not_verified or []),
                    "functions": report,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"機械で読める結果を書き出した: {json_out}")

    # この翻訳単位にあって、検証の対象にしなかった関数。画面だけを見た人が
    # 「このファイルを全部検証した」と読まないように、見ていない範囲も出す。
    # 成果物と JSON には残していたが、画面には出ていなかった。
    if not_verified:
        shown = "、".join(not_verified[:5])
        more = f"、ほか {len(not_verified) - 5} 件" if len(not_verified) > 5 else ""
        print(
            f"検証の対象にしなかった関数: {len(not_verified)} 件"
            f"（{shown}{more}）。契約を書いていないので、この関数そのものは"
            "検証していない（呼ばれていれば、本体から効果だけは読んでいる）"
        )

    # 検査を緩めたことを、画面にも必ず出す。いちばん読まれる出口なのに、
    # `--emit-llvm` を付けたときにしか出ていなかった。JSON と成果物には
    # 残していたので、画面だけを見た人が「全部確かめた」と読む形だった。
    relaxed_here = _relaxed_note(ignore_kinds, baseline, fail_on)
    if relaxed_here:
        print(
            "検査を緩めて走らせた（"
            + "、".join(relaxed_here)
            + "）。緩めた分は確かめていない"
        )

    if write_baseline is not None:
        write_baseline.write_text(
            "# proof_cpp の基準線。ここに挙げた未証明は、--baseline で失敗に数えない。\n"
            "# A proof_cpp baseline: what it lists is not counted as a failure\n"
            "# when passed back with --baseline.\n"
            + "\n".join(baseline_lines(report))
            + "\n",
            encoding="utf-8",
        )
        print(f"基準線を書き出した: {write_baseline}")

    return 1 if failures else 0


def report_lock_order(facts: dict[str, LockFacts]) -> int:
    """ロックの取得順序と、クラスごとの使われ方を報告する。"""
    lock_edges, acquired_by, unresolved = resolve_lock_order(facts)
    if not lock_edges and not any(acquired_by.values()) and not unresolved:
        return 0

    failures = 0
    print("── ロックの取得順序 " + "─" * 40)
    print(
        "  どの関数も、どのスレッドから呼ばれうるものとして見る"
        "（呼び出し側を限定していない）。"
    )

    # どの関数がどのロックを取るか。推移的な取得も含める。
    callers: dict[str, list[str]] = {}
    for symbol, names in acquired_by.items():
        for name in names:
            callers.setdefault(name, []).append(facts[symbol].label)
    for name in sorted(callers):
        print(f"    {name} を取る: " + "、".join(sorted(callers[name])))

    cycles = find_lock_cycles(lock_edges)
    for cycle in cycles:
        print("  [反例] デッドロック: ロックの取得順序に循環がある")
        print("         " + " → ".join(cycle))
        if len(cycle) == 2 and cycle[0] == cycle[1]:
            print(
                "         同じ宣言のロックを2つ続けて取っている。別々のオブジェクトなら"
            )
            print(
                "         それ自体は正しいが、2つのスレッドが逆の組で呼ぶと待ち合わせる。"
            )
            print("         ロックの取得順序を、アドレスなどで一意に決めること。")
        else:
            print(
                "         別々のスレッドがこの順序で取得すると、互いの解放を待ち合わせうる。"
            )
            print("         ロックの取得順序を1つに揃えること。")
        failures += 1
    if unresolved:
        # どのロックを渡したのかが決まらない呼び出しがある。そのロックは順序の
        # グラフに載らないので、「循環は無い」と言い切れない。
        print(
            "  [未検証] 引数で渡されたロックのうち、どのオブジェクトなのかが"
            "決まらないものがある: " + "、".join(sorted(unresolved))
        )
        print(
            "           そのロックは取得順序のグラフに載らないため、循環が"
            "無いことは確かめられていない。"
        )
        print("           ロックを呼び出しの戻り値のまま渡さず、変数に受けてから渡すこと。")
        failures += 1
    if not cycles and lock_edges:
        label = (
            "  → 取得順序に循環はない（この翻訳単位の範囲で）"
            if not unresolved
            else "  → 分かった範囲では取得順序に循環はない"
        )
        print(label)
        for before, after in sorted(lock_edges):
            print(f"    {before} → {after}")
    print()
    return failures


def is_generated(symbol: str) -> bool:
    """検証の対象にしない関数か。

    コンパイラが生成したもの（グローバル変数の初期化など）と、標準ライブラリの
    内部実装がこれにあたる。後者は実体化されて CIR に現れることがあるが、利用側の
    コードを検証するうえでは契約として扱うほうが筋が良い。
    """
    if symbol.startswith(("__cxx_global_var_init", "_GLOBAL__sub_I", "__cxa_")):
        return True
    # 標準ライブラリの関数。`_ZZ…` は、その中で定義されたラムダなどの局所的な
    # 実体で、`std::vector::emplace_back` の内部がこの形で現れる。名前の先頭だけ
    # を見ていると取りこぼす。
    body = symbol.lstrip("_Z")
    return body.startswith(("NSt", "St", "NKSt", "ZNSt", "ZNKSt", "ZZNSt", "ZZNKSt"))


# 本体から読み取れる効果と、それを書き表す条項の形。
# `sets` と `clears` の対象は旗の名前で、どのオブジェクトかは第1引数に固定される。
# ほかは実引数に置き換えられる綴り（`arg0` / `result`）を対象に取る。
_EFFECT_SOURCES = {
    "allocates": "allocates",
    "frees": "frees",
    "invalidates": "invalidates",
    "derives": "derives",
    "sets": "sets",
    "clears": "clears",
    "escapes": "escapes",
}


def reachable_symbols(module: Module, roots: list[str]) -> set[str]:
    """与えた関数から、呼び出しをたどって届く関数のマングル名。"""
    calls: dict[str, set[str]] = {}
    for symbol, func in module.funcs.items():
        found: set[str] = set()

        def walk(ops: list[Op], into: set[str] = found) -> None:
            for op in ops:
                if op.name == "cir.call":
                    m = re.search(r'cir\.call\s+@("[^"]*"|[\w.$]+)\(', op.header)
                    if m is not None:
                        into.add(m.group(1).strip('"'))
                for region in op.regions:
                    walk(region.ops, into)

        walk(func.body or [])
        calls[symbol] = found

    seen = set(roots)
    queue = list(roots)
    while queue:
        current = queue.pop()
        for callee in calls.get(current, ()):  # noqa: SIM118 - 既定値を使う
            if callee not in seen:
                seen.add(callee)
                queue.append(callee)
    return seen


def infer_effect_specs(
    module: Module,
    env: Environment,
    specs: dict[str, spec_mod.FunctionSpec],
    type_specs: dict[str, spec_mod.TypeSpec],
    *,
    unroll: int,
    alias_limit: int = DEFAULT_ALIAS_LIMIT,
    timeout_ms: int,
    reachable: set[str] | None = None,
) -> set[str]:
    """契約の無い関数の効果を本体から読み取り、契約として登録する。

    契約の無い関数を呼ぶと、呼び出し側は呼び先が何をしたのかを何も言えなくなる。
    確保して返す関数も、引数を解放する関数も、列を変更してイテレータを無効に
    する関数も、呼び出し側からは素通りに見える。だが本体はそこにあるのだから、
    何をするかは読み取れる。

    ここで読み取るのは、実引数に置き換えられる形の効果だけである。事前条件や
    事後条件は推論しない。本体から推論した条件を証明に使うと、書いていない
    仕様を勝手に強めることになり、どこまでが宣言でどこからが偶然かが
    分からなくなる。

    効果は呼び出しを通じて伝わるので、変化が止まるまで繰り返す。
    """
    # 手で契約を書いた関数も候補に入れる。書いた契約に効果が挙がっていなくても、
    # 本体が無効化しているならそれは起きる。`ensures` だけ書いたとたんに
    # 無効化の検査が消える、という向きの誤りを防ぐ。
    candidates = [
        (symbol, func)
        for symbol, func in module.funcs.items()
        if func.body
        and not is_generated(symbol)
        and stdlib.find(symbol) is None
        and (reachable is None or symbol in reachable)
    ]
    if not candidates:
        return set()

    named: set[str] = set()
    for _ in range(4):
        changed = False
        for symbol, func in candidates:
            verifier = Verifier(
                module,
                env,
                default_unroll=unroll,
                alias_limit=alias_limit,
                specs=specs,
                type_specs=type_specs,
                timeout_ms=timeout_ms,
            )
            try:
                # 契約があるなら渡す。渡さないと不変条件が使われず、ループを
                # 展開しきれない関数で記号実行が膨れ上がる。ここで見るのは
                # 効果だけで、立った証明義務は使わない。
                result = verifier.run_function(func, specs.get(symbol))
            except Exception:  # noqa: BLE001 - 読み取れない関数は飛ばす
                continue
            clauses = [
                spec_mod.Clause(
                    kind=_EFFECT_SOURCES[kind],
                    expr=spec_mod.Ref(target),
                    source=f"{kind} {target}{qualifier}",
                    origin="inferred",
                    qualifier=qualifier,
                )
                for kind, target, qualifier in sorted(result.inferred)
                if kind in _EFFECT_SOURCES
            ]
            if not result.unchecked_calls:
                # 本体の中の呼び出しがすべて既知だった。ここに挙げた効果が
                # すべてであると言ってよい。呼び出し側はこの印を見て、
                # イテレータを無効にせずに済ませられる。
                clauses.append(
                    spec_mod.Clause(
                        kind="summarized",
                        expr=spec_mod.Ref("this"),
                        source="本体を読み切った",
                        origin="inferred",
                    )
                )
                if result.writes_nothing:
                    # 外から届く記憶域に何も書いていない。呼び出し側は、この
                    # 関数を越えて記憶域の中身を覚えていられる。const の
                    # メンバ関数を呼ぶたびにメンバの値が分からなくなる、
                    # という形を避けるのに要る。
                    clauses.append(
                        spec_mod.Clause(
                            kind="readonly",
                            expr=spec_mod.Ref("this"),
                            source="記憶域に書かない",
                            origin="inferred",
                        )
                    )
            if not clauses:
                continue
            existing = specs.get(symbol)

            # 仮引数の名前を位置に直す。人は `frees { p }` と書き、本体から
            # 読み取った効果は `frees arg0` と言う。同じものを指しているので、
            # 揃えてから比べないと重複を見逃す。
            positions = {
                name: f"arg{index}"
                for index, name in enumerate(
                    (existing.param_names if existing else []) or []
                )
                if name
            }

            def _target(clause: spec_mod.Clause) -> str:
                expr = clause.expr
                name = expr.name if isinstance(expr, spec_mod.Ref) else clause.source
                return positions.get(name, name)

            # 同じ対象への同じ効果を二重に持たせない。人が `frees { p }` と
            # 書いた関数の本体からも「p を解放する」を読み取るので、両方を
            # 持たせると呼び出し側で二重解放になる。節の字面で重複を見ると、
            # 書き方が違うだけで別物として通ってしまう。
            before: set[tuple[str, str]] = set()
            if existing is not None:
                for c in existing.clauses:
                    before.add((c.kind, c.source))
                    before.add((c.kind, _target(c)))
            fresh = [
                c
                for c in clauses
                if (c.kind, c.source) not in before
                and (c.kind, _target(c)) not in before
            ]
            if not fresh:
                continue
            if existing is not None:
                # 手で書いた契約に読み取った効果を足す。書いた節はそのまま残す。
                existing.clauses.extend(fresh)
            else:
                spec = spec_mod.FunctionSpec(
                    name=demangle(symbol), params=[], return_type=None
                )
                spec.clauses.extend(clauses)
                specs[symbol] = spec
            if any(c.kind != "summarized" for c in clauses):
                named.add(demangle(symbol))
            changed = True
        if not changed:
            break
    return named


@dataclass
class LockFacts:
    """1つの関数について、ロックに関して分かったこと。"""

    symbol: str
    label: str
    # この関数の本体の中で観測した取得順序。
    edges: set[tuple[str, str]]
    # この関数が直に取得するロック（宣言の呼び名）。
    acquires: set[str]
    # (呼び出し時点で保持していたロック, 呼び先, 実引数の宣言の呼び名)。
    call_sites: list[tuple[frozenset[str], str, tuple[str | None, ...]]]


_ARG_RE = re.compile(r"^@arg(\d+)$")


def _substitute(
    names: set[str],
    actuals: tuple[str | None, ...],
    unresolved: set[str] | None = None,
) -> set[str]:
    """呼び出し先の呼び名を、呼び出し側の呼び名に置き換える。

    呼び出し先で `@arg0` と呼ばれていたロックは、呼び出し側では第1引数に
    渡したものである。実引数が呼び出し側でも引数なら、`@argN` のまま上へ
    伝わり、最後まで決まらなければその関数に固有の名前として扱う。

    実引数がどのロックなのか決まらないことがある（`take(pick(0))` のように、
    呼び出しの戻り値をそのまま渡す形）。黙って落とすと、そのロックは取得順序の
    グラフから消え、一段はさんだ循環を「循環は無い」と報告してしまう。決まら
    なかったことを `unresolved` に控え、報告で未検証として出す。
    """
    out: set[str] = set()
    for name in names:
        m = _ARG_RE.match(name)
        if m is None:
            out.add(name)
            continue
        index = int(m.group(1))
        if index < len(actuals) and actuals[index] is not None:
            out.add(actuals[index])
        elif unresolved is not None:
            unresolved.add(name)
    return out


def _qualify(name: str, symbol: str) -> str:
    """最後まで決まらなかった引数のロックに、関数ごとの名前を与える。

    別々の関数の `@arg0` を同じ節点にすると、ありもしない循環が出てしまう。
    """
    m = _ARG_RE.match(name)
    return f"{demangle(symbol)} の第{int(m.group(1)) + 1}引数" if m else name


def resolve_lock_order(
    facts: dict[str, LockFacts],
) -> tuple[set[tuple[str, str]], dict[str, set[str]], set[str]]:
    """関数をまたいだ取得順序のグラフと、関数ごとに取るロックを求める。

    呼び出し先が内部で取るロックは、呼び出し側の保持集合には現れない。
    そのままでは `b` を保持したまま `a` を取る関数を呼んでも順序の辺が立たず、
    一段はさんだだけの循環を取り逃がす。そこで「この関数を呼ぶと推移的にどの
    ロックを取るか」を呼び出しグラフ上の不動点として求め、呼び出しの時点で
    保持していたロックとの間に辺を張る。

    保持集合は有限なので、繰り返しは必ず止まる。相互再帰があっても同じである。
    """
    reach: dict[str, set[str]] = {sym: set(f.acquires) for sym, f in facts.items()}
    unresolved: set[str] = set()
    for _ in range(len(facts) + 1):
        changed = False
        for sym, f in facts.items():
            grown = set(reach[sym])
            for _held, callee, actuals in f.call_sites:
                if callee in reach:
                    grown |= _substitute(reach[callee], actuals, unresolved)
            if grown != reach[sym]:
                reach[sym] = grown
                changed = True
        if not changed:
            break

    edges: set[tuple[str, str]] = set()
    for sym, f in facts.items():
        for before, after in f.edges:
            edges.add((_qualify(before, sym), _qualify(after, sym)))
        for held, callee, actuals in f.call_sites:
            if callee not in reach or not held:
                continue
            for after in _substitute(reach[callee], actuals):
                for before in held:
                    edges.add((_qualify(before, sym), _qualify(after, sym)))

    acquired_by = {sym: {_qualify(n, sym) for n in names} for sym, names in reach.items()}
    return edges, acquired_by, unresolved


def find_lock_cycles(edges: set[tuple[str, str]]) -> list[list[str]]:
    """取得順序のグラフから、互いに独立な循環を見つける。

    循環は1つとは限らない。1つ直せば済むかのように見せると、残りが隠れる。
    見つけた循環に含まれる節点を順に除いて、別の循環を探し直す。
    """
    cycles: list[list[str]] = []
    remaining = set(edges)
    while True:
        found = find_lock_cycle(remaining)
        if found is None:
            return cycles
        cycles.append(found)
        # 見つけた循環の節点を外して、残りを探す。
        dropped = set(found)
        remaining = {
            (before, after)
            for before, after in remaining
            if before not in dropped and after not in dropped
        }


def find_lock_cycle(edges: set[tuple[str, str]]) -> list[str] | None:
    """ロックの取得順序の有向グラフから、循環を1つ見つける。"""
    graph: dict[str, set[str]] = {}
    for before, after in edges:
        graph.setdefault(before, set()).add(after)
        graph.setdefault(after, set())

    state: dict[str, int] = {}  # 0: 未訪問, 1: 探索中, 2: 完了
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for nxt in sorted(graph.get(node, ())):
            if state.get(nxt, 0) == 1:
                # 探索中の節点へ戻った。そこからが循環。
                start = stack.index(nxt)
                return stack[start:] + [nxt]
            if state.get(nxt, 0) == 0:
                found = visit(nxt)
                if found is not None:
                    return found
        stack.pop()
        state[node] = 2
        return None

    for node in sorted(graph):
        if state.get(node, 0) == 0:
            found = visit(node)
            if found is not None:
                return found
    return None


def _record_of(func: Func) -> str | None:
    """その特殊メンバ関数が、どのクラスのものか。"""
    if not func.params:
        return None
    text = func.params[0][1]
    m = re.search(r'(?:struct|record)<(?:class|struct|union)?\s*"([^"]+)"', text)
    if m is not None:
        return m.group(1)
    m = re.search(r"!rec_([\w.$]+)", text)
    return m.group(1) if m is not None else None


def _owned_without_release(
    module: Module, specs: dict[str, spec_mod.FunctionSpec]
) -> list[str]:
    """構築子が握ると宣言しているのに、どこも手放さないクラスを挙げる。

    `owns` と書いた時点で「このオブジェクトが資源を持つ」という宣言になる。
    デストラクタが `frees(owned)` と書いていなければ、そのオブジェクトが死ぬ
    たびに資源が残る。ただし、`release()` のように別のメンバ関数へ所有権を
    渡す設計もあるので、クラスのどのメンバ関数も手放すと宣言していないときに
    限って報告する。
    """
    owning: dict[str, str] = {}
    releasing: set[str] = set()
    destructors: dict[str, str] = {}
    for symbol, func in module.funcs.items():
        record = _record_of(func)
        if record is None:
            continue
        if func.special == "dtor":
            destructors[record] = symbol
        spec = specs.get(symbol)
        if spec is None:
            continue
        if func.special.endswith("ctor") and spec.of_kind("owns"):
            owning.setdefault(record, symbol)
        if spec.of_kind("frees") or spec.of_kind("releases"):
            releasing.add(record)

    out: list[str] = []
    for record, ctor in sorted(owning.items()):
        if record in releasing:
            continue
        if record not in destructors:
            # デストラクタがこの翻訳単位に無い。別の翻訳単位にあるかもしれない。
            continue
        out.append(
            f"`{demangle(ctor)}` は `owns` と宣言しているが、`{record}` の"
            "どのメンバ関数も手放すと宣言していない。デストラクタに "
            "`frees(owned)` を書けば、どの経路でも手放すことを確かめられる"
        )
    return out


def _axioms_for(
    fspec: spec_mod.FunctionSpec | None,
    type_specs: dict[str, spec_mod.TypeSpec],
    predicates: dict[str, spec_mod.PredicateSpec],
    ghosts: dict[str, spec_mod.GhostSpec],
    axioms: list[tuple[str, object]],
    plain_axioms: list[tuple[str, object]],
) -> list[tuple[str, object]]:
    """この関数の検証に置く公理を選ぶ。"""
    if not axioms:
        return []
    used: set[str] = set()
    if fspec is not None:
        used |= spec_mod.names_used(fspec.clauses, predicates)
    for tspec in type_specs.values():
        used |= spec_mod.names_used(tspec.clauses, predicates)
    return axioms if used & ghosts.keys() else plain_axioms


def prove_lemma(
    module: Module,
    env: Environment,
    lemma: spec_mod.LemmaSpec,
    *,
    predicates: dict[str, spec_mod.PredicateSpec],
    ghosts: dict[str, spec_mod.GhostSpec],
    axioms: list[tuple[str, object]],
    unroll: int,
    alias_limit: int = DEFAULT_ALIAS_LIMIT,
    timeout_ms: int,
    type_specs: dict[str, spec_mod.TypeSpec] | None = None,
    report: list[dict] | None = None,
    certificate: cert_mod.Certificate | None = None,
) -> tuple[int, object | None]:
    """補題をひとつ証明する。通れば、以後の関数で使える仮定を返す。

    通らなかった補題は仮定にしない。偽の命題を仮定に入れると、そこから何でも
    証明できてしまい、以降の「証明できた」がすべて無意味になる。
    """
    head = f"── 補題 {lemma.name} "
    print(head + "─" * max(0, 58 - len(head)))
    verifier = Verifier(
        module,
        env,
        default_unroll=unroll,
        alias_limit=alias_limit,
        type_specs=type_specs,
        predicates=predicates,
        ghosts=ghosts,
        axioms=axioms,
        timeout_ms=timeout_ms,
    )
    try:
        obligations, fact = verifier.prove_lemma(lemma)
    except UnsupportedConstruct as exc:
        print(f"  [未対応] {exc}")
        print()
        return 1, None
    except spec_mod.SpecError as exc:
        print(f"  [仕様の誤り] {exc}")
        _report_found_so_far(verifier, timeout_ms)
        print()
        return 1, None

    if lemma.induction_var is not None:
        print(f"  帰納法: 引数 `{lemma.induction_var}` について、基底と段階に分けて証明する")
    results = [solve(ob, timeout_ms) for ob in obligations]
    if certificate is not None:
        for r in results:
            certificate.record_obligation(
                owner=f"補題 {lemma.name}",
                symbol="",
                kind=r.obligation.kind,
                kind_label=KIND_LABEL.get(r.obligation.kind, r.obligation.kind),
                message=r.obligation.message,
                status=r.status,
                condition=r.obligation.condition,
                path=r.obligation.path,
                loc=r.obligation.loc,
                assumptions=list(axioms),
            )
    proved = [r for r in results if r.status == "proved"]
    refuted = [r for r in results if r.status == "refuted"]
    unknown = [r for r in results if r.status == "unknown"]
    print(
        f"  検証条件: {len(results)} 件"
        f"（証明 {len(proved)} / 反例 {len(refuted)} / 不明 {len(unknown)}）"
    )
    for r in refuted + unknown:
        mark = "反例" if r.status == "refuted" else "不明"
        print(f"  [{mark}] {KIND_LABEL.get(r.obligation.kind, r.obligation.kind)}")
        print(f"         {r.obligation.message}")
        if r.status == "unknown" and r.reason:
            print(f"         決められなかった理由: {_unknown_hint(r.reason)}")
        if r.model:
            print(f"         反例: {r.model}")
    if report is not None:
        report.append(
            {
                "lemma": lemma.name,
                "induction": lemma.induction_var,
                "proved": len(proved),
                "refuted": len(refuted),
                "unknown": len(unknown),
            }
        )
    if refuted or unknown:
        print("  → 証明できなかった。この補題は仮定として使わない")
        print()
        return 1, None
    print("  → 証明できた。以後の関数ではこの補題を仮定として使う")
    print()
    return 0, fact


def verify_function(
    module: Module,
    env: Environment,
    func: Func,
    fspec: spec_mod.FunctionSpec | None,
    *,
    unroll: int,
    alias_limit: int = DEFAULT_ALIAS_LIMIT,
    timeout_ms: int,
    specs: dict[str, spec_mod.FunctionSpec] | None = None,
    type_specs: dict[str, spec_mod.TypeSpec] | None = None,
    predicates: dict[str, spec_mod.PredicateSpec] | None = None,
    ghosts: dict[str, spec_mod.GhostSpec] | None = None,
    axioms: list[tuple[str, object]] | None = None,
    check_nan: bool = False,
    show_cir: bool = False,
    enum_casts: list[astinfo.EnumCast] | None = None,
    ignore_kinds: frozenset[str] = frozenset(),
    baseline: set[tuple[str, str, str]] | None = None,
    fail_on: str = "any",
    report: list[dict] | None = None,
    certificate: cert_mod.Certificate | None = None,
) -> tuple[int, LockFacts | None]:
    label = fspec.name if fspec else demangle(func.symbol)
    # テンプレートの実引数を書かない契約は、実体化したものすべてに当たる。
    # どの実体の話なのかが分からないと反例が読めないので、見出しには実体の
    # 名前を出す。
    actual = demangle(func.symbol)
    if fspec is not None and actual != label:
        wanted = canonical_name(label)
        if wanted in (canonical_name(actual), canonical_name(strip_template_args(actual))):
            label = actual
    print(f"── 関数 {label}  [{func.symbol}] " + "─" * max(0, 46 - len(label) - len(func.symbol)))
    target = thunk_target(func.symbol)
    if target != func.symbol:
        print(
            "  これは呼び出し調整のための中継（thunk）で、コンパイラが作る。"
            f"行き先: {demangle(target)}"
        )

    verifier = Verifier(
        module,
        env,
        default_unroll=unroll,
        alias_limit=alias_limit,
        specs=specs,
        type_specs=type_specs,
        predicates=predicates,
        ghosts=ghosts,
        axioms=axioms,
        check_nan=check_nan,
        timeout_ms=timeout_ms,
        enum_casts=enum_casts,
    )
    try:
        result = verifier.run_function(func, fspec)
    except UnsupportedConstruct as exc:
        if os.environ.get("PROOF_CPP_DEBUG"):
            traceback.print_exc()
        print(f"  [未対応] {exc}")
        _report_found_so_far(verifier, timeout_ms)
        print()
        return 1, None
    except spec_mod.SpecError as exc:
        print(f"  [仕様の誤り] {exc}")
        print()
        return 1, None
    except (AssertionError, ValueError) as exc:
        # 検証器が読めない形に当たっている。文面の無い AssertionError のまま
        # 出すと、開発者には何も分からない。未対応として扱い、どこで止まったかを
        # 言う。
        if os.environ.get("PROOF_CPP_DEBUG"):
            traceback.print_exc()
        detail = str(exc) or "検証器が読めない形に当たった"
        print(f"  [未対応] {detail}")
        print("         （PROOF_CPP_DEBUG=1 を付けると、どの演算で止まったかが出る）")
        _report_found_so_far(verifier, timeout_ms)
        print()
        return 1, None
    except RecursionError:
        print("  [内部エラー] 入れ子が深すぎて検証できなかった")
        _report_found_so_far(verifier, timeout_ms)
        print()
        return 1, None
    except Exception as exc:  # noqa: BLE001 - 1つの関数で落ちても他は検証する
        print(f"  [内部エラー] この関数は検証できなかった: {type(exc).__name__}: {exc}")
        if os.environ.get("PROOF_CPP_DEBUG"):
            traceback.print_exc()
        else:
            print("         （PROOF_CPP_DEBUG=1 を付けると詳しい情報が出る）")
        print()
        return 1, None

    if fspec and any(c.origin != "inferred" for c in fspec.clauses):
        origins = {c.origin for c in fspec.clauses}
        where = {
            "spec-file": "仕様ファイル",
            "source": "ソース内の契約 (pre/post)",
            "stdlib": "標準ライブラリの既知の契約",
            "inferred": "本体から読み取った効果",
            "base": "基底クラスに書かれた契約（引き継ぎ）",
        }
        print(
            "  契約の出どころ: "
            + "、".join(sorted(where.get(o, o) for o in origins))
        )
    else:
        print("  契約なし（未定義動作の検査のみ）")

    # 検証せずに置いた前提を並べる。`assume` は呼び出し側でも検査しないので、
    # 黙っていると、証明がこの前提の上に乗っていることが誰にも分からない。
    # 判定は下げない（下げると逃げ道として使えなくなる）が、必ず見せる。
    if fspec:
        assumed = [
            c.source for c in fspec.of_kind("assume") if c.origin != "inferred"
        ]
        if assumed:
            print(
                "  検証せずに置いた前提（呼び出し側でも確かめない）: "
                + "、".join(f"`{text}`" for text in assumed)
            )
            if certificate is not None:
                for text in assumed:
                    note = f"{fspec.name}: assume {{ {text} }}"
                    if note not in certificate.assumptions:
                        certificate.assumptions.append(note)

    # 同じ条件の義務は一度だけ解く。ループを展開すると同じものが何十件も並ぶ。
    solved: dict[tuple, CheckResult] = {}
    results: list[CheckResult] = []
    for obligation in result.obligations:
        if obligation.kind in ignore_kinds:
            continue
        key = (
            obligation.kind,
            obligation.message,
            obligation.condition.sexpr() if hasattr(obligation.condition, "sexpr") else str(obligation.condition),
            obligation.path.sexpr() if hasattr(obligation.path, "sexpr") else str(obligation.path),
        )
        found = solved.get(key)
        if found is None:
            found = solve(obligation, timeout_ms, result.unsigned_symbols)
            solved[key] = found
            if certificate is not None:
                # 同じ問いを二度書かない。ループを展開すると同じ義務が何十件も
                # 並ぶので、解いたときだけ残す。
                certificate.record_obligation(
                    owner=label,
                    symbol=func.symbol,
                    kind=obligation.kind,
                    kind_label=KIND_LABEL.get(obligation.kind, obligation.kind),
                    message=obligation.message,
                    status=found.status,
                    condition=obligation.condition,
                    path=obligation.path,
                    loc=obligation.loc,
                    assumptions=list(axioms or []),
                )
        elif found.obligation.loc != obligation.loc:
            # 同じ問いがソースの別の場所から出ている。解き直す必要はないが、
            # 答えを最初の場所のものとして出すと、もう一方が見えなくなる。
            found = dataclasses.replace(found, obligation=obligation)
        results.append(found)

    # 同じ内容の義務をまとめて表示する。
    proved = [r for r in results if r.status == "proved"]
    refuted = [r for r in results if r.status == "refuted"]
    unknown = [r for r in results if r.status == "unknown"]

    print(f"  検証条件: {len(results)} 件（証明 {len(proved)} / 反例 {len(refuted)} / 不明 {len(unknown)}）")

    # 同じ検証条件が複数の経路で破れることがある。種別と文面だけでまとめると、
    # 同じ文面で場所の違うものが 1 つに潰れて、片方が見えなくなる。場所も鍵に
    # 入れる。
    shown: set[tuple[str, str, object]] = set()
    for r in refuted + unknown:
        key = (r.obligation.kind, r.obligation.message, r.obligation.loc)
        if key in shown:
            continue
        shown.add(key)
        mark = "反例" if r.status == "refuted" else "不明"
        print(f"  [{mark}] {KIND_LABEL.get(r.obligation.kind, r.obligation.kind)}")
        print(f"         {r.obligation.message}")
        if r.status == "unknown" and r.reason:
            print(f"         決められなかった理由: {_unknown_hint(r.reason)}")
        if r.obligation.loc is not None:
            path, line_no, column = r.obligation.loc
            print(f"         該当: {path}:{line_no}:{column}")
            text = source_line(path, line_no)
            if text is not None:
                print(f"               {text}")
                print("               " + " " * max(0, column - 1) + "^")
        elif r.obligation.detail and not r.obligation.detail.startswith("0 行目"):
            print(f"         該当: {r.obligation.detail}")
        if show_cir and r.obligation.detail:
            print(f"         ClangIR: {r.obligation.detail}")
        if r.model:
            print(f"         反例: {r.model}")

    if proved:
        kinds: dict[str, int] = {}
        for r in proved:
            kinds[r.obligation.kind] = kinds.get(r.obligation.kind, 0) + 1
        print("  証明できた条件:")
        for kind, count in sorted(kinds.items()):
            print(f"    - {KIND_LABEL.get(kind, kind)}: {count} 件")

    if result.stdlib_used:
        print(
            "  標準ライブラリとして既知の契約を使った呼び出し: "
            + "、".join(sorted({stdlib.describe(sym) for sym in result.stdlib_used}))
        )
    if result.assumed_calls:
        print("  契約を使って置き換えた呼び出し: " + "、".join(result.assumed_calls))
    for callee, concept, where in result.concept_axioms:
        # 証明ではなく仮定である。渡す側が要件を満たさないものを渡せば成り立た
        # ないので、何を置いたかを読めるようにしておく。
        need = axioms_mod.requirements_for(concept)
        what = need.statement if need is not None else concept
        print(
            f"  [仮定] `{callee}` は `{concept}` で縛られている。"
            f"規格が課す要件を公理として置いた（{where}）: {what}"
        )
    if result.virtual_calls:
        print(
            "  仮想呼び出し（静的な型に書かれた契約だけで要約。派生の実装が"
            "その契約を満たすことは、派生の契約の側で確かめる）: "
            + "、".join(demangle(sym) for sym in result.virtual_calls)
        )
    externals = [demangle(sym) for sym, is_external in result.unchecked_calls if is_external]
    missing = [demangle(sym) for sym, is_external in result.unchecked_calls if not is_external]
    if externals:
        print(
            "  外部関数として扱った呼び出し（戻り値は型が許す任意の値。関数の中身と"
            "副作用は検査対象外）: " + "、".join(sorted(set(externals)))
        )
    if missing:
        print(
            "  [注意] 契約の無い関数を呼んでいる。契約を書けば呼び出し側も検証できる: "
            + "、".join(sorted(set(missing)))
        )

    for gap in result.gaps:
        print(f"  [未検証] {gap}")
    for warning in dict.fromkeys(result.warnings):
        print(f"  [注意] {warning}")

    if refuted or unknown:
        # 証明できなかったときだけ、手がかりを出す。通ったときに出すと雑音に
        # なる（構築の値が分からないことは、通る関数には関係しない）。
        for hint in dict.fromkeys(getattr(result, "hints", [])):
            print(f"  [手がかり] {hint}")
        print("  → 証明できなかった")
    elif result.gaps:
        print("  → 証明しきれていない（検証が届いていない箇所がある）")
    else:
        if result.warnings or missing:
            print("  → この関数の検証条件はすべて成立した（ただし上記の注意つき）")
        elif (result.loop_count > 0 and result.loops_with_measure == result.loop_count) or (
            result.loop_count == 0 and result.recursive_calls > 0
        ):
            print(
                "  → 証明できた: 未定義動作が起きず、必ず停止し、事後条件を満たす（全正当性）"
            )
        else:
            print("  → 証明できた: 未定義動作が起きず、事後条件を満たす（部分正当性）")

    if certificate is not None and not (refuted or unknown or result.gaps):
        certificate.note_verified(func.symbol, len(proved))

    print()
    facts = LockFacts(
        symbol=func.symbol,
        label=label,
        edges=set(result.lock_edges),
        acquires=set(result.lock_summary),
        call_sites=list(result.call_sites),
    )

    if report is not None:
        report.append(
            {
                "function": label,
                "symbol": func.symbol,
                "proved": len(proved),
                "refuted": len(refuted),
                "unknown": len(unknown),
                # 検証せずに置いた前提。画面と成果物と解き直しには出していたが、
                # CI が読む JSON にだけ入っていなかった。証明がこの前提の上に
                # 立っていることは、どの出口でも分かるようにする。
                "assumptions": [
                    c.source
                    for c in (fspec.of_kind("assume") if fspec else [])
                    if c.origin != "inferred"
                ]
                + [
                    "proof_assume（本体）"
                    for gap in result.gaps
                    if "`proof_assume` を、証明せずに仮定として使った" in gap
                ],
                "gaps": list(result.gaps),
                "obligations": [
                    {
                        "kind": r.obligation.kind,
                        "label": KIND_LABEL.get(r.obligation.kind, r.obligation.kind),
                        "message": r.obligation.message,
                        "status": r.status,
                        "reason": r.reason,
                        "model": r.model,
                        "file": r.obligation.loc[0] if r.obligation.loc else None,
                        "line": r.obligation.loc[1] if r.obligation.loc else None,
                        "column": r.obligation.loc[2] if r.obligation.loc else None,
                    }
                    for r in refuted + unknown
                ],
            }
        )

    # 失敗として数えるもの。既知として基準線に挙げたものは数えない。
    counted = list(refuted)
    if fail_on in ("any", "unknown"):
        counted += unknown
    if baseline is not None:
        counted = [
            r
            for r in counted
            if (func.symbol, r.obligation.kind, r.obligation.message) not in baseline
        ]
    gaps = result.gaps if fail_on == "any" else []
    return (1 if (counted or gaps) else 0), facts


def _relaxed_note(
    ignore_kinds: frozenset[str], baseline: Path | None, fail_on: str
) -> list[str]:
    """検査を緩めた内容。報告・印・成果物・JSON で同じものを使う。

    種別を外す `--ignore-kind`、既知として見逃す `--baseline`、何を失敗と
    数えるかを緩める `--fail-on` の 3 つが、同じ効き方をする。
    """
    note = sorted(ignore_kinds or [])
    if baseline is not None:
        path = Path(baseline)
        digest = (
            cert_mod.sha256_file(path)[:16] if path.exists() else "読めなかった"
        )
        note.append(f"基準線 {path.name} ({digest})")
    if fail_on != "any":
        note.append(f"--fail-on {fail_on}")
    return note


def baseline_lines(report: list[dict]) -> list[str]:
    """基準線のファイルに書く行。既知の未証明をそのまま残すために使う。"""
    lines = []
    for item in report:
        for ob in item["obligations"]:
            lines.append(f"{item['symbol']}\t{ob['kind']}\t{ob['message']}")
    return sorted(set(lines))


def read_baseline(path: Path) -> set[tuple[str, str, str]]:
    """基準線のファイルを読む。"""
    known: set[tuple[str, str, str]] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) == 3:
            known.add((parts[0], parts[1], parts[2]))
    return known


def run_recheck(directory: Path, timeout_ms: int) -> int:
    """書き出した証明を読み直し、ソルバへかけ直す。

    この経路は記号実行も ClangIR も通さない。検証器が立てた問いが本当に充足不能
    なのかだけを、もう一度ソルバに尋ねる。検証器の Python にある間違いでソルバの
    返事を読み違えていた、という筋の誤りはここで落ちる。
    """
    manifest_path = directory / "manifest.json"
    if not manifest_path.exists():
        print(f"証明の成果物が無い: {manifest_path}", file=sys.stderr)
        return 2
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    print(f"証明の成果物を読み直す: {directory}")
    # どの版が出した証明かを伝える。版が違えば、前提として置いている言語規則も
    # 違いうる。同じ問いを解き直せても、同じ規則で作られたとは限らない。
    written_by = manifest.get("tool", "不明")
    now = f"proof_cpp {cirproof_version}"
    print(f"  書き出した道具: {written_by}" + ("" if written_by == now else f"（いまは {now}）"))
    # コンパイルの条件も伝える。`-I` や `-D` が違えば、同じソースでも別の
    # コードがコンパイルされる。
    # 見ていない関数があれば言う。成果物が「このファイルを検証した」と読まれ
    # ないようにする。
    # 検証の出発点として置いた前提の数。解き直しても、この前提そのものは出て
    # こない。何の上に立った証明かを、解き直す人に伝える。
    premises = manifest.get("premises") or []
    if premises:
        print(
            f"  検証の出発点として置いた前提: {len(premises)} 件"
            "（`--list-axioms` で中身を出せる）"
        )
    untouched = manifest.get("not_verified_functions") or []
    if untouched:
        print(
            f"  この翻訳単位で検証の対象にしなかった関数: {len(untouched)} 件"
            + "（" + "、".join(untouched[:5]) + ("、…" if len(untouched) > 5 else "") + "）"
        )
    recorded_args = manifest.get("extra_args")
    if recorded_args:
        print("  clang へ渡した追加の引数: " + " ".join(recorded_args))
    axiom_count = manifest.get("language_axioms")
    if axiom_count is not None and axiom_count != len(axioms_mod.LANGUAGE_AXIOMS):
        print(
            f"  前提として置いた言語規則の数が違う: 書き出したとき {axiom_count} 件、"
            f"いま {len(axioms_mod.LANGUAGE_AXIOMS)} 件"
        )
    print(f"  書き出したときのソルバ: {manifest.get('solver', '不明')}")
    print(f"  いまのソルバ: z3 {z3.get_version_string()}")
    current, note = cert_mod.source_is_current(directory)
    print(f"  {note}")
    # 契約のほうも突き合わせる。契約を緩めれば同じコードでも通るので、ソース
    # だけ見ても「何を証明したのか」は決まらない。
    for spec_note in cert_mod.specs_are_current(directory):
        print(f"  {spec_note}")
        current = False
    # 問いの出どころになったファイル（ヘッダを含む）も突き合わせる。ソースだけ
    # 見ていたので、依存型ライブラリのようにヘッダ側に中身がある場合に、
    # 書き換えても気づけなかった。
    for input_note in cert_mod.inputs_are_current(directory):
        print(f"  {input_note}")
        current = False
    # 問いが 1 件も無い成果物。緩める旗で全部を黙らせると、こうなる。解き直し
    # ても何も出てこないので、「すべて解き直せた」とだけ見えるのは具合が悪い。
    if not (manifest.get("entries") or []):
        print(
            "  [注意] この成果物には問いが 1 件も無い。"
            "緩める旗で全部を黙らせたか、検証するものが無かったかである",
            file=sys.stderr,
        )
    # 目録に書いた「検証せずに置いた前提」を、契約ファイルから数え直す。契約は
    # ハッシュで守られているので、そこに書いてある `assume` が本当の数である。
    # 目録だけを空にして「前提なしの証明」に見せかける手を、これで捕まえる。
    if current:
        from_specs: list[str] = []
        for item in manifest.get("specs") or []:
            path = Path(item["path"])
            if not path.exists():
                continue
            try:
                parsed = spec_mod.parse_spec_file(path.read_text(encoding="utf-8"))
            except spec_mod.SpecError:
                continue
            for fspec in parsed:
                for clause in getattr(fspec, "clauses", []):
                    if clause.kind == "assume" and clause.origin != "inferred":
                        from_specs.append(f"{fspec.name}: assume {{ {clause.source} }}")
        listed = manifest.get("assumptions") or []
        if sorted(from_specs) != sorted(listed):
            print(
                "  [食い違い] 目録の「検証せずに置いた前提」が、契約に書いてある"
                f"ものと合わない（契約 {len(from_specs)} 件 ／ 目録 {len(listed)} 件）。"
                "目録が書き換えられている可能性がある",
                file=sys.stderr,
            )
            current = False

    # 前提の一覧そのものも突き合わせる。問いの中身には前提が残るので証明自体は
    # 健全だが、目録から消せば「何に依っているか」の記録が嘘になる。問いごとの
    # `assumed` は見出しと照らしてあるが、この一覧は誰も見ていなかった。
    # 道具の版が違えば公理の数も変わりうるので、同じ版のときだけ食い違いとする。
    if written_by == now:
        expected = {a.ident for a in axioms_mod.LANGUAGE_AXIOMS}
        recorded = set(premises)
        if not recorded >= expected:
            missing = sorted(expected - recorded)
            print(
                "  [食い違い] 目録の前提が、この道具が置く公理を網羅していない"
                f"（足りない: {len(missing)} 件、例: {'、'.join(missing[:3])}）。"
                "目録が書き換えられている可能性がある",
                file=sys.stderr,
            )
            current = False
    # 検査を緩めたまま書き出した成果物なら、解き直す人に真っ先に伝える。
    # 緩めた分の問いはそもそも書き出されていないので、解き直しても出てこない。
    relaxed = manifest.get("relaxed") or []
    if relaxed:
        print(
            "  この証明は検査を緩めて書き出されている（"
            + "、".join(relaxed)
            + "）。緩めた分は確かめていない"
        )
    # 検証せずに置いた前提。解き直しても、この前提そのものは出てこない。
    # 何の上に立った証明かを、解き直す人に伝える。
    assumptions = manifest.get("assumptions") or []
    if assumptions:
        print(
            "  この証明は、検証していない前提の上に立っている（"
            + "、".join(assumptions)
            + "）。呼び出し側でも確かめていない"
        )
    print()

    results = cert_mod.recheck(directory, timeout_ms=timeout_ms)
    bad = [r for r in results if not r.ok]
    for r in bad:
        entry = r.entry
        print(f"  [合わない] {entry['ident']} {entry['owner']}  {entry['message']}")
        print(f"             {entry['file']}: {r.detail}")
    unproved = [r for r in results if r.ok and r.entry.get("status") != "proved"]
    print(
        f"  検証条件: {len(results)} 件"
        f"（一致 {len(results) - len(bad)} / 食い違い {len(bad)}）"
    )
    if unproved:
        # 証明できなかった問いも書き出してある。反例が出たものは「反例がある」
        # ことを、決めきれなかったものは問いそのものを残すためである。
        print(
            f"  うち、書き出したときに証明できていなかったもの: {len(unproved)} 件"
            "（反例が出たもの、決めきれなかったもの）"
        )
    if bad:
        print("  → 書き出した証明と、いま解き直した答えが食い違っている")
        return 1
    if not current:
        print(
            "  → 証明はすべて解き直せたが、ソースが変わっている。"
            "いまのコードの証明としては使えない"
        )
        return 1
    print("  → 書き出した証明をすべて解き直せた")
    # 解き直しが示すのはここまでである。問いがソースから正しく導かれたことは
    # 示さない。見出しを残したまま式だけを自明に unsat なものへ差し替え、目録の
    # ハッシュも揃えれば、ここは通る。読んだ人が「偽造されていない証明」と
    # 受け取らないように、毎回書く。
    print(
        "     （示したのは、入っている問いを解き直すと同じ答えになることまで。"
        "問いがソースから正しく導かれたことは、検証器を走らせ直さないと分からない）"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="proof_cpp",
        description="ClangIR と LLVM IR の間で C++ 関数を検証する",
    )
    parser.add_argument(
        "source", type=Path, nargs="?", help="検証する C++ ソース"
    )
    parser.add_argument(
        "-s",
        "--spec",
        type=Path,
        action="append",
        default=None,
        help="仕様ファイル (.proof)。呼び出し先の契約が別のファイルにあるときは"
        "何枚でも並べられる",
    )
    parser.add_argument("--std", default="c++17", help="言語バージョン (既定: c++17)")
    parser.add_argument(
        "--clang",
        default=DEFAULT_CLANG,
        help="ClangIR を有効にしてビルドした clang++（既定: 環境変数 PROOF_CPP_CLANG、または clang++）",
    )
    parser.add_argument("--unroll", type=int, default=8, help="ループ展開の既定回数")
    parser.add_argument(
        "--alias-limit",
        type=int,
        default=DEFAULT_ALIAS_LIMIT,
        help="同じ型を指すポインタ引数を、何個まで別名の組み合わせとして調べるか",
    )
    parser.add_argument("--timeout", type=int, default=10000, help="1件あたりの解答制限 (ms)")
    parser.add_argument("--only", action="append", default=None, help="この関数だけ検証する")
    parser.add_argument("--show-cir", action="store_true", help="生成した ClangIR を表示する")
    parser.add_argument("--env", action="store_true", help="前提とする環境・言語仕様を表示する")
    parser.add_argument(
        "--all", dest="check_all", action="store_true",
        help="契約が無い関数も未定義動作の検査だけ行う",
    )
    parser.add_argument(
        "--check-nan", dest="check_nan", action="store_true",
        help="浮動小数点の結果が NaN や無限大にならないことも確かめる",
    )
    parser.add_argument(
        "--instantiate",
        action="append",
        default=None,
        metavar="NAME",
        help="このテンプレートを実体化してから検証する（例: --instantiate 'Ring<int, 4>'）。"
        "ソースに明示的実体化を書き足さずに、使われていない実体を検証できる",
    )
    parser.add_argument(
        "--emit-proof",
        type=Path,
        default=None,
        metavar="DIR",
        help="証明の成果物を書き出す。検証条件ごとの SMT-LIB2 と、それを束ねる"
        "manifest.json を置く。`--recheck` で別の処理系にかけ直せる",
    )
    parser.add_argument(
        "--recheck",
        type=Path,
        default=None,
        metavar="DIR",
        help="`--emit-proof` で書き出した証明を読み直し、ソルバへかけ直して終わる"
        "（記号実行も ClangIR も通さない）",
    )
    parser.add_argument(
        "--emit-llvm",
        type=Path,
        default=None,
        metavar="PATH",
        help="検証がすべて通ったときだけ、同じ経路で LLVM IR を書き出す",
    )
    parser.add_argument(
        "-X",
        dest="extra",
        action="append",
        default=None,
        help="clang へ渡す追加引数。1つずつ `=` で繋いで書く (例: -X=-Iinclude)",
    )
    parser.add_argument(
        "--compile-db",
        type=Path,
        default=None,
        help="compile_commands.json（かそれを置くディレクトリ）から、"
        "この翻訳単位のインクルードパス・マクロ定義・言語の版を拾う",
    )
    parser.add_argument(
        "--json",
        dest="json_out",
        type=Path,
        default=None,
        help="機械で読める結果を JSON で書き出す（CI から読むため）",
    )
    parser.add_argument(
        "--fail-on",
        choices=("any", "unknown", "refuted"),
        default="any",
        help="どこまでを失敗とするか。any: 反例・不明・未検証、"
        "unknown: 反例と不明、refuted: 反例だけ（既定: any）",
    )
    parser.add_argument(
        "--ignore-kind",
        action="append",
        default=None,
        metavar="KIND",
        help="この種別の検証条件を立てない（例: --ignore-kind signed-overflow）。"
        "既存のコードに当てはじめるときに使う",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="既知の未証明を書いたファイル。そこに挙がっているものは失敗に数えない",
    )
    parser.add_argument(
        "--write-baseline",
        type=Path,
        default=None,
        help="いまの未証明を基準線のファイルへ書き出す",
    )
    parser.add_argument(
        "--list-kinds",
        action="store_true",
        help="検証条件の種別を並べて終わる（--ignore-kind に渡す名前）",
    )
    parser.add_argument(
        "--list-axioms",
        action="store_true",
        help="検証の出発点（言語仕様・標準ライブラリ・ターゲット環境について"
        "前提として置いていること）を並べて終わる",
    )
    parser.add_argument(
        "--strict-spec",
        action="store_true",
        help="`-s` で渡した仕様ファイルの関数が、この翻訳単位に見つからないときも失敗にする",
    )
    args = parser.parse_args(argv)

    if args.list_kinds:
        print("検証条件の種別（--ignore-kind に渡せる名前）:")
        for kind, label in sorted(KIND_LABEL.items()):
            print(f"  {kind:24} {label}")
        return 0

    if args.list_axioms:
        # 検証の出発点。証明するものではなく、規格に書いてあることとして置く。
        # ソースを渡さずに呼べるようにしてあるので、ターゲットは既定のまま
        # 並べる。実際の検証では CIR のモジュール属性から読む。
        env = Environment(target=TargetInfo(), language=LanguageModel(std=args.std))
        print("検証の出発点（証明の対象ではなく前提）:")
        print()
        for line in axioms_mod.describe(env):
            print(line)
        return 0

    if args.recheck is not None:
        return run_recheck(args.recheck, args.timeout)

    if args.source is None:
        parser.error("検証する C++ ソースを渡すこと")

    extra_args: list[Path] | list[str] = list(args.extra or [])
    std = args.std
    if args.compile_db is not None:
        picked = compile_db_args(args.compile_db, args.source)
        for word in picked:
            if word.startswith("-std=") and "--std" not in (argv or sys.argv[1:]):
                std = word[len("-std=") :]
            else:
                extra_args.append(word)

    spec_path: list[Path] = list(args.spec or [])
    if not spec_path:
        # `.proof` を既定とし、Rattle の証明支援系にならった `.antt` も探す。
        for suffix in (".proof", ".antt"):
            candidate = args.source.with_suffix(suffix)
            if candidate.exists():
                spec_path = [candidate]
                break

    # 検査を緩める旗。種別を外す `--ignore-kind`、既知として見逃す
    # `--baseline`、何を失敗と数えるかを緩める `--fail-on` の 3 つが、
    # 同じ効き方をする。書き出すものすべてに、緩めた内容を残す。
    relaxed = _relaxed_note(
        frozenset(args.ignore_kind or []), args.baseline, args.fail_on
    )

    certificate = None
    if args.emit_proof is not None:
        certificate = cert_mod.Certificate(
            args.emit_proof, source=args.source, specs=spec_path
        )
        certificate.relaxed = relaxed

    # 契約の誤りは、検証の途中で分かることもある（述語の本体に数を書いた場合
    # など、解く直前まで真偽値でないと分からない）。traceback を見せずに、
    # 仕様ファイルの誤りとして報告する。
    try:
        status = verify_file(
            args.source,
            spec_path,
            std=std,
            clang=args.clang,
            unroll=args.unroll,
            alias_limit=args.alias_limit,
            timeout_ms=args.timeout,
            only=args.only,
            show_cir=args.show_cir,
            show_env=args.env,
            check_all=args.check_all,
            check_nan=args.check_nan,
            extra_args=extra_args or None,
            strict_spec=args.strict_spec,
            spec_is_default=not args.spec,
            ignore_kinds=frozenset(
            kind for entry in (args.ignore_kind or []) for kind in entry.split(",")
            ),
            baseline=args.baseline,
            write_baseline=args.write_baseline,
            fail_on=args.fail_on,
            json_out=args.json_out,
            certificate=certificate,
            instantiate=args.instantiate,
        )
    except spec_mod.SpecError as exc:
        paths = spec_path if isinstance(spec_path, list) else [spec_path]
        where = "、".join(str(x) for x in paths if x) or str(args.source)
        print(f"仕様ファイル {where} の誤り: {exc}", file=sys.stderr)
        return 2

    manifest_sha = ""
    if certificate is not None:
        path = certificate.write_manifest()
        manifest_sha = cert_mod.sha256_file(path)
        counts = certificate.manifest()["counts"]
        print(
            f"証明の成果物を書き出した: {path}"
            f"（検証条件 {counts['total']} 件、うち証明 {counts['proved']} 件）"
        )
        print(f"  読み直すには: proof_cpp --recheck {certificate.directory}")

    if args.emit_llvm is not None:
        # 緩めたまま書き出すなら、そう言う。緩めた分は確かめていないので、
        # 「検証を通った」とだけ言うと、読む人が確かめた範囲を見誤る。
        passed = "検証を通った" if not relaxed else (
            "緩めた分（" + "、".join(relaxed) + "）を除いて検証を通った"
        )
        if status == 0:
            emit_llvm_ir(args.source, std, args.clang, args.emit_llvm, extra_args or None)
            if certificate is None and relaxed:
                # 成果物を書き出さないときでも、緩めた分は IR に残す。残さないと、
                # 緩めて通した IR と、検査を全部通した IR が見分けられない。
                # 4 つの出口（画面・IR の印・成果物・JSON）のうち、ここだけが
                # 黙っていた。
                text = args.emit_llvm.read_text(encoding="utf-8")
                args.emit_llvm.write_text(
                    cert_mod.annotate_llvm_ir(text, {}, "", relaxed),
                    encoding="utf-8",
                )
            if certificate is not None:
                # 検証を通った関数に、LLVM IR のメタデータとして印を付ける。
                # 後段の道具から「どの関数が検証済みか」を読めるようにする。
                text = args.emit_llvm.read_text(encoding="utf-8")
                args.emit_llvm.write_text(
                    cert_mod.annotate_llvm_ir(
                        text, certificate.verified, manifest_sha, relaxed
                    ),
                    encoding="utf-8",
                )
                print(
                    f"{passed}ので LLVM IR を書き出した（検証済みの印つき、"
                    f"{len(certificate.verified)} 関数）: {args.emit_llvm}"
                )
            else:
                print(f"{passed}ので LLVM IR を書き出した: {args.emit_llvm}")
        else:
            print("検証を通らなかったので LLVM IR は書き出さない", file=sys.stderr)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
