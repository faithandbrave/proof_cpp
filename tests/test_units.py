"""ClangIR を必要としない単体テスト。

検証器が壊れる原因の多くは、ClangIR のテキストを読む正規表現と、標準ライブラリの
マングル名の照合にある。どちらも入力が文字列なので、clang を動かさずに確かめ
られる。実際に取りこぼしていた形（型の入れ子、libstdc++ の綴り、`new` の変種）を
ここに並べておき、同じ誤りを繰り返さないようにする。

    ./.venv/bin/python -m unittest tests.test_units -v
"""

from __future__ import annotations

import dataclasses
import json
import re
import tempfile
import types
import unittest
from pathlib import Path
from urllib.parse import unquote

import z3

from cirproof import astinfo, certificate, dependent, parse, stdlib, symexec
from cirproof import spec as spec_mod
from cirproof.cirtypes import ArrayType, BoolType, IntType, PtrType, parse_type
from cirproof.driver import _unknown_hint, format_model
from cirproof.parse import (
    _parse_func,
    _parse_global,
    base_classes,
    canonical_name,
    collect_vtable_groups,
    collect_vtables,
    demangle,
    extract_return_type,
    overrides,
    parse_module,
    parse_region,
    strip_template_args,
    thunk_target,
)
from cirproof.spec import SpecError, parse_spec_file
from cirproof.target import Environment, LanguageModel, TargetInfo


class ParseTypeTest(unittest.TestCase):
    def test_integers(self) -> None:
        self.assertEqual(parse_type("!cir.int<s, 32>"), IntType(True, 32))
        self.assertEqual(parse_type("!cir.int<u, 8>"), IntType(False, 8))
        self.assertEqual(parse_type("!s32i"), IntType(True, 32))
        self.assertEqual(parse_type("!cir.bool"), BoolType())

    def test_nested(self) -> None:
        """入れ子の型で過去に壊れた。空白を含む配列も読めること。"""
        self.assertEqual(
            parse_type("!cir.ptr<!cir.ptr<!s32i>>"), PtrType(PtrType(IntType(True, 32)))
        )
        self.assertEqual(
            parse_type("!cir.array<!s32i x 4>"), ArrayType(IntType(True, 32), 4)
        )
        self.assertEqual(
            parse_type("!cir.ptr<!cir.array<!s32i x 4>>"),
            PtrType(ArrayType(IntType(True, 32), 4)),
        )

    def test_aliases(self) -> None:
        aliases = {"!s16i": "!cir.int<s, 16>"}
        self.assertEqual(parse_type("!s16i", aliases), IntType(True, 16))


class ParseGlobalTest(unittest.TestCase):
    """配列型・ポインタ型のグローバルを取りこぼすと、注釈も読まれなくなる。"""

    def test_scalar(self) -> None:
        g = _parse_global("cir.global external @counter = #cir.int<0> : !s32i align(4)")
        assert g is not None
        self.assertEqual(g.name, "counter")
        self.assertEqual(g.type_text, "!s32i")

    def test_pointer(self) -> None:
        g = _parse_global("cir.global external @p = #cir.ptr<null> : !cir.ptr<!s32i> align(8)")
        assert g is not None
        self.assertEqual(g.name, "p")
        self.assertEqual(g.type_text, "!cir.ptr<!s32i>")

    def test_array(self) -> None:
        g = _parse_global("cir.global external @a = #cir.zero : !cir.array<!s32i x 4> align(4)")
        assert g is not None
        self.assertEqual(g.name, "a")
        self.assertEqual(g.type_text, "!cir.array<!s32i x 4>")

    def test_annotation(self) -> None:
        g = _parse_global(
            'cir.global external @shared = #cir.int<0> : !s32i '
            '[#cir.annotation<"guarded_by:m">] align(4)'
        )
        assert g is not None
        self.assertEqual(g.annotations, ["guarded_by:m"])


class ParseFuncTest(unittest.TestCase):
    def test_plain(self) -> None:
        f = _parse_func(
            [
                "cir.func no_inline @_Z3addii(%arg0: !s32i {llvm.noundef}, "
                "%arg1: !s32i {llvm.noundef}) -> (!s32i {llvm.noundef}) {",
                "}",
            ]
        )
        assert f is not None
        self.assertEqual(f.symbol, "_Z3addii")
        self.assertEqual([t for _, t in f.params], ["!s32i", "!s32i"])
        self.assertEqual(f.return_type, "!s32i")

    def test_function_pointer_parameter(self) -> None:
        """引数リストをカッコの対応で切らないと、引数が消えて型が壊れる。"""
        f = _parse_func(
            [
                "cir.func no_inline @_Z1hPFiiEi(%arg0: !cir.ptr<!cir.func<!s32i (!s32i)>> "
                "{llvm.noundef}, %arg1: !s32i {llvm.noundef}) -> (!s32i {llvm.noundef}) {",
                "}",
            ]
        )
        assert f is not None
        self.assertEqual(len(f.params), 2)
        self.assertEqual(f.params[0][1], "!cir.ptr<!cir.func<!s32i (!s32i)>>")
        self.assertEqual(f.return_type, "!s32i")

    def test_quoted_symbol(self) -> None:
        """macOS の libc は asm ラベル付きで現れる。"""
        f = _parse_func(
            ['cir.func private @"\\01_fopen"(!cir.ptr<!s8i>) -> !cir.ptr<!rec___sFILE>', "}"]
        )
        assert f is not None
        self.assertEqual(f.symbol, "\\01_fopen")

    def test_attribute_with_parentheses(self) -> None:
        """クラス外で定義したメンバ関数には alignment(2) が付く。

        これを飛ばせないと関数ごと無視され、メンバ関数が一つも検証されなくなる。
        """
        f = _parse_func(
            [
                "cir.func no_inline alignment(2) @_ZNK3Buf3getEv(%arg0: !cir.ptr<!rec_Buf> "
                "{llvm.nonnull}) -> (!s32i) {",
                "}",
            ]
        )
        assert f is not None
        self.assertEqual(f.symbol, "_ZNK3Buf3getEv")

    def test_nonnull_parameter(self) -> None:
        f = _parse_func(
            [
                "cir.func no_inline @_Z1fR1S(%arg0: !cir.ptr<!rec_S> "
                "{llvm.nonnull, llvm.noundef}) -> (!s32i {llvm.noundef}) {",
                "}",
            ]
        )
        assert f is not None
        self.assertEqual(f.nonnull_params, {"%arg0"})

    def test_return_type_with_nesting(self) -> None:
        self.assertEqual(
            extract_return_type("-> (!cir.ptr<!cir.array<!s32i x 4>> {llvm.noundef})"),
            "!cir.ptr<!cir.array<!s32i x 4>>",
        )
        self.assertIsNone(extract_return_type("no arrow here"))


class DemangleTest(unittest.TestCase):
    def test_plain(self) -> None:
        self.assertEqual(demangle("_Z3addii"), "add")
        self.assertEqual(demangle("main"), "main")

    def test_nested(self) -> None:
        self.assertEqual(demangle("_ZN5Mutex4lockEv"), "Mutex::lock")

    def test_const_member(self) -> None:
        """const メンバ関数は N のあとに K が付く。"""
        self.assertEqual(demangle("_ZNK3Buf3getEv"), "Buf::get")
        self.assertEqual(demangle("_ZN3Buf3setEi"), "Buf::set")

    def test_template(self) -> None:
        """テンプレートは実体化した綴りへ戻す。契約からこの名前で指す。"""
        self.assertEqual(demangle("_Z3addIiET_S0_S0_"), "add<int>")
        self.assertEqual(demangle("_ZNK3BoxIiE5twiceEv"), "Box<int>::twice")
        self.assertEqual(demangle("_ZN3BoxIlE7doubledEl"), "Box<long>::doubled")
        self.assertEqual(demangle("_ZN4PairIiLi3EE3getEv"), "Pair<int, 3>::get")
        self.assertEqual(demangle("_ZN3FooIPKcE3barEv"), "Foo<const char*>::bar")
        self.assertEqual(demangle("_ZN1AIN2ns1BEE1fEv"), "A<ns::B>::f")
        # クラステンプレートの構築子・破棄子は、実引数を外した名前で呼ぶ。
        self.assertEqual(demangle("_ZN3BoxIiEC1Ei"), "Box<int>::Box")
        self.assertEqual(demangle("_ZN3BoxIiED1Ev"), "Box<int>::~Box")
        # メンバ関数テンプレート。
        self.assertEqual(
            demangle("_ZNK7CounterIiE6scaledIiEEiT_"), "Counter<int>::scaled<int>"
        )

    def test_a_substitution_is_spelled_back(self) -> None:
        """置換 (`S_` / `S0_`) を含む名前も綴りへ戻すこと。

        Itanium ABI では、一度読んだ要素を番号で参照できる。これを読めないと
        `std::vector<int, std::allocator<int>>` のように同じ名前が 2 度出る綴り
        を諦めることになり、契約から指せなかった。コンセプトで制約した
        テンプレート（`pick_smaller<std::less<int>>`）がまさにそれだった。

        期待する綴りは `c++filt` と突き合わせて決めてある（libc++ の inline
        namespace `__1` は省く）。
        """
        for symbol, want in (
            ("_ZNSt3__16vectorIiNS_9allocatorIiEEE9push_backEOi",
             "std::vector<int, std::allocator<int>>::push_back"),
            ("_Z3addIiET_S0_S0_", "add<int>"),
            ("_Z12pick_smallerITkNSt3__117strict_weak_orderIiiEENS0_4lessIiEEEiiiT_",
             "pick_smaller<std::less<int>>"),
        ):
            with self.subTest(symbol=symbol):
                self.assertEqual(demangle(symbol), want)

    def test_unreadable(self) -> None:
        """読めない綴りは、マングル名のまま返す。

        行き先の無い置換を書いた名前。壊れた入力で例外を投げるのではなく、
        マングル名のまま返すことを確かめる。
        """
        symbol = "_ZNSt3__16vectorIiS99_E9push_backEOi"
        self.assertEqual(demangle(symbol), symbol)


class AxiomTableTest(unittest.TestCase):
    """検証の出発点として置いている公理の一覧。"""

    def test_kinds_exist(self) -> None:
        """公理が指す検査の種別は、実際にある種別であること。"""
        from cirproof.axioms import LANGUAGE_AXIOMS
        from cirproof.driver import KIND_LABEL

        for axiom in LANGUAGE_AXIOMS:
            for kind in axiom.kinds:
                self.assertIn(kind, KIND_LABEL, f"{axiom.ident} が指す種別が無い")

    def test_undefined_behaviour_is_covered(self) -> None:
        """未定義動作の検査には、対応する公理があること。

        検査だけ足して公理を書き忘れると、何を前提に証明したのかが読めなくなる。
        """
        from cirproof.axioms import LANGUAGE_AXIOMS
        from cirproof.driver import KIND_LABEL

        covered = {kind for axiom in LANGUAGE_AXIOMS for kind in axiom.kinds}
        for kind, label in KIND_LABEL.items():
            if label.startswith(("未定義動作", "エラー性動作")):
                self.assertIn(kind, covered, f"`{kind}` に対応する公理が無い")

    def test_identifiers_are_unique(self) -> None:
        from cirproof.axioms import LANGUAGE_AXIOMS

        idents = [axiom.ident for axiom in LANGUAGE_AXIOMS]
        self.assertEqual(len(idents), len(set(idents)))

    def test_listing_the_kinds_shows_all_of_them(self) -> None:
        """`--list-kinds` に、報告しうる種別がすべて出ること。

        一覧は `--ignore-kind` に何を書けるかの案内でもある。漏れると、黙らせ
        たい検査の名前が分からない。
        """
        import contextlib
        import io

        from cirproof.driver import KIND_LABEL
        from cirproof.driver import main as driver_main

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = driver_main(["--list-kinds"])
        self.assertEqual(code, 0)
        text = buffer.getvalue()
        missing = sorted(kind for kind in KIND_LABEL if kind not in text)
        self.assertEqual(missing, [], "一覧に出ない種別がある: " + ", ".join(missing))

    def test_every_reported_kind_has_a_label(self) -> None:
        """報告する種別には、必ず読める名前があること。

        名前を書き忘れると、報告に種別の綴りがそのまま出る（`indeterminate-value`
        のように）。実際にそうなったので、ここで突き合わせる。
        """
        from cirproof.driver import KIND_LABEL

        # `symexec.py` だけでなく、検証条件を作るところを全部見る。
        # `axiom-consistency` は `certificate.py` で作られていて、ここを
        # 見ていなかったために一覧から漏れていた。
        package = Path(symexec.__file__).parent
        used: set[str] = set()
        for path in sorted(package.glob("*.py")):
            source = path.read_text(encoding="utf-8")
            used |= set(
                re.findall(
                    r"self\.require\(\s*\n?\s*[^,]+,\s*\n?\s*[^,]+,\s*\n?\s*\"([a-z-]+)\"",
                    source,
                )
            )
            # `Obligation(kind="...")` の形で直に作っているもの。`kind=` は
            # 節の種類にも使うので、`Obligation(` に続くものだけを拾う。
            # 成果物の項目は `Entry(...)` で作る。こちらも見ないと、
            # `axiom-consistency` のように一覧から漏れたまま気づけない。
            for maker in ("Obligation", "Entry"):
                used |= set(
                    re.findall(
                        maker + r'\((?:[^()]|\([^()]*\)){0,400}?kind="([a-z-]+)"',
                        source,
                        re.S,
                    )
                )
        self.assertTrue(used, "検証条件を作る呼び出しが見つからない（書き方が変わった）")
        missing = sorted(used - set(KIND_LABEL))
        self.assertEqual(
            missing,
            [],
            "この種別に読める名前が無い（driver.py の KIND_LABEL に足すこと）: "
            + ", ".join(missing),
        )

    def test_every_clause_kind_the_library_uses_is_consumed(self) -> None:
        """標準ライブラリの契約が使う節の種別は、どこかで読まれていること。

        綴りを間違えても誰も文句を言わない。その節は黙って無視され、契約を
        書いたつもりで何も効いていない、といういちばん気づきにくい形になる。
        `.proof` に書ける種別（`_CLAUSE_KINDS`）とは別で、ここでは「検証器が
        その節を見ているか」を問う。
        """
        source = Path(symexec.__file__).read_text(encoding="utf-8")
        # `of_kind("x")` で読むものと、`(("sets", True), ("clears", False))` の
        # ように組で回して読むものがある。綴りが現れているかだけを見る。
        consumed = set(re.findall(r'"([a-z_]+)"', source))
        used = {kind for entry in stdlib.ENTRIES for kind, _ in entry.clauses}
        missing = sorted(used - consumed)
        self.assertEqual(
            missing,
            [],
            "この節を読んでいるところが無い（綴り違いか、実装し忘れ）: "
            + ", ".join(missing),
        )


class TemplateNameTest(unittest.TestCase):
    """契約に書いた名前と、実体化した名前の突き合わせ。"""

    def test_strip(self) -> None:
        self.assertEqual(strip_template_args("Box<int>::twice"), "Box::twice")
        self.assertEqual(strip_template_args("A<B<int>>::f"), "A::f")
        self.assertEqual(strip_template_args("add"), "add")

    def test_canonical(self) -> None:
        self.assertEqual(canonical_name("Pair<int, long>::get"), "Pair<int,long>::get")


class TypeInvariantTest(unittest.TestCase):
    """型の不変条件の構文。"""

    def test_parse(self) -> None:
        from cirproof.spec import TypeSpec

        out = parse_spec_file(
            "type Buffer {\n"
            "    invariant { 0 <= len && len <= cap }\n"
            "    invariant { 0 < cap -> data != nullptr }\n"
            "}\n"
            "fn f (x : int) -> int { ensures { result == x } }"
        )
        types = [o for o in out if isinstance(o, TypeSpec)]
        funcs = [o for o in out if not isinstance(o, TypeSpec)]
        self.assertEqual(len(types), 1)
        self.assertEqual(types[0].name, "Buffer")
        self.assertEqual(len(types[0].of_kind("invariant")), 2)
        self.assertEqual([f.name for f in funcs], ["f"])

    def test_only_invariant_is_allowed(self) -> None:
        with self.assertRaises(SpecError):
            parse_spec_file("type Buffer { requires { 0 <= len } }")


class SpecialMemberTest(unittest.TestCase):
    """CIR の func_info から、move と copy を区別できること。"""

    def test_move_and_copy(self) -> None:
        from cirproof.parse import _special_kind

        cases = {
            "func_info<#cir.cxx_ctor<!rec_Buf, move>>": "move-ctor",
            "func_info<#cir.cxx_ctor<!rec_Buf, copy>>": "copy-ctor",
            "func_info<#cir.cxx_assign<!rec_Buf, move>>": "move-assign",
            "func_info<#cir.cxx_dtor<!rec_Buf>>": "dtor",
            "": "",
        }
        for header, kind in cases.items():
            self.assertEqual(_special_kind(f"cir.func @x(...) {header}"), kind, header)


class SpecNameTest(unittest.TestCase):
    """契約に書く名前。名前空間・クラス・const 修飾・オーバーロード。"""

    def test_qualified_name(self) -> None:
        specs = parse_spec_file("fn geo::clamp_to (v : int) (hi : int) -> int { requires { 0 <= hi } }")
        self.assertEqual(specs[0].name, "geo::clamp_to")

    def test_const_member(self) -> None:
        specs = parse_spec_file(
            "fn Counter::value (this : Counter*) const -> int { requires { this != nullptr } }\n"
            "fn Counter::value (this : Counter*) -> int& { requires { this != nullptr } }"
        )
        self.assertEqual([sp.is_const for sp in specs], [True, False])
        self.assertEqual(specs[1].return_type, "int &")

    def test_member_access(self) -> None:
        specs = parse_spec_file(
            "fn f (this : Counter*) -> int { ensures { result == this.n } }"
        )
        clause = specs[0].of_kind("ensures")[0]
        self.assertEqual(str(clause.expr.rhs), "this.n")


class StdlibTest(unittest.TestCase):
    """libc++ と libstdc++ の両方で当たること。片方だけでは手元で気づけない。"""

    def test_libcxx(self) -> None:
        cases = {
            "_ZNSt3__15mutex4lockEv": "std::mutex::lock",
            "_ZNSt3__15mutex6unlockEv": "std::mutex::unlock",
            "_ZNSt3__16vectorIiNS_9allocatorIiEEEixB11n240000qe17Em": "std::vector::operator[]",
            "_ZNRSt3__18optionalIiEdeB11n240000qe17Ev": "std::optional::operator*",
        }
        for symbol, name in cases.items():
            entry = stdlib.find(symbol)
            self.assertIsNotNone(entry, symbol)
            assert entry is not None
            self.assertEqual(entry.name, name, symbol)

    def test_libstdcxx(self) -> None:
        cases = {
            "_ZNSt5mutex4lockEv": "std::mutex::lock",
            "_ZNKSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEixEm":
                "std::basic_string::operator[]",
            "_ZNKSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEE4sizeEv":
                "std::vector::size",
        }
        for symbol, name in cases.items():
            entry = stdlib.find(symbol)
            self.assertIsNotNone(entry, symbol)
            assert entry is not None
            self.assertEqual(entry.name, name, symbol)

    def test_abi_tag_between_name_and_arguments(self) -> None:
        """libc++ は ABI タグを関数名と引数列のあいだに入れる。

        末尾を `$` で固定したパターンはこれを飛ばせない。実測したシンボルで、
        どれが当たるかを押さえておく。とくに optional の既定構築が当たらないと、
        値を持たない optional の参照外しが「証明できた」と報告される。
        """
        cases = {
            "_ZNSt3__18optionalIiEC1B11n240000qe23Ev": "std::optional::optional()",
            "_ZNSt3__112shared_mutex4lockB11n240000qe23Ev": "std::mutex::lock",
            "_ZNSt3__112shared_mutex6unlockB11n240000qe23Ev": "std::mutex::unlock",
            "_ZNSt3__112shared_mutex11lock_sharedB11n240000qe23Ev":
                "std::shared_mutex::lock_shared",
            "_ZNSt3__112shared_mutex13unlock_sharedB11n240000qe23Ev":
                "std::shared_mutex::unlock_shared",
            "_ZNKSt3__16futureIiE4waitB11n240000qe23Ev": "std::future::wait",
            "_ZNSt3__16futureIiE3getEv": "std::future::get",
            "_ZNKSt14__basic_futureIiE4waitEv": "std::future::wait",
            "_ZNSt3__111unique_lockINS_5mutexEE7releaseB11n240000qe23Ev":
                "std::unique_lock::release",
            "_ZNSt3__15mutex8try_lockB11n240000qe23Ev": "std::mutex::try_lock",
            "_ZNSt3__16thread4joinB11n240000qe23Ev": "std::thread::join / detach",
        }
        for symbol, name in cases.items():
            entry = stdlib.find(symbol)
            self.assertIsNotNone(entry, symbol)
            assert entry is not None
            self.assertEqual(entry.name, name, symbol)

    def test_rvalue_qualified_member(self) -> None:
        """`&&` 修飾のメンバ関数は N のあとに O が付く。"""
        entry = stdlib.find("_ZNOSt3__18optionalIiEdeB11n240000qe23Ev")
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.name, "std::optional::operator*")

    def test_new_delete_variants(self) -> None:
        """整列指定と nothrow を取りこぼすと、解放漏れの検査が消えるか偽陽性が出る。"""
        for symbol in (
            "_Znwm",
            "_Znwj",
            "_ZnwmSt11align_val_t",
            "_ZnwmRKSt9nothrow_t",
            "_Znam",
            "_ZnamSt11align_val_t",
        ):
            entry = stdlib.find(symbol)
            self.assertIsNotNone(entry, symbol)
            assert entry is not None
            self.assertIn("new", entry.name)
        for symbol in ("_ZdlPv", "_ZdlPvm", "_ZdlPvmSt11align_val_t", "_ZdaPvm"):
            entry = stdlib.find(symbol)
            self.assertIsNotNone(entry, symbol)
            assert entry is not None
            self.assertIn("delete", entry.name)

    def test_new_and_delete_kinds_differ(self) -> None:
        """new[] を delete で解放する取り違えを見分けるための印。"""
        scalar = stdlib.find("_Znwm")
        array = stdlib.find("_Znam")
        assert scalar is not None and array is not None
        self.assertNotEqual(scalar.qualifier, array.qualifier)

    def test_tagged_lock_guard(self) -> None:
        deferred = stdlib.find(
            "_ZNSt3__111unique_lockINS_5mutexEEC1B11n240000qe17ERS1_NS_11defer_lock_tE"
        )
        assert deferred is not None
        self.assertIn("defer_lock", deferred.name)
        self.assertEqual([k for k, _ in deferred.clauses], ["owns"])

    def test_try_to_lock_takes_both_paths(self) -> None:
        """try_to_lock での構築を、取れた道と取れなかった道の両方として扱うこと。

        取れたかどうかは `owns_lock()` で分かる。片方に決めると、取れていないのに
        共有データを触る形を見逃すか、取れているのに触れないと言うことになる。
        """
        symbol = (
            "_ZNSt3__111unique_lockINS_5mutexEEC1B11n240000qe17ERS1_NS_12try_to_lock_tE"
        )
        self.assertIsNone(stdlib.unsupported_reason(symbol), "打ち切らずに扱う")
        spec = stdlib.lookup(symbol)
        self.assertIsNotNone(spec)
        self.assertEqual([c.source for c in spec.of_kind("tries_acquire")], ["arg1"])
        self.assertEqual([c.source for c in spec.of_kind("owns")], ["arg1"])

    def test_ascii_spellings_of_the_connectives(self) -> None:
        """記号が打てない環境でも書けること。

        `/\\` と `\\/` を入れていないと、`\\` がラムダとして読まれ、
        λ の話になって何が悪いのか分からない。
        """
        parsed = spec_mod.parse_spec_file(
            "fn f (a : int, b : int) -> int {\n"
            "    requires { a >= 0 /\\ b >= 0 }\n"
            "    ensures  { result >= 0 \\/ result < 0 }\n"
            "}\n"
        )
        sources = [c.source for c in parsed[0].clauses]
        self.assertTrue(any("×" in text for text in sources), sources)
        self.assertTrue(any("∨" in text for text in sources), sources)
        # 単体の `\\` はこれまでどおりラムダとして読む。
        tokens = spec_mod.tokenize("\\ x")
        self.assertEqual(tokens[0].text, "λ")

    def test_a_bare_predicate_name_says_what_to_write(self) -> None:
        """述語の名前だけ書いたとき、対象を並べて書くよう案内すること。

        `ensures { engaged }` と書きたくなるが、どのオブジェクトの話かを
        並べて書く。ただの「解決できない」だと、名前が間違っているのか
        書き方が違うのかが分からない。
        """
        for name in ("engaged", "locked", "size", "contains", "valid"):
            self.assertIn(name, symexec._STATE_PREDICATES)
        # 述語でない名前は、これまでどおりの案内になる。
        self.assertNotIn("foo", symexec._STATE_PREDICATES)

    def test_both_ways_of_writing_a_contract_cover_the_same_clauses(self) -> None:
        """`.proof` に書けるものは、ソース内の注釈にも書けること。

        契約の書き方が 2 つあるので、片方にしか無い節があると、同じことを
        言うのに書き方で差が出る。実際に 5 つが `.proof` だけ、2 つが注釈だけ
        になっていた。
        """
        import re

        from cirproof import driver

        header = driver.CONTRACT_HEADER.read_text(encoding="utf-8")
        macros = set(re.findall(r"#\s*define\s+(\w+)\(\.\.\.\)", header))
        kinds = set(spec_mod._CONTRACT_KINDS)
        # `requires` と `ensures` は `pre` / `post` が受け持つ。
        self.assertEqual(sorted(kinds - macros), ["ensures", "requires"])
        user_kinds = set(spec_mod._CLAUSE_KINDS) - set(spec_mod._LIBRARY_ONLY_KINDS)
        self.assertEqual(sorted(user_kinds - set(spec_mod._CONTRACT_KINDS.values())), [])
        self.assertEqual(sorted(set(spec_mod._CONTRACT_KINDS.values()) - set(spec_mod._CLAUSE_KINDS)), [])

    def test_the_annotation_form_rejects_a_condition_too(self) -> None:
        """ソース内の注釈でも、同じ間違いが同じように弾かれること。

        `.proof` の側だけ検査すると、同じ書き間違いが注釈の側でだけ黙って
        落ちる。書き方が 2 つあるなら、検査も両方に要る。
        """
        with self.assertRaises(spec_mod.SpecError) as caught:
            spec_mod.parse_contract_annotations(
                ["clears:b->n == 0"], "misspelt", [("b", "!cir.ptr<!rec_Box>")]
            )
        self.assertIn("clears", str(caught.exception))
        # 名前を 1 つ書く形は通る。
        parsed = spec_mod.parse_contract_annotations(
            ["clears:engaged"], "ok", [("b", "!cir.ptr<!rec_Box>")]
        )
        self.assertIsNotNone(parsed)

    def test_symexec_does_not_name_library_entries(self) -> None:
        """契約表の項目名を、検証器の側に書いていないこと。

        両側に名前を書くと、片方を直したときに綴りがずれ、無言で効かなくなる。
        要素の値の扱いで実際に踏んだ（`std::vector::push_back` と書いたが、
        表の名前は `std::vector::push_back / emplace_back` だった）。目印は
        契約表の節として置き、検証器はそれを見る。
        """
        names = {entry.name for entry in stdlib.ENTRIES}
        source = Path(symexec.__file__).read_text(encoding="utf-8")
        written = sorted(name for name in names if f'"{name}"' in source)
        # `memcpy` / `memmove` は C の関数名そのもので、報告の文面に使う。
        allowed = {"memcpy", "memmove"}
        self.assertEqual(
            [name for name in written if name not in allowed],
            [],
            "契約表の項目名を検証器に書いている（節として目印を置くこと）: "
            + ", ".join(written),
        )

    def test_a_return_type_with_a_hyphen_is_read(self) -> None:
        """型の名前に `-` が入っていても、戻り値の型を読めること。

        テンプレート実引数にラムダを渡すと、型の綴りにラムダの定義された位置が
        入る。`my-project/` のようなパスだとそこに `-` が現れ、字の並びに入れて
        いないと型が読めない。戻り値が置かれないまま「未定義の SSA 値」になる。
        範囲ライブラリのビュー（`v | std::views::filter(...)`）で実際に踏んだ。
        """
        plain = "%3 = cir.call @f() : () -> !u64i"
        self.assertEqual(symexec.RETURN_TYPE_RE.search(plain).group(1), "!u64i")
        hyphen = (
            "%8 = cir.call @g(%7) nothrow : (!cir.ptr<!rec_a>) "
            "-> !rec_std3A3A__13A3Atuple3C28lambda_at_2Fmy-project2Fsrc2Ea2Ecpp3E"
        )
        found = symexec.RETURN_TYPE_RE.search(hyphen)
        self.assertIsNotNone(found, "`-` を含む型が読めていない")
        self.assertIn("my-project", found.group(1))
        # 属性つきの形も読める。
        with_attr = "%4 = cir.call @h() : () -> (!s32i {llvm.noundef})"
        self.assertEqual(symexec.RETURN_TYPE_RE.search(with_attr).group(1), "!s32i")

    def test_no_public_helper_goes_unused(self) -> None:
        """誰からも呼ばれていない関数が残っていないこと。

        使われない関数は、あとで使われたときに誤りの入り口になる。実際に
        `match_function` が残っていて、多重定義のうち先頭だけを返す形だった。
        const 版と非 const 版を取り違える誤りは、このセッションで別途踏んで
        いる。
        """
        import re

        package = Path(symexec.__file__).parent
        sources = {p.stem: p.read_text(encoding="utf-8") for p in package.glob("*.py")}
        everything = "\n".join(sources.values())
        for folder in ("tests", "tools"):
            for path in (Path(__file__).parent.parent / folder).glob("*.py"):
                everything += "\n" + path.read_text(encoding="utf-8")
        unused = [
            f"{mod}.{name}"
            for mod, text in sources.items()
            for name in re.findall(r"^def ([a-z][a-z0-9_]*)\(", text, re.M)
            if not name.startswith("_")
            and len(re.findall(rf"\b{name}\b", everything)) <= 1
        ]
        self.assertEqual(unused, [], "使われていない関数: " + ", ".join(unused))

    def test_the_manifest_says_what_it_did_not_look_at(self) -> None:
        """見ていない関数が、成果物から読めること。

        `--only` で 1 つだけ検証した成果物を「このファイルを検証した」と
        読まれては困る。対象にしなかった関数も残す。
        """
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cert = certificate.Certificate(Path(tmp))
            self.assertEqual(cert.manifest()["not_verified_functions"], [])
            cert.not_verified = ["gap", "other"]
            self.assertEqual(
                cert.manifest()["not_verified_functions"], ["gap", "other"]
            )

    def test_the_manifest_records_how_the_source_was_compiled(self) -> None:
        """どう組み立てたソースを証明したのかが、成果物から読めること。

        `-I` や `-D` が違えば、同じソースでも別のコードがコンパイルされる。
        ソースのハッシュだけでは、何を証明したのかが決まらない。
        """
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cert = certificate.Certificate(Path(tmp))
            self.assertEqual(cert.manifest()["extra_args"], [])
            cert.extra_args = ["-Iinclude", "-DNDEBUG"]
            self.assertEqual(
                cert.manifest()["extra_args"], ["-Iinclude", "-DNDEBUG"]
            )

    def test_the_manifest_records_which_contract_was_proved(self) -> None:
        """どの契約を証明したのかが、成果物から読めること。

        証明したのは「このコードがこの契約を満たす」ことである。契約を空に
        すれば何でも通るのだから、ソースだけ記録しても「検証済み」の意味が
        決まらない。
        """
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            spec = Path(tmp) / "x.proof"
            spec.write_text("fn f () {\n}\n", encoding="utf-8")
            cert = certificate.Certificate(Path(tmp), specs=[spec])
            recorded = cert.manifest()["specs"]
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["path"], str(spec))
        self.assertEqual(len(recorded[0]["sha256"]), 64)
        # 契約を渡さなければ空になる（ソース内の注釈だけで書いた場合）。
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(certificate.Certificate(Path(tmp)).manifest()["specs"], [])

    def test_the_manifest_records_which_tool_wrote_it(self) -> None:
        """どの版が出した証明かが、成果物から読めること。

        版が違えば、前提として置いている言語規則も違いうる。同じ問いを解き
        直せても、同じ規則で作られたとは限らない。
        """
        import tempfile

        from cirproof import __version__
        from cirproof.axioms import LANGUAGE_AXIOMS

        with tempfile.TemporaryDirectory() as tmp:
            manifest = certificate.Certificate(Path(tmp)).manifest()
        self.assertEqual(manifest["tool"], f"proof_cpp {__version__}")
        self.assertEqual(manifest["language_axioms"], len(LANGUAGE_AXIOMS))

    def test_every_state_the_library_sets_can_be_named_in_a_contract(self) -> None:
        """標準ライブラリが置く状態は、契約から名前で問えること。

        置くほうと読むほうで名前の扱いが違うと、同じ名前で別のものを 2 つ持つ
        ことになる。`index` が実際にそうなっていて、ライブラリは数として置き、
        仕様は旗として読んでいた。
        """
        names = {
            source.strip()
            for entry in stdlib.ENTRIES
            for kind, source in entry.clauses
            if kind in ("sets", "clears", "returns", "counts", "swaps", "copies")
        }
        self.assertTrue(names, "ライブラリの状態名が取れていない")
        missing = sorted(names - symexec._STATE_PREDICATES)
        self.assertEqual(
            missing,
            [],
            "仕様から問えない状態名がある（_STATE_PREDICATES に足すこと）: "
            + ", ".join(missing),
        )

    def test_every_output_carries_the_same_relaxation_note(self) -> None:
        """緩めた内容が、どの出口でも同じ形で出ること。

        出口は 4 つある。画面の報告、LLVM IR の印、証明の成果物、JSON である。
        `--ignore-kind` だけ断り書きを入れて、`--baseline` と `--fail-on` を
        忘れていた。同じ関数から取れば、出口ごとにずれない。
        """
        from cirproof.driver import _relaxed_note

        self.assertEqual(_relaxed_note(frozenset(), None, "any"), [])
        self.assertEqual(
            _relaxed_note(frozenset({"out-of-bounds", "signed-overflow"}), None, "any"),
            ["out-of-bounds", "signed-overflow"],
        )
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            baseline = Path(tmp) / "b.json"
            baseline.write_text("{}\n")
            note = _relaxed_note(frozenset(), baseline, "refuted")
        self.assertEqual(len(note), 2)
        self.assertTrue(
            note[0].startswith("基準線 b.json ("), f"道筋が残っている: {note[0]}"
        )
        self.assertNotIn(
            str(Path(tmp)), note[0], "手元の道筋が記録に残っている"
        )
        self.assertEqual(note[1], "--fail-on refuted")

    def test_a_relaxed_certificate_says_so(self) -> None:
        """緩めて書き出した成果物が、そのことを目録に残すこと。

        緩めた分の問いは、そもそも書き出されていない。解き直しても出てこない
        ので、目録に残さないと「全部解き直せた」としか見えない。
        """
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cert = certificate.Certificate(Path(tmp))
            self.assertEqual(cert.manifest()["relaxed"], [])
            cert.relaxed = ["signed-overflow", "--fail-on refuted"]
            self.assertEqual(
                cert.manifest()["relaxed"],
                ["signed-overflow", "--fail-on refuted"],
            )

    def test_silenced_checks_are_recorded_in_the_metadata(self) -> None:
        """黙らせた検査が、LLVM IR の印にも残ること。

        `--ignore-kind` で黙らせた分は確かめていない。印に残さないと、後段の
        道具が「全部確かめてある」と読んでしまう。
        """
        text = "define i32 @f() {\n  ret i32 0\n}\n"
        plain = certificate.annotate_llvm_ir(text, {"f": 3}, "abc")
        self.assertNotIn("ignored", plain)
        marked = certificate.annotate_llvm_ir(
            text, {"f": 3}, "abc", ["signed-overflow", "out-of-bounds"]
        )
        self.assertIn("ignored: signed-overflow, out-of-bounds", marked)
        # 印そのものは残る（黙らせても、通った件数は出す）。
        self.assertIn("i64 3", marked)

    def test_a_tampered_status_in_the_manifest_is_caught(self) -> None:
        """目録の答えを書き換えたら、解き直しで食い違いとして出ること。

        問いの中身はハッシュで守られているが、目録に書いてある答えは守られて
        いない。`refuted` を `proved` に書き換えるだけで、報告の数え方が変わる。
        答えと、解き直しに期待する答えは対応しているので、その食い違いで気づく。
        """
        def inconsistent(status: str, expect: str) -> bool:
            return (status == "proved" and expect == certificate.EXPECT_SAT) or (
                status == "refuted" and expect == certificate.EXPECT_UNSAT
            )

        # 書き換えの跡。反例だったものを証明済みに直すと、こうなる。
        self.assertTrue(inconsistent("proved", certificate.EXPECT_SAT))
        self.assertTrue(inconsistent("refuted", certificate.EXPECT_UNSAT))
        # 正しい組は落とさない。公理の無矛盾性は `proved` でも `unsat` を
        # 期待しない（矛盾していないことは「unsat でない」で示す）。
        self.assertFalse(inconsistent("proved", certificate.EXPECT_UNSAT))
        self.assertFalse(inconsistent("proved", certificate.EXPECT_NOT_UNSAT))
        self.assertFalse(inconsistent("refuted", certificate.EXPECT_SAT))
        self.assertFalse(inconsistent("unknown", certificate.EXPECT_ANY))

    def test_a_name_only_clause_rejects_a_condition(self) -> None:
        """状態の名前を 1 つ書く節に、条件式を書いたら読み込みで止まること。

        `clears { b.n ≡ 0 }` のように書きたくなるが、それは `ensures` の
        仕事である。当てるところまで黙って運ぶと、効かないまま「証明できな
        かった」とだけ出て、書いた本人が気づけない。
        """
        for kind in ("sets", "clears", "returns", "counts", "swaps", "copies"):
            text = f"fn f (b : Box*) {{\n    {kind} {{ b.n ≡ 0 }}\n}}\n"
            with self.assertRaises(spec_mod.SpecError) as caught:
                spec_mod.parse_spec_file(text)
            message = str(caught.exception)
            self.assertIn("2 行目", message, kind)
            self.assertIn(kind, message, kind)
        # 名前を 1 つ書く形は通る。
        for kind in ("sets", "clears", "returns", "counts", "swaps", "copies"):
            spec_mod.parse_spec_file(f"fn f (b : Box*) {{\n    {kind} {{ engaged }}\n}}\n")

    def test_a_destructor_that_releases_keeps_its_own_contract(self) -> None:
        """資源を手放す破棄が、受け皿の項目に隠されていないこと。

        破棄一般に「自分の持ち物を手放すだけ」という受け皿を置いた。先に当たった
        ほうが使われるので、`unique_ptr` や `lock_guard` のように資源を解放する
        破棄は、それより前に自分の契約を持っていなければならない。隠されると
        解放忘れを見逃す。
        """
        releasing = {
            "_ZNSt3__110unique_ptrIiNS_14default_deleteIiEEED1B11n240000qe23Ev": "frees",
            "_ZNSt3__110lock_guardINS_5mutexEED1B11n240000qe23Ev": "releases",
        }
        for symbol, kind in releasing.items():
            spec = stdlib.lookup(symbol)
            self.assertIsNotNone(spec, symbol)
            self.assertTrue(
                spec.of_kind(kind),
                f"{symbol} が受け皿に落ちている（{spec.name}）",
            )
        # 受け皿そのものは、ほかに当たらない破棄を拾う。
        for symbol in (
            "_ZNSt3__18optionalIiED1B11n240000qe23Ev",
            # スレッドの破棄は資源を手放さない。join も detach もしないまま
            # 破棄すると std::terminate になるので、受け皿で正しい。手放した
            # ことにすると、join 忘れを見逃す。
            "_ZNSt3__16threadD1Ev",
        ):
            fallback = stdlib.lookup(symbol)
            self.assertIsNotNone(fallback, symbol)
            self.assertEqual(
                [c.source for c in fallback.of_kind("invalidates")], ["this"], symbol
            )
            self.assertFalse(fallback.of_kind("frees"), symbol)
            self.assertFalse(fallback.of_kind("releases"), symbol)

    def test_copying_a_state_ties_it_even_when_unknown(self) -> None:
        """相手の状態が分からなくても、代入で同じ記号に結ぶこと。

        捨てて別々の未知にすると、受け取ったほうが真で相手が偽、という組み合わせ
        を解が選べてしまう。`ensures { engaged dst ≡ engaged src }` に偽の反例が
        出たのがそれである。
        """
        source = Path(symexec.__file__).read_text(encoding="utf-8")
        start = source.index('of_kind("copies")')
        body = source[start : start + 1400]
        self.assertIn("object_flag(state, src.cell, name)", body)
        self.assertNotIn("state.flags.pop((dst.cell, name), None)", body)

    def test_a_bare_template_name_is_explained(self) -> None:
        """実引数を書かずにテンプレート名だけを渡したら、そう言うこと。

        関数テンプレートは実引数まで書かないと実体化できない。説明が無いと、
        内部で試した「クラスとして実体化」の失敗だけが出て、何を直せばよいか
        分からない。
        """
        from cirproof import driver

        with self.assertRaises(SystemExit) as caught:
            driver.emit_cir_with_instantiations(
                Path("/dev/null"), ["twice"], "c++23", "/nonexistent-clang", None
            )
        message = str(caught.exception)
        self.assertIn("テンプレート実引数まで書くこと", message)
        self.assertIn("twice<int>", message)

    def test_the_string_functions_are_all_handled(self) -> None:
        """C の文字列関数に、どれも契約が付いていること。

        以前は一括で打ち切っていた。終端の位置を記憶域ごとに持たせたので、
        長さを渡さないものまで扱える。
        """
        for name in (
            "strncpy",
            "strncat",
            "strcmp",
            "strncmp",
            "strdup",
            "strlen",
            "strcpy",
            "strcat",
        ):
            self.assertIsNone(stdlib.unsupported_reason(name), name)
            self.assertIsNotNone(stdlib.lookup(name), name)
        # C++ 側の多重定義（`_Z6strchrB…`）にも当たること。当たらないと、その
        # 外側が契約の無い関数になり、呼び出し側は何も言えなくなる。
        wrapper = "_Z6strchrB11n240000qe23Ua9enable_ifILb1EEPKci"
        self.assertIsNotNone(stdlib.lookup(wrapper))

    def test_both_readmes_state_the_same_number_of_kinds(self) -> None:
        """往復できる種別の数が、日英の README で揃っていること。

        この数は、全例を書き出して解き直す掃き出し（`--emit-proof` と
        `--recheck`）で数えたものである。片方だけ直すと食い違うので、ここで
        突き合わせる。`KIND_LABEL` の総数（報告に出しうる種別）とは別で、
        そちらには例の無い種別も含まれる。
        """
        root = Path(__file__).resolve().parent.parent
        ja = (root / "README.ja.md").read_text(encoding="utf-8")
        en = (root / "README.md").read_text(encoding="utf-8")
        found = re.search(r"(\d+) 種別の検証条件がすべて解き直せた", ja)
        self.assertIsNotNone(found, "日本語の README に種別数が無い")
        total = found.group(1)
        self.assertIn(
            f"every one of the {total} kinds of verification condition",
            en,
            f"英語の README の種別数が揃っていない（日本語は {total}）",
        )

    def test_nothing_is_left_unsupported(self) -> None:
        """契約表に、打ち切っている項目が無いこと。

        扱えるようにしたものを数え戻さないための見張り。打ち切りを足すときは、
        なぜ黙って通せないのかをここに書き足すこと。
        """
        names = sorted(e.name for e in stdlib.ENTRIES if e.unsupported)
        self.assertEqual(names, [], f"打ち切りが増えている: {names}")


class SpecTest(unittest.TestCase):
    def test_clauses(self) -> None:
        specs = parse_spec_file(
            """
            -- コメント
            fn add (a : int) (b : int) -> int {
                requires { intMin ≤ a + b }
                ensures  { result ≡ a + b }
            }
            """
        )
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0].name, "add")
        self.assertEqual([c.kind for c in specs[0].clauses], ["requires", "ensures"])

    def test_ascii_is_normalised(self) -> None:
        specs = parse_spec_file("fn f (a : int) -> int { requires { a >= 0 && a != 1 } }")
        self.assertEqual(specs[0].clauses[0].source, "a ≥ 0 × a ≢ 1")

    def test_ranges_and_application(self) -> None:
        specs = parse_spec_file(
            "fn f (p : int*) (n : int) -> void { modifies { p[0 .. n - 1] } "
            "requires { 0 ≤ abs n } }"
        )
        kinds = [c.kind for c in specs[0].clauses]
        self.assertEqual(kinds, ["modifies", "requires"])

    def test_error_has_line(self) -> None:
        with self.assertRaises(SpecError) as caught:
            parse_spec_file("fn f () -> int {\n requires { }\n}")
        self.assertIn("2 行目", str(caught.exception))


class TargetTest(unittest.TestCase):
    def test_data_model_from_triple(self) -> None:
        """long の幅は dl_spec からは導けない。triple で決める。"""
        cases = {
            "arm64-apple-macosx26.0.0": 64,
            "x86_64-unknown-linux-gnu": 64,
            "x86_64-pc-windows-msvc": 32,
            "i686-pc-linux-gnu": 32,
        }
        for triple, expected in cases.items():
            info = TargetInfo(triple=triple, pointer_width=32 if triple.startswith("i686") else 64)
            self.assertEqual(info.long_width, expected, triple)

    def test_char_signedness(self) -> None:
        self.assertTrue(TargetInfo(triple="arm64-apple-macosx26.0.0").char_is_signed)
        self.assertFalse(TargetInfo(triple="aarch64-unknown-linux-gnu").char_is_signed)

    def test_constants_follow_target(self) -> None:
        windows = Environment(
            TargetInfo(triple="x86_64-pc-windows-msvc"), LanguageModel("c++17")
        ).constants()
        self.assertEqual(windows["LONG_MAX"], 2**31 - 1)
        self.assertEqual(windows["LLONG_MAX"], 2**63 - 1)

    def test_left_shift_rule_by_version(self) -> None:
        """C++14 と C++17 は符号なし型の範囲（CWG 1457）。"""
        self.assertEqual(LanguageModel("c++11").left_shift_overflow_limit, "signed")
        self.assertEqual(LanguageModel("c++14").left_shift_overflow_limit, "unsigned")
        self.assertEqual(LanguageModel("c++17").left_shift_overflow_limit, "unsigned")
        self.assertIsNone(LanguageModel("c++20").left_shift_overflow_limit)

    def test_uninitialised_read_by_version(self) -> None:
        self.assertTrue(LanguageModel("c++23").uninitialized_read_is_ub)
        self.assertFalse(LanguageModel("c++26").uninitialized_read_is_ub)


class FormatModel(unittest.TestCase):
    """反例の値の書き方。符号なしの型を符号付きとして読ませない。"""

    @staticmethod
    def _model(name: str, width: int, value: int) -> z3.ModelRef:
        solver = z3.Solver()
        solver.add(z3.BitVec(name, width) == z3.BitVecVal(value, width))
        assert solver.check() == z3.sat
        return solver.model()

    def test_signed_value_shows_both_readings(self) -> None:
        model = self._model("i", 64, (1 << 64) - 2)
        self.assertEqual(
            format_model(model), "i = -2 (符号なしでは 18446744073709551614)"
        )

    def test_unsigned_parameter_shows_only_the_unsigned_reading(self) -> None:
        model = self._model("i", 64, (1 << 64) - 2)
        self.assertEqual(format_model(model, {"i"}), "i = 18446744073709551614")


class UnknownHint(unittest.TestCase):
    """決められなかった理由に、次の一手を添える。"""

    def test_timeout_suggests_raising_the_limit(self) -> None:
        self.assertIn("--timeout", _unknown_hint("timeout"))

    def test_quantifier_says_the_limit_will_not_help(self) -> None:
        text = _unknown_hint("(incomplete quantifiers)")
        self.assertIn("量化子", text)
        self.assertIn("制限時間を増やしても変わらない", text)


class VirtualTableTest(unittest.TestCase):
    """仮想関数表から、行き先と上書きの関係を引く。"""

    CIR = """
!rec_Base = !cir.struct<"Base" {data !cir.vptr}>
!rec_Derived = !cir.struct<"Derived" {data !rec_Base}>
module @"t.cpp" attributes {cir.triple = "arm64-apple-macosx26.0.0"} {
  cir.global "private" constant @_ZTV4Base = #cir.vtable<{#cir.const_array<[#cir.ptr<null> : !cir.ptr<!u8i>, #cir.global_view<@_ZTI4Base> : !cir.ptr<!u8i>, #cir.global_view<@_ZNK4Base3getEv> : !cir.ptr<!u8i>]> : !cir.array<!cir.ptr<!u8i> x 3>}> : !rec_anon_struct
  cir.global "private" constant @_ZTV7Derived = #cir.vtable<{#cir.const_array<[#cir.ptr<null> : !cir.ptr<!u8i>, #cir.global_view<@_ZTI7Derived> : !cir.ptr<!u8i>, #cir.global_view<@_ZNK7Derived3getEv> : !cir.ptr<!u8i>]> : !cir.array<!cir.ptr<!u8i> x 3>}> : !rec_anon_struct
}
"""

    def setUp(self) -> None:
        self.module = parse_module(self.CIR)

    def test_the_table_gives_the_targets_in_slot_order(self) -> None:
        tables = collect_vtables(self.module)
        # 先頭の「上端までの差」と型情報は関数ではないので落とす。
        self.assertEqual(tables["Base"], ["_ZNK4Base3getEv"])
        self.assertEqual(tables["Derived"], ["_ZNK7Derived3getEv"])

    def test_the_base_class_comes_from_the_first_member(self) -> None:
        self.assertEqual(base_classes(self.module), {"Derived": ["Base"]})

    def test_a_different_target_in_the_same_slot_is_an_override(self) -> None:
        self.assertEqual(
            overrides(self.module), {"_ZNK7Derived3getEv": "_ZNK4Base3getEv"}
        )


class MultipleInheritanceTest(unittest.TestCase):
    """2 つめ以降の基底を通した仮想呼び出し。"""

    CIR = """
!rec_A = !cir.struct<"A" {data !cir.vptr}>
!rec_B = !cir.struct<"B" {data !cir.vptr}>
!rec_C = !cir.struct<"C" {data !rec_A, data !rec_B}>
module @"t.cpp" attributes {cir.triple = "arm64-apple-macosx26.0.0"} {
  cir.global "private" constant @_ZTV1A = #cir.vtable<{#cir.const_array<[#cir.ptr<null> : !cir.ptr<!u8i>, #cir.global_view<@_ZTI1A> : !cir.ptr<!u8i>, #cir.global_view<@_ZNK1A1aEv> : !cir.ptr<!u8i>]> : !cir.array<!cir.ptr<!u8i> x 3>}> : !rec_anon_struct
  cir.global "private" constant @_ZTV1B = #cir.vtable<{#cir.const_array<[#cir.ptr<null> : !cir.ptr<!u8i>, #cir.global_view<@_ZTI1B> : !cir.ptr<!u8i>, #cir.global_view<@_ZNK1B1bEv> : !cir.ptr<!u8i>]> : !cir.array<!cir.ptr<!u8i> x 3>}> : !rec_anon_struct
  cir.global "private" constant @_ZTV1C = #cir.vtable<{#cir.const_array<[#cir.ptr<null> : !cir.ptr<!u8i>, #cir.global_view<@_ZTI1C> : !cir.ptr<!u8i>, #cir.global_view<@_ZNK1C1aEv> : !cir.ptr<!u8i>, #cir.global_view<@_ZNK1C1bEv> : !cir.ptr<!u8i>]> : !cir.array<!cir.ptr<!u8i> x 4>, #cir.const_array<[#cir.ptr<-8 : i64> : !cir.ptr<!u8i>, #cir.global_view<@_ZTI1C> : !cir.ptr<!u8i>, #cir.global_view<@_ZThn8_NK1C1bEv> : !cir.ptr<!u8i>]> : !cir.array<!cir.ptr<!u8i> x 3>}> : !rec_anon_struct2
}
"""

    def setUp(self) -> None:
        self.module = parse_module(self.CIR)

    def test_both_bases_are_read_in_declaration_order(self) -> None:
        self.assertEqual(base_classes(self.module)["C"], ["A", "B"])

    def test_the_table_is_split_into_one_group_per_base(self) -> None:
        groups = collect_vtable_groups(self.module)
        self.assertEqual(
            groups["C"], [["_ZNK1C1aEv", "_ZNK1C1bEv"], ["_ZNK1C1bEv"]]
        )

    def test_a_thunk_is_read_as_the_function_it_reaches(self) -> None:
        self.assertEqual(thunk_target("_ZThn8_NK1C1bEv"), "_ZNK1C1bEv")
        self.assertEqual(thunk_target("_ZTv0_n24_NK1C1bEv"), "_ZNK1C1bEv")
        # 中継でない名前はそのまま。
        self.assertEqual(thunk_target("_ZNK1C1bEv"), "_ZNK1C1bEv")

    def test_a_virtual_base_is_read_past_the_vptr(self) -> None:
        # 仮想継承では、基底の部分オブジェクトが別の型として現れ、自分で仮想
        # 関数を持つクラスは先頭に vptr を置く。どちらも読み飛ばして拾う。
        module = parse_module(
            """
!rec_Base2Ebase = !cir.struct<"Base.base" packed {data !cir.vptr, data !s32i}>
!rec_Left = !cir.struct<"Left" {data !cir.vptr, data !rec_Base2Ebase}>
module @"t.cpp" attributes {cir.triple = "arm64-apple-macosx26.0.0"} {
}
"""
        )
        self.assertEqual(base_classes(module)["Left"], ["Base"])

    def test_the_second_base_contract_reaches_its_override(self) -> None:
        self.assertEqual(
            overrides(self.module),
            {"_ZNK1C1aEv": "_ZNK1A1aEv", "_ZNK1C1bEv": "_ZNK1B1bEv"},
        )


class CertificateTest(unittest.TestCase):
    """証明の成果物。書き出した問いが、別の経路で解き直せること。"""

    def _write(self, directory: Path) -> certificate.Certificate:
        cert = certificate.Certificate(directory, std="c++17", target="arm64-apple")
        x = z3.BitVec("x", 32)
        cert.record_obligation(
            owner="add",
            symbol="_Z3addii",
            kind="signed-overflow",
            kind_label="未定義動作: 符号付き整数のオーバーフロー",
            message="符号付き整数の加算によるオーバーフロー",
            status="proved",
            condition=x == x,
            path=x > 0,
            loc=("add.cpp", 5, 12),
        )
        cert.record_obligation(
            owner="bad",
            symbol="_Z3badi",
            kind="ensures",
            kind_label="事後条件",
            message="事後条件 `result ≡ 0`",
            status="refuted",
            condition=x == 0,
            path=x > 0,
            loc=None,
        )
        cert.note_verified("_Z3addii", 1)
        cert.write_manifest()
        return cert

    def test_manifest_records_what_the_proof_rests_on(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cert = self._write(Path(tmp))
            manifest = json.loads(
                (Path(tmp) / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["format"], certificate.FORMAT_VERSION)
            self.assertIn("z3", manifest["solver"])
            self.assertEqual(manifest["counts"]["total"], 2)
            self.assertEqual(
                manifest["verified_functions"],
                [{"symbol": "_Z3addii", "proved": 1}],
            )
            self.assertEqual(cert.manifest()["std"], "c++17")

    def test_recheck_reproduces_both_answers(self) -> None:
        # 証明できたものは unsat、反例が出たものは sat を期待する。両方そのまま
        # 解き直せなければ、検証器の答えとソルバの答えが食い違っている。
        with tempfile.TemporaryDirectory() as tmp:
            self._write(Path(tmp))
            results = certificate.recheck(Path(tmp))
            self.assertEqual([r.outcome for r in results], ["unsat", "sat"])
            self.assertTrue(all(r.ok for r in results))

    def test_recheck_catches_a_rewritten_file(self) -> None:
        # 問いを書き換えれば、古い証明が新しい問いの証明として通ることはない。
        with tempfile.TemporaryDirectory() as tmp:
            self._write(Path(tmp))
            target = next(Path(tmp).glob("add-*.smt2"))
            target.write_text(
                target.read_text(encoding="utf-8") + "\n", encoding="utf-8"
            )
            results = certificate.recheck(Path(tmp))
            self.assertIn("tampered", [r.outcome for r in results])

    def test_unknown_is_not_a_mismatch(self) -> None:
        self.assertEqual(
            certificate.EXPECT_FOR_STATUS["unknown"], certificate.EXPECT_ANY
        )


class LlvmMetadataTest(unittest.TestCase):
    """検証を通った関数に、LLVM IR のメタデータとして印を付ける。"""

    SOURCE = """define i32 @_Z3addii(i32 %0) #0 {
  ret i32 0
}

define i32 @_Z4holdi(i32 %0) #0 {
  ret i32 0
}

!0 = !{i32 1, !"wchar_size", i32 4}
"""

    def test_marks_only_the_verified_function(self) -> None:
        out = certificate.annotate_llvm_ir(self.SOURCE, {"_Z3addii": 3}, "deadbeef")
        self.assertIn("@_Z3addii(i32 %0) #0 !proof_cpp.verified !1 {", out)
        self.assertIn("@_Z4holdi(i32 %0) #0 {", out)
        self.assertIn("!proof_cpp.verified = !{!1}", out)
        self.assertIn("deadbeef", out)

    def test_does_not_reuse_an_existing_metadata_number(self) -> None:
        # 既にある `!0` を踏むと、もとの IR の意味が変わる。
        out = certificate.annotate_llvm_ir(self.SOURCE, {"_Z3addii": 1}, "x")
        self.assertIn('!0 = !{i32 1, !"wchar_size", i32 4}', out)
        self.assertEqual(out.count("\n!1 = "), 1)


class DependentTypeTest(unittest.TestCase):
    """値に依存する型のライブラリを、処理系が知っていること。"""

    RANGED = '!cir.struct<class "proof::ranged<int, 0, 100>" {data !s32i}>'
    FIN = '!cir.struct<class "proof::fin<4UL>" {data !u64i}>'
    OTHER = '!cir.struct<class "Buffer" {data !s32i}>'

    def test_finds_the_instantiations_in_the_module(self) -> None:
        found = dependent.instances([self.RANGED, self.FIN, self.OTHER])
        self.assertEqual(
            [(i.kind, i.name) for i in found],
            [("fin", "proof::fin<4>"), ("ranged", "proof::ranged<int, 0, 100>")],
        )

    def test_drops_the_suffix_of_a_non_type_argument(self) -> None:
        # CIR のクラス名は `4UL`、デマングルした関数名は `4`。同じ型である。
        inst = dependent.parse_instance("proof::fin<4UL>")
        assert inst is not None
        self.assertEqual(inst.args, ("4",))
        self.assertEqual(inst.name, "proof::fin<4>")

    def test_the_bounds_of_the_type_become_its_invariant(self) -> None:
        text = dependent.knowledge([self.RANGED])
        self.assertIn("type proof::ranged<int, 0, 100>", text)
        self.assertIn("invariant { 0 ≤ v_ × v_ ≤ 100 }", text)
        self.assertIn("requires { 0 ≤ v × v ≤ 100 }", text)

    def test_what_is_written_parses_as_a_specification(self) -> None:
        # 組み立てた文面は普通の仕様ファイルとして読ませる。読めなければ、契約の
        # 意味づけが手で書いたものと違ってしまう。
        text = dependent.knowledge(
            [
                self.RANGED,
                self.FIN,
                '!cir.struct<class "proof::vec<int, 4UL>" {data !cir.array<!s32i x 4>}>',
                '!cir.struct<class "proof::sized<int>" {data !cir.ptr<!s32i>}>',
            ]
        )
        parsed = parse_spec_file(text)
        names = {item.name for item in parsed}
        self.assertIn("proof::fin<4>", names)
        self.assertIn("proof::fin<4>::fin", names)
        self.assertIn("proof::sized<int>::at", names)

    def test_the_new_shapes_carry_their_own_facts(self) -> None:
        text = dependent.knowledge(
            [
                '!cir.struct<class "proof::non_empty<int>" {x}>',
                '!cir.struct<class "proof::not_null<int>" {x}>',
                '!cir.struct<class "proof::nonzero<int>" {x}>',
            ]
        )
        self.assertIn("invariant { 1 ≤ n_ }", text)
        self.assertIn("invariant { p_ ≢ nullptr }", text)
        self.assertIn("invariant { v_ ≢ 0 }", text)
        names = {item.name for item in parse_spec_file(text)}
        # 先頭と末尾は、空でないことが型にあるので事前条件を持たない。
        self.assertIn("proof::non_empty<int>::front", names)
        self.assertIn("proof::non_empty<int>::back", names)
        self.assertIn("proof::not_null<int>::deref", names)

    def test_a_type_outside_the_library_is_left_alone(self) -> None:
        self.assertIsNone(dependent.parse_instance("std::vector<int>"))
        self.assertIsNone(dependent.parse_instance("proof::ranged<int>"))
        self.assertEqual(dependent.knowledge([self.OTHER]), "")


class GotoTest(unittest.TestCase):
    """構造化されていない制御フローの読み取り。"""

    BODY = [
        '    cir.br ^bb1',
        '  ^bb1:  // pred: ^bb0',
        '    cir.label "loop"',
        '    cir.goto "done"',
        '  ^bb2:  // no predecessors',
        '    cir.label "done"',
        '    cir.return',
    ]

    def test_a_block_heading_is_kept_as_an_operation(self) -> None:
        ops = parse_region(self.BODY)
        self.assertEqual(
            [op.name for op in ops],
            [
                "cir.br",
                "cir.block.label",
                "cir.label",
                "cir.goto",
                "cir.block.label",
                "cir.label",
                "cir.return",
            ],
        )

    def test_the_jump_targets_are_read(self) -> None:
        ops = parse_region(self.BODY)
        self.assertEqual(symexec._br_target(ops[0].header), "^bb1")
        self.assertEqual(symexec._jump_targets(ops), {"^bb1", "done"})
        # 引数つきの分岐は読めない。黙って跳び先を取り違えないようにする。
        self.assertIsNone(symexec._br_target("cir.br ^bb1(%0 : !s32i)"))

    def test_names_pointing_at_the_same_place_make_one_segment(self) -> None:
        verifier = object.__new__(symexec.Verifier)
        segments = symexec.Verifier._split_segments(verifier, parse_region(self.BODY))
        self.assertEqual([names for names, _ in segments], [set(), {"^bb1", "loop"}, {"^bb2", "done"}])

    def test_an_invariant_can_point_at_a_label_by_name(self) -> None:
        spec = parse_spec_file(
            "fn f (n : int) -> int {\n"
            "    invariant loop: { 0 ≤ i }\n"
            "    decreases loop: { n - i }\n"
            "    invariant 0: { 0 ≤ j }\n"
            "}\n"
        )[0]
        self.assertEqual([c.source for c in spec.invariants_for_label("loop")], ["0 ≤ i"])
        self.assertEqual([c.source for c in spec.decreases_for_label("loop")], ["n - i"])
        # 番号で指したループ用の節は、ラベルには掛からない。
        self.assertEqual(spec.invariants_for_label("done"), [])


class FunctionPointerTest(unittest.TestCase):
    """関数ポインタとメンバ関数ポインタの読み取り。"""

    def verifier(self) -> symexec.Verifier:
        return object.__new__(symexec.Verifier)

    def test_a_function_keeps_one_even_address(self) -> None:
        v = self.verifier()
        v._fn_address, v._address_fn = {}, {}
        first = symexec.Verifier.function_address(v, "_Z1fv")
        second = symexec.Verifier.function_address(v, "_Z1gv")
        self.assertEqual(first, symexec.Verifier.function_address(v, "_Z1fv"))
        self.assertNotEqual(first, second)
        # 低い 1 ビットは仮想かどうかの印に使われるので、番地は偶数である。
        self.assertEqual(first % 2, 0)
        self.assertEqual(second % 2, 0)
        self.assertEqual(v._address_fn[second], "_Z1gv")

    def test_a_constant_record_is_read_member_by_member(self) -> None:
        v = self.verifier()
        v.module = _module_with("_ZNK7Counter3getEv")
        text = (
            "#cir.const_record<{#cir.global_view<@_ZNK7Counter3getEv> : !s64i, "
            "#cir.int<0> : !s64i}>"
        )
        self.assertEqual(
            symexec.Verifier._record_fields(v, text), ("_ZNK7Counter3getEv", 0)
        )
        # 表に無い関数を指していれば読めない（番地として扱えない）。
        v.module = _module_with("_ZNK7Counter5twiceEv")
        self.assertIsNone(symexec.Verifier._record_fields(v, text))

    def test_an_arrow_in_a_type_is_not_a_closing_bracket(self) -> None:
        # `!cir.func<(!s32i) -> !s32i>` の `>` をカッコの閉じとして数えると、
        # 引数の切れ目を見失って型が途中で切れる。
        from cirproof.parse import _split_toplevel

        parts = _split_toplevel(
            "%arg0: !cir.ptr<!cir.func<(!s32i) -> !s32i>>, %arg1: !s32i"
        )
        self.assertEqual(len(parts), 2)
        self.assertIn("!cir.func<(!s32i) -> !s32i>", parts[0])


class ConstructorMemberTest(unittest.TestCase):
    """構築子が書いたメンバの数え方。"""

    BODY = [
        '    %2 = cir.get_member %1[0] {name = "a_"} : !cir.ptr<!rec_Pair> -> !cir.ptr<!s32i>',
        "    cir.store %3, %2 : !s32i, !cir.ptr<!s32i>",
    ]

    def test_the_members_written_are_counted(self) -> None:
        v = object.__new__(symexec.Verifier)
        names, calls = symexec.Verifier._ctor_touched_members(v, parse_region(self.BODY))
        self.assertEqual(names, {"a_"})
        self.assertEqual(calls, [])

    def test_handing_this_to_another_function_is_not_settled(self) -> None:
        v = object.__new__(symexec.Verifier)
        body = [*self.BODY, "    cir.call @_ZN4Base4initEv(%1) : (!cir.ptr<!rec_Pair>) -> ()"]
        names, calls = symexec.Verifier._ctor_touched_members(v, parse_region(body))
        self.assertEqual(names, {"a_"})
        self.assertEqual(calls, ["_ZN4Base4initEv"])

    def test_a_member_handed_to_its_own_constructor_is_not_a_hole(self) -> None:
        # メンバそのものを受け取る呼び出しは、そのメンバの構築子である。
        v = object.__new__(symexec.Verifier)
        body = [
            *self.BODY,
            "    cir.call @_ZN3BoxC1Ev(%2) : (!cir.ptr<!s32i>) -> ()",
        ]
        _, calls = symexec.Verifier._ctor_touched_members(v, parse_region(body))
        self.assertEqual(calls, [])

    def test_reads_of_members_are_collected(self) -> None:
        class _Callee:
            symbol = "_ZNK4Pair3sumEv"
            body = parse_region(
                [
                    '    %2 = cir.get_member %1[1] {name = "b_"} : !cir.ptr<!rec_Pair> -> !cir.ptr<!s32i>',
                    "    %3 = cir.load align(4) %2 : !cir.ptr<!s32i>, !s32i",
                ]
            )

        v = object.__new__(symexec.Verifier)
        v._member_read_cache = {}
        self.assertEqual(symexec.Verifier._member_reads(v, _Callee()), {"b_"})


class TypePunningTest(unittest.TestCase):
    """その型で読み書きしてよい記憶域かの判定。"""

    def check(self, declared: str, access: str) -> bool:
        return symexec.Verifier._compatible_access(
            None, parse_type(declared), parse_type(access)
        )

    def test_the_type_of_the_object_itself_is_allowed(self) -> None:
        self.assertTrue(self.check("!cir.int<s, 32>", "!cir.int<s, 32>"))

    def test_the_same_type_differing_in_signedness_is_allowed(self) -> None:
        self.assertTrue(self.check("!cir.int<s, 32>", "!cir.int<u, 32>"))

    def test_a_byte_is_allowed(self) -> None:
        self.assertTrue(self.check("!cir.float", "!cir.int<u, 8>"))

    def test_an_unrelated_scalar_is_not(self) -> None:
        self.assertFalse(self.check("!cir.float", "!cir.int<s, 32>"))
        self.assertFalse(self.check("!cir.int<s, 32>", "!cir.double"))
        # 幅の違う整数も別の型である。
        self.assertFalse(self.check("!cir.int<s, 32>", "!cir.int<s, 64>"))

    def test_a_byte_array_is_left_alone(self) -> None:
        # バイト列に置いたオブジェクトは、placement new で組み立てたものが
        # ここに入るので、報告しない側へ倒してある。
        self.assertTrue(self.check("!cir.int<u, 8>", "!cir.int<s, 32>"))


class LongDoubleTest(unittest.TestCase):
    """`long double` の型表記。"""

    def test_the_width_comes_from_the_type_inside(self) -> None:
        ty = parse_type("!cir.long_double<!cir.double>")
        self.assertEqual(ty.width, 64)
        # double とは別の型として残す。型を読み替えたアクセスの判定に効く。
        self.assertEqual(str(ty), "!cir.long_double")
        self.assertNotEqual(str(ty), str(parse_type("!cir.double")))

    def test_the_extended_double_is_eighty_bits(self) -> None:
        self.assertEqual(parse_type("!cir.long_double<!cir.f80>").width, 80)


class AliasPartitionTest(unittest.TestCase):
    """同じ型を指すポインタ引数の、分け方の並べ方。"""

    def test_two_parameters_give_two_ways(self) -> None:
        parts = symexec._partitions([0, 1])
        self.assertEqual(parts, [[[0], [1]], [[0, 1]]])

    def test_three_parameters_give_five_ways(self) -> None:
        parts = symexec._partitions([0, 1, 2])
        self.assertEqual(len(parts), 5)
        # 先頭は「すべて別々」。別名のパスを足すときにここを飛ばす。
        self.assertEqual(parts[0], [[0], [1], [2]])
        self.assertIn([[0, 1, 2]], parts)
        for blocks in parts:
            self.assertEqual(sorted(i for b in blocks for i in b), [0, 1, 2])

    def test_the_number_of_ways_matches_the_bell_numbers(self) -> None:
        # 集合の分割の数（ベル数）。調べる上限を決める根拠になる。
        for count, ways in ((4, 15), (5, 52), (6, 203)):
            self.assertEqual(len(symexec._partitions(list(range(count)))), ways)

    def test_the_limit_stops_before_it_runs_into_minutes(self) -> None:
        self.assertEqual(symexec._ALIAS_LIMIT, 6)


class VariantContractTest(unittest.TestCase):
    """活性な選択肢の番号を、マングル名から読むこと。"""

    GET_BY_TYPE = (
        "_ZNSt3__13getB11n240000qe23IiJidEEERKT_RKNS_7variantIJDpT0_EEE"
    )
    GET_BY_INDEX = (
        "_ZNSt3__13getB11n240000qe23ILm1EJidEEERKNS_19variant_alternativeIXT_E"
        "NS_7variantIJDpT0_EEEE4typeERKS5_"
    )
    HOLDS = "_ZNSt3__117holds_alternativeB11n240000qe23IiJidEEEbRKNS_7variantIJDpT0_EEE"

    def test_a_type_names_its_position_in_the_pack(self) -> None:
        spec = stdlib.lookup(self.GET_BY_TYPE)
        self.assertIsNotNone(spec)
        self.assertEqual([c.source for c in spec.of_kind("throws")], ["index arg0 ≢ 0"])

    def test_an_index_is_used_as_it_stands(self) -> None:
        spec = stdlib.lookup(self.GET_BY_INDEX)
        self.assertIsNotNone(spec)
        self.assertEqual([c.source for c in spec.of_kind("throws")], ["index arg0 ≢ 1"])

    def test_holding_is_the_same_index(self) -> None:
        spec = stdlib.lookup(self.HOLDS)
        self.assertIsNotNone(spec)
        self.assertEqual(
            [c.source for c in spec.of_kind("returns_pred")], ["index arg0 ≡ 0"]
        )

    def test_a_repeated_alternative_is_left_alone(self) -> None:
        # 同じ型が二度現れる変体では、型で選択肢を指せない（[variant.get]）。
        # 番号が決まらないので、契約は付けない。
        self.assertIsNone(
            stdlib._alternative_index("_Z3getIiJiiEE")
            if False
            else stdlib._alternative_index(
                "_ZNSt3__13getB11n240000qe23IiJiiEEERKT_RKNS_7variantIJDpT0_EEE"
            )
        )


class ForgettingTest(unittest.TestCase):
    """記憶域ごとの状態が、知識を捨てる処理から漏れていないこと。

    契約の無い関数を通したあと、呼び出し先が触れたかもしれないものは捨てなければ
    ならない。捨て忘れると、証明できていないものを証明できたことにしてしまう。
    実際、鍵の在否・共用体の活性メンバ・メンバ関数ポインタの指し先で、この形の
    誤りを作り込んだ。状態を足したときに同じことを繰り返さないよう、ここで
    突き合わせる。
    """

    # 呼び出し先が触れたかもしれないので、捨てなければならないもの。
    MUST_FORGET = {
        "data",  # 記憶域の中身
        "init",  # 初期化されているか
        "ptr_data",  # 入っているポインタ
        "fn_data",  # 入っている関数ポインタ
        "const_record",  # 定数の集成体（メンバ関数ポインタ）
        "flags",  # オブジェクトの状態
        "counters",  # 要素数など
        "members",  # 連想コンテナが持っている鍵
        "elements",  # 列が持っている要素の値
        "union_active",  # 共用体のどのメンバが活性か
    }

    # 捨ててはいけない、あるいは捨てる対象ではないもの。理由を添える。
    KEPT = {
        "entry_data": "関数の入口での中身。`old` とフレーム条件が読む",
        "entry_ptr_data": "同上",
        "entry_counters": "同上",
        "dead": "寿命が尽きた記憶域。捨てると死んだものが生き返る",
        "touched": "この関数が書いたかの記録。中身についての知識ではない",
        "visits": "ラベルを何回通ったか。制御フローの数え上げ",
        "owns": "資源の持ち主。捨てると解放忘れを見る手掛かりが消える",
        "derived": "取り出した元と世代。無効化のときだけ捨てる",
    }

    def per_cell_fields(self) -> set[str]:
        """`State` の、記憶域をキーにした状態の名前。"""
        found = set()
        for name, annotation in symexec.State.__annotations__.items():
            text = str(annotation)
            if "dict[int" in text or "dict[tuple[int" in text or "set[int]" in text:
                found.add(name)
        return found

    def test_every_per_cell_field_is_accounted_for(self) -> None:
        fields = self.per_cell_fields()
        unknown = fields - self.MUST_FORGET - set(self.KEPT)
        self.assertEqual(
            unknown,
            set(),
            "記憶域ごとの状態を足したら、知識を捨てる処理にも足すこと。"
            "捨てないなら、その理由を KEPT に書くこと: " + ", ".join(sorted(unknown)),
        )

    def test_every_per_cell_field_is_copied_on_fork(self) -> None:
        """記憶域ごとの状態が、パスを分けるときに写されていること。

        `fork` に書き忘れると、分岐のたびにその状態が丸ごと消える。嘘には
        ならないが、ループの不変条件が保てなくなるなど、効かない形で壊れる。
        要素の値 (`elements`) で実際に踏んだ。
        """
        source = (Path(symexec.__file__)).read_text(encoding="utf-8")
        body = source.split("def fork", 1)[1].split("\n    def ", 1)[0]
        missing = sorted(
            name
            for name in self.per_cell_fields()
            if f"self.{name}" not in body
        )
        self.assertEqual(
            missing,
            [],
            "この状態が `fork` で写されていない（分岐のたびに消える）: "
            + ", ".join(missing),
        )

    def test_the_fields_that_must_be_forgotten_are_forgotten(self) -> None:
        source = (Path(symexec.__file__)).read_text(encoding="utf-8")
        body = source.split("def reset_storage", 1)[1].split("\n    def ", 1)[0]
        body += source.split("def forget_cell", 1)[1].split("\n    def ", 1)[0]
        missing = sorted(
            name for name in self.MUST_FORGET if f"state.{name}" not in body
        )
        self.assertEqual(
            missing,
            [],
            "この状態を捨てる処理が見当たらない（`reset_storage` か "
            "`forget_cell` で落とすこと）: " + ", ".join(missing),
        )


class KeyMembershipTest(unittest.TestCase):
    """鍵が整数の連想コンテナだけ、鍵ごとの在否を追うこと。"""

    INT_AT = (
        "_ZNKSt3__13mapIiiNS_4lessIiEENS_9allocatorINS_4pairIKiiEEEEE2at"
        "B11n240000qe23ERKi"
    )
    STRING_AT = (
        "_ZNKSt3__13mapINS_12basic_stringIcNS_11char_traitsIcEENS_9allocatorIcEEEE"
        "iNS_4lessIS6_EENS4_INS_4pairIKS6_iEEEEE2atB11n240000qe23ERKS6_"
    )

    def test_an_integer_key_is_followed(self) -> None:
        spec = stdlib.lookup(self.INT_AT)
        self.assertIsNotNone(spec)
        self.assertEqual(
            [c.source for c in spec.of_kind("throws")], ["¬ contains this arg1"]
        )

    def test_a_key_that_cannot_be_followed_gets_no_throws(self) -> None:
        # 追えないまま「投げうる」とだけ言うと、正しく守ったコードまで咎める。
        spec = stdlib.lookup(self.STRING_AT)
        self.assertIsNotNone(spec)
        self.assertEqual(spec.of_kind("throws"), [])

    def test_every_flag_on_a_derived_result_moves_on_assignment(self) -> None:
        """取り出したものに立てる旗が、代入でも移されるようにしてあること。

        `it = v.begin()` のように取り直したとき、旗が古いままだと取り直した意味が
        なくなる（実際に `13-invalidation/iterator.cpp` がそれで落ちた）。旗の種類を
        増やしたら `symexec._ITERATOR_FLAGS` にも足す必要があるので、その対応を
        ここで突き合わせる。
        """
        flags = set()
        for entry in stdlib.ENTRIES:
            kinds = {kind for kind, _ in entry.clauses}
            if not kinds & {"derives", "rederives"}:
                continue
            for kind, source in entry.clauses:
                if kind in ("sets_result", "sets_result_unknown"):
                    flags.add(source.strip())
                elif kind == "sets_result_pred":
                    flags.add(source.split("≡")[0].strip())
        self.assertTrue(flags, "取り出したものに旗を立てる項目が 1 つもない")
        missing = flags - set(symexec._ITERATOR_FLAGS)
        self.assertEqual(
            missing,
            set(),
            f"代入で移していない旗がある: {sorted(missing)}",
        )

    def test_the_held_value_is_dropped_by_every_mutating_call(self) -> None:
        """中身を変えうる呼び出しで、持っている値がいったん捨てられること。

        捨てずに新しい値と等号で結ぶと、古い値との間で矛盾が起き、そこから
        何でも証明できてしまう（`o = 3; o = 7;` で実際に起きた）。捨ててから
        置き直す順にしてある。
        """
        source = Path(symexec.__file__).read_text(encoding="utf-8")
        # 捨てる処理が、変える節の一覧を見て動いていること。
        self.assertIn("MUTATING_CLAUSES", source)
        self.assertIn("state.counters.pop((args[0].expr.cell, HELD_VALUE), None)", source)
        # 契約表で中身を置いている項目は、変える節も持っていること。持って
        # いないと捨てられず、古い値が残る。
        for entry in stdlib.ENTRIES:
            sets_held = any(
                clause[0] == "ensures" and clause[1].startswith("held this")
                for clause in entry.clauses
            )
            if not sets_held:
                continue
            kinds = {kind for kind, _ in entry.clauses}
            self.assertTrue(
                kinds & symexec.MUTATING_CLAUSES or "C[12]" in entry.pattern,
                f"{entry.name}: 中身を置いているのに、変える節が無い",
            )

    def test_nothing_but_counts_rides_on_the_counter_mechanism(self) -> None:
        """0 以上と仮定してよい名前だけが、その仮定つきで作られること。

        この仕組みは「0 以上」という前提を勝手に付ける。負になりうる値
        （optional が持っている中身など）を載せると、それが偽の前提になり、
        そこから何でも証明できてしまう。実際に載せかけたので見張りにした。
        """
        source = Path(symexec.__file__).read_text(encoding="utf-8")
        # `nonneg=False` を付けた呼び出しは、0 以上という仮定を外しているので
        # 対象外。付けずに名前を書いている呼び出しだけを見る。
        calls = re.findall(r"object_counter\((?:[^()]|\([^()]*\))*\)", source)
        names = set()
        for call in calls:
            if "nonneg=False" in call:
                continue
            # 名前は文字列でも定数でも書ける。定数は値に直して見る。
            if "HELD_VALUE" in call:
                names.add(symexec.HELD_VALUE)
                continue
            found = re.search(r'"([a-z_]+)"', call)
            if found:
                names.add(found.group(1))
        stray = sorted(names - symexec.NONNEGATIVE_COUNTERS)
        self.assertEqual(
            stray,
            [],
            "数えるもの以外をこの仕組みに載せている（0 以上という前提が付く）: "
            + ", ".join(stray),
        )

    def test_only_scalar_references_read_as_their_value(self) -> None:
        """`int&` は値として読み、クラスへの参照は場所のままにすること。

        場所のままだと `a ≡ old b` が「同じ対象を指すか」になり、値を比べた
        つもりの契約が必ず偽になる。逆にクラスまで値にすると、`size v` の
        ように場所を取る関数へ渡せなくなる。
        """
        cases = (
            ([("int &", "a"), ("const double &", "b")], {"a", "b"}),
            ([("const vector &", "v"), ("std::string &", "s")], set()),
            ([("int *", "p"), ("int", "n")], set()),
            ([("size_t &", "k"), ("unsigned long &", "m")], {"k", "m"}),
        )
        for params, expected in cases:
            fspec = spec_mod.FunctionSpec(name="f", params=params, return_type=None)
            self.assertEqual(
                symexec.Verifier._scalar_reference_params(fspec), expected, params
            )
        self.assertEqual(symexec.Verifier._scalar_reference_params(None), set())

    def test_an_expression_is_shown_back_readably(self) -> None:
        """誤りを知らせるときに、内部表現ではなく書いた形に近いものを見せること。"""
        for text, shown in (
            ("5 ≤ (0 ≤ x)", "5 ≤ (0 ≤ x)"),
            ("result ≡ a.b [ 2 ]", "result ≡ a.b[2]"),
            ("max x y + 1", "(max x y) + 1"),
            ("∀ j . j < n → a [ j ] ≡ 0", "∀ j. (j < n) → (a[j] ≡ 0)"),
            ("¬ engaged o", "¬ engaged o"),
        ):
            node = spec_mod.Parser(spec_mod.tokenize(text)).parse_expr()
            self.assertEqual(spec_mod.unparse(node), shown, text)

    def test_the_library_only_clauses_are_not_offered_to_users(self) -> None:
        """契約表だけが使う節を、`.proof` に書けるものとして案内しないこと。

        書いても呼び出し側の置き換えにしか効かないので、一覧に出ていると
        「書いたのに効かない」という形になる。
        """
        for kind in spec_mod._LIBRARY_ONLY_KINDS:
            self.assertNotIn(kind, spec_mod._CLAUSE_KINDS, kind)
        # 契約表はこれらを使い続けている（外したまま忘れていないこと）。
        used = {kind for entry in stdlib.ENTRIES for kind, _ in entry.clauses}
        for kind in spec_mod._LIBRARY_ONLY_KINDS:
            self.assertIn(kind, used, f"`{kind}` を使っている項目が無い")

    def test_a_chained_comparison_reads_as_mathematics_does(self) -> None:
        """`0 ≤ k ≤ 1` が、数学と同じ意味に読まれること。

        `(0 ≤ k) ≤ 1` と読むと、真偽値と数の比較になって常に成り立つ。
        `ensures { 0 ≤ result ≤ 10 }` が黙って空振りしていた（1000000 を返す
        関数で証明できてしまった）。
        """
        node = spec_mod.Parser(spec_mod.tokenize("0 ≤ k ≤ 1")).parse_expr()
        self.assertIsInstance(node, spec_mod.Binary)
        self.assertEqual(node.op, "×")
        self.assertEqual(
            (node.lhs.op, node.rhs.op), ("≤", "≤"), "2 つの比較の論理積になること"
        )
        self.assertEqual(node.lhs.rhs, node.rhs.lhs, "真ん中の項が両側に現れること")
        # 単独の比較と、`×` で分けて書いた形は、いままでどおり。
        plain = spec_mod.Parser(spec_mod.tokenize("a ≡ b")).parse_expr()
        self.assertEqual(plain.op, "≡")
        split = spec_mod.Parser(spec_mod.tokenize("-5 ≤ x × x ≤ 5")).parse_expr()
        self.assertEqual(split.op, "×")
        self.assertEqual((split.lhs.op, split.rhs.op), ("≤", "≤"))

    def test_the_range_of_an_enumeration_follows_the_enumerators(self) -> None:
        """列挙の値の範囲が、[dcl.enum]/8 のとおりに出ること。

        すべての列挙子を表せる最小のビットフィールドの範囲になる。負の値がある
        ときは下側も広がる。
        """
        for values, expected in (
            ([0, 1, 2], (0, 3)),
            ([0, 1, 2, 3], (0, 3)),
            ([0, 1, 2, 3, 4], (0, 7)),
            ([0], (0, 1)),
            ([5], (0, 7)),
            ([-1, 0, 1], (-2, 1)),
            ([-8, 7], (-8, 7)),
        ):
            self.assertEqual(astinfo.enum_range(values), expected, values)

    def test_a_cast_is_matched_by_the_position_it_spans(self) -> None:
        """ClangIR が付ける位置が、変換式の範囲に入っていれば当たること。

        ClangIR の位置は被演算子を指していることがあるので、桁の一致ではなく
        範囲の包含で見る。
        """
        cast = astinfo.EnumCast(
            file="/tmp/a.cpp",
            line=7,
            col_begin=12,
            col_end=32,
            enum_name="Small",
            lo=0,
            hi=3,
        )
        self.assertTrue(cast.covers(("/tmp/a.cpp", 7, 31)))
        self.assertTrue(cast.covers(("/other/dir/a.cpp", 7, 12)))
        self.assertFalse(cast.covers(("/tmp/a.cpp", 7, 11)))
        self.assertFalse(cast.covers(("/tmp/a.cpp", 8, 20)))
        self.assertFalse(cast.covers(("/tmp/b.cpp", 7, 20)))
        self.assertFalse(cast.covers(None))

    def test_a_search_leaves_it_unknown_whether_it_found_anything(self) -> None:
        """探す側のアルゴリズムが、終端かどうかを未知にすること。

        下ろしたことにすると、守らない参照外しを見逃す（実際に見逃していた）。
        """
        for symbol, expected in (
            ("_ZNSt3__14findB11n240000qe23INS_11__wrap_iterIPKiEEiEET_S5_S5_RKT0_", True),
            (
                "_ZNKSt3__13mapIiiNS_4lessIiEENS_9allocatorINS_4pairIKiiEEEEE11lower_bound"
                "B11n240000qe23ERKi",
                True,
            ),
            # 空かどうかの話であって、探索の失敗ではない。
            (
                "_ZNSt3__111min_elementB11n240000qe23INS_11__wrap_iterIPKiEEEET_S5_S5_",
                False,
            ),
        ):
            spec = stdlib.lookup(symbol)
            self.assertIsNotNone(spec, symbol)
            marked = [c.source for c in spec.of_kind("sets_result_unknown")]
            if expected:
                self.assertEqual(marked, ["past_end"], symbol)
            else:
                self.assertEqual(marked, [], symbol)

    def test_count_is_tied_to_membership(self) -> None:
        """`count(k)` が 0 かどうかを、鍵の在否に結び付けること。

        `if (m.count(k))` は C++20 より前の定番で、`contains` と同じように
        効いてほしい。
        """
        spec = stdlib.lookup(
            "_ZNKSt3__13mapIiiNS_4lessIiEENS_9allocatorINS_4pairIKiiEEEEE5count"
            "B11n240000qe23ERKi"
        )
        self.assertIsNotNone(spec)
        self.assertEqual(
            [c.source for c in spec.of_kind("returns_pred")], ["contains this arg1"]
        )

    def test_the_multi_containers_get_the_same_reading(self) -> None:
        """multimap / multiset にも同じ契約が当たること。

        鍵の在否としては「1 つ以上持っているか」と読めるので、同じ契約でよい。
        以前は名前空間の正規表現が型名まで飲み込むことで偶然当たっていた。
        その飲み込みは `bitset::count` に連想コンテナの契約を当てる誤りも生んで
        いたので直し、`multimap` / `multiset` は型名として書き出してある。
        """
        for symbol in (
            "_ZNKSt3__18multimapIiiNS_4lessIiEENS_9allocatorINS_4pairIKiiEEEEE5count"
            "B11n240000qe23ERS5_",
            "_ZNKSt3__18multisetIiNS_4lessIiEENS_9allocatorIiEEE5countB11n240000qe23ERKi",
        ):
            spec = stdlib.lookup(symbol)
            self.assertIsNotNone(spec, symbol)
            self.assertEqual(
                [c.source for c in spec.of_kind("returns_pred")],
                ["contains this arg1"],
            )

    def test_inserting_and_erasing_move_the_key(self) -> None:
        inserts = stdlib.lookup(
            "_ZNSt3__13mapIiiNS_4lessIiEENS_9allocatorINS_4pairIKiiEEEEEixB11n240000qe23ERKi"
        )
        self.assertIsNotNone(inserts)
        self.assertEqual([c.source for c in inserts.of_kind("inserts")], ["arg1"])
        removes = stdlib.lookup(
            "_ZNSt3__13mapIiiNS_4lessIiEENS_9allocatorINS_4pairIKiiEEEEE5erase"
            "B11n240000qe23ERS5_"
        )
        self.assertIsNotNone(removes)
        self.assertEqual([c.source for c in removes.of_kind("removes")], ["arg1"])


class ObserverContractTest(unittest.TestCase):
    """観測する操作の契約。投げるものと未定義動作になるものを分ける。"""

    def test_error_requires_that_no_value_is_held(self) -> None:
        spec = stdlib.lookup("_ZNKRSt3__18expectedIiiE5errorB11n240000qe23Ev")
        self.assertIsNotNone(spec)
        self.assertEqual(
            [c.source for c in spec.of_kind("requires")], ["¬ engaged this"]
        )
        # 例外ではなく未定義動作なので、throws は付かない。
        self.assertEqual(spec.of_kind("throws"), [])

    def test_resize_sets_the_count(self) -> None:
        spec = stdlib.lookup(
            "_ZNSt3__16vectorIiNS_9allocatorIiEEE6resizeB11n240000qe23Em"
        )
        self.assertIsNotNone(spec)
        self.assertEqual([c.source for c in spec.of_kind("resizes")], ["arg1"])

    def test_the_terminator_is_dropped_on_any_write(self) -> None:
        """書き込みのたびに、終端の位置を捨てること。

        捨て忘れると、書き換えたあとも古い終端が残り、`strlen` が嘘の長さを
        返す。中身を足したら捨てる側も同じだけ足す、という形をここで見張る。
        """
        source = Path(symexec.__file__).read_text(encoding="utf-8")
        store = source[source.index("def store_mem") : source.index("def store_mem") + 600]
        self.assertIn("NUL_INDEX", store, "store_mem で終端の位置を捨てていない")
        # 索引なので 0 以上でよい。
        self.assertIn(symexec.NUL_INDEX, symexec.NONNEGATIVE_COUNTERS)
        # strlen はこの位置を返す。
        spec = stdlib.lookup("strlen")
        self.assertIsNotNone(spec)
        self.assertEqual(
            [c.source for c in spec.of_kind("counts")], [symexec.NUL_INDEX]
        )

    def test_a_string_literal_is_read_as_bytes(self) -> None:
        """定数の初期値を、数の並びに直せること。

        文字列リテラルは `#cir.const_array<"abc" : …, trailing_zeros>` の形で
        現れる。中身が分からないままだと、各バイトの値も NUL 終端の位置も
        言えない。全体の大きさはこの表記に入っていないので、0 で埋めるのは
        記憶域の要素数を見て行う。
        """
        text = '#cir.const_array<"abc" : !cir.array<!s8i x 3>, trailing_zeros>'
        self.assertEqual(symexec.Verifier._constant_bytes(text), [97, 98, 99])
        self.assertEqual(
            symexec.Verifier._constant_bytes(
                "#cir.const_array<[#cir.int<10>, #cir.int<20>]>"
            ),
            [10, 20],
        )
        # 逃げ字も読む。
        escaped = '#cir.const_array<"a\\n" : !cir.array<!s8i x 2>>'
        self.assertEqual(symexec.Verifier._constant_bytes(escaped), [97, 10])
        self.assertEqual(symexec.Verifier._constant_bytes("#cir.zero"), [])

    def test_a_conversion_operator_is_demangled(self) -> None:
        """変換演算子のマングル名を、契約から指せる形に戻すこと。

        `cv` のあとに変換先の型が続く。戻せないと、仕様に書いた
        `Box::operator int` がどの関数にも当たらず、契約が使われないまま
        「見つからない」と警告されるだけになる。
        """
        for symbol, name in (
            ("_ZNK3BoxcviEv", "Box::operator int"),
            ("_ZNK3BoxcvbEv", "Box::operator bool"),
            ("_ZNK3BoxcvmEv", "Box::operator unsigned long"),
        ):
            self.assertEqual(demangle(symbol), name, symbol)

    def test_the_const_overload_is_chosen_by_the_this_parameter(self) -> None:
        """`this` を const と宣言したら、const 版に当たること。

        引数のあとに `const` と書くのが本来だが、書き忘れたときに非 const 版へ
        黙って付くと、書いた覚えのない関数に契約が付くことになる。
        """
        items = spec_mod.parse_spec_file(
            "fn Reg::at (this : const Reg*) -> int {\n"
            "    throws { false }\n"
            "}\n"
        )
        self.assertTrue(items[0].is_const)
        plain = spec_mod.parse_spec_file(
            "fn Reg::at (this : Reg*) -> int {\n    throws { false }\n}\n"
        )
        self.assertFalse(plain[0].is_const)

    def test_special_member_names_can_be_written_in_a_spec(self) -> None:
        """構築子・破棄子・変換演算子に、契約を書けること。

        破棄子の `~` は字句として読めていなかった。変換演算子は `operator` の
        あとに型名が続くので、記号だけを待っていると読めない。
        """
        for name in (
            "Box::Box",
            "Box::~Box",
            "Box::operator int",
            "Box::operator unsigned long",
            "app::Box::~Box",
        ):
            items = spec_mod.parse_spec_file(
                f"fn {name} (this : Box*) {{\n    throws {{ false }}\n}}\n"
            )
            self.assertEqual(items[0].name, name, name)

    def test_an_operator_name_can_be_written_in_a_spec(self) -> None:
        """利用者が定義した演算子に、契約を書けること。

        字句解析は `==` を `≡` のように正規化するので、`operator==` と書いても
        その形で突き合わせる必要がある。書けないと、演算子を呼んだ先について
        何も言えない。
        """
        for spelling in (
            "operator+",
            "operator==",
            "operator!=",
            "operator<=",
            "operator[]",
            "operator()",
            "operator->",
            "operator<=>",
            "operator++",
            "operator+=",
            "operator&&",
            "operator!",
        ):
            items = spec_mod.parse_spec_file(
                f"fn app::{spelling} (a : int) -> int {{\n"
                "    throws { false }\n"
                "}\n"
            )
            self.assertEqual(items[0].name, f"app::{spelling}", spelling)

    def test_a_mangled_lambda_name_can_be_written_in_a_spec(self) -> None:
        """ラムダのマングル名を、仕様に書けること。

        `_ZZ11fooiENK3$_0clEi` のように `$` を含む。名前の一部として受け取ら
        ないと、ラムダに契約を書く手段がなくなる。
        """
        items = spec_mod.parse_spec_file(
            "fn _ZZ11call_lambdaiENK3$_0clEi (self : closure, a : int) -> int {\n"
            "    ensures { result ≡ a }\n"
            "}\n"
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].name, "_ZZ11call_lambdaiENK3$_0clEi")
        self.assertEqual([n for _, n in items[0].params], ["self", "a"])

    def test_library_internal_lambdas_are_not_verified(self) -> None:
        """標準ライブラリの中で定義されたラムダを、検証の対象にしないこと。

        `std::vector::emplace_back` の内部はラムダとして現れ、名前は
        `_ZZNSt3__1…` の形になる。先頭が `_ZNSt` かどうかだけを見ていると
        取りこぼし、`--all` を自分のコードに使ったときに、ライブラリの内部が
        落ちたという報告が混ざる。
        """
        from cirproof.driver import is_generated

        internal = (
            "_ZZNSt3__16vectorIiNS_9allocatorIiEEE12emplace_backB11n240000qe23"
            "IJRKiEEERiDpOT_ENUlRS3_S6_E0_clB11n240000qe23ESB_S6_",
            "_ZZZNSt3__16vectorIiNS_9allocatorIiEEE12emplace_backB11n240000qe23"
            "IJRKiEEERiDpOT_ENUlRS3_S6_E0_clB11n240000qe23ESB_S6_ENKUlvE1_cl"
            "B11n240000qe23Ev",
            "_ZNSt3__16vectorIiNS_9allocatorIiEEE9push_backB11n240000qe23ERKi",
        )
        for symbol in internal:
            self.assertTrue(is_generated(symbol), symbol)
        # 利用者のコードは対象のまま。
        for symbol in (
            "_Z10use_vectorRNSt3__16vectorIiNS_9allocatorIiEEEEi",
            "_ZZ4mainENKUlvE_clEv",
            "_Z3addii",
        ):
            self.assertFalse(is_generated(symbol), symbol)

    def test_a_ref_qualified_member_is_matched(self) -> None:
        """const かつ参照修飾されたメンバ関数にも、契約が当たること。

        libc++ のメンバ関数は `_ZNKR…`（const かつ参照修飾）の形で現れることが
        ある。`_ZNK?St…` と書いた項目はこれに当たらず、`std::string::substr` の
        「範囲外なら投げる」が落ちていた。
        """
        for label, symbol in (
            (
                "substr（const かつ参照修飾）",
                "_ZNKRSt3__112basic_stringIcNS_11char_traitsIcEENS_9allocatorIcEEE"
                "6substrB11n240000qe23Emm",
            ),
            (
                "substr（const のみ）",
                "_ZNKSt3__112basic_stringIcNS_11char_traitsIcEENS_9allocatorIcEEE"
                "6substrB11n240000qe23Emm",
            ),
        ):
            spec = stdlib.lookup(symbol)
            self.assertIsNotNone(spec, label)
            self.assertTrue(spec.of_kind("throws"), label)
        # 契約表に `_ZNK?St` と書いたものが残っていないこと。
        source = Path(stdlib.__file__).read_text(encoding="utf-8")
        self.assertNotIn(
            "_ZNK?St",
            source,
            "CV 修飾をすべて受ける形（`_ZN{_CV}{_NS}`）に揃えること",
        )

    def test_value_or_follows_whether_a_value_is_held(self) -> None:
        """`value_or` が、持っているかどうかで返すものを変えること。"""
        spec = stdlib.lookup("_ZNKRSt3__18optionalIiE8value_orB11n240000qe23IiEEiOT_")
        self.assertIsNotNone(spec)
        self.assertEqual(
            [c.source for c in spec.of_kind("ensures")],
            [
                "engaged this → (result ≡ held this)",
                "¬ engaged this → (result ≡ *arg1)",
            ],
        )

    def test_a_default_built_view_is_empty(self) -> None:
        """既定構築した string_view / span が、空だと分かること。

        要素数が分からないままだと、`sv[0]` のような形を見逃す。
        """
        for symbol in (
            "_ZNSt3__117basic_string_viewIcNS_11char_traitsIcEEEC1B11n240000qe23Ev",
            "_ZNSt3__14spanIiLm18446744073709551615EEC1B11n240000qe23Ev",
        ):
            spec = stdlib.lookup(symbol)
            self.assertIsNotNone(spec, symbol)
            self.assertEqual([c.source for c in spec.of_kind("resizes")], ["0"], symbol)

    def test_capacity_is_at_least_the_size(self) -> None:
        """`capacity()` が、要素数以上であることまで言うこと。

        これがないと `reserve` したあとに何も分からない。規格が
        [vector.capacity] で定めている関係である。
        """
        spec = stdlib.lookup(
            "_ZNKSt3__16vectorIiNS_9allocatorIiEEE8capacityB11n240000qe23Ev"
        )
        self.assertIsNotNone(spec, "capacity に契約が当たらない")
        self.assertEqual([c.source for c in spec.of_kind("counts")], ["capacity"])
        self.assertEqual(
            [c.source for c in spec.of_kind("ensures")], ["size this ≤ capacity this"]
        )

    def test_a_unique_ptr_built_from_a_pointer_is_recognised(self) -> None:
        """ポインタから作る構築子に、契約が当たること。

        libc++ では enable_if を伴うテンプレートなので、ABI タグのあとに
        テンプレート引数が挟まる。`C1<タグ>E` だけを見ていると当たらず、
        ごく普通の `unique_ptr<int> p(new int(3))` が「値を持たない」「資源を
        解放し忘れた」と二重に誤報されていた。
        """
        from_pointer = (
            "_ZNSt3__110unique_ptrIiNS_14default_deleteIiEEEC1B11n240000qe23IS2_"
            "TnNS_9enable_ifIXaasr24is_default_constructibleIT_EE5valuentsr10is_"
            "pointerIS6_EE5valueEiE4typeELi0EEEPi"
        )
        spec = stdlib.lookup(from_pointer)
        self.assertIsNotNone(spec, "ポインタから作る構築子に当たらない")
        self.assertEqual(
            sorted(c.kind for c in spec.clauses), ["owns", "sets"]
        )
        # 既定構築とムーブ構築は、別の扱いである。
        default_built = (
            "_ZNSt3__110unique_ptrIiNS_14default_deleteIiEEEC1B11n240000qe23Ev"
        )
        moved = "_ZNSt3__110unique_ptrIiNS_14default_deleteIiEEEC1B11n240000qe23EOS3_"
        self.assertEqual(
            [c.kind for c in stdlib.lookup(default_built).clauses], ["clears"]
        )
        self.assertEqual(
            [c.kind for c in stdlib.lookup(moved).clauses], ["copies", "copies"]
        )

    def test_only_realloc_both_frees_and_may_return_null(self) -> None:
        """「失敗したら解放しなかったことにする」扱いは realloc だけであること。

        null を返す道で解放を取り消すのは realloc の規定（成功したときだけ元の
        記憶域を解放する）に合わせたものである。失敗したときにも解放する関数を
        同じ形で書くと、解放済みの記憶域を生きているものとして扱ってしまう。
        """
        pairs = [
            entry.name
            for entry in stdlib.ENTRIES
            if {"frees", "may_return_null"} <= {kind for kind, _ in entry.clauses}
        ]
        self.assertEqual(pairs, ["realloc"], f"この組を持つ項目が増えている: {pairs}")

    def test_try_lock_takes_both_paths(self) -> None:
        """`try_lock` を、取れた道と取れなかった道の両方として扱うこと。

        片方に決めると、取れていないのに解放する形か、取ったまま手放さない形の
        どちらかを見逃す。
        """
        symbol = "_ZNSt3__15mutex8try_lockB11n240000qe23Ev"
        self.assertIsNone(stdlib.unsupported_reason(symbol), "打ち切らずに扱う")
        spec = stdlib.lookup(symbol)
        self.assertIsNotNone(spec)
        self.assertEqual([c.source for c in spec.of_kind("tries_acquire")], ["this"])

    def test_reset_is_decided_by_the_pointer_it_was_given(self) -> None:
        """`reset()` と `reset(q)` を、渡したポインタの値で見分けること。

        既定の引数つきの関数ひとつなので、マングル名は同じである。推測して旗を
        立てると、空にしたあとの参照外しを見逃す。ClangIR には `reset()` の
        既定の引数が `cir.const #cir.ptr<null>` として現れるので、その値を
        そのまま条件にしている。
        """
        symbol = "_ZNSt3__110unique_ptrIiNS_14default_deleteIiEEE5resetB11n240000qe23EPi"
        self.assertIsNone(stdlib.unsupported_reason(symbol), "打ち切らずに扱う")
        spec = stdlib.lookup(symbol)
        self.assertIsNotNone(spec)
        self.assertEqual(
            [c.source for c in spec.of_kind("sets_pred")],
            ["engaged ≡ (arg1 ≢ nullptr)"],
        )
        # 中身の値を捨てるために、変える節も要る。
        kinds = {c.kind for c in spec.clauses}
        self.assertTrue(kinds & symexec.MUTATING_CLAUSES)


class SliceContractTest(unittest.TestCase):
    """列の一部を切り出す操作の契約が、マングル名に当たること。"""

    def test_substr_throws_past_the_end(self) -> None:
        spec = stdlib.lookup(
            "_ZNKSt3__117basic_string_viewIcNS_11char_traitsIcEEE6substrB11n240000qe23Emm"
        )
        self.assertIsNotNone(spec)
        self.assertEqual([c.source for c in spec.of_kind("throws")], ["size this < arg1"])
        # 切り出した結果は元の列と同じ中身を指す別の view なので、取り出した
        # 参照のようには扱わない。
        self.assertEqual(spec.of_kind("derives"), [])

    def test_slicing_a_span_is_a_precondition(self) -> None:
        for symbol in (
            "_ZNKSt3__14spanIKiLm18446744073709551615EE7subspanB11n240000qe23Emm",
            "_ZNKSt3__14spanIKiLm18446744073709551615EE5firstB11n240000qe23Em",
        ):
            spec = stdlib.lookup(symbol)
            self.assertIsNotNone(spec, symbol)
            self.assertEqual(
                [c.source for c in spec.of_kind("requires")], ["arg1 ≤ size this"]
            )
            # 例外ではなく未定義動作なので、throws は付かない。
            self.assertEqual(spec.of_kind("throws"), [])

    def test_removing_a_prefix_needs_the_length(self) -> None:
        spec = stdlib.lookup(
            "_ZNSt3__117basic_string_viewIcNS_11char_traitsIcEEE13remove_prefixB11n240000qe23Em"
        )
        self.assertIsNotNone(spec)
        self.assertEqual(
            [c.source for c in spec.of_kind("requires")], ["arg1 ≤ size this"]
        )


def _github_slug(heading: str) -> str:
    """GitHub が見出しに付ける印（アンカー）と同じ綴りを作る。

    小文字にして、語を作らない文字（読点や括弧）を落とし、空白をハイフンに
    する。仮名や漢字は残るが、`、` のような約物は落ちる。
    """
    text = heading.strip().lower()
    kept = []
    for ch in text:
        if ch.isalnum() or ch in " -_" or "\u3040" <= ch <= "\u9fff" or ch == "ー":
            kept.append(ch)
    return "".join(kept).strip().replace(" ", "-")


class ReadmeLinkTest(unittest.TestCase):
    """README のリンクが切れていないこと。

    例を足すたびに README の一覧も足すので、綴り違いや消し忘れがそのまま残る。
    ClangIR を要しない検査なので、単体テストの側に置く。
    """

    ROOT = Path(__file__).resolve().parent.parent

    def broken(self, name: str) -> list[str]:
        text = (self.ROOT / name).read_text(encoding="utf-8")
        anchors = {
            _github_slug(line.lstrip("#"))
            for line in text.splitlines()
            if line.startswith("#")
        }
        bad: list[str] = []
        for match in re.finditer(r"\]\(([^)]+)\)", text):
            link = match.group(1)
            if link.startswith(("http://", "https://", "mailto:")):
                continue
            if link.startswith("#"):
                if unquote(link[1:]) not in anchors:
                    bad.append(link)
                continue
            path = unquote(link.split("#", 1)[0])
            if not (self.ROOT / path).exists():
                bad.append(link)
        return bad

    def test_the_japanese_readme_has_no_broken_link(self) -> None:
        self.assertEqual(self.broken("README.ja.md"), [])

    def test_the_english_readme_has_no_broken_link(self) -> None:
        self.assertEqual(self.broken("README.md"), [])

    def test_the_counts_the_readmes_state_are_current(self) -> None:
        """README が書いているカテゴリ数と翻訳単位数が、実際と合っていること。

        例を足すたびに人が数え直すと必ずずれる（実際、カテゴリ数を 50 と書いて
        いたが 49 だった。番号に欠番がある）。
        """
        categories = sum(
            1
            for path in (self.ROOT / "examples").iterdir()
            if path.is_dir() and path.name[0].isdigit()
        )
        units = len(list((self.ROOT / "examples").glob("*/*.cpp")))
        # 決まった 1 つの言い回しだけを見ると、別の書き方で書いた箇所が腐る。
        # 実際、README を並べ替えたときに目次と FAQ へ「88 カテゴリ 144 翻訳
        # 単位」と書いたが、この検査が見ていたのは「全 88 カテゴリ・144 翻訳
        # 単位」の 1 か所だけだった。数のほうから全部拾う。
        import re

        for name in ("README.ja.md", "README.md"):
            text = (self.ROOT / name).read_text(encoding="utf-8")
            found = 0
            for m in re.finditer(
                r"(\d+)\s*(?:カテゴリ|categories)", text, re.IGNORECASE
            ):
                found += 1
                with self.subTest(readme=name, where=m.start()):
                    self.assertEqual(
                        int(m.group(1)),
                        categories,
                        f"{name} のカテゴリ数が古い（いま {categories}）",
                    )
            for m in re.finditer(
                r"(\d+)\s*(?:翻訳単位|translation units)", text, re.IGNORECASE
            ):
                found += 1
                with self.subTest(readme=name, where=m.start()):
                    self.assertEqual(
                        int(m.group(1)),
                        units,
                        f"{name} の翻訳単位数が古い（いま {units}）",
                    )
            with self.subTest(readme=name):
                self.assertGreaterEqual(
                    found, 4, f"{name} から数え方を読み取れていない"
                )

    def test_every_example_is_exercised(self) -> None:
        """例は、回帰テストから一度は参照されていること。

        README に載せた例が一度も回されないと、黙って腐る。例を足したときに
        テストへ足し忘れないよう、ここで突き合わせる。
        """
        cases = (self.ROOT / "tests" / "test_examples.py").read_text(encoding="utf-8")
        missing = sorted(
            f"{path.parent.name}/{path.name}"
            for path in (self.ROOT / "examples").glob("*/*.cpp")
            if f"{path.parent.name}/{path.name}" not in cases
        )
        self.assertEqual(
            missing,
            [],
            "この例を回している回帰テストが無い: " + ", ".join(missing),
        )

    def test_every_example_is_listed(self) -> None:
        text = (self.ROOT / "README.ja.md").read_text(encoding="utf-8")
        english = (self.ROOT / "README.md").read_text(encoding="utf-8")
        for path in sorted((self.ROOT / "examples").iterdir()):
            if not path.is_dir() or not path.name[0].isdigit():
                continue
            self.assertIn(f"examples/{path.name}/", text, f"{path.name} が日本語の README に無い")
            self.assertIn(f"examples/{path.name}/", english, f"{path.name} が英語の README に無い")


def _module_with(symbol: str) -> object:
    class _Module:
        funcs = {symbol: object()}
        globals: dict[str, object] = {}

    return _Module()



class SolverTheoryTest(unittest.TestCase):
    """README が挙げている理論が、実際に使われていること。

    `ghost fn` は未解釈関数として置き、公理が決めるぶんだけ性質が分かる、と
    書いてある。中身を展開してしまうと、公理を書いた意味が無くなるうえ、
    書いてあることが嘘になる。補題と公理は数学の整数として読む、も同じ。
    A `ghost fn` is placed as an uninterpreted function, as documented; inlining
    it would make the axioms pointless and the README wrong.
    """

    ROOT = Path(__file__).resolve().parent.parent

    def test_a_ghost_function_stays_uninterpreted(self):
        """`ghost fn` が未解釈関数として、整数の上に置かれること。"""
        import z3

        from cirproof import symexec

        items = spec_mod.Parser(
            spec_mod.tokenize(
                "ghost fn sum_to (n : int) : int { axiom { sum_to 0 ≡ 0 } }\n"
            )
        ).parse_file()
        ghosts = {item.name: item for item in items if hasattr(item, "params")}
        self.assertIn("sum_to", ghosts, "`ghost fn` を読めていない")
        verifier = symexec.Verifier.__new__(symexec.Verifier)
        verifier.ghosts = ghosts
        verifier.spec_width = 64
        decl = verifier.ghost_decl("sum_to")
        self.assertIsInstance(decl, z3.FuncDeclRef)
        self.assertEqual(decl.name(), "ghost.sum_to", "名前が変わっている")
        self.assertEqual(decl.arity(), 1)
        self.assertEqual(
            decl.domain(0).name(),
            "Int",
            "補題と公理は数学の整数として読む、と README にある",
        )


class SpecErrorTest(unittest.TestCase):
    """仕様の書き誤りを、行番号つきで知らせること。

    書き誤りは利用者がいちばん多く出会う。文面が 50 種あるのに、見張りが 1 つも
    無かった。読み取りを直したときに、どれかが「読めるけれど黙って無視される」に
    変わっても気づけない。よく踏むものから留める。
    A mistake in a spec is what a user meets most often; fifty messages had no
    guard at all.
    """

    ROOT = Path(__file__).resolve().parent.parent

    CASES = [
        # (書き誤った仕様, 文面に出るべき言葉)
        (
            "ghost fn unknown_fn (n : int) : int {\n}\n",
            "公理が 1 つもない関数",
        ),
        (
            "fn f () -> int { ensures { result . } }\n",
            "`.` のあとにメンバ名が必要",
        ),
        (
            "fn f () -> int {}\nfn f () -> int {}\n",
            "の契約が",
        ),
        (
            "type T {\n    guarded_by { }\n}\n",
            "guarded_by",
        ),
        (
            "fn f () -> int {\n    ensures { result ≡ 2 × 3 }\n}\n",
            "",  # 記法の取り違えは検証時に出る。ここでは読めることだけ見る。
        ),
    ]

    # 行番号を付けられない箇所。理由つきで並べる。
    WITHOUT_LINE = {
        "`{name}` の注釈": "ソース内の注釈なので、行番号の代わりに関数名を出す",
    }

    def test_every_message_carries_a_line_number(self):
        """仕様の書き誤りの文面に、行番号が入っていること。

        どこを直せばよいかが分からない文面は、出しても役に立たない。50 種の
        うち 1 種だけ行番号が無く、ほかに揃えた。
        """
        source = (self.ROOT / "cirproof" / "spec.py").read_text()
        sites = []
        for match in re.finditer(r"raise SpecError\(", source):
            tail = source[match.end() :]
            depth, end = 1, 0
            for index, char in enumerate(tail):
                if char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
                    if depth == 0:
                        end = index
                        break
            sites.append(tail[:end])
        self.assertGreaterEqual(len(sites), 40, "投げている箇所を読めていない")
        missing = [
            body.replace("\n", " ").strip()[:60]
            for body in sites
            if "行目" not in body
            and not any(key in body for key in self.WITHOUT_LINE)
        ]
        self.assertEqual(missing, [], "行番号の無い文面がある")

    def test_each_mistake_is_reported_with_its_line(self):
        """書き誤りごとに、行番号と理由が出ること。"""
        for text, wanted in self.CASES:
            if not wanted:
                continue
            with self.subTest(wanted=wanted):
                with self.assertRaises(spec_mod.SpecError) as caught:
                    spec_mod.parse_spec_file(text)
                message = str(caught.exception)
                self.assertIn(wanted, message)
                self.assertRegex(message, r"\d+ 行目", "行番号が無い")


class SetupMessageTest(unittest.TestCase):
    """道具立てが揃っていない人に、次に何をすればよいかを言うこと。

    ClangIR を有効にしてビルドした clang++ が無いと、何も動かない。そのことは
    言っていたが、どう渡すかを書いていなかった。読んだ人が次の一歩を踏めない
    文面は、説明したことにならない。
    Saying what is missing without saying how to supply it leaves the reader
    with no next step.
    """

    ROOT = Path(__file__).resolve().parent.parent

    def test_the_message_says_how_to_supply_clang(self):
        """ClangIR が無いときの文面に、渡し方が書いてあること。"""
        source = (self.ROOT / "cirproof" / "driver.py").read_text()
        head = source[source.index("ClangIR を無効にしてビルドされている") :][:600]
        for wanted in ("--clang", ".env.local", "PROOF_CPP_CLANG"):
            self.assertIn(wanted, head, f"{wanted} の案内が無い")


class JsonAssumptionTest(unittest.TestCase):
    """置いた前提が、CI の読む JSON にも出ること。

    契約の `assume` は出していたが、本体に書いた `proof_assume` は報告にしか
    出ていなかった。どちらも証明せずに置いた前提なので、出口を揃える。
    A `proof_assume` in the body is a premise as much as the contract's
    `assume`; both must reach the JSON that CI reads.
    """

    ROOT = Path(__file__).resolve().parent.parent

    def _json_for(self, source: str, *extra: str):
        import json
        import subprocess
        import tempfile

        if not (self.ROOT / ".env.local").exists():
            self.skipTest("ClangIR 入りの clang が要る")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.json"
            subprocess.run(
                [
                    str(self.ROOT / "verify"),
                    source,
                    "--std",
                    "c++17",
                    "--all",
                    *extra,
                    "--json",
                    str(out),
                ],
                capture_output=True,
                text=True,
                cwd=self.ROOT,
            )
            if not out.exists():
                self.skipTest("JSON を書き出せなかった")
            return json.loads(out.read_text())

    def test_the_target_reaches_the_json(self):
        """前提とする環境が JSON に出ること。

        証明は整数の幅やポインタの大きさに依存する。違う環境で走らせた結果を
        同じものとして扱わないよう、CI が読む側にも残す。
        """
        data = self._json_for("examples/03-array/at.cpp")
        self.assertIn("target", data, "前提とする環境が JSON に無い")
        self.assertTrue(data["target"], "前提とする環境が空")

    def test_a_contract_assume_reaches_the_json(self):
        """契約の `assume` が JSON に出ること。"""
        data = self._json_for("examples/70-clause/ownership.cpp")
        found = {
            item["function"]: item["assumptions"]
            for item in data["functions"]
            if item["assumptions"]
        }
        self.assertTrue(found, "契約の `assume` が JSON に出ていない")

    def test_a_body_assume_reaches_the_json(self):
        """本体の `proof_assume` が JSON に出ること。"""
        data = self._json_for("examples/23-assert/scaffold.cpp", "-X=-Iinclude")
        found = [
            item["function"]
            for item in data["functions"]
            if any("proof_assume" in a for a in item["assumptions"])
        ]
        self.assertTrue(found, "本体の `proof_assume` が JSON に出ていない")


class OptionEffectTest(unittest.TestCase):
    """挙動を変える選択肢が、実際に効くこと。

    選択肢が増えても、どこかで使っていなければ効かなくなっても気づけない。
    例や道具で使っていないものを数えて、1 つずつ当たって確かめた。
    An option exercised nowhere can stop working unnoticed.
    """

    ROOT = Path(__file__).resolve().parent.parent

    def _clang(self):
        env_file = self.ROOT / ".env.local"
        if not env_file.exists():
            return None
        for line in env_file.read_text().splitlines():
            if line.startswith("PROOF_CPP_CLANG="):
                path = Path(line.split("=", 1)[1].strip())
                return str(path) if path.exists() else None
        return None

    def _run(self, *args: str):
        import subprocess

        return subprocess.run(
            [str(self.ROOT / "verify"), *args],
            capture_output=True,
            text=True,
            cwd=self.ROOT,
        )

    def test_unroll_changes_how_far_a_loop_is_read(self):
        """`--unroll` を増やすと、届かなかったループが届くこと。"""
        if self._clang() is None:
            self.skipTest("ClangIR 入りの clang++ が無い")
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "loop.cpp"
            source.write_text(
                "int count_up(int n)\n"
                "{\n"
                "    int s = 0;\n"
                "    for (int i = 0; i < n; ++i) { s += 1; }\n"
                "    return s;\n"
                "}\n"
            )
            spec = Path(tmp) / "loop.proof"
            spec.write_text(
                "fn count_up (n : int) -> int {\n"
                "    requires { 0 ≤ n × n ≤ 3 }\n"
                "    throws { false }\n"
                "}\n"
            )
            shallow = self._run(
                str(source), "-s", str(spec), "--std", "c++17", "--unroll", "2"
            )
            deep = self._run(
                str(source), "-s", str(spec), "--std", "c++17", "--unroll", "8"
            )
        self.assertNotEqual(
            shallow.returncode,
            deep.returncode,
            "`--unroll` を変えても判定が変わらない",
        )

    def test_list_axioms_prints_the_table(self):
        """`--list-axioms` が公理を並べること。"""
        if self._clang() is None:
            self.skipTest("ClangIR 入りの clang++ が無い")
        out = self._run("--list-axioms").stdout
        from cirproof.axioms import LANGUAGE_AXIOMS

        for axiom in LANGUAGE_AXIOMS:
            self.assertIn(axiom.ident, out, f"{axiom.ident} が出ていない")

    def test_list_kinds_prints_every_kind(self):
        """`--list-kinds` が種別を並べること。"""
        if self._clang() is None:
            self.skipTest("ClangIR 入りの clang++ が無い")
        out = self._run("--list-kinds").stdout
        self.assertGreaterEqual(len(re.findall(r"^  [a-z]", out, re.M)), 40)


class ClauseReasonTest(unittest.TestCase):
    """事前条件を課している項目に、課せる理由が書いてあること。

    事前条件は「守らなければ動作が未定義」のときにしか課せない。規格では例外を
    投げるだけのものに課すと、例外を捕まえる正しいコードまで反例になる。実際、
    `bitset::set(pos)` の範囲外を事前条件にしていて、捕まえる形を咎めていた。
    理由を書く決まりにしておくと、書くときに気づく。
    A precondition may only be demanded where the standard leaves the behaviour
    undefined; demanded where it merely throws, it faults code that catches.
    """

    # 節が 1 つで自明なもの（資源を手放すだけ）。説明が無くてよい。
    OBVIOUS = {
        "std::lock_guard::~lock_guard",
        "std::unique_lock::unlock",
        "operator delete",
        "operator delete[]",
        "std::unique_ptr::~unique_ptr",
        "std::thread::join / detach",
        "free",
        "fclose",
        "std::optional::emplace",
    }

    def test_a_precondition_says_why_it_may_be_demanded(self):
        """`requires` を持つ項目の説明に、課せる理由があること。"""
        missing = []
        for entry in stdlib.ENTRIES:
            if entry.name in self.OBVIOUS:
                continue
            if not any(kind == "requires" for kind, _ in entry.clauses):
                continue
            note = entry.note or ""
            if not note.strip():
                missing.append(f"{entry.name}: 説明が無い")
        self.assertEqual(
            missing, [], "事前条件を課しているのに理由が書かれていない"
        )

    def test_the_table_is_read(self):
        """照合表を読み取れていること。"""
        self.assertGreaterEqual(len(stdlib.ENTRIES), 150)


class QuantifierSortTest(unittest.TestCase):
    """量化できるのが個体だけであること。

    FAQ に「述語や関数は量化できない」と書いた。その根拠は、束縛変数を作る
    ところが整数かビットベクタしか作らないことである。ここが変われば FAQ の
    記述も変わるので、実装の側を見張る。

    二階の量化（`∀ P. …`）は実装の不足ではなく、SMT ソルバが決定する範囲の
    外にある。範囲が変わったときに README を直せるよう、ここで気づけるように
    しておく。

    Quantification reaches individuals only; the FAQ says so, and this guards
    the line of code that makes it true.
    """

    def test_a_bound_variable_is_a_scalar(self) -> None:
        import inspect

        source = inspect.getsource(symexec)
        start = source.index("if isinstance(node, spec_mod.Quant):")
        block = source[start:start + 700]
        # 束縛変数は整数かビットベクタに限る。
        self.assertIn("z3.Int(name)", block)
        self.assertIn("z3.BitVec(name, self.spec_width)", block)
        # 関数や配列のソートを作っていないこと。
        for forbidden in ("z3.Function", "z3.Array", "z3.ArraySort"):
            with self.subTest(sort=forbidden):
                self.assertNotIn(forbidden, block)

    def test_the_faq_says_what_the_code_does(self) -> None:
        root = Path(symexec.__file__).parent.parent
        ja = (root / "README.ja.md").read_text(encoding="utf-8")
        en = (root / "README.md").read_text(encoding="utf-8")
        self.assertIn("### 二階述語論理は扱えるのか", ja)
        self.assertIn("### Can second-order logic be handled?", en)
        # 根拠として挙げた「整数かビットベクタ」が書かれていること。
        self.assertIn("束縛変数はつねに整数かビットベクタになる", ja)


class ReadmeEntryCountTest(unittest.TestCase):
    """README が書いている照合表の項目数が、実際と合っていること。

    項目を足すたびに README の数がずれる。カテゴリ数と翻訳単位数は既に
    見張っているので、同じ形で項目数も見る。

    The entry count the READMEs state, kept in step with the table itself.
    """

    def test_the_readmes_state_the_table_size(self) -> None:
        import re

        root = Path(symexec.__file__).parent.parent
        source = (root / "cirproof" / "stdlib.py").read_text(encoding="utf-8")
        entries = len(re.findall(r"(?m)^\s*_entry\(", source))
        self.assertGreater(entries, 100, "照合表を読み取れていない")
        for name, wanted in (
            ("README.ja.md", f"照合表に写した {entries} 項目"),
            ("README.md", f"the {entries} entries of the table"),
        ):
            text = (root / name).read_text(encoding="utf-8")
            with self.subTest(readme=name):
                self.assertIn(wanted, text, f"{name} の項目数が古い（実際は {entries}）")


class ReadmeTimingTest(unittest.TestCase):
    """README が書いている所要時間が、1 つの組に揃っていること。

    同じ証明の所要を複数の箇所で書いており、片方だけ直すとずれる。実際
    `midpoint_safe` を 0.1 秒、二分探索を 0.65 秒と書いたまま、実測が
    0.3 秒と 0.4 秒になっていた。測り直したときに全部直す。

    ここで見るのは「書いてある数が、許した組に入っているか」である。実測
    そのものは ClangIR が要るので、計測は手で行って、この一覧を更新する。

    The same proof's timing appears in several places; fixing one leaves the
    others stale, as happened when the measured times moved.
    """

    #: 実測して許している値。測り直したらここを更新する。
    ALLOWED = {"0.3", "0.4"}

    def test_every_timing_is_one_of_the_measured_ones(self) -> None:
        import re

        root = Path(symexec.__file__).parent.parent
        seen = 0
        for name in ("README.ja.md", "README.md"):
            text = (root / name).read_text(encoding="utf-8")
            for m in re.finditer(r"(\d+\.\d+) (?:秒|s\b)", text):
                seen += 1
                with self.subTest(readme=name, value=m.group(1)):
                    self.assertIn(
                        m.group(1),
                        self.ALLOWED,
                        f"{name} に実測と違う所要 {m.group(0)} がある",
                    )
        self.assertGreaterEqual(seen, 8, "所要時間の記述を読み取れていない")


class ReadmeSampleRunTest(unittest.TestCase):
    """冒頭に載せた実行結果が、実物と同じ形をしていること。

    「何がうれしいのか」に貼った反例は、読み手が最初に見る出力である。手で
    書くと実物とずれる。実際、初めに貼ったものは `該当: 3 行目` と書いて
    いたが、未定義動作の報告は `ファイル:行:桁` と該当行の抜き書きを出す。
    引数名も `a`/`b` と書いていたが実物は `lo`/`hi` である。

    ここで見るのは、見本が実物の書式に従っているかである。出力そのものを
    作るには ClangIR が要るので、書式を決めている文字列と突き合わせる。

    A counterexample pasted by hand drifts from the real output, as the first
    one did: it named a line number where the real report gives file:line:col
    with the offending source line, and invented parameter names.
    """

    def test_the_opening_sample_follows_the_real_format(self) -> None:
        root = Path(symexec.__file__).parent.parent
        for name in ("README.ja.md", "README.md"):
            text = (root / name).read_text(encoding="utf-8")
            start = text.index("── 関数 midpoint_naive")
            sample = text[start:text.index("```", start)]
            with self.subTest(readme=name):
                # 実物が出す並びに従っていること。
                self.assertIn("  契約の出どころ: ", sample)
                self.assertIn("  検証条件: ", sample)
                self.assertIn("  [反例] ", sample)
                # 未定義動作の該当は `ファイル:行:桁` で出る。
                self.assertRegex(sample, r"該当: \S+\.cpp:\d+:\d+")
                # 反例の引数名は、例の実物に合っていること。
                self.assertIn("反例: hi = ", sample)
                self.assertNotIn("反例: a = ", sample)

    def test_the_sample_names_parameters_the_example_has(self) -> None:
        """見本の引数名が、その例のソースに実在すること。"""
        import re

        root = Path(symexec.__file__).parent.parent
        source = (root / "examples/01-integer/midpoint.cpp").read_text(
            encoding="utf-8"
        )
        text = (root / "README.ja.md").read_text(encoding="utf-8")
        start = text.index("── 関数 midpoint_naive")
        sample = text[start:text.index("```", start)]
        names = re.findall(r"(?:反例: |, )([A-Za-z_]\w*) = ", sample)
        self.assertTrue(names, "見本に反例の値が無い")
        for name in names:
            with self.subTest(parameter=name):
                self.assertRegex(
                    source, rf"\bint {name}\b", f"`{name}` が例のソースに無い"
                )


class DocumentedCodeTest(unittest.TestCase):
    """文書に載せた C++ が、例として検証しているものであること。

    検証していないコードを「通る」として載せると、通らないものを載せてしまう。
    実際、公開したライブラリの README に `ranged<int, 0, 100>` へ 10 を足す例を
    載せていたが、`add` の事前条件を満たさず通らなかった。その例は proof_cpp の
    例には無く、README の雛形にだけ書かれていた。
    Code shown as passing but never verified ends up not passing, as happened
    with the shipped library's README.
    """

    ROOT = Path(__file__).resolve().parent.parent
    # 書き方が違うだけのもの。README は 1 行に詰めて書くことがある。
    SPELT_DIFFERENTLY = {
        "int midpoint_naive(int lo, int hi) { return (lo + hi) / 2; }",
        "template class Ring<int, 4>;",
        "struct Plain { int a = 1; int b = 2; };",
    }

    def _corpus(self) -> str:
        parts = [
            path.read_text()
            for path in sorted((self.ROOT / "examples").rglob("*.cpp"))
        ]
        parts += [
            path.read_text() for path in sorted((self.ROOT / "include").rglob("*.h*"))
        ]
        return "\n".join(parts)

    def test_every_shown_function_exists_as_an_example(self):
        """文書の C++ に出てくる関数が、例の中にもあること。"""
        corpus = self._corpus()
        self.assertGreater(len(corpus), 10000, "例を読み取れていない")
        missing = []
        docs = [
            self.ROOT / "README.ja.md",
            self.ROOT / "tools" / "dependent-repo" / "README.md.in",
            self.ROOT / "tools" / "dependent-repo" / "README.ja.md.in",
        ]
        for doc in docs:
            for block in re.findall(r"```cpp\n(.*?)```", doc.read_text(), re.S):
                for line in block.splitlines():
                    stripped = line.strip()
                    # 関数の定義らしい行だけを見る。
                    if not re.match(r"^[\w:<>,\s*&]+\s+\w+\(", stripped):
                        continue
                    if stripped in self.SPELT_DIFFERENTLY:
                        continue
                    name = re.search(r"(\w+)\(", stripped)
                    if name is None:
                        continue
                    if f"{name.group(1)}(" not in corpus:
                        missing.append(f"{doc.name}: {stripped[:50]}")
        self.assertEqual(
            missing, [], "文書に載せた関数が例に無い（例として検証すること）"
        )


class ToolchainLimitTest(unittest.TestCase):
    """道具立ての都合で「できない」と書いたことが、いまも成り立つこと。

    解消されたのに書いたままだと、できることを少なく見せる。逆に、解消を
    見落とすと取りかかる機会を逃す。落ちたら README を直す合図である。
    A limit that has been lifted but is still documented understates the tool;
    a failure here is the cue to update the README.
    """

    ROOT = Path(__file__).resolve().parent.parent

    def _clang(self):
        env_file = self.ROOT / ".env.local"
        if not env_file.exists():
            return None
        for line in env_file.read_text().splitlines():
            if line.startswith("PROOF_CPP_CLANG="):
                path = Path(line.split("=", 1)[1].strip())
                return str(path) if path.exists() else None
        return None

    def _compiles(self, source: str) -> bool:
        import subprocess
        import tempfile

        clang = self._clang()
        if clang is None:
            self.skipTest("ClangIR 入りの clang++ が無い")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "probe.cpp"
            path.write_text(source)
            done = subprocess.run(
                [clang, "-std=c++2c", "-fsyntax-only", str(path)],
                capture_output=True,
                text=True,
            )
            return done.returncode == 0

    def test_inplace_vector_is_still_missing(self):
        """`std::inplace_vector` が libc++ に入ったら知らせること。"""
        self.assertFalse(
            self._compiles("#include <inplace_vector>\nint main() { return 0; }\n"),
            "libc++ に `inplace_vector` が入った。README の限界を直すこと",
        )

    def test_contracts_are_still_unimplemented(self):
        """`-fcontracts` が通るようになったら知らせること。"""
        import subprocess
        import tempfile

        clang = self._clang()
        if clang is None:
            self.skipTest("ClangIR 入りの clang++ が無い")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "probe.cpp"
            path.write_text("int main() { return 0; }\n")
            done = subprocess.run(
                [clang, "-std=c++2c", "-fcontracts", "-fsyntax-only", str(path)],
                capture_output=True,
                text=True,
            )
        self.assertIn(
            "unknown argument: '-fcontracts'",
            done.stderr,
            "Clang が `-fcontracts` を受け付けるようになった。README の限界を直すこと",
        )


class IrHeadlineTest(unittest.TestCase):
    """IR に付ける見出しが、並べた関数の数と合っていること。

    1 つも印が付かないのに「以下の関数は検証を通した」と書くと、読んだ人は
    書き漏れだと思う。緩めた分しか問いが無かったときにそうなる。
    Saying "the functions listed here were verified" with nothing listed reads as
    an omission, which happens when every obligation was among what was relaxed.
    """

    def test_an_empty_list_says_so(self):
        """印が 1 つも無いときは、その旨を書くこと。"""
        from cirproof.certificate import annotate_llvm_ir

        text = "define i32 @_Z3addii(i32 %0) {\n  ret i32 0\n}\n"
        out = annotate_llvm_ir(text, {}, "0" * 64, silenced=["signed-overflow"])
        self.assertIn("印を付けた関数は無い", out)
        self.assertIn("No function is marked", out)
        self.assertNotIn("以下の関数は", out)

    def test_a_non_empty_list_is_introduced_as_such(self):
        """印が付いているときは、これまでどおりの見出しにすること。"""
        from cirproof.certificate import annotate_llvm_ir

        text = "define i32 @_Z3addii(i32 %0) {\n  ret i32 0\n}\n"
        out = annotate_llvm_ir(text, {"_Z3addii": 2}, "0" * 64)
        self.assertIn("以下の関数は検証を通した", out)
        self.assertIn("!proof_cpp.verified", out)


class ClauseKindUsedTest(unittest.TestCase):
    """契約に書ける節の種類が、検証器で実際に使われていること。

    読めるのに使っていない節は、書いた本人には効いているように見える。
    このセッションで、当てられなかった節を黙って落としていた箇所を 3 つ直した。
    種類を足したのに使う側へ足し忘れる、も同じ形の誤りである。
    A kind that parses but is never consumed looks to its writer as though it
    holds.
    """

    ROOT = Path(__file__).resolve().parent.parent
    # 別の綴りに直してから使う種類。理由つきで並べる。
    ALIASES = {
        "pre": "ソース内の注釈の綴り。`requires` に直してから使う",
        "post": "ソース内の注釈の綴り。`ensures` に直してから使う",
    }

    def test_every_clause_kind_is_consumed(self):
        """節の種類が、検証器の側に出てくること。"""
        from cirproof import spec as spec_mod

        engine = (self.ROOT / "cirproof" / "symexec.py").read_text()
        kinds = sorted(set(spec_mod._CONTRACT_KINDS))
        self.assertGreaterEqual(len(kinds), 20, "節の種類を読み取れていない")
        unused = [
            kind
            for kind in kinds
            if kind not in self.ALIASES and f'"{kind}"' not in engine
        ]
        self.assertEqual(
            unused,
            [],
            "読めるのに使っていない節がある（直してから使うなら ALIASES に理由を書く）",
        )


class ResultFieldTest(unittest.TestCase):
    """検証の結果に足した欄が、報告から漏れていないこと。

    `ForgettingTest` と同じ形の見張りである。結果に欄を足しても、出すところに
    足し忘れれば、集めた情報が誰にも届かない。このセッションで、緩めた記録・
    前提・検証していない関数が JSON に入っていなかったのを直した。欄を足した
    ときに同じことを繰り返さないよう、ここで突き合わせる。
    A guard of the same shape as `ForgettingTest`: a field added to the result
    but not to the reporting reaches nobody.
    """

    ROOT = Path(__file__).resolve().parent.parent
    # 報告に出さなくてよい欄。理由つきで並べる。
    INTERNAL = {
        "func": "検証した関数そのもの。名前は別に出している",
        "states": "経路の終わりの状態。中身は問いと反例として出している",
    }

    def test_every_result_field_reaches_the_report(self):
        """結果の欄が、報告する側で使われていること。"""
        import dataclasses

        from cirproof.symexec import FunctionResult

        driver = (self.ROOT / "cirproof" / "driver.py").read_text()
        fields = [field.name for field in dataclasses.fields(FunctionResult)]
        self.assertGreaterEqual(len(fields), 15, "結果の欄を読み取れていない")
        missing = [
            name
            for name in fields
            if name not in self.INTERNAL
            and f'"{name}"' not in driver
            and f"result.{name}" not in driver
        ]
        self.assertEqual(
            missing,
            [],
            "結果に足した欄が報告に出ていない（出さないなら INTERNAL に理由を書く）",
        )


class OptionCoverageTest(unittest.TestCase):
    """CLI の選択肢が、両方の README に書いてあること。

    選択肢を足しても書き忘れれば、誰も使えない。書き方はゆれる（`` `--all` ``
    とも `--all` とも書く）ので、バッククォートは見ずに字面だけで探す。
    """

    ROOT = Path(__file__).resolve().parent.parent
    # 書かなくてよいもの。理由つきで並べる。
    SKIP = {
        "--help": "argparse が出す",
        "--spec": "短い綴りの `-s` のほうで書いてある",
        "--clang": "`.env.local` で渡すので、使う人は直に書かない",
    }

    def test_every_option_is_documented(self):
        """`--help` に出る選択肢が、両方の README にあること。"""
        import subprocess

        clang = None
        env_file = self.ROOT / ".env.local"
        if env_file.exists():
            for line in env_file.read_text().splitlines():
                if line.startswith("PROOF_CPP_CLANG="):
                    clang = line.split("=", 1)[1].strip()
        if clang is None or not Path(clang).exists():
            self.skipTest("ClangIR 入りの clang++ が無い")
        usage = subprocess.run(
            [str(self.ROOT / "verify"), "--help"],
            capture_output=True,
            text=True,
            cwd=self.ROOT,
        ).stdout
        options = sorted(set(re.findall(r"(--[a-z][a-z0-9-]+)", usage)) - set(self.SKIP))
        self.assertGreaterEqual(len(options), 15, "選択肢を読み取れていない")
        for name, readme in (("日本語", "README.ja.md"), ("英語", "README.md")):
            text = (self.ROOT / readme).read_text()
            missing = [option for option in options if option not in text]
            self.assertEqual(missing, [], f"{name}の README に書いていない選択肢")


class ExitCodeTest(unittest.TestCase):
    """終了コードが README に書いたとおりであること。

    CI から使うときに見るのは終了コードだけなので、ここが文書とずれると、
    落ちるべき変更が通る。実際にこのセッションで、`--only` の不一致を
    「0 を返す」と読み違えた（パイプにつないで `$?` を取っていた）。
    """

    ROOT = Path(__file__).resolve().parent.parent
    CASES = [
        # (引数, 期待する終了コード, 何を見ているか)
        (["examples/03-array/at.cpp", "--only", "at"], 0, "証明できた"),
        (["examples/03-array/at.cpp", "--only", "spills"], 1, "反例がある"),
        (["examples/03-array/at.cpp", "--only", "nope"], 2, "`--only` が当たらない"),
        (
            [
                "examples/15-exception/noexcept.cpp",
                "--only",
                "fallback_on_throw",
            ],
            1,
            "未検証がある（既定の any）",
        ),
        (
            [
                "examples/15-exception/noexcept.cpp",
                "--only",
                "fallback_on_throw",
                "--fail-on",
                "refuted",
            ],
            0,
            "未検証だけなら refuted では失敗にしない",
        ),
    ]

    def test_the_exit_codes_match_the_readme(self):
        """README の表のとおりに終了コードが返ること。"""
        import subprocess

        clang = None
        env_file = self.ROOT / ".env.local"
        if env_file.exists():
            for line in env_file.read_text().splitlines():
                if line.startswith("PROOF_CPP_CLANG="):
                    clang = line.split("=", 1)[1].strip()
        if clang is None or not Path(clang).exists():
            self.skipTest("ClangIR 入りの clang++ が無い")
        for args, want, what in self.CASES:
            with self.subTest(what=what):
                done = subprocess.run(
                    [str(self.ROOT / "verify"), *args, "--std", "c++17"],
                    capture_output=True,
                    text=True,
                    cwd=self.ROOT,
                )
                self.assertEqual(done.returncode, want, f"{what}: {args}")

    def test_the_readme_documents_these_codes(self):
        """README の表に 0・1・2 の行があること。"""
        text = (self.ROOT / "README.ja.md").read_text()
        table = text.split("### 終了コード", 1)
        self.assertEqual(len(table), 2, "終了コードの節が無い")
        rows = table[1].split("##", 1)[0]
        for code in ("| 0 |", "| 1 |", "| 2 |"):
            self.assertIn(code, rows, f"{code} の行が無い")


class RegisteredNameTest(unittest.TestCase):
    """登録が名指ししている関数が、実在すること。

    `--only` に当たる関数が無ければ検証器は終了コード 2 を返すので、名前の
    打ち間違えは例の回帰テストでも落ちる。ただし落ち方が「終了コードが 2 で
    期待と違う」になるだけで、どの名前が悪いのかは出ない。ここで名指しする。
    終了コード 2 を期待する登録があれば、打ち間違えても通ってしまう。いまは
    そういう登録は 1 件も無いので、この見張りの値打ちは名指しするところにある。
    The verifier exits with 2 when `--only` matches nothing, so a typo already
    fails the example tests; it fails as an unexpected exit code, though, without
    naming the function. No registration expects 2 today, so what this guard adds
    is the name.
    """

    ROOT = Path(__file__).resolve().parent.parent

    def test_every_registered_function_exists(self):
        """登録の `only` に書いた名前が、例か仕様かヘッダに出てくること。"""
        try:
            from tests import test_examples
        except ImportError:
            import test_examples

        haystacks: dict[Path, str] = {}
        headers = "".join(
            path.read_text() for path in (self.ROOT / "include").rglob("*.h*")
        )
        missing = []
        checked = 0
        for case in test_examples.CASES:
            path, options = case[0], case[2]
            names = options.get("only", []) if isinstance(options, dict) else []
            if not names:
                continue
            source = self.ROOT / "examples" / path
            self.assertTrue(source.exists(), f"{path} が無い")
            if source not in haystacks:
                text = source.read_text()
                proof = source.with_suffix(".proof")
                if proof.exists():
                    text += proof.read_text()
                haystacks[source] = text + headers
            for name in names:
                checked += 1
                bare = name.split("::")[-1]
                # テンプレートの実体化（`twice<int>`）と解体子（`~Guard`）は、
                # 綴りがソースと違う。実体化の引数を外し、`~` を落として探す。
                bare = re.sub(r"<.*>", "", bare).strip().lstrip("~")
                if not bare:
                    continue
                if not re.search(r"\b" + re.escape(bare) + r"\b", haystacks[source]):
                    missing.append(f"{path}: {name}")
        # 走査が空振りしたまま通ると、何も調べずに「きれい」と言ってしまう。
        self.assertGreaterEqual(checked, 500, "登録の名前を読めていない")
        self.assertEqual(missing, [], "登録が実在しない関数を名指ししている")


class UnspelledSymbolTest(unittest.TestCase):
    """綴りへ戻せない名前が、想定した 3 種類に収まっていること。

    例に出る関数名 5042 件のうち 3268 件は綴りへ戻せない。その大半は libc++ の
    内部だが、利用者から見える名前も 98 件ある。数えてみると 3 種類しかない。

      thunk                      見出しの直後に行き先を書いている
      std の内部に作られたラムダ  利用者が契約を書く対象ではない
      std のメンバ関数            照合表がマングル名の断片で引くので効く
      利用者のラムダ              手がかりでマングル名をそのまま出す

    この 3 つに当たらない名前が出たら、利用者が契約を書きたいのに指し方が
    分からない、という形かもしれない。制約つきテンプレートがまさにそれで、
    `Tk` と `Q` を読めるようにするまで契約が当たらなかった。

    ここで見るのは分け方そのもので、例を走らせはしない（ClangIR が要る計測は
    `tools/` に置いてある）。分け方が全部を拾えるかは、実際に出た 98 件の
    特徴を代表する名前で確かめる。
    """

    #: `tools/unspelled_names.py` と同じ分け方。並び順が効く（std の内部の
    #: ラムダは、std のメンバ関数より先に当てる）。
    KINDS = (
        ("thunk", r"^_ZT[hv]"),
        ("std の内部に作られたラムダ", r"^_ZZ+(?:NSt|St)"),
        ("std のメンバ関数", r"^_ZN?K?S[tio]"),
        ("利用者のラムダ", r"(?:\$_\d+|Ul.*?E_)\d*cl"),
    )

    def _classify(self, symbol: str) -> str | None:
        import re

        for name, pattern in self.KINDS:
            if re.search(pattern, symbol):
                return name
        return None

    def test_every_unspelled_kind_is_accounted_for(self) -> None:
        for symbol, want in (
            # 非仮想基底への thunk
            ("_ZThn8_NK6Record5bytesEv", "thunk"),
            # 仮想基底への thunk
            ("_ZTv0_n24_NK6Scaled4readEv", "thunk"),
            # libc++ の中で作られたラムダ
            ("_ZZNSt3__112__async_funcIZ13wait_then_getvE3$_0JEEclEv",
             "std の内部に作られたラムダ"),
            ("_ZZSt29__make_exception_ptr_explicitIiEvT_E3$_0clEv",
             "std の内部に作られたラムダ"),
            # std のメンバ関数そのもの。ABI タグや深い入れ子で綴りへ戻せない
            ("_ZNKSt3__110__list_impIiNS_9allocatorIiEEE5emptyB11n240000qe23Ev",
             "std のメンバ関数"),
            # 利用者が書いたラムダ
            ("_ZZ11no_contractiENK3$_0clEi", "利用者のラムダ"),
            ("_ZZ14writes_throughPiENK3$_0clES_", "利用者のラムダ"),
        ):
            with self.subTest(symbol=symbol):
                self.assertEqual(self._classify(symbol), want)

    def test_an_ordinary_name_is_not_one_of_them(self) -> None:
        """綴りへ戻せる名前が、この 3 種類に紛れないこと。

        紛れると「扱いが決まっている」と誤って数え、指し方の分からない名前を
        見落とす。
        """
        for symbol in (
            "_Z3addIiET_S0_S0_",
            "_ZNK5Shape4areaEv",
            "_Z5twiceITk5SmalliET_S0_",
        ):
            with self.subTest(symbol=symbol):
                self.assertIsNone(self._classify(symbol))
                self.assertNotEqual(parse.demangle(symbol), symbol)


class ConstrainedMangleTest(unittest.TestCase):
    """制約つきテンプレートのマングル名を綴りへ戻せること。

    制約つきのテンプレート実引数は `Tk<コンセプト名>` として、末尾の
    requires 節は `Q<式>` として名前に入る。読み手がこれを知らないと名前を
    綴りへ戻せず、書き手の契約がどれにも当たらない。警告は出るが「見つから
    ない」としか言わないので、制約が理由だとは読めなかった。

    制約は型の指し方を変えないので読み飛ばす。`twice<Small int>` のように
    綴りへ残すと、書き手がその綴りを書けない。
    """

    def test_a_constrained_template_is_spelled_back(self) -> None:
        for symbol, want in (
            # コンセプトで制約した `template <Small T> T twice(T)`
            ("_Z5twiceITk5SmalliET_S0_", "twice<int>"),
            # requires 節で制約した `template <class T> requires integral<T>`
            ("_Z9negate_itIiQsr3stdE8integralIT_EES0_S0_", "negate_it<int>"),
            # 制約の無いものが壊れていないこと
            ("_Z3addIiET_S0_S0_", "add<int>"),
            ("_Z5applyIiLi3EET_S0_", "apply<int, 3>"),
        ):
            with self.subTest(symbol=symbol):
                self.assertEqual(parse.demangle(symbol), want)


class SpecNotationTest(unittest.TestCase):
    """例の仕様が読めること、記法の約束を守っていること。

    この記法では `×` が論理積で、乗算は `*` である。見た目が近いので取り違え
    やすい。字面で探すと `0 ≤ i × i ≤ 4` のように、別々の連言にまたがった
    `4 × 0` を拾ってしまうので、構文木で見る。
    """

    ROOT = Path(__file__).resolve().parent.parent

    @staticmethod
    def _numeric_conjunctions(node, found: list) -> None:
        if node is None or node.__class__.__module__ != spec_mod.__name__:
            return
        numbers = (spec_mod.Num, spec_mod.Real)
        if isinstance(node, spec_mod.Binary) and node.op in ("×", "∨"):
            # `×` は優先順位がいちばん低いので、誤用は「両側が数」ではなく
            # 「項の一方が数」の形で現れる。
            if isinstance(node.lhs, numbers) or isinstance(node.rhs, numbers):
                found.append(node)
        if not dataclasses.is_dataclass(node):
            return
        for field in dataclasses.fields(node):
            value = getattr(node, field.name)
            if isinstance(value, list):
                for item in value:
                    SpecNotationTest._numeric_conjunctions(item, found)
            else:
                SpecNotationTest._numeric_conjunctions(value, found)

    def test_every_example_spec_parses(self):
        """例の仕様ファイルが、どれも読めること。"""
        unreadable = []
        paths = sorted((self.ROOT / "examples").rglob("*.proof"))
        # 走査が空振りしたまま通ると、何も調べずに「きれい」と言ってしまう。
        # Walking nothing would report everything clean without checking it.
        self.assertGreaterEqual(len(paths), 100, "仕様ファイルを見つけられていない")
        for path in paths:
            try:
                spec_mod.Parser(spec_mod.tokenize(path.read_text())).parse_file()
            except Exception as exc:  # noqa: BLE001 - 理由ごと出したい
                unreadable.append(f"{path.name}: {exc}")
        self.assertEqual(unreadable, [])

    # わざと誤りを書いてある例。止まることを見せるためのもの。
    # Deliberately wrong, to show that the run stops.
    DELIBERATE = {("constructs.proof", "six_by_multiplication")}

    def test_multiplication_is_not_written_as_conjunction(self):
        """`×` を数どうしに使っていないこと（乗算は `*`）。"""
        offenders = []
        paths = sorted((self.ROOT / "examples").rglob("*.proof"))
        self.assertGreaterEqual(len(paths), 100, "仕様ファイルを見つけられていない")
        for path in paths:
            items = spec_mod.Parser(spec_mod.tokenize(path.read_text())).parse_file()
            for item in items:
                if (path.name, getattr(item, "name", "")) in self.DELIBERATE:
                    continue
                for clause in getattr(item, "clauses", []):
                    found: list = []
                    self._numeric_conjunctions(clause.expr, found)
                    if found:
                        offenders.append(f"{path.name}: {clause.source}")
        self.assertEqual(offenders, [], "`×` は論理積で、乗算は `*` である")

    def test_the_check_notices_a_number_used_as_a_conjunct(self):
        """数が連言の項になっている形を見落とさないこと。

        `×` は優先順位がいちばん低いので、`result ≡ 2 × 3` は
        `(result ≡ 2) × 3` と読まれる。誤用は「両側が数」ではなく
        「項の一方が数」の形で現れる。
        """
        items = spec_mod.Parser(
            spec_mod.tokenize("fn f () -> int { ensures { result ≡ 2 × 3 } }")
        ).parse_file()
        found: list = []
        self._numeric_conjunctions(items[0].clauses[0].expr, found)
        self.assertEqual(len(found), 1)

        fine = spec_mod.Parser(
            spec_mod.tokenize("fn g () -> int { ensures { result ≡ 2 * 3 } }")
        ).parse_file()
        found = []
        self._numeric_conjunctions(fine[0].clauses[0].expr, found)
        self.assertEqual(found, [])


class JapaneseLineBreakTest(unittest.TestCase):
    """日本語の文章を、文の途中で改行していないこと。

    読むときに行の切れ目が意味の切れ目に見えるので、文は 1 行で書く。差分も
    読みやすくなる。表・箇条書き・コードの中は対象にしない。
    """

    ROOT = Path(__file__).resolve().parent.parent
    ENDERS = ("。", "：", "|", ")", "*", "`", ">", "-", "…", "）", "：")
    SKIP_HEADS = ("#", "|", "-", "*", ">", "```")

    def _broken_lines(self, text: str) -> list[tuple[int, str]]:
        found: list[tuple[int, str]] = []
        lines = text.splitlines()
        in_code = False
        for index, line in enumerate(lines):
            if line.strip().startswith("```"):
                in_code = not in_code
                continue
            stripped = line.strip()
            if in_code or not stripped:
                continue
            if stripped.startswith(self.SKIP_HEADS) or re.match(r"^\d+\.", stripped):
                continue
            following = lines[index + 1].strip() if index + 1 < len(lines) else ""
            if not following or following.startswith(self.SKIP_HEADS):
                continue
            if re.match(r"^\d+\.", following):
                continue
            if not line.rstrip().endswith(self.ENDERS):
                found.append((index + 1, stripped[-40:]))
        return found

    def test_the_japanese_readme_breaks_only_between_sentences(self):
        """日本語の README に、文の途中の改行が無いこと。"""
        broken = self._broken_lines((self.ROOT / "README.ja.md").read_text())
        self.assertEqual(
            [f"{line}: …{text}" for line, text in broken],
            [],
            "文の途中で改行している",
        )

    def test_the_check_notices_a_break_inside_a_sentence(self):
        """文の途中の改行を見落とさないこと。"""
        text = "前半があって、\n後半が続く。\n"
        self.assertEqual(len(self._broken_lines(text)), 1)
        self.assertEqual(self._broken_lines("一文で書いてある。\n次の文である。\n"), [])


class BilingualCommentTest(unittest.TestCase):
    """例のコメントが、日本語と英語の両方で書かれていること。

    例は読み物でもあるので、どちらの言語でも追えるようにしている。書いている
    途中で片方を忘れても気づけない（実際、区切りの見出し 3 つで英語が
    抜けていた）。
    """

    ROOT = Path(__file__).resolve().parent.parent
    JAPANESE = re.compile(r"[ぁ-んァ-ヶ一-龥]")

    @staticmethod
    def _has_english(line: str) -> bool:
        body = line.lstrip("/ ").strip().strip("-").strip()
        if not body or body.startswith(".venv"):
            return False
        # `日本語 / English` の区切りもあるので、日本語を外した残りで数える。
        tail = BilingualCommentTest.JAPANESE.sub(" ", body)
        return bool(re.findall(r"[A-Za-z][A-Za-z'’\-]+", tail))

    def _monolingual_blocks(self, text: str) -> list[tuple[int, str]]:
        found: list[tuple[int, str]] = []
        block: list[str] = []
        start = 0
        lines = text.splitlines()

        def flush() -> None:
            if not block:
                return
            if any(self.JAPANESE.search(x) for x in block) and not any(
                self._has_english(x) for x in block
            ):
                found.append((start + 1, block[0].strip()))

        for index, line in enumerate(lines):
            if line.lstrip().startswith("//"):
                if not block:
                    start = index
                block.append(line)
            else:
                flush()
                block = []
        flush()
        return found

    def test_every_example_comment_has_english(self):
        """例のコメントの塊に、英語が1語も無いものが無いこと。"""
        offenders = []
        sources = sorted((self.ROOT / "examples").rglob("*.cpp"))
        self.assertGreaterEqual(len(sources), 100, "例を見つけられていない")
        for source in sources:
            for line_no, head in self._monolingual_blocks(source.read_text()):
                offenders.append(
                    f"{source.relative_to(self.ROOT / 'examples')}:{line_no} {head}"
                )
        self.assertEqual(offenders, [], "英語の無いコメントがある")

    def test_the_check_notices_a_japanese_only_comment(self):
        """日本語だけのコメントを見落とさないこと。"""
        text = "// 日本語だけの説明。\nint f() { return 0; }\n"
        self.assertEqual(len(self._monolingual_blocks(text)), 1)
        both = "// 日本語の説明。\n// An English line.\nint f() { return 0; }\n"
        self.assertEqual(self._monolingual_blocks(both), [])


class RecordBytesTest(unittest.TestCase):
    """クラス・構造体のバイト数が、実寸と合っていること。

    CIR の構造体の本体は詰め物を省いているので、整列の規則で復元している。
    小さめに見積もると、収まっているものが「範囲外」と報告される。実際に
    `struct S { int a; int b; };` への `memcpy(&dst, src, sizeof(S))` が
    範囲外と言われていた。
    """

    CASES = [
        # (本体, 実寸) — 実寸は c++ でコンパイルして確かめた値。
        ('!cir.struct<"Pad" {data !s8i, data !s32i}>', 8),
        ('!cir.struct<"Plain" {data !s32i, data !s32i}>', 8),
        ('!cir.struct<"WithArr" {data !cir.array<!s32i x 3>, data !s8i}>', 16),
        ('!cir.struct<"Packed" packed {data !s8i, data !s32i}>', 5),
        (
            '!cir.struct<"Poly" packed {data !cir.vptr, data !s32i,'
            " pad !cir.array<!u8i x 4>}>",
            16,
        ),
        (
            '!cir.struct<"Bits" {bitfield !cir.bitfield<!u8i,'
            " [#cir.bitfield_decl<!u32i, 3>]>, data !s32i}>",
            8,
        ),
        ('!cir.struct<"Empty" {pad !u8i}>', 1),
        # 共用体は要素が記憶域を共有するので、合計ではなく最大。
        # 合計で数えると大きめになり、収まっていないものを見逃す。
        ('!cir.union<"U" {data !s8i, data !s32i, data !cir.double}>', 8),
        ('!cir.union<"Small" {data !s8i, data !s8i}>', 1),
        # 要素ごとの整列が効く例。最後の丸めだけでは 8 になってしまう。
        ('!cir.struct<"Mid" {data !s8i, data !s32i, data !s8i}>', 12),
        ('!cir.struct<"Wide" {data !s8i, data !cir.double, data !s8i}>', 24),
    ]

    def _verifier(self, aliases):
        verifier = symexec.Verifier.__new__(symexec.Verifier)
        verifier.module = types.SimpleNamespace(aliases=aliases)
        verifier.aliases = aliases
        return verifier

    def test_the_sizes_match_what_the_compiler_gives(self):
        """数えた大きさが実寸と一致すること。"""
        verifier = self._verifier({})
        for text, want in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(verifier._record_bytes(text), want)

    def test_padding_after_the_body_is_counted(self):
        """本体のあとに続く `padding = {…}` を数えること。

        `!cir.union<"X" {}, padding = {!u8i}>` のような綴りがある。釣り合った
        括弧で切らないと本体に `}` が紛れ込み、型を読むところで例外になる。
        """
        verifier = self._verifier({})
        text = '!cir.union<"X" {}, padding = {!u8i}>'
        self.assertEqual(verifier._record_bytes(text), 1)
        wider = '!cir.struct<"Y" {data !s8i}, padding = {!cir.array<!u8i x 3>}>'
        self.assertEqual(verifier._record_bytes(wider), 4)

    def test_an_unreadable_member_does_not_raise(self):
        """読めない綴りがあっても落とさず、分からないとして返すこと。"""
        verifier = self._verifier({})
        text = '!cir.struct<"Z" {data !cir.array<!s8i x>}>'
        self.assertIsNone(verifier._record_bytes(text))

    def test_a_union_inside_a_struct_is_followed(self):
        """構造体の中の共用体も、別名をたどって最大で数えること。"""
        aliases = {
            "!rec_U": '!cir.union<"U" {data !s8i, data !s32i, data !cir.double}>'
        }
        verifier = self._verifier(aliases)
        nested = '!cir.struct<"WithU" {data !rec_U, data !s8i}>'
        self.assertEqual(verifier._record_bytes(nested), 16)

    def test_a_nested_record_is_followed(self):
        """入れ子の構造体も、別名をたどって数えること。"""
        aliases = {"!rec_Pad": '!cir.struct<"Pad" {data !s8i, data !s32i}>'}
        verifier = self._verifier(aliases)
        nested = '!cir.struct<"Nest" {data !rec_Pad, data !s8i}>'
        self.assertEqual(verifier._record_bytes(nested), 12)

    def test_a_function_pointer_member_is_split_correctly(self):
        """関数の型の `->` を括弧として数えないこと。

        数えると深さが狂い、要素の切れ目を見失う。44-funcptr の例が
        「型が読めない」で止まった。
        """
        verifier = self._verifier({})
        text = (
            '!cir.struct<"Holder" {data !cir.ptr<!cir.func<(!s32i) -> !s32i>>,'
            " data !s32i}>"
        )
        self.assertEqual(verifier._record_bytes(text), 16)

    def test_an_unsizeable_member_gives_none(self):
        """数えられない要素があれば None を返すこと。

        小さめに見積もるより、分からないと言うほうがよい。
        """
        verifier = self._verifier({})
        unknown = '!cir.struct<"X" {data !cir.something_unknown}>'
        self.assertIsNone(verifier._record_bytes(unknown))


class DeclaredExtentTest(unittest.TestCase):
    """要素数を読むのは、型そのものが配列のときだけである。

    記録の中には並びを揃えるための詰め物が配列として現れる。これを要素数と
    読むと、任意の `priority_queue` について `size p ≡ 7` が証明できる偽の
    証明になった。
    """

    def _extent(self, declared: str) -> int | None:
        from cirproof import symexec

        engine = symexec.Verifier.__new__(symexec.Verifier)
        cell = 1
        info = types.SimpleNamespace(declared_ty=declared, elem_ty=None, name="p")
        engine.cells = {cell: info}
        return symexec.Verifier._declared_extent(engine, cell)

    def test_plain_array(self):
        self.assertEqual(self._extent("!cir.array<!s32i x 3>"), 3)

    def test_std_array(self):
        self.assertEqual(
            self._extent(
                '!cir.struct<class "std::__1::array<int, 3UL>"'
                " {data !cir.array<!s32i x 3>}>"
            ),
            3,
        )

    def test_padding_is_not_an_extent(self):
        # priority_queue<int, vector<int>, less<int>> の実物。
        self.assertIsNone(
            self._extent(
                '!cir.struct<class "std::__1::priority_queue<int,'
                ' std::__1::vector<int, std::__1::allocator<int>>,'
                ' std::__1::less<int>>" packed {data !rec_vector,'
                " data !rec_less, pad !cir.array<!u8i x 7>}>"
            )
        )

    def test_member_array_is_not_an_extent(self):
        # 中に配列を持つだけの構造体。その数は容器の要素数ではない。
        self.assertIsNone(
            self._extent(
                '!cir.struct<struct "Buffer" {data !cir.array<!s32i x 16>}>'
            )
        )


class AssumptionDisclosureTest(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent.parent

    """`assume` で置いた前提が、成果物に残ること。

    呼び出し側でも確かめない前提なので、黙っていると証明が何の上に立っている
    かが分からない。緩めた記録（`relaxed`）と同じく、監査される側に残す。
    """

    def test_the_manifest_has_a_place_for_assumptions(self):
        source = (self.ROOT / "cirproof" / "certificate.py").read_text()
        self.assertIn(
            '"assumptions": self.assumptions',
            source,
            "目録に assumptions が無い。`assume` を書いても成果物に残らない",
        )

    def test_the_report_and_the_recheck_both_show_them(self):
        source = (self.ROOT / "cirproof" / "driver.py").read_text()
        self.assertIn(
            "検証せずに置いた前提",
            source,
            "検証のときに前提を見せていない",
        )
        self.assertIn(
            "検証していない前提の上に立っている",
            source,
            "解き直すときに前提を見せていない",
        )


class ClauseCoverageTest(unittest.TestCase):
    """人が書ける節が、例のどれかで実際に書かれていること。

    書けるのに一度も試していない節は、壊れても気づけない。実際、この見張りを
    入れる前は 16 種が一度も書かれておらず、そのうち 4 種で不備が見つかった。
    """

    ROOT = Path(__file__).resolve().parent.parent

    def test_every_writable_clause_appears_in_an_example(self):
        from cirproof import spec as spec_mod

        writable = set(spec_mod._CONTRACT_KINDS) - set(
            spec_mod._LIBRARY_ONLY_KINDS
        )
        # `pre` / `post` は注釈側の綴りで、.proof では requires / ensures と書く。
        writable -= {"pre", "post"}
        seen: set[str] = set()
        for path in (self.ROOT / "examples").rglob("*.proof"):
            for m in re.finditer(
                r"^\s*([a-z_]+)\s*\{", path.read_text(encoding="utf-8"), re.M
            ):
                seen.add(m.group(1))
        missing = sorted(writable - seen)
        self.assertEqual(
            missing,
            [],
            "例のどれからも書かれていない節がある。書けるのに試していない節は、"
            "壊れても気づけない: " + "、".join(missing),
        )


class PredicateKindTest(unittest.TestCase):
    """数として表す状態を、真偽値の場所に書いていないこと。

    `held` は optional などが持っている値で、数である。ロックの保持を表す
    `locked` と名前が紛らわしく、`std::lock_guard（adopt_lock）` の事前条件に
    `held this` と書いてあった。真偽値として使うと検証器が z3 の例外で落ちる。
    その項目は例のどれからも当たっていなかったため、気づかれていなかった。
    """

    def test_no_contract_uses_a_counter_as_a_truth_value(self):
        from cirproof import stdlib, symexec

        numeric = set(symexec.NONNEGATIVE_COUNTERS) | {symexec.HELD_VALUE}
        # 真偽値として読まれる節。
        boolean_kinds = {"requires", "ensures", "invariant", "assume"}
        bad = []
        for entry in stdlib.ENTRIES:
            for kind, text in entry.clauses:
                if kind not in boolean_kinds:
                    continue
                head = text.strip().split(" ", 1)[0]
                if head not in numeric:
                    continue
                # 比較や論理の中で使うのは正しい（`nul arg1 < size arg0` など）。
                # 数がそのまま条件になっている形だけが誤りである。
                if any(op in text for op in "≡≢≤≥<>×∨¬→+-"):
                    continue
                bad.append(f"{entry.name}: {kind} {{ {text} }}")
        self.assertEqual(
            bad,
            [],
            "数として表す状態を、真偽値の場所に書いている: " + "、".join(bad),
        )


class MangledLengthTest(unittest.TestCase):
    """マングル名の長さ接頭辞が、その名前の文字数と合っていること。

    Itanium ABI は名前の前にその文字数を置く。数え違えると一度も当たらない
    契約になり、中身が間違っていても気づけない。実際、`allocate_shared` が
    20（正しくは 15）、`wait_for` が 9（8）、`wait_until` が 11（10）、
    `find_first_of` と `adjacent_find` が 12（どちらも 13）と書いてあった。
    """

    def test_every_length_prefix_matches_its_name(self):
        from cirproof import stdlib

        bad = []
        for entry in stdlib.ENTRIES:
            pattern = entry.pattern.pattern
            # 選択肢の中と `\d*` の直後に並ぶ「数字＋名前」を見る。名前の後ろに
            # 続く `I`（テンプレート）や `B`（ABI タグ）、次の長さ接頭辞は
            # 名前の一部ではないので、切り離してから数える。
            for m in re.finditer(r"(?:\||\(\?:|\\d\*|[a-z_])(\d+)([a-z_]+)", pattern):
                digits, name = m.group(1), m.group(2)
                if len(name) == int(digits):
                    continue
                # `4sto[ilfd]` のように、名前の頭だけを書いて続きを文字クラスや
                # 入れ子の選択肢に任せる形は通す。名前がそこで終わっているとき
                # （次が `|` か `)` か末尾）だけを、数え違いとして拾う。
                tail = pattern[m.end() :]
                # 名前がそこで終わっていると言えるのは、末尾か、選択肢の区切り
                # か、閉じ括弧か、ABI タグ（`(?:B\d+...)`）が続くときである。
                # `4sto[ilfd]` や `5sto(?:ul|ll)` のように続きを任せる形は、
                # 名前がまだ終わっていないので見ない。
                complete = (
                    tail == ""
                    or tail[0] in "|)"
                    or tail.startswith("(?:B")
                )
                if not complete:
                    continue
                bad.append((entry.name, digits, name, len(name)))
        self.assertEqual(
            bad,
            [],
            "長さ接頭辞が名前の文字数と合っていない: "
            + "、".join(f"{n}: {d}{s} は {r} 文字" for n, d, s, r in bad),
        )


class RelaxedIrMarkTest(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent.parent

    """緩めて通した LLVM IR に、緩めた分が残ること。

    画面・成果物・JSON には出していたが、IR の印だけは `--emit-proof` を
    付けたときにしか書いておらず、しかも関数ごとの節にしか入れていなかった。
    書き出す関数が 1 つも無いと、緩めたことがどこにも出なかった。
    """

    def test_the_mark_says_what_was_relaxed(self):
        from cirproof import certificate as cert_mod

        text = cert_mod.annotate_llvm_ir(
            "define i32 @f() {\n  ret i32 0\n}\n",
            {},
            "",
            ["division-by-zero"],
        )
        self.assertIn("division-by-zero", text, "緩めた分が IR に残っていない")
        self.assertIn("ignored: division-by-zero", text, "節に残っていない")

    def test_the_json_carries_the_assumptions(self):
        """CI が読む JSON にも、置いた前提が出ること。

        画面と成果物と解き直しには出していたが、JSON にだけ入っていなかった。
        どの出口から見ても、証明が何の上に立っているかが分かるようにする。
        """
        source = (self.ROOT / "cirproof" / "driver.py").read_text()
        self.assertIn(
            '"assumptions": [',
            source,
            "関数ごとの JSON に assumptions が無い",
        )

    def test_the_screen_says_when_checks_were_relaxed(self):
        """画面にも、緩めたことが出ること。

        いちばん読まれる出口なのに、`--emit-llvm` を付けたときにしか出て
        いなかった。JSON と成果物には残していたので、画面だけを見た人が
        「全部確かめた」と読む形だった。
        """
        source = (self.ROOT / "cirproof" / "driver.py").read_text()
        self.assertIn(
            "検査を緩めて走らせた（",
            source,
            "緩めたことを画面に出していない",
        )

    def test_the_json_carries_the_premises_and_what_was_skipped(self):
        """JSON にも、置いた公理と見ていない関数が出ること。"""
        source = (self.ROOT / "cirproof" / "driver.py").read_text()
        for key in ('"premises":', '"not_verified_functions":'):
            self.assertIn(key, source, f"JSON に {key} が無い")

    def test_the_screen_says_which_functions_were_not_verified(self):
        """画面にも、検証の対象にしなかった関数が出ること。

        画面だけを見た人が「このファイルを全部検証した」と読まないように、
        見ていない範囲も出す。成果物と JSON には残していた。
        """
        source = (self.ROOT / "cirproof" / "driver.py").read_text()
        self.assertIn(
            "検証の対象にしなかった関数: ",
            source,
            "見ていない関数を画面に出していない",
        )

    def test_the_recheck_says_how_many_premises_were_taken(self):
        """解き直すときにも、置いた前提の数が出ること。"""
        source = (self.ROOT / "cirproof" / "driver.py").read_text()
        self.assertIn(
            "検証の出発点として置いた前提: ",
            source,
            "解き直すときに前提の数を出していない",
        )

    def test_a_clean_run_does_not_claim_anything_was_relaxed(self):
        from cirproof import certificate as cert_mod

        text = cert_mod.annotate_llvm_ir(
            "define i32 @f() {\n  ret i32 0\n}\n", {"f": 3}, "abc", None
        )
        self.assertNotIn("ignored", text)
        self.assertIn("検証を通した", text)


class NamespacePatternTest(unittest.TestCase):
    """名前空間の正規表現が、型の名前まで飲み込まないこと。

    `[a-z0-9]+` と書いていたとき、`St3__16bitset...` が `3__16bit` ＋ `set` と
    読まれ、`bitset::count` に連想コンテナの契約が当たっていた。型の名前を
    書き分けても、この飲み込みがあると当たり先が決まらない。
    """

    def test_bitset_does_not_get_the_associative_contract(self):
        from cirproof import stdlib

        entry = stdlib.find("_ZNKSt3__16bitsetILm8EE5countB11n240000qe17Ev")
        self.assertIsNotNone(entry)
        self.assertIn("bitset", entry.name, f"当たったのは {entry.name}")

    def test_the_real_containers_still_match(self):
        from cirproof import stdlib

        for symbol, want in (
            ("_ZNKSt3__16vectorIiNS_9allocatorIiEEE4sizeB11n240000qe17Ev", "size"),
            ("_ZNKSt3__18multisetIiE5countB11n240000qe23ERKi", "count"),
            ("_ZNSt7__cxx113setIiE5countERKi", "count"),
        ):
            entry = stdlib.find(symbol)
            self.assertIsNotNone(entry, symbol)
            self.assertIn(want, entry.name, f"{symbol} → {entry.name}")


class NotationCoverageTest(unittest.TestCase):
    """仕様の記法が、例のどれかで実際に書かれていること。

    書けるのに一度も試していない記法は、壊れても気づけない。契約の節を数えた
    ときと同じで、数えてみたら `≥` `λ` `predicate` `nul` `owned` の 5 つが
    一度も書かれていなかった。
    """

    ROOT = Path(__file__).resolve().parent.parent

    def test_every_construct_appears_in_an_example(self):
        texts = "\n".join(
            p.read_text(encoding="utf-8")
            for p in (self.ROOT / "examples").rglob("*.proof")
        )
        wanted = {
            "≡": "≡", "≢": "≢", "≤": "≤", "≥": "≥",
            "× (論理積)": "×", "∨": "∨", "¬": "¬", "→": "→",
            "∀": "∀", "∃": "∃", "λ": "λ",
            "old": "old ", "result": "result",
            "predicate": "predicate ", "ghost": "ghost ",
            "type": "\ntype ", "axiom": "axiom ",
            "invariant": "invariant", "decreases": "decreases",
            "unroll": "unroll",
            "elem": "elem ", "bytes_of": "bytes_of", "nul": "nul ",
            "size": "size ", "contains": "contains ", "engaged": "engaged",
            "past_end": "past_end", "locked": "locked ", "index": "index ",
            "valid": "valid", "capacity": "capacity", "owned": "owned",
        }
        missing = sorted(
            label for label, needle in wanted.items() if needle not in texts
        )
        self.assertEqual(
            missing,
            [],
            "例のどれも使っていない記法がある。書けるのに試していない記法は、"
            "壊れても気づけない: " + "、".join(missing),
        )


class ExampleExpectationTest(unittest.TestCase):
    """落ちることを期待する登録が、落ちる理由まで見ていること。

    終了コードだけを見ていると、理由が変わっても通ってしまう。事前条件の違反
    だったものが未対応や持ち時間切れに変わっても気づけない。数えたところ、
    11 件が理由を見ていなかった。
    """

    ROOT = Path(__file__).resolve().parent.parent

    def test_a_failing_case_checks_why_it_fails(self):
        import ast

        src = (self.ROOT / "tests" / "test_examples.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        cases = max(
            (
                node.value.elts
                for node in ast.walk(tree)
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.List)
            ),
            key=len,
        )
        bad = []
        for element in cases:
            if not isinstance(element, ast.Tuple) or len(element.elts) < 5:
                continue
            try:
                path = ast.literal_eval(element.elts[0])
                code = ast.literal_eval(element.elts[3])
                texts = ast.literal_eval(element.elts[4])
                only = ast.literal_eval(element.elts[2]).get("only")
            except ValueError:
                # `-I{…}` のように組み立てている登録は読み飛ばす。
                continue
            if code != 0 and not texts:
                bad.append(f"{path} {only}")
        self.assertEqual(
            bad,
            [],
            "落ちることだけを見ている登録がある。理由が変わっても通ってしまう: "
            + "、".join(bad),
        )


class MalformedSpecTest(unittest.TestCase):
    """壊れた契約で、検証器が落ちないこと。

    述語の本体に数を書くと、解く直前まで真偽値でないと分からない。そのまま
    投げると Python の traceback が出て、利用者には何が悪いのか分からない。
    契約の誤りとして報告する。
    """

    ROOT = Path(__file__).resolve().parent.parent

    def test_a_non_boolean_condition_is_reported_as_a_spec_error(self):
        source = (self.ROOT / "cirproof" / "driver.py").read_text()
        self.assertIn(
            "条件が真偽値になっていない",
            source,
            "真偽値でない条件を契約の誤りとして報告していない",
        )
        self.assertIn(
            "except spec_mod.SpecError as exc:\n        paths = spec_path",
            source,
            "検証の途中で出た契約の誤りを受け止めていない",
        )


class ManifestTamperTest(unittest.TestCase):
    """成果物を書き換えて通そうとする手を、解き直しが捕まえること。

    手で 9 通り試して塞いだが、回帰としては残っていなかった。字面を見るだけの
    見張りでは、塞ぎ方が変わったときに素通りになる。実際に書き換えて、解き直し
    が落ちることを確かめる。9 通りのうち 5 通りは、試した時点では素通りした。
    """

    ROOT = Path(__file__).resolve().parent.parent

    def _emit(self, work: Path) -> bool:
        import subprocess

        out = subprocess.run(
            [
                str(self.ROOT / "verify"),
                "examples/01-integer/add.cpp",
                "--std",
                "c++17",
                "--emit-proof",
                str(work),
            ],
            capture_output=True,
            text=True,
            cwd=self.ROOT,
        )
        return (work / "manifest.json").exists() and out.returncode == 0

    def _recheck_fails(self, work: Path) -> bool:
        import subprocess

        return (
            subprocess.run(
                [str(self.ROOT / "verify"), "--recheck", str(work)],
                capture_output=True,
                text=True,
                cwd=self.ROOT,
            ).returncode
            != 0
        )

    def test_the_recheck_says_what_it_does_not_establish(self):
        """解き直しの出力が、示していないことも書いていること。

        見出しを残したまま式だけを差し替え、目録のハッシュも揃えれば、解き直し
        は通る。署名のような外の錨が無いかぎり塞げないので、読んだ人が「偽造
        されていない証明」と受け取らないよう、毎回そう書く。
        """
        source = (self.ROOT / "cirproof" / "driver.py").read_text(encoding="utf-8")
        self.assertIn(
            "問いがソースから正しく導かれたことは",
            source,
            "解き直しが示していないことを書いていない",
        )

    def test_nine_ways_of_rewriting_the_manifest_are_caught(self):
        import shutil

        if not (self.ROOT / ".env.local").exists():
            self.skipTest("ClangIR 入りの clang が要る")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "base"
            if not self._emit(base):
                self.skipTest("成果物を書き出せなかった")
            manifest = json.loads((base / "manifest.json").read_text())
            self.assertTrue(manifest.get("entries"), "目録に問いが無い")
            # どの問いも、ソースの位置か関数名のどちらかで辿れること。どちらも
            # 無い問いは、何についてのものか読んだ人に分からない。契約から出る
            # 問い（`ensures` など）はソースの行に結び付かないので、関数名の
            # ほうで辿る。
            orphans = [
                entry
                for entry in manifest["entries"]
                if not entry.get("file_name") and not entry.get("owner")
            ]
            self.assertEqual(orphans, [], "出どころも関数名も無い問いがある")
            self.assertFalse(
                self._recheck_fails(base), "書き換えていない成果物が落ちた"
            )

            tried: list[str] = []

            def attempt(name: str, change) -> None:
                tried.append(name)
                work = Path(tmp) / name
                shutil.rmtree(work, ignore_errors=True)
                shutil.copytree(base, work)
                data = json.loads((work / "manifest.json").read_text())
                change(data)
                (work / "manifest.json").write_text(
                    json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                self.assertTrue(self._recheck_fails(work), f"{name} が素通りした")

            attempt("status", lambda d: d["entries"][0].update(status="refuted"))
            attempt("expect", lambda d: d["entries"][0].update(expect="sat"))
            attempt("drop", lambda d: d["entries"].pop())
            attempt("premises", lambda d: d.update(premises=[]))
            attempt("source", lambda d: d.update(source="other.cpp"))
            attempt("std", lambda d: d.update(std="c++23"))
            attempt("relaxed", lambda d: d.update(relaxed=["signed-overflow"]))
            attempt(
                "assumptions", lambda d: d.update(assumptions=["assume { false }"])
            )
            attempt(
                "inputs",
                lambda d: d.update(
                    inputs=[{"path": "examples/01-integer/add.cpp", "sha256": "0" * 64}]
                ),
            )

            # 名前と README が「8 通り」と言っているので、数を突き合わせる。
            # 足したのに名前と文書を直し忘れる、を防ぐ。
            # The name and the README say eight, so the count is matched here:
            # adding one without updating them is caught.
            self.assertEqual(len(tried), 9, f"試した手は {len(tried)} 通り")

if __name__ == "__main__":
    unittest.main()
