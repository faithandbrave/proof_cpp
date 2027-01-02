"""examples/ の各例が期待どおりの結果になることを確かめる回帰テスト。

    .venv/bin/python -m tests.test_examples
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from cirproof.driver import DEFAULT_CLANG, verify_file
from cirproof.driver import main as driver_main

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
CLANG = DEFAULT_CLANG

# (ソース, 言語バージョン, 追加引数, 期待する終了コード, 出力に含まれるべき文字列)
CASES = [
    # 浮動小数点は、同じプロセスで式が溜まると求解が遅くなるので先に回す。
    # 浮動小数点が NaN にならないこと。
    (
        "14-float/nan.cpp",
        "c++17",
        {
            "only": ["divide_guarded", "product", "is_nan", "extended_sum"],
            "timeout_ms": 180000,
        },
        0,
        ["証明できた"],
    ),
    (
        "14-float/nan.cpp",
        "c++17",
        {"only": ["divide", "difference"], "timeout_ms": 180000},
        1,
        ["事後条件 `¬ isnan result`"],
    ),
    (
        "14-float/nan.cpp",
        "c++17",
        {"only": ["difference"], "check_nan": True, "check_all": True, "timeout_ms": 180000},
        1,
        ["浮動小数点の減算の結果が NaN になる", "∞"],
    ),
    # 例外を投げないと宣言した関数。
    (
        "15-exception/noexcept.cpp",
        "c++17",
        {"only": ["checked_value", "checked_at"]},
        0,
        ["証明できた"],
    ),
    # 投げうる関数の事後条件。`throw` で抜けた経路には課さないので、正常系の
    # 約束だけが証明義務になる（投げた先は検証していないという注記が付く）。
    (
        "15-exception/noexcept.cpp",
        "c++17",
        {"only": ["positive_or_throw"]},
        1,
        ["事後条件: 1 件", "`throw` から先"],
    ),
    # 参照で受ける catch。どの catch が当たるかは見ていないので、反例ではなく
    # 「確かめていない」として報告する（捕まえている形まで咎めない）。
    (
        "15-exception/noexcept.cpp",
        "c++17",
        {"only": ["fallback_on_throw"]},
        1,
        ["どの catch が当たるかを見ていない"],
    ),
    # catch 節の中も検証する。投げうる呼び出しの直前の状態から入るので、
    # どちらの経路でも事後条件が成り立つことと、そこで握っていた資源が見える。
    (
        "15-exception/noexcept.cpp",
        "c++17",
        {
            "only": [
                "caught_value",
                "recovered",
                "released_in_catch",
                "caught_from_callee",
            ]
        },
        0,
        ["事後条件: 2 件"],
    ),
    (
        "15-exception/noexcept.cpp",
        "c++17",
        {"only": ["acquire_in_try"]},
        1,
        ["資源の解放忘れ", "return -2;"],
    ),
    # 呼び出し先が投げるまでに書き換えたかもしれない先は、未知に戻す。
    # 戻さないと、書き換えられたのに変わっていないことにして証明してしまう。
    (
        "15-exception/noexcept.cpp",
        "c++17",
        {"only": ["value_after_throw"]},
        1,
        ["事後条件 `result ≡ 1 ∨ result ≡ 0`"],
    ),
    (
        "15-exception/noexcept.cpp",
        "c++17",
        {"only": ["divide_in_catch"]},
        1,
        ["0 による除算", "noexcept.cpp:84"],
    ),
    # 例外が飛ぶ経路での資源漏れ。報告は抜けた場所である `throw` を指す。
    (
        "15-exception/noexcept.cpp",
        "c++17",
        {"only": ["leak_on_throw"]},
        1,
        ["資源の解放忘れ", "throw std::runtime_error"],
    ),
    (
        "15-exception/noexcept.cpp",
        "c++17",
        {"only": ["freed_before_throw"]},
        1,
        ["検証条件: 0 件", "`throw` から先"],
    ),
    (
        "15-exception/noexcept.cpp",
        "c++17",
        {"only": ["unchecked_value", "unchecked_at"]},
        1,
        [
            "投げないと宣言した関数から例外が出ていく",
            "`std::optional::value` が例外を投げる条件",
            "`std::vector::at` が例外を投げる条件",
        ],
    ),
    # 構造体のメンバごとの追跡。
    (
        "16-struct/member.cpp",
        "c++17",
        {
            "only": ["fully_initialised", "from_reference", "sum_members"],
            "check_all": True,
        },
        0,
        ["証明できた"],
    ),
    (
        "16-struct/member.cpp",
        "c++17",
        {"only": ["partly_initialised", "member_of_local"], "check_all": True},
        1,
        ["不定値の読み出し", "ポインタを返している"],
    ),
    # ポインタで渡された領域の境界。
    ("17-buffer/bounds.cpp", "c++17", {"only": ["checked", "fill"]}, 0, ["全正当性"]),
    (
        "17-buffer/bounds.cpp",
        "c++17",
        {"only": ["unchecked", "fill_off_by_one"]},
        1,
        ["範囲外アクセス（要素数 契約の `size`）", "a.size = 0"],
    ),
    # C の確保関数は null を返しうる。
    ("18-cmemory/malloc.cpp", "c++17", {"only": ["checked"]}, 0, ["証明できた"]),
    (
        "18-cmemory/malloc.cpp",
        "c++17",
        {"only": ["realloc_keeps_on_failure"]},
        0,
        ["証明できた"],
    ),
    # realloc は成功したときだけ解放する。片方に決めると、失敗したときの
    # 漏れか、成功したあとの解放済みアクセスのどちらかを見逃す。
    (
        "18-cmemory/malloc.cpp",
        "c++17",
        {"only": ["realloc_loses_on_failure"]},
        1,
        ["資源の解放忘れ"],
    ),
    (
        "18-cmemory/malloc.cpp",
        "c++17",
        {"only": ["unchecked", "leaked_on_error", "mismatched"]},
        1,
        [
            "null ポインタの参照外し",
            "malloc() の戻り値 = nullptr",
            "確保した記憶域を解放しないまま",
            "確保と解放の対応が違う",
        ],
    ),
    # switch 文。
    (
        "19-switch/dispatch.cpp",
        "c++17",
        {"only": ["with_default", "falls_through"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "19-switch/dispatch.cpp",
        "c++17",
        {"only": ["without_default"], "check_all": True},
        1,
        ["0 による除算"],
    ),
    ("01-integer/add.cpp", "c++17", {}, 0, ["証明できた"]),
    ("01-integer/abs.cpp", "c++17", {}, 0, ["証明できた"]),
    ("01-integer/max2.cpp", "c++17", {}, 0, ["証明できた"]),
    ("01-integer/divide.cpp", "c++17", {}, 0, ["証明できた"]),
    ("01-integer/add_short.cpp", "c++17", {}, 0, ["証明できた"]),
    (
        "03-array/at.cpp",
        "c++17",
        {"only": ["at", "initialised", "cell", "from_row", "in_row"]},
        0,
        ["証明できた"],
    ),
    # 多次元配列。内側の寸法を越えた添字は、平らに見れば記憶域の中でも反例。
    (
        "03-array/at.cpp",
        "c++17",
        {"only": ["spills"]},
        1,
        ["範囲外アクセス"],
    ),
    # 次元をまたいだポインタ演算。平らにした記憶域の端ではなく内側の配列で切れる。
    (
        "03-array/at.cpp",
        "c++17",
        {"only": ["across_rows"]},
        1,
        ["内側の配列（要素数 3）の外を読み書きしている"],
    ),
    (
        "02-loop/sum_to.cpp",
        "c++17",
        {},
        0,
        ["ループ不変条件（保存）", "証明できた", "全正当性"],
    ),
    ("05-contract/contract_in_source.cpp", "c++17", {}, 0, ["ソース内の契約", "証明できた"]),
    # 左シフトは C++17 では未定義動作、C++20 以降は定義された動作。
    (
        "07-resource/unique.cpp",
        "c++23",
        {
            "only": [
                "made",
                "made_negative",
                "moved",
                "after_reset_with",
                "handed_over",
            ]
        },
        0,
        ["証明できた"],
    ),
    # 空にしたあとの参照外し。旗を推測していると見逃す。
    (
        "07-resource/unique.cpp",
        "c++23",
        {"only": ["after_reset"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # release() したあとの参照外しと、受け取ったまま解放していない形。
    (
        "07-resource/unique.cpp",
        "c++23",
        {"only": ["after_release"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "07-resource/unique.cpp",
        "c++23",
        {"only": ["released_and_leaked"]},
        1,
        ["資源の解放忘れ"],
    ),
    (
        "09-optional/optional.cpp",
        "c++23",
        {
            "only": [
                "kept",
                "kept_negative",
                "reassigned",
                "held_or",
                "empty_or",
                "self_assign",
                "after_swap",
                "after_std_swap",
                "copy_into",
                "empty_after_reset",
            ]
        },
        0,
        ["証明できた"],
    ),
    # 空になった optional の参照外し。古い状態が残っていると見逃す。
    (
        "09-optional/optional.cpp",
        "c++23",
        {"only": ["from_empty"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # 長さ接頭つきのバイト列。残りを確かめる版は全正当性で証明でき、
    # 確かめない版は範囲外として捕まる。実務で境界の誤りがいちばん出る形。
    # 分からないものを分からないまま置けているかの見張り。どれも証明できないのが
    # 正しい。一度は (3)(4) を証明できるようにしてしまい、取り消した。
    # 到達不能と言ったところへの到達。経路を閉じてあれば通る。
    (
        "62-unreachable/paths.cpp",
        "c++17",
        {"only": ["unguarded"]},
        1,
        ["到達不能コードへの到達"],
    ),
    (
        "62-unreachable/paths.cpp",
        "c++17",
        {"only": ["guarded", "covered"]},
        0,
        ["証明できた"],
    ),
    # 範囲外のオブジェクトへの仮想呼び出し。vptr を読むところで範囲を見る。
    (
        "42-virtual/shape.cpp",
        "c++17",
        {"only": ["call_within_range", "Counted::value", "Doubled::value"]},
        0,
        ["証明できた"],
    ),
    (
        "42-virtual/shape.cpp",
        "c++17",
        {"only": ["call_past_the_end"]},
        1,
        ["範囲外"],
    ),
    # 構造体のポインタを歩いたときの範囲。メンバを取り出すところで見る。
    (
        "04-pointer/struct_stride.cpp",
        "c++17",
        {"only": ["within_range", "copy_within_range"]},
        0,
        ["証明できた"],
    ),
    (
        "04-pointer/struct_stride.cpp",
        "c++17",
        {"only": ["past_the_end"]},
        1,
        ["範囲外"],
    ),
    (
        "04-pointer/struct_stride.cpp",
        "c++17",
        {"only": ["past_the_end_by_subscript"]},
        1,
        ["範囲外"],
    ),
    (
        "04-pointer/struct_stride.cpp",
        "c++17",
        {"only": ["copy_past_the_end"]},
        1,
        ["範囲外"],
    ),
    # 止まるまでに見つかった未定義動作も出す。捨てると「未対応」しか出ない。
    (
        "12-undefined/patterns.cpp",
        "c++17",
        {"only": ["lock_through_null"]},
        1,
        ["止まるまでに", "反例"],
    ),
    # 乗算のつもりで `×` を書いた契約。記法の取り違えとして止まる。
    (
        "84-notation/constructs.cpp",
        "c++17",
        {"only": ["six_by_multiplication"]},
        1,
        ["`×` は論理積で、乗算は `*` と書く"],
    ),
    # 宣言だけの型。大きさが分からないと、理由つきで報告する。
    (
        "18-cmemory/memset.cpp",
        "c++17",
        {"only": ["wipe_opaque"]},
        1,
        ["この翻訳単位で定義されていない"],
    ),
    # 対を取るアルゴリズムは、両方が同じ列から来ていること。
    (
        "50-range/algorithm.cpp",
        "c++17",
        {
            "only": [
                "count_positive",
                "fill_in_order",
                "select_median",
                "holds_value",
                "contains_all",
                "swap_across_two",
                "merge_into",
                "has_subsequence",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "50-range/algorithm.cpp",
        "c++17",
        {"only": ["count_across_two"]},
        1,
        ["別々の列から取ったイテレータ"],
    ),
    (
        "50-range/algorithm.cpp",
        "c++17",
        {"only": ["holds_across_two"]},
        1,
        ["別々の列から取ったイテレータ"],
    ),
    (
        "50-range/algorithm.cpp",
        "c++17",
        {"only": ["contains_all_second_mixed"]},
        1,
        ["別々の列から取ったイテレータ"],
    ),
    (
        "50-range/algorithm.cpp",
        "c++17",
        {"only": ["has_subsequence_mixed"]},
        1,
        ["別々の列から取ったイテレータ"],
    ),
    # 正しい使い方が咎められないこと。反例が出たら負けである。
    (
        "90-ordering/violating.cpp",
        "c++20",
        {"only": ["both_ways<Evil>"]},
        1,
        ["事後条件"],
    ),
    (
        "90-ordering/violating.cpp",
        "c++20",
        {"only": ["self_compare<AlwaysTrue>"]},
        1,
        ["事後条件"],
    ),
    (
        "90-ordering/equivalence.cpp",
        "c++20",
        {"only": ["same_as_self<std::equal_to<int>>"]},
        0,
        ["すべて成立した", "[concept.equiv]/2"],
    ),
    (
        "90-ordering/equivalence.cpp",
        "c++20",
        {"only": ["forward_implies_back<std::equal_to<int>>"]},
        0,
        ["すべて成立した"],
    ),
    (
        "90-ordering/equivalence.cpp",
        "c++20",
        {"only": ["chains<std::equal_to<int>>"]},
        0,
        ["すべて成立した"],
    ),
    (
        "90-ordering/comparator.cpp",
        "c++20",
        {"only": ["equivalence_chains<std::less<int>>"]},
        0,
        ["すべて成立した"],
    ),
    (
        "90-ordering/comparator.cpp",
        "c++20",
        {"only": ["never_less_than_self<std::less<int>>"]},
        0,
        ["証明できた", "すべて成立した"],
    ),
    (
        "90-ordering/comparator.cpp",
        "c++20",
        {"only": ["never_both_ways<std::less<int>>"]},
        0,
        ["すべて成立した",
         # 仮定であることと、規格のどこに書いてあるかが出ること。
         "[仮定]", "[concept.strictweakorder]/2", "狭義弱順序である",
         "引数を書き換えないものとして扱う"],
    ),
    (
        "89-concept/constrained.cpp",
        "c++20",
        {"all": True},
        0,
        ["twice<int>", "negate_it<int>", "sum_all<int, int, int>"],
    ),
    (
        "88-lambda/capture.cpp",
        "c++17",
        {"only": ["add_one", "uses_named", "ignores_result",
                  "writes_through", "uses_result", "uses_capture"]},
        0,
        ["証明できた"],
    ),
    (
        "88-lambda/capture.cpp",
        "c++17",
        {"only": ["no_contract"]},
        1,
        ["ラムダ自身に契約を書くこと",
         "_ZZ11no_contractiENK3$_0clEi (self : closure"],
    ),
    (
        "87-correct/uses.cpp",
        "c++17",
        {
            "only": [
                "clear_sequence",
                "optional_starts_empty",
                "shared_starts_empty",
                "unique_starts_empty",
                "stack_size",
                "find_letter",
                "any_as_int",
                "third_bit",
                "five_milliseconds",
                "callable_starts_empty",
                "first_of",
                "erase_one",
                "queue_back",
                "stack_pop",
                "wait_a_moment",
                "built_from_nullopt",
                "build_four",
            ]
        },
        0,
        ["証明できた"],
    ),
    # 本体に書いた `proof_assume` も、証明せずに置いた前提である。CI が読む
    # JSON に出ないと、何の上に立った証明かが分からない。
    (
        "23-assert/scaffold.cpp",
        "c++17",
        {"only": ["from_trusted_source"], "check_all": True,
         "extra_args": ["-Iinclude"]},
        1,
        ["`proof_assume` を、証明せずに仮定として使った"],
    ),
    # C++26 では不定値の読み出しがエラー性動作になる。種別が版で変わるので、
    # その版でも走らせないと `erroneous-read` が一度も立たない。
    (
        "12-undefined/patterns.cpp",
        "c++26",
        {"only": ["uninitialized"], "check_all": True},
        1,
        ["エラー性動作: 不定値の読み出し"],
    ),
    # 呼び出し調整の中継（thunk）は、何のための中継かを添える。利用者の書いた
    # 関数ではないので、名前だけでは分からない。
    (
        "42-virtual/shape.cpp",
        "c++23",
        {"check_all": True},
        1,
        ["呼び出し調整のための中継（thunk）", "行き先: Scaled::read"],
    ),
    # 成り立たない補題は、以後の関数で仮定として使わない。
    (
        "37-ghost/summation.cpp",
        "c++17",
        {"check_all": True},
        1,
        ["この補題は仮定として使わない"],
    ),
    # `bytes_of` は大きさを読むだけで、決めない。`size` で縛れば通る。
    (
        "18-cmemory/memcpy.cpp",
        "c++17",
        {"only": ["copy_bounded_by_size"]},
        0,
        ["証明できた"],
    ),
    (
        "18-cmemory/memcpy.cpp",
        "c++17",
        {"only": ["copy_bounded_by_bytes_of"]},
        1,
        ["`bytes_of p` は大きさを読むだけで、決めない"],
    ),
    # `bitset::set(pos)` の範囲外は未定義動作ではなく例外。
    (
        "77-bitset/index.cpp",
        "c++17",
        {"only": ["set_within"]},
        0,
        ["証明できた"],
    ),
    (
        "77-bitset/index.cpp",
        "c++17",
        {"only": ["set_beyond"]},
        1,
        ["投げないと宣言した関数"],
    ),
    # コンテナのイテレータを渡す `copy_n`。指している列まで辿って測る。
    (
        "76-reach/counted.cpp",
        "c++17",
        {"only": ["copy_three_checked"]},
        0,
        ["証明できた"],
    ),
    (
        "76-reach/counted.cpp",
        "c++17",
        {"only": ["copy_three_unchecked"]},
        1,
        ["範囲外"],
    ),
    # `std::clamp` は `hi < lo` のとき動作が未定義（[alg.clamp]/2）。
    (
        "50-range/algorithm.cpp",
        "c++17",
        {"only": ["clamp_to_percent", "clamp_guarded"]},
        0,
        ["証明できた"],
    ),
    (
        "50-range/algorithm.cpp",
        "c++17",
        {"only": ["clamp_with_swapped_bounds"]},
        1,
        ["事前条件"],
    ),
    (
        "50-range/algorithm.cpp",
        "c++17",
        {"only": ["clamp_unchecked"]},
        1,
        ["事前条件"],
    ),
    # 共用体の大きさは要素の最大。合計で数えると、収まっていない長さを見逃す。
    (
        "40-union/variant_access.cpp",
        "c++17",
        {"only": ["fill_scalar_exactly"]},
        0,
        ["証明できた"],
    ),
    (
        "40-union/variant_access.cpp",
        "c++17",
        {"only": ["fill_scalar_too_far"]},
        1,
        ["範囲外"],
    ),
    # memset の長さが領域に収まっているか。詰め物を含めて数える。
    (
        "18-cmemory/memset.cpp",
        "c++17",
        {"only": ["fill_pairs_exactly", "fill_tagged_exactly"]},
        0,
        ["証明できた"],
    ),
    (
        "18-cmemory/memset.cpp",
        "c++17",
        {"only": ["fill_pairs_too_far"]},
        1,
        ["範囲外"],
    ),
    # 構造体まるごとの複写。コピー先の大きさは数えられるので、範囲外とは
    # 言わない（コピー元は外から来るので分からないと報告する）。
    (
        "18-cmemory/memcpy.cpp",
        "c++17",
        {"only": ["copy_whole_record"]},
        1,
        ["コピー元の大きさが分からない"],
    ),
    # `catch (...)` は捕まえ先が確かだが、catch の本体は実行する。
    (
        "15-exception/catch_all.cpp",
        "c++17",
        {"only": ["caught_by_all", "caught_inside"]},
        0,
        ["証明できた"],
    ),
    (
        "15-exception/catch_all.cpp",
        "c++17",
        {"only": ["rethrown"]},
        1,
        ["投げ"],
    ),
    (
        "15-exception/catch_all.cpp",
        "c++17",
        {"only": ["thrown_again"]},
        1,
        ["投げ"],
    ),
    (
        "15-exception/catch_all.cpp",
        "c++17",
        {"only": ["caught_by_type", "second_handler"]},
        0,
        ["証明できた"],
    ),
    (
        "15-exception/catch_all.cpp",
        "c++17",
        {"only": ["caught_by_base"]},
        0,
        ["証明できた"],
    ),
    (
        "15-exception/catch_all.cpp",
        "c++17",
        {"only": ["caught_by_other_type"]},
        1,
        ["どの catch が当たるか"],
    ),
    (
        "15-exception/catch_all.cpp",
        "c++17",
        {"only": ["typed_rethrow"]},
        1,
        ["投げ"],
    ),
    # 行き先の分からない関数ポインタを呼ぶと、知っていたことを捨てる。
    (
        "44-funcptr/dispatch.cpp",
        "c++17",
        {"only": ["written_without_call"]},
        0,
        ["証明できた"],
    ),
    (
        "44-funcptr/dispatch.cpp",
        "c++17",
        {"only": ["written_then_called"]},
        1,
        ["事後条件"],
    ),
    # 登録で確かめていなかった関数。いまの振る舞いを留める。
    (
        "18-cmemory/memcpy.cpp",
        "c++17",
        {"only": ["compare_fits"]},
        0,
        ["証明できた"],
    ),
    (
        "18-cmemory/memcpy.cpp",
        "c++17",
        {"only": ["compare_too_far"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "38-dependent/dependent.cpp",
        "c++17",
        {"extra_args": ["-Iinclude"], "only": ["element_at"]},
        0,
        ["証明できた"],
    ),
    (
        "24-quantifier/forall.cpp",
        "c++17",
        {"only": ["increment_all"], "check_all": True, "timeout_ms": 60000},
        0,
        ["検証条件: 15 件（証明 15 / 反例 0 / 不明 0）"],
    ),
    (
        "27-inference/effects.cpp",
        "c++17",
        {"only": ["append"]},
        1,
        ["事後条件"],
    ),
    (
        "29-class/stack.cpp",
        "c++17",
        {
            "only": [
                "Stack::full",
                "Stack::pop",
                "Stack::size",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "36-template/generic.cpp",
        "c++17",
        {
            "only": [
                "twice_int",
                "twice_long",
                "Ring<int, 4>::Ring",
                "Ring<int, 4>::size",
                "Ring<int, 4>::full",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "42-virtual/shape.cpp",
        "c++17",
        {
            "only": [
                "Reading::read",
                "Shape::area",
                "Sized::bytes",
                "Square::Square",
                "broken_area",
                "record_bytes",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "44-funcptr/dispatch.cpp",
        "c++17",
        {
            "only": [
                "Counter::get",
                "Counter::twice",
                "Tagged::kind",
                "add_one",
                "add_two",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "45-ctor/forgot.cpp",
        "c++17",
        {
            "only": [
                "Both::Both",
                "Both::sum",
                "Pair::Pair",
                "Pair::sum",
            ]
        },
        0,
        ["証明できた"],
    ),
    # 範囲 for では要素の値が使えない。落ちたときに手がかりを出す。
    (
        "86-hint/range_for.cpp",
        "c++17",
        {"only": ["total_by_index"]},
        0,
        ["全正当性"],
    ),
    (
        "86-hint/range_for.cpp",
        "c++17",
        {"only": ["total_by_range"]},
        1,
        ["要素の値と結びつかない"],
    ),
    # 既定のメンバ初期化子の値。契約を書けば使える。
    (
        "85-defaults/members.cpp",
        "c++17",
        {"only": ["with_contract", "assigned"]},
        0,
        ["証明できた"],
    ),
    (
        "85-defaults/members.cpp",
        "c++17",
        {"only": ["without_contract"]},
        1,
        ["オーバーフロー", "手がかり"],
    ),
    # 仕様の記法のうち、例のどれも使っていなかったもの。
    (
        "84-notation/constructs.cpp",
        "c++17",
        {
            "only": [
                "at_least",
                "doubled",
                "len_of",
                "sum_small",
                "takes",
            ]
        },
        0,
        ["証明できた", "全正当性"],
    ),
    # 終端の directory_iterator を参照外しする。未定義動作。
    (
        "83-filesystem/entries.cpp",
        "c++17",
        {"only": ["first_checked"]},
        0,
        ["証明できた"],
    ),
    (
        "83-filesystem/entries.cpp",
        "c++17",
        {"only": ["first_entry", "from_end"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # 照合していない smatch から取り出す。未定義動作。
    (
        "82-regex/ready.cpp",
        "c++17",
        {"only": ["from_matched", "from_searched", "from_checked"]},
        0,
        ["証明できた"],
    ),
    (
        "82-regex/ready.cpp",
        "c++17",
        {"only": ["from_unready", "from_unchecked"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # flat_map の鍵。map と同じ読み方でよい。
    (
        "81-flat/keys.cpp",
        "c++23",
        {"only": ["at_held", "holds", "insert_then_holds"]},
        0,
        ["証明できた"],
    ),
    (
        "81-flat/keys.cpp",
        "c++23",
        {"only": ["at_unknown"]},
        1,
        ["例外"],
    ),
    # 空の std::function を呼ぶ。投げるのであって未定義動作ではない。
    (
        "80-callable/empty.cpp",
        "c++17",
        {"only": ["call_set", "call_checked", "call_may_throw"]},
        0,
        ["証明できた"],
    ),
    (
        "80-callable/empty.cpp",
        "c++17",
        {"only": ["call_empty", "call_unchecked"]},
        1,
        ["例外"],
    ),
    # valarray の添字と initializer_list の要素数。
    (
        "79-valarray/index.cpp",
        "c++17",
        {"only": ["last_element", "size_of", "at_index", "count_of"]},
        0,
        ["証明できた"],
    ),
    (
        "79-valarray/index.cpp",
        "c++17",
        {"only": ["past_the_end", "at_unbounded"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "79-valarray/index.cpp",
        "c++17",
        {"only": ["sum_of"]},
        1,
        ["未初期化のポインタ"],
    ),
    # 探した結果の参照外し。イテレータでは捕まり、生のポインタでは捕まらない。
    (
        "78-found/past_end.cpp",
        "c++17",
        {"only": ["checked_iterator", "unchecked_pointer", "checked_pointer"]},
        0,
        ["証明できた", "終端を返しうる"],
    ),
    (
        "78-found/past_end.cpp",
        "c++17",
        {"only": ["unchecked_iterator"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # bitset の添字。範囲外は未定義動作。test は投げる。
    (
        "77-bitset/index.cpp",
        "c++17",
        {"only": ["last_bit", "at_index", "count_bounded"]},
        0,
        ["証明できた"],
    ),
    (
        "77-bitset/index.cpp",
        "c++17",
        {"only": ["past_the_end", "at_unbounded"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "77-bitset/index.cpp",
        "c++17",
        {"only": ["tested", "count_after_set"]},
        1,
        ["例外"],
    ),
    # 個数で区切るアルゴリズム。
    (
        "76-reach/counted.cpp",
        "c++17",
        {"only": ["fill_fits", "copy_fits", "fill_sized", "generate_fits"]},
        0,
        ["証明できた"],
    ),
    (
        "76-reach/counted.cpp",
        "c++17",
        {
            "only": [
                "fill_overruns",
                "copy_overruns",
                "generate_overruns",
                "uninitialized_overruns",
            ]
        },
        1,
        ["収まっている"],
    ),
    (
        "76-reach/counted.cpp",
        "c++17",
        {"only": ["fill_unsized"]},
        1,
        ["確かめていない"],
    ),
    # 照合表にあって例のどれも当てていなかった契約（確保とロック）。
    (
        "76-reach/allocation.cpp",
        "c++17",
        {
            "only": [
                "nothrow_checked",
                "nothrow_array",
                "from_allocate_shared",
                "duplicate_length",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "76-reach/allocation.cpp",
        "c++17",
        {"only": ["nothrow_unchecked", "duplicate_unchecked"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "76-reach/allocation.cpp",
        "c++17",
        {"only": ["nothrow_leaks"]},
        1,
        ["解放"],
    ),
    (
        "76-reach/locks.cpp",
        "c++17",
        {"only": ["adopts", "unlocks_early", "shared_round_trip"]},
        0,
        ["証明できた"],
    ),
    (
        "76-reach/locks.cpp",
        "c++17",
        {"only": ["adopts_without_taking", "shared_keeps"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # 照合表にあって例のどれも当てていなかった契約（コンテナと文字列）。
    (
        "76-reach/containers.cpp",
        "c++17",
        {
            "only": [
                "pop_front_size",
                "after_reserve",
                "data_before_grow",
                "shrink_view",
                "shrink_suffix",
                "variant_is_first",
                "fill_bytes",
                "has_name",
                "count_ones",
                "fill_fits",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "76-reach/containers.cpp",
        "c++17",
        {"only": ["fill_too_far"]},
        1,
        ["範囲外"],
    ),
    (
        "76-reach/containers.cpp",
        "c++17",
        {"only": ["pop_front_unchecked", "shrink_view_unchecked"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "76-reach/containers.cpp",
        "c++17",
        {"only": ["data_then_grow"]},
        1,
        ["無効になった"],
    ),
    # optional が値を持っているかどうか。
    (
        "75-optional/holding.cpp",
        "c++17",
        {"only": ["deref_made", "deref_emplaced", "arrow_checked"]},
        0,
        ["証明できた"],
    ),
    (
        "75-optional/holding.cpp",
        "c++17",
        {"only": ["deref_nullopt", "deref_after_reset", "arrow_unchecked"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # スマートポインタが中身を持っているかどうか。
    (
        "74-smartptr/holding.cpp",
        "c++17",
        {
            "only": [
                "deref_made_shared",
                "checked_shared",
                "checked_unique",
                "through_get",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "74-smartptr/holding.cpp",
        "c++17",
        {
            "only": [
                "deref_empty_shared",
                "deref_empty_unique",
                "unchecked_shared",
                "through_get_unchecked",
            ]
        },
        1,
        ["呼び出し先の事前条件"],
    ),
    # future から取り出せるのは 1 度だけ。
    (
        "73-future/once.cpp",
        "c++17",
        {"only": ["from_promise", "checked", "wait_then_get"]},
        0,
        ["証明できた"],
    ),
    (
        "73-future/once.cpp",
        "c++17",
        {"only": ["twice", "unchecked"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # 待ち合わせとアトミック。
    (
        "72-guard/waiting.cpp",
        "c++17",
        {"only": ["waits", "peek_hits", "read_total"]},
        0,
        ["証明できた"],
    ),
    (
        "72-guard/waiting.cpp",
        "c++17",
        {"only": ["waits_holding"]},
        1,
        ["待ち合わせ"],
    ),
    (
        "72-guard/waiting.cpp",
        "c++17",
        {"only": ["peek_total"]},
        1,
        ["データ競合"],
    ),
    # std::mutex で守ったメンバ。ロックを取っていれば通る。
    (
        "72-guard/std_mutex.cpp",
        "c++17",
        {"only": ["Counter::read_by_hand", "Counter::read_by_guard", "read_free"]},
        0,
        ["証明できた"],
    ),
    (
        "72-guard/std_mutex.cpp",
        "c++17",
        {"only": ["Counter::peek", "peek_free"]},
        1,
        ["データ競合"],
    ),
    # 相互再帰の停止性は見ていない。書いた測度が効かないことを報告する。
    (
        "71-mutual/recursion.cpp",
        "c++17",
        {"only": ["down_alone"]},
        0,
        ["全正当性"],
    ),
    (
        "71-mutual/recursion.cpp",
        "c++17",
        {"only": ["even_step", "odd_step"]},
        1,
        ["測度を見る場所が無い"],
    ),
    # 例のどれもが当てていなかったライブラリの契約。
    (
        "70-clause/library.cpp",
        "c++17",
        {"only": ["lower_checked", "try_shared_then_unlock"]},
        0,
        ["証明できた"],
    ),
    (
        "70-clause/library.cpp",
        "c++17",
        {"only": ["lower_unchecked"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "70-clause/library.cpp",
        "c++17",
        {"only": ["try_shared_unchecked"]},
        1,
        ["保持していないロックの解放"],
    ),
    # 鍵の出し入れと、同じ範囲を指す節。
    (
        "70-clause/registry.cpp",
        "c++17",
        {
            "only": [
                "add_then_holds",
                "remove_then_holds",
                "add_remove_holds",
                "add_then_value",
                "over_one_array",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "70-clause/registry.cpp",
        "c++17",
        {"only": ["other_key", "value_without_add"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "70-clause/registry.cpp",
        "c++17",
        {"only": ["reversed_pair"]},
        1,
        ["逆に渡している"],
    ),
    (
        "70-clause/registry.cpp",
        "c++17",
        {"only": ["across_arrays"]},
        1,
        ["別々の列"],
    ),
    # 状態と戻り値の節を人が書いた契約で使う。
    (
        "70-clause/state.cpp",
        "c++17",
        {
            "only": [
                "open_then_check",
                "close_then_check",
                "open_close_check",
                "size_twice",
                "end_is_end",
                "first_is_not_end",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "70-clause/state.cpp",
        "c++17",
        {"only": ["unknown_state"]},
        1,
        ["事後条件"],
    ),
    # 所有と無効化と仮定の節。`assume` は報告に必ず出す。
    (
        "70-clause/ownership.cpp",
        "c++17",
        {
            "only": [
                "fresh_before_grow",
                "owns_and_releases",
                "divide_required",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "70-clause/ownership.cpp",
        "c++17",
        {"only": ["divide_assumed"]},
        0,
        ["検証せずに置いた前提"],
    ),
    (
        "70-clause/ownership.cpp",
        "c++17",
        {"only": ["stale_after_grow"]},
        1,
        ["無効になった"],
    ),
    (
        "70-clause/ownership.cpp",
        "c++17",
        {"only": ["owns_and_drops"]},
        1,
        ["解放忘れ"],
    ),
    (
        "70-clause/ownership.cpp",
        "c++17",
        {"only": ["divide_unguarded"]},
        1,
        ["0 による除算"],
    ),
    # 確保と解放の節を人が書いた契約で使う。
    (
        "70-clause/memory.cpp",
        "c++17",
        {"only": ["make", "make_undeclared", "round_trip", "through_dispose"]},
        0,
        ["証明できた"],
    ),
    (
        "70-clause/memory.cpp",
        "c++17",
        {"only": ["dispose"]},
        1,
        ["どう確保されたかは分からない"],
    ),
    (
        "70-clause/memory.cpp",
        "c++17",
        {"only": ["unchecked"]},
        1,
        ["null"],
    ),
    (
        "70-clause/memory.cpp",
        "c++17",
        {"only": ["drops_it"]},
        1,
        ["解放忘れ"],
    ),
    # 資源の節を人が書いた契約で使う。引数の名前で書けることを見張る。
    (
        "70-clause/resource.cpp",
        "c++17",
        {
            "only": [
                "takes_and_gives",
                "takes_only",
                "gives_back",
                "through_helpers",
                "waits_for",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "70-clause/resource.cpp",
        "c++17",
        {"only": ["takes_undeclared"]},
        1,
        ["手放していない"],
    ),
    (
        "70-clause/resource.cpp",
        "c++17",
        {"only": ["gives_without_taking"]},
        1,
        ["保持していないロックの解放"],
    ),
    (
        "70-clause/resource.cpp",
        "c++17",
        {"only": ["waits_while_holding"]},
        1,
        ["待ち合わせ"],
    ),
    # コンテナアダプタ。空のときの top / front / back / pop は未定義動作。
    (
        "69-adaptor/empty.cpp",
        "c++23",
        {"only": ["top_checked", "front_checked", "push_then_top"]},
        0,
        ["証明できた"],
    ),
    (
        "69-adaptor/empty.cpp",
        "c++23",
        {
            "only": [
                "top_unchecked",
                "pop_unchecked",
                "back_unchecked",
                "top_pq_unchecked",
            ]
        },
        1,
        ["呼び出し先の事前条件"],
    ),
    # 連結リストの先頭と末尾。空の列では未定義動作。
    (
        "68-list/front.cpp",
        "c++23",
        {"only": ["guarded_list", "guarded_fl", "guarded_begin", "walk"]},
        0,
        ["証明できた"],
    ),
    (
        "68-list/front.cpp",
        "c++23",
        {"only": ["unguarded_list", "unguarded_back", "deref_begin", "one_past"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # イテレータを動かした先が終端かどうか。断じていたのをやめ、見張りで立てる。
    (
        "67-iterator/past_end.cpp",
        "c++23",
        {"only": ["last_of"]},
        0,
        ["証明できた"],
    ),
    (
        "67-iterator/past_end.cpp",
        "c++23",
        {"only": ["past_the_end"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # 要素を足していくループ。要素の値を縛れば、停止性まで込みで証明できる。
    (
        "66-sum/bounded.cpp",
        "c++23",
        {},
        0,
        ["全正当性"],
    ),
    # 契約が引数を参照外しする操作。文字列では値で来るので、同じ節を当てると
    # その関数ごと検証できなくなる。実際に 2 つ作り込んだ。
    (
        "65-byvalue/containers.cpp",
        "c++23",
        {},
        0,
        ["証明できた"],
    ),
    (
        "65-byvalue/arguments.cpp",
        "c++23",
        {},
        0,
        ["証明できた"],
    ),
    # 列の要素の値。縛れば桁あふれを排除でき、書き換えたら忘れる。
    (
        "64-element/values.cpp",
        "c++23",
        {
            "only": [
                "first_two",
                "first_two_at",
                "one_element",
                "push_then_back",
                "assigned",
                "string_end",
                "string_chars",
                "prepend_front",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "64-element/values.cpp",
        "c++23",
        {
            "only": [
                "after_unknown",
                "after_write",
                "after_assign",
                "after_sort",
                "ends_differ",
                "push_then_front",
                "prepend_back",
            ]
        },
        1,
        ["事後条件"],
    ),
    # 構造化束縛。std::get と組のメンバを結んでいないと、ほどいた値が切れる。
    (
        "63-binding/pair.cpp",
        "c++23",
        {"only": ["sum_of", "from_values"]},
        0,
        ["証明できた"],
    ),
    (
        "63-binding/pair.cpp",
        "c++23",
        {"only": ["sum_by_value"]},
        0,
        ["証明できた"],
    ),
    (
        "63-binding/pair.cpp",
        "c++23",
        {"only": ["sum_unbounded"]},
        1,
        ["符号付き整数のオーバーフロー"],
    ),
    # ビルドに組み込む例。どのテストからも参照されておらず、壊れても気づけな
    # かった。CMake は回さず、同じソースと契約が通ることだけを見る。
    (
        "cmake-project/src/buffer.cpp",
        "c++17",
        {"extra_args": ["-Iexamples/cmake-project/include"]},
        0,
        ["全正当性"],
    ),
    (
        "cmake-project/src/clamp.cpp",
        "c++17",
        {"extra_args": ["-Iexamples/cmake-project/include"], "check_all": True},
        0,
        ["証明できた"],
    ),
    # const オブジェクトへの書き込み。グローバルも局所も捕まること。
    (
        "61-const/write.cpp",
        "c++17",
        {"only": ["write_global"]},
        1,
        ["const オブジェクトへの書き込み"],
    ),
    (
        "61-const/write.cpp",
        "c++17",
        {"only": ["write_local"]},
        1,
        ["const オブジェクトへの書き込み"],
    ),
    (
        "61-const/write.cpp",
        "c++17",
        {"only": ["read_table", "keep_const"]},
        0,
        ["証明できた"],
    ),
    # 自分の型に書いた効果が、呼び出し側に伝わること。4 つの効果すべてを
    # `modifies` と並べて書いてあるので、効果を忘却より前へ戻すとここが落ちる。
    # 実際に `clears` `removes` `swaps` の 3 つがそれで打ち消されていた。
    # 当てられなかった節が、黙って落ちずに伝わること。
    # 型の節が、どの型にも当たらない。綴りの誤りを伝える。
    (
        "60-effect/ignored.cpp",
        "c++23",
        {"only": ["count_of"]},
        0,
        ["どの型にも当たらない"],
    ),
    # 枠にメンバだけを挙げても当てられない。効いていないことを伝える。
    (
        "60-effect/ignored.cpp",
        "c++23",
        {"only": ["member_frame"]},
        1,
        ["この節は効いていない"],
    ),
    (
        "60-effect/ignored.cpp",
        "c++23",
        {"only": ["whole_frame"]},
        0,
        ["証明できた"],
    ),
    (
        "60-effect/ignored.cpp",
        "c++17",
        {"check_all": True},
        1,
        ["この節は効いていない"],
    ),
    (
        "60-effect/clauses.cpp",
        "c++17",
        {"check_all": True},
        0,
        ["証明できた"],
    ),
    # 要素数は、型に書いてあるものだけ使ってよい。
    (
        "59-unknown/extent.cpp",
        "c++23",
        {"only": ["pq_size", "ring_used"]},
        1,
        ["事後条件"],
    ),
    (
        "59-unknown/extent.cpp",
        "c++23",
        {"only": ["array_bound"]},
        0,
        ["証明できた"],
    ),
    (
        "59-unknown/pointer.cpp",
        "c++23",
        {"check_all": True},
        1,
        ["証明 0 /"],
    ),
    (
        "59-unknown/lock.cpp",
        "c++17",
        {"check_all": True},
        1,
        ["証明 0 /"],
    ),
    (
        "59-unknown/assoc.cpp",
        "c++23",
        {"check_all": True},
        1,
        ["証明 0 /"],
    ),
    (
        "59-unknown/optional.cpp",
        "c++23",
        {"check_all": True},
        1,
        ["証明 0 /"],
    ),
    (
        "59-unknown/container.cpp",
        "c++23",
        {"check_all": True},
        1,
        ["証明 0 /"],
    ),
    (
        "59-unknown/member.cpp",
        "c++17",
        {"check_all": True},
        1,
        ["証明 0 /"],
    ),
    ("58-parser/record.cpp", "c++17", {"only": ["read_field"]}, 0, ["全正当性"]),
    ("58-parser/record.cpp", "c++17", {"only": ["parse_decimal"]}, 0, ["全正当性"]),
    (
        "58-parser/record.cpp",
        "c++17",
        {"only": ["parse_decimal_unchecked"]},
        1,
        ["符号付き整数のオーバーフロー"],
    ),
    (
        "58-parser/record.cpp",
        "c++17",
        {"only": ["read_field_unchecked"]},
        1,
        ["範囲外アクセス"],
    ),
    (
        "57-literal/bytes.cpp",
        "c++23",
        {
            "only": [
                "first_byte",
                "terminator",
                "second_number",
                "length_of_literal",
                "copy_fits",
                "length_after_copy",
                "cat_fits",
            ]
        },
        0,
        ["証明できた"],
    ),
    # 終端を書き換えたら長さは分からなくなる。古い長さが残ると嘘になる。
    # 終端の無い列を、終端まで読む関数へ渡す。
    (
        "57-literal/bytes.cpp",
        "c++23",
        {"only": ["length_of_argument", "find_byte_fits"]},
        0,
        ["証明できた"],
    ),
    (
        "57-literal/bytes.cpp",
        "c++23",
        {"only": ["bounded_length_unterminated", "find_byte_too_far"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "57-literal/bytes.cpp",
        "c++23",
        {"only": ["length_of_unterminated", "compare_unterminated"]},
        1,
        ["終端がその領域の中にある"],
    ),
    (
        "57-literal/bytes.cpp",
        "c++23",
        {"only": ["length_after_write"]},
        1,
        ["事後条件"],
    ),
    # 収まらない領域への strcpy。終端の位置が分かるから言える。
    (
        "57-literal/bytes.cpp",
        "c++23",
        {"only": ["copy_overflows"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "57-literal/bytes.cpp",
        "c++23",
        {"only": ["cat_overflows"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # 終端の位置を捨てる経路を、1 つずつ見張る。まとめて 1 件にすると、どれか
    # 1 つが通るようになっても残りで失敗し続けるので気づけない。
    (
        "57-literal/bytes.cpp",
        "c++23",
        {"only": ["forgets_after_opaque"]},
        1,
        ["事後条件"],
    ),
    (
        "57-literal/bytes.cpp",
        "c++23",
        {"only": ["forgets_after_memset"]},
        1,
        ["事後条件"],
    ),
    (
        "57-literal/bytes.cpp",
        "c++23",
        {"only": ["forgets_after_alias"]},
        1,
        ["事後条件"],
    ),
    (
        "57-literal/bytes.cpp",
        "c++23",
        {"only": ["forgets_after_memcpy"]},
        1,
        ["事後条件"],
    ),
    ("56-ctor-spec/box.cpp", "c++23", {}, 0, ["証明できた"]),
    ("55-operator/user_defined.cpp", "c++23", {}, 0, ["証明できた"]),
    # 参照キャプチャの書き換えも含む。閉包の中を `*(self.名前)` で名指しする。
    ("54-lambda/closure.cpp", "c++23", {}, 0, ["証明できた"]),
    (
        "54-lambda/closure.cpp",
        "c++23",
        {"only": ["accumulate"]},
        0,
        ["証明できた"],
    ),
    ("53-reference/swap.cpp", "c++23", {"only": ["swap_two", "size_of", "pick"]}, 0, ["証明できた"]),
    ("53-reference/swap.cpp", "c++23", {"only": ["swap_broken"]}, 1, ["事後条件"]),
    # 空振りしやすい書き方。どれも反例が出なければならない。通ってしまったら、
    # その契約は何も言っていない。
    ("52-vacuous/traps.cpp", "c++23", {"only": ["out_of_range"]}, 1, ["事後条件"]),
    ("52-vacuous/traps.cpp", "c++23", {"only": ["both_wrong"]}, 1, ["事後条件"]),
    ("52-vacuous/traps.cpp", "c++23", {"only": ["implies_wrong"]}, 1, ["事後条件"]),
    ("52-vacuous/traps.cpp", "c++23", {"only": ["leave_alone"]}, 1, ["事後条件"]),
    ("52-vacuous/traps.cpp", "c++23", {"only": ["product"]}, 1, ["事後条件"]),
    ("51-enum/range.cpp", "c++23", {"only": ["checked", "within_seven", "as_number"]}, 0, ["証明できた"]),
    ("51-enum/range.cpp", "c++23", {"only": ["unchecked"]}, 1, ["列挙の値の範囲の外"]),
    ("01-integer/unsigned_wrap.cpp", "c++23", {"only": ["checked_gap"]}, 0, ["証明できた"]),
    ("01-integer/unsigned_wrap.cpp", "c++23", {"only": ["gap"]}, 1, ["事後条件"]),
    ("01-integer/shift.cpp", "c++17", {}, 1, ["負の値の左シフト", "左シフトの桁あふれ"]),
    ("01-integer/shift.cpp", "c++20", {}, 0, ["証明できた"]),
    # 中点計算は素朴な実装だけが落ちる。
    ("01-integer/midpoint.cpp", "c++17", {}, 1, ["midpoint_naive", "符号付き整数の加算"]),
    # 関数をまたいだ検証。呼び出し側で事前条件を証明する。
    ("05-contract/pipeline.cpp", "c++17", {"only": ["percentage", "safe_report"]}, 0, ["証明できた"]),
    ("05-contract/pipeline.cpp", "c++17", {"only": ["report"]}, 1, ["呼び出し先の事前条件", "whole = 0"]),
    # 矛盾した事前条件。何も確かめられていないことを未検証として報告する。
    (
        "05-contract/contradiction.cpp",
        "c++17",
        {"only": ["reachable"]},
        0,
        ["証明できた"],
    ),
    (
        "05-contract/contradiction.cpp",
        "c++17",
        {"only": ["never_called"]},
        1,
        ["事前条件を同時に満たす入力が無い", "証明しきれていない"],
    ),
    # std::variant から取り出す。活性な選択肢を番号で追う。
    (
        "40-union/variant_access.cpp",
        "c++23",
        {"only": ["checked_get"]},
        0,
        ["std::holds_alternative", "証明できた"],
    ),
    (
        "40-union/variant_access.cpp",
        "c++23",
        {"only": ["unchecked_get", "wrong_check"]},
        1,
        ["投げないと宣言した関数から例外が出ていく", "std::get"],
    ),
    # アルゴリズムに渡す範囲。同じ列から、正しい並びで取ったものか。
    (
        "50-range/algorithm.cpp",
        "c++23",
        {"only": ["sorted", "guarded_find"]},
        0,
        ["証明できた"],
    ),
    (
        "50-range/algorithm.cpp",
        "c++23",
        {"only": ["unguarded_find"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "50-range/algorithm.cpp",
        "c++23",
        {"only": ["mixed", "reversed"]},
        1,
        ["範囲にならないイテレータの対", "別々の列から取ったイテレータ", "先頭と末尾が逆"],
    ),
    # 連想コンテナ。鍵が整数なら、どの鍵を持っているかを鍵ごとに追える。
    # try_emplace はすでにある鍵では何もしないので、値について言えない。
    (
        "49-assoc/lookup.cpp",
        "c++23",
        {"only": ["tried_value"]},
        1,
        ["事後条件"],
    ),
    (
        "49-assoc/lookup.cpp",
        "c++23",
        {
            "only": [
                "held_in_multi",
                "assigned_value",
                "bounded_value",
                "holds",
                "holds_via_find",
                "checked",
                "inserted",
                "in_set",
                "by_try_emplace",
                "by_count",
                "by_find",
            ]
        },
        0,
        ["証明できた"],
    ),
    (
        "49-assoc/lookup.cpp",
        "c++23",
        {"only": ["unchecked_find"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "49-assoc/lookup.cpp",
        "c++23",
        {"only": ["unchecked", "erased", "after_opaque"]},
        1,
        ["投げないと宣言した関数から例外が出ていく"],
    ),
    # 文字列から数へ、any から値へ。投げる形と null を返す形を分ける。
    (
        "48-convert/parse.cpp",
        "c++23",
        {"only": ["parse_or_throw", "peek_checked"]},
        0,
        ["証明できた"],
    ),
    (
        "48-convert/parse.cpp",
        "c++23",
        {"only": ["parse", "take"]},
        1,
        ["投げないと宣言した関数から例外が出ていく"],
    ),
    (
        "48-convert/parse.cpp",
        "c++23",
        {"only": ["peek_unchecked"]},
        1,
        ["null ポインタの参照外し"],
    ),
    # 列の一部を切り出す。substr は投げ、subspan は未定義動作になる。
    (
        "47-view/slice.cpp",
        "c++23",
        {"only": ["checked_tail", "checked_part", "head", "size_of_default"]},
        0,
        ["std::basic_string_view::substr", "std::span::subspan"],
    ),
    # 既定構築した view は空。要素数が分からないと、この添字を見逃す。
    (
        "47-view/slice.cpp",
        "c++23",
        {"only": ["first_of_default"]},
        1,
        ["範囲外"],
    ),
    (
        "47-view/slice.cpp",
        "c++23",
        {"only": ["unchecked_tail"]},
        1,
        ["投げないと宣言した関数から例外が出ていく"],
    ),
    (
        "47-view/slice.cpp",
        "c++23",
        {"only": ["unchecked_part"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    # ポインタ引数の別名。
    ("04-pointer/alias.cpp", "c++17", {"only": ["distinct"]}, 0, ["証明できた"]),
    (
        "04-pointer/alias.cpp",
        "c++17",
        {"only": ["write_then_divide", "compare"]},
        1,
        ["0 による除算", "p と q が同じ"],
    ),
    (
        "04-pointer/alias.cpp",
        "c++17",
        {"only": ["rotate_distinct"]},
        0,
        ["証明できた"],
    ),
    (
        "04-pointer/alias.cpp",
        "c++17",
        {"only": ["rotate_three"]},
        1,
        ["a と b が同じ"],
    ),
    # フレーム条件。書き換えないものは変わらない。
    (
        "05-contract/frame.cpp",
        "c++17",
        {"only": ["use_written", "use_untouched"]},
        0,
        ["証明できた"],
    ),
    ("05-contract/frame.cpp", "c++17", {"only": ["use_after_clear"]}, 1, ["事後条件 `result ≡ 0`"]),
    # modifies は仮定するだけでなく、本体が守っているかも確かめる。
    ("05-contract/frame.cpp", "c++17", {"only": ["write_one"]}, 0, ["証明できた"]),
    (
        "05-contract/frame.cpp",
        "c++17",
        {"only": ["write_both"]},
        1,
        ["`q` は `modifies` に挙がっていないので"],
    ),
    # 書き換える範囲を限ったフレーム条件。
    ("05-contract/frame_range.cpp", "c++17", {"only": ["keeps_tail"]}, 0, ["証明できた"]),
    (
        "05-contract/frame_range.cpp",
        "c++17",
        {"only": ["forgets_prefix"]},
        1,
        ["事後条件 `result ≡ 42`"],
    ),
    # 呼び出し先の副作用。
    (
        "05-contract/side_effect.cpp",
        "c++17",
        {"only": ["after_pure", "after_bump"]},
        0,
        ["証明できた"],
    ),
    ("05-contract/side_effect.cpp", "c++17", {"only": ["after_unknown"]}, 1, ["事後条件"]),
    # 外部入力の扱い。
    (
        "05-contract/input_validation.cpp",
        "c++17",
        {"only": ["apply_checked", "apply_trusted", "pick_masked"]},
        0,
        ["信頼の置きどころ", "証明できた"],
    ),
    (
        "05-contract/input_validation.cpp",
        "c++17",
        {"only": ["apply_unchecked"]},
        1,
        ["呼び出し先の事前条件", "外部関数として扱った呼び出し"],
    ),
    ("05-contract/input_validation.cpp", "c++17", {"only": ["pick_raw"], "check_all": True}, 1,
     ["範囲外アクセス", "read_byte() の戻り値"]),
    # ループが止まることの証明。
    ("02-loop/termination.cpp", "c++17", {"only": ["count_up"]}, 0, ["全正当性"]),
    (
        "02-loop/termination.cpp",
        "c++17",
        {},
        1,
        ["測度 `n - i` が反復で減る", "測度 `n` が 0 以上である"],
    ),
    # 再帰が有限で終わることの証明。
    ("11-recursion/factorial.cpp", "c++17", {"only": ["digit_sum"]}, 0, ["全正当性"]),
    (
        "11-recursion/factorial.cpp",
        "c++17",
        {"only": ["no_progress", "even_only"]},
        1,
        ["再帰呼び出しで測度 `n` が減る"],
    ),
    # 浮動小数点から整数への変換。
    ("14-float/to_int.cpp", "c++17", {"only": ["checked", "widen"], "check_all": True}, 0, ["証明できた"]),
    (
        "14-float/to_int.cpp",
        "c++17",
        {"only": ["unchecked"], "check_all": True},
        1,
        ["浮動小数点から整数への変換が範囲外"],
    ),
    # 集成体初期化。
    ("03-array/at.cpp", "c++17", {"only": ["initialised"]}, 0, ["証明できた"]),
    # ポインタの有効性と寿命。
    ("04-pointer/lifetime.cpp", "c++17", {"only": ["ok_scope"], "check_all": True}, 0, ["証明できた"]),
    (
        "04-pointer/lifetime.cpp",
        "c++17",
        {"check_all": True},
        1,
        [
            "関数内の `x` を指すポインタを返している",
            "寿命が尽きた `y` への読み出し",
            "null ポインタの読み出し",
        ],
    ),
    ("04-pointer/pointer.cpp", "c++17", {"only": ["deref"]}, 1, ["null ポインタの参照外し", "p = nullptr"]),
    (
        "04-pointer/pointer.cpp",
        "c++17",
        {"only": ["deref_safe", "deref_checked", "add_to"]},
        0,
        ["証明できた"],
    ),
    # ミューテックスの解放忘れとロック順序。
    (
        "06-concurrency/mutex.cpp",
        "c++17",
        {"check_all": True},
        1,
        [
            "資源の手放し忘れ",
            "すでに保持している `a` を再び取得している",
            "保持していない `a` を解放している",
            "デッドロック: ロックの取得順序に循環がある",
            "a → b → a",
        ],
    ),
    ("06-concurrency/mutex.cpp", "c++17", {"only": ["good", "order_ab"], "check_all": True}, 0, ["証明できた"]),
    # 関数をまたいだ無効化と所有権。契約の無い呼び先の本体から効果を読み取る。
    (
        "13-invalidation/across_functions.cpp",
        "c++17",
        {
            "only": [
                "use_after_append",
                "use_after_grow",
                "leaked",
                "mismatched",
            ],
            "check_all": True,
        },
        1,
        [
            "無効になった参照・イテレータの使用",
            "資源の解放忘れ",
            "確保と解放の対応が違う",
        ],
    ),
    (
        "13-invalidation/across_functions.cpp",
        "c++17",
        {"only": ["use_after_count", "round_trip"], "check_all": True},
        0,
        ["証明できた"],
    ),
    # イテレータの有効性。値で返るので、入れ物のほうに由来を覚えておく。
    (
        "13-invalidation/iterator.cpp",
        "c++17",
        {"only": ["grown", "reassigned"], "check_all": True},
        1,
        ["無効になった参照・イテレータの使用"],
    ),
    (
        "13-invalidation/iterator.cpp",
        "c++17",
        {"only": ["plain", "retaken"], "check_all": True},
        0,
        ["証明できた"],
    ),
    # 局所変数のアドレスが関数より長く残る場所へ渡る経路。
    (
        "13-invalidation/escaping.cpp",
        "c++17",
        {
            "only": [
                "returned",
                "stashed_in_global",
                "stashed_in_member",
                "stashed_through_call",
            ],
            "check_all": True,
        },
        1,
        [
            "寿命が尽きるオブジェクトへのポインタを返している",
            "関数より長く生きる場所へ局所変数のアドレスを入れている",
            "呼び出し先はこれを関数より長く生きるところへ入れる",
        ],
    ),
    (
        "13-invalidation/escaping.cpp",
        "c++17",
        {"only": ["local_holder", "kept_static", "keep"], "check_all": True},
        0,
        ["証明できた"],
    ),
    # クラスの中でのロックの追跡と、関数をまたいだ取得順序。
    (
        "06-concurrency/class_locks.cpp",
        "c++17",
        {"check_all": True},
        1,
        [
            "`this.n` は `this.m` が守っているが、ロックを保持しないまま",
            # 一段はさんでも順序の辺が立つ。backward は right を保持したまま
            # take_left を呼ぶ。
            "left → right → left",
            # 同じクラスの2つのオブジェクトを順に取る形。
            "Account::guard → Account::guard",
            "left を取る: backward、forward、take_left、use",
            # guarded_by は `this` だけでなく引数のオブジェクトにも効く。
            "`to.balance` は `to.guard` が守っているが",
            # 同じオブジェクトを2つの引数に渡すと自己デッドロックになる。
            "すでに保持している `this.guard` を再び取得している",
        ],
    ),
    (
        "06-concurrency/class_locks.cpp",
        "c++17",
        {"only": ["Counter::bump", "touch_right"], "check_all": True},
        0,
        ["証明できた"],
    ),
    # std::unique_lock のタグ付き構築。
    (
        "06-concurrency/unique_lock.cpp",
        "c++17",
        {
            "only": [
                "lock_then_release",
                "deferred_then_locked",
                "locked_at_construction",
                "try_checked",
                "try_to_lock_checked",
                "released_then_unlocked",
            ],
            "check_all": True,
        },
        0,
        ["証明できた"],
    ),
    # try_lock は取れた道と取れなかった道の両方を見る。片方に決めると、
    # 握っていないものの解放か、握ったままの取りこぼしを見逃す。
    (
        "06-concurrency/unique_lock.cpp",
        "c++17",
        {"only": ["try_unchecked"], "check_all": True},
        1,
        ["保持していないロックの解放"],
    ),
    (
        "06-concurrency/unique_lock.cpp",
        "c++17",
        {"only": ["try_forgotten"], "check_all": True},
        1,
        ["資源の手放し忘れ"],
    ),
    (
        "06-concurrency/unique_lock.cpp",
        "c++17",
        {"only": ["try_to_lock_unchecked"], "check_all": True},
        1,
        ["ロックを持たない共有データへのアクセス"],
    ),
    # release() は所有だけを外す。解放したことにすると、握りっぱなしを見逃す。
    (
        "06-concurrency/unique_lock.cpp",
        "c++17",
        {"only": ["released_and_left"], "check_all": True},
        1,
        ["資源の手放し忘れ"],
    ),
    (
        "06-concurrency/unique_lock.cpp",
        "c++17",
        {"only": ["deferred"], "check_all": True},
        1,
        ["ロックを持たない共有データへのアクセス"],
    ),
    # ロックを保持したまま待つこと。
    (
        "20-starvation/holding.cpp",
        "c++17",
        {"only": ["io_outside_lock", "bounded_loop_while_locked"], "check_all": True},
        0,
        ["証明できた", "全正当性"],
    ),
    (
        "20-starvation/holding.cpp",
        "c++17",
        {"only": ["sleep_while_locked", "io_while_locked"], "check_all": True},
        1,
        ["ロックを保持したまま待つ操作を呼んでいる"],
    ),
    (
        "20-starvation/holding.cpp",
        "c++17",
        {"only": ["loop_while_locked"], "check_all": True},
        1,
        ["保持したままのループに停止性の測度が無い"],
    ),
    # ロックで守るべき共有データ。
    (
        "06-concurrency/data_race.cpp",
        "c++17",
        {"check_all": True},
        1,
        [
            "`shared_counter` は `m` が守っているが、ロックを保持しないまま読み出し",
            "ロックを保持しないまま書き込み",
            "x = -1",
        ],
    ),
    ("06-concurrency/data_race.cpp", "c++17", {"only": ["increment"], "check_all": True}, 0, ["証明できた"]),
    # 記憶域の確保と解放。
    (
        "07-resource/heap.cpp",
        "c++17",
        {"check_all": True},
        1,
        [
            "確保した記憶域を解放しないまま関数を抜けている",
            "二重解放のおそれ",
            "解放済みの `allocate_int() の戻り値` への読み出し",
        ],
    ),
    (
        "07-resource/heap.cpp",
        "c++17",
        {"only": ["balanced", "hand_over"], "check_all": True},
        0,
        ["証明できた"],
    ),
    # ロック以外の資源。
    (
        "07-resource/thread_and_file.cpp",
        "c++17",
        {"only": ["joined", "closed"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "07-resource/thread_and_file.cpp",
        "c++17",
        {"only": ["forgot_join", "forgot_close"], "check_all": True},
        1,
        ["スレッドを手放していない", "確保したファイルを解放しないまま"],
    ),
    # C++ 標準ライブラリを、契約が付いているものとして扱う。
    (
        "08-stdlib/lock_guard.cpp",
        "c++17",
        {"only": ["guarded", "guarded_early_return"], "check_all": True},
        0,
        ["std::lock_guard", "証明できた"],
    ),
    (
        "08-stdlib/lock_guard.cpp",
        "c++17",
        {"check_all": True},
        1,
        ["std::mutex::lock", "ロックを手放していない", "a → b → a"],
    ),
    (
        "08-stdlib/new_delete.cpp",
        "c++17",
        {"check_all": True},
        1,
        [
            "確保した記憶域を解放しないまま関数を抜けている: new で確保した記憶域",
            "二重解放のおそれ",
            "解放済みの `new で確保した記憶域` への読み出し",
        ],
    ),
    ("08-stdlib/new_delete.cpp", "c++17", {"only": ["balanced"], "check_all": True}, 0, ["証明できた"]),
    # std::optional の状態を変える操作。
    (
        "09-optional/construct.cpp",
        "c++17",
        {"only": ["from_value", "assigned"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "09-optional/construct.cpp",
        "c++17",
        {"only": ["after_reset"], "check_all": True},
        1,
        ["`engaged this` を呼び出し前に満たす"],
    ),
    # 再帰ミューテックス。
    (
        "06-concurrency/recursive.cpp",
        "c++17",
        {"only": ["recursive_balanced"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "06-concurrency/recursive.cpp",
        "c++17",
        {"only": ["recursive_unbalanced", "plain_twice"], "check_all": True},
        1,
        ["ロックを手放していない", "ロックの二重取得"],
    ),
    # std::optional の有効性。
    (
        "09-optional/optional.cpp",
        "c++17",
        {"only": ["checked", "checked_with_has_value"], "check_all": True},
        0,
        ["std::optional::has_value", "証明できた"],
    ),
    # std::expected の error() は、値を持っているときに呼ぶと未定義動作。
    (
        "09-optional/expected.cpp",
        "c++23",
        {"only": ["right_error"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "09-optional/expected.cpp",
        "c++23",
        {"only": ["wrong_error"], "check_all": True},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "09-optional/optional.cpp",
        "c++17",
        {"only": ["unchecked", "inverted"], "check_all": True},
        1,
        ["`engaged this` を呼び出し前に満たす", "o.engaged = 偽"],
    ),
    # 連続した列の添字アクセス。
    (
        "10-container/vector.cpp",
        "c++17",
        {"only": ["first_unguarded"]},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "10-container/vector.cpp",
        "c++17",
        {
            "only": [
                "checked",
                "front_if_nonempty",
                "after_resize",
                "first_guarded",
                "first_after_push",
                "room",
                "copy_vector",
                "assign_n",
                "copy_constructed",
            ],
            "check_all": True,
        },
        0,
        ["証明できた"],
    ),
    # resize は要素数を置き換える。そのあとの添字は要素数から判断される。
    (
        "10-container/vector.cpp",
        "c++17",
        {"only": ["past_resize"], "check_all": True},
        1,
        ["呼び出し先の事前条件"],
    ),
    (
        "10-container/vector.cpp",
        "c++17",
        {"only": ["front_unchecked"], "check_all": True},
        1,
        ["`0 < size this` を呼び出し前に満たす"],
    ),
    (
        "10-container/vector.cpp",
        "c++17",
        {"only": ["unchecked", "first_unchecked", "off_by_one"], "check_all": True},
        1,
        ["`arg1 < size this` を呼び出し前に満たす", "v.size = 0"],
    ),
    # 参照とイテレータの有効性。
    (
        "13-invalidation/reference.cpp",
        "c++17",
        {"only": ["safe_reference", "taken_again"]},
        0,
        ["証明できた"],
    ),
    (
        "13-invalidation/reference.cpp",
        "c++17",
        {"only": ["dangling_reference", "front_then_clear"]},
        1,
        ["無効になった参照・イテレータの使用", "そのあと `v` が変更されている"],
    ),
    # 未定義動作のパターン集。
    # 型の不変条件。
    (
        "26-invariant/buffer.cpp",
        "c++17",
        {"only": ["Buffer::size", "Buffer::capacity", "Buffer::at", "Buffer::push"]},
        0,
        ["証明できた"],
    ),
    (
        "26-invariant/buffer.cpp",
        "c++17",
        {"only": ["Buffer::shrink_broken"]},
        1,
        ["型の不変条件"],
    ),
    # 不変条件は引数で渡されたオブジェクトにも課される。
    (
        "26-invariant/buffer.cpp",
        "c++17",
        {"only": ["Buffer::slack_of"]},
        0,
        ["証明できた"],
    ),
    (
        "26-invariant/buffer.cpp",
        "c++17",
        {"only": ["Buffer::wreck"]},
        1,
        ["型の不変条件"],
    ),
    # 切り離したスレッドへ渡したローカル。
    (
        "06-concurrency/thread_lifetime.cpp",
        "c++17",
        {"only": ["joined_local", "detached_static"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "06-concurrency/thread_lifetime.cpp",
        "c++17",
        {"only": ["detached_local"], "check_all": True},
        1,
        ["スレッドへ渡したローカル"],
    ),
    # move したあとの使用。
    (
        "25-move/after_move.cpp",
        "c++17",
        {"only": ["use_destination"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "25-move/after_move.cpp",
        "c++17",
        {"only": ["use_after_move", "use_after_move_assign"], "check_all": True},
        1,
        ["move したあとのオブジェクト"],
    ),
    (
        "25-move/after_move.cpp",
        "c++17",
        {"only": ["deref_after_move"], "check_all": True},
        1,
        ["呼び出し先の事前条件"],
    ),
    # 量化子。式が溜まると求解が遅くなるので、関数ごとに分けて回す。
    (
        "24-quantifier/forall.cpp",
        "c++17",
        {"only": ["fill_zero"], "check_all": True, "timeout_ms": 60000},
        0,
        ["全正当性"],
    ),
    (
        "24-quantifier/forall.cpp",
        "c++17",
        {"only": ["fill_with"], "check_all": True, "timeout_ms": 60000},
        0,
        ["全正当性"],
    ),
    # increment_all は、義務はすべて証明できるが、パスの到達可能性の判定が
    # 解けたり解けなかったりする。結果が安定しないので回帰には入れない。
    (
        "24-quantifier/forall.cpp",
        "c++17",
        {"only": ["fill_every_other"], "check_all": True, "timeout_ms": 60000},
        1,
        ["ループ不変条件（保存）"],
    ),
    # 本体に置く表明と仮定。契約ヘッダを読ませるので include の指定が要る。
    (
        "23-assert/scaffold.cpp",
        "c++17",
        {
            "only": ["clamp_and_halve"],
            "check_all": True,
            "extra_args": [f"-I{ROOT / 'include'}"],
        },
        0,
        ["証明できた"],
    ),
    (
        "23-assert/scaffold.cpp",
        "c++17",
        {
            "only": ["halve_unchecked"],
            "check_all": True,
            "extra_args": [f"-I{ROOT / 'include'}"],
        },
        1,
        ["本体の表明"],
    ),
    (
        "23-assert/scaffold.cpp",
        "c++17",
        {
            "only": ["from_trusted_source"],
            "check_all": True,
            "extra_args": [f"-I{ROOT / 'include'}"],
        },
        1,
        ["仮定として使った"],
    ),
    # memcpy の領域の重なり。
    (
        "18-cmemory/memcpy.cpp",
        "c++17",
        {"only": ["copy_apart", "shift_left_ok", "copy_halves", "copy_n", "compare"]},
        0,
        ["証明できた"],
    ),
    # 探す側は見つからなければ null を返す。確かめずに参照外しすれば捕まる。
    (
        "18-cmemory/memcpy.cpp",
        "c++17",
        {"only": ["first_found"]},
        1,
        ["null ポインタの参照外し"],
    ),
    (
        "18-cmemory/memcpy.cpp",
        "c++17",
        {"only": ["shift_left_broken"]},
        1,
        ["領域の重なり"],
    ),
    # 名前空間・クラス・const 修飾・オーバーロードの指し方。
    (
        "22-names/overloads.cpp",
        "c++17",
        {},
        0,
        ["証明できた"],
    ),
    # 入口の値を指す old。
    (
        "21-oldvalue/relative.cpp",
        "c++17",
        {"only": ["increment", "swap_ok", "accumulate"]},
        0,
        ["証明できた"],
    ),
    (
        "21-oldvalue/relative.cpp",
        "c++17",
        {"only": ["swap_broken"]},
        1,
        ["事後条件"],
    ),
    (
        "12-undefined/patterns.cpp",
        "c++17",
        {"check_all": True},
        1,
        [
            "符号付き整数のオーバーフロー",
            "0 による除算",
            "シフト量が範囲外",
            "不定値の読み出し",
            "範囲外アクセス",
            "配列の範囲を越えたポインタの作成",
            "null ポインタの参照外し",
            "寿命が尽きるオブジェクトへのポインタを返している",
            "寿命が尽きたオブジェクトへのアクセス",
            "解放済みの記憶域へのアクセス",
            "二重解放",
            "確保と解放の対応が違う",
            "値を返さずに関数の終わりに達する",
        ],
    ),
    # 型の不変条件。
    (
        "26-invariant/buffer.cpp",
        "c++17",
        {"only": ["Buffer::size", "Buffer::capacity", "Buffer::at", "Buffer::push"]},
        0,
        ["証明できた"],
    ),
    (
        "26-invariant/buffer.cpp",
        "c++17",
        {"only": ["Buffer::shrink_broken"]},
        1,
        ["型の不変条件"],
    ),
    # 切り離したスレッドへ渡したローカル。
    (
        "06-concurrency/thread_lifetime.cpp",
        "c++17",
        {"only": ["joined_local", "detached_static"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "06-concurrency/thread_lifetime.cpp",
        "c++17",
        {"only": ["detached_local"], "check_all": True},
        1,
        ["スレッドへ渡したローカル"],
    ),
    # move したあとの使用。
    (
        "25-move/after_move.cpp",
        "c++17",
        {"only": ["use_destination"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "25-move/after_move.cpp",
        "c++17",
        {"only": ["use_after_move", "use_after_move_assign"], "check_all": True},
        1,
        ["move したあとのオブジェクト"],
    ),
    (
        "25-move/after_move.cpp",
        "c++17",
        {"only": ["deref_after_move"], "check_all": True},
        1,
        ["呼び出し先の事前条件"],
    ),
    # 量化子。式が溜まると求解が遅くなるので、関数ごとに分けて回す。
    (
        "24-quantifier/forall.cpp",
        "c++17",
        {"only": ["fill_zero"], "check_all": True, "timeout_ms": 60000},
        0,
        ["全正当性"],
    ),
    (
        "24-quantifier/forall.cpp",
        "c++17",
        {"only": ["fill_with"], "check_all": True, "timeout_ms": 60000},
        0,
        ["全正当性"],
    ),
    # increment_all は、義務はすべて証明できるが、パスの到達可能性の判定が
    # 解けたり解けなかったりする。結果が安定しないので回帰には入れない。
    (
        "24-quantifier/forall.cpp",
        "c++17",
        {"only": ["fill_every_other"], "check_all": True, "timeout_ms": 60000},
        1,
        ["ループ不変条件（保存）"],
    ),
    # 本体に置く表明と仮定。契約ヘッダを読ませるので include の指定が要る。
    (
        "23-assert/scaffold.cpp",
        "c++17",
        {
            "only": ["clamp_and_halve"],
            "check_all": True,
            "extra_args": [f"-I{ROOT / 'include'}"],
        },
        0,
        ["証明できた"],
    ),
    (
        "23-assert/scaffold.cpp",
        "c++17",
        {
            "only": ["halve_unchecked"],
            "check_all": True,
            "extra_args": [f"-I{ROOT / 'include'}"],
        },
        1,
        ["本体の表明"],
    ),
    (
        "23-assert/scaffold.cpp",
        "c++17",
        {
            "only": ["from_trusted_source"],
            "check_all": True,
            "extra_args": [f"-I{ROOT / 'include'}"],
        },
        1,
        ["仮定として使った"],
    ),
    # memcpy の領域の重なり。
    (
        "18-cmemory/memcpy.cpp",
        "c++17",
        {"only": ["copy_apart", "shift_left_ok", "copy_halves"]},
        0,
        ["証明できた"],
    ),
    (
        "18-cmemory/memcpy.cpp",
        "c++17",
        {"only": ["shift_left_broken"]},
        1,
        ["領域の重なり"],
    ),
    # 名前空間・クラス・const 修飾・オーバーロードの指し方。
    (
        "22-names/overloads.cpp",
        "c++17",
        {},
        0,
        ["証明できた"],
    ),
    # 入口の値を指す old。
    (
        "21-oldvalue/relative.cpp",
        "c++17",
        {"only": ["increment", "swap_ok", "accumulate"]},
        0,
        ["証明できた"],
    ),
    (
        "21-oldvalue/relative.cpp",
        "c++17",
        {"only": ["swap_broken"]},
        1,
        ["事後条件"],
    ),
    (
        "12-undefined/patterns.cpp",
        "c++17",
        {"only": ["unsigned_wraps"], "check_all": True},
        0,
        ["証明できた"],
    ),
    # 契約なしの未定義動作検査。
    (
        "01-integer/undefined_behavior.cpp",
        "c++17",
        {"check_all": True},
        1,
        ["不定値の読み出し", "範囲外アクセス", "0 による剰余算", "符号付き整数の乗算"],
    ),
    # C++26 では不定値の読み出しはエラー性動作として区別される。
    (
        "01-integer/undefined_behavior.cpp",
        "c++26",
        {"check_all": True, "only": ["read_uninitialized"]},
        1,
        ["エラー性動作"],
    ),
    # ヘッダに書いた契約が、定義側と呼び出し側の両方で使われること。
    (
        "28-translation-unit/shape.cpp",
        "c++17",
        {"check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "28-translation-unit/caller.cpp",
        "c++17",
        {"only": ["scaled"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "28-translation-unit/caller.cpp",
        "c++17",
        {"only": ["bad_bound", "unbounded_area"], "check_all": True},
        1,
        ["`shape::clamp_to` の事前条件", "`shape::area` の事前条件"],
    ),
    # 契約ファイルを `-s` で渡す道。
    (
        "28-translation-unit/caller_via_spec.cpp",
        "c++17",
        {
            "spec": "28-translation-unit/library.proof",
            "only": ["scaled_up"],
            "check_all": True,
        },
        0,
        ["証明できた", "信頼の置きどころ"],
    ),
    (
        "28-translation-unit/caller_via_spec.cpp",
        "c++17",
        {
            "spec": "28-translation-unit/library.proof",
            "only": ["zero_factor"],
            "check_all": True,
        },
        1,
        ["`shape::scale` の事前条件"],
    ),
    # 境界の検査がループの中でも効くこと。off-by-one は反例になる。
    (
        "17-buffer/bounds.cpp",
        "c++17",
        {"only": ["fill_off_by_one"]},
        1,
        ["範囲外アクセス"],
    ),
    (
        "17-buffer/bounds.cpp",
        "c++17",
        {"only": ["fill"]},
        0,
        ["全正当性"],
    ),
    # 本体から読み取る効果。読み切れていない関数と、枝の片方だけの効果。
    (
        "27-inference/effects.cpp",
        "c++17",
        {
            "only": ["taken_after", "read_after_always", "after_fill"],
            "check_all": True,
        },
        0,
        ["証明できた"],
    ),
    # 渡していないオブジェクトは未初期化のまま。渡したほうは初期化されたものと
    # して扱う（README の「信頼の置きどころ」に挙げてある選択）。
    (
        "27-inference/effects.cpp",
        "c++17",
        {"only": ["beside_fill"], "check_all": True},
        1,
        ["未初期化の `q.a_` を読み出している"],
    ),
    (
        "27-inference/effects.cpp",
        "c++17",
        {"only": ["grown"], "check_all": True},
        1,
        ["無効になった参照・イテレータの使用"],
    ),
    (
        "27-inference/effects.cpp",
        "c++17",
        {"only": ["divide_after"], "check_all": True},
        1,
        ["0 による除算"],
    ),
    (
        "27-inference/effects.cpp",
        "c++17",
        {"only": ["read_after_maybe"], "check_all": True},
        1,
        ["`std::optional::operator*` の事前条件"],
    ),
    # ループの中で要素数が変わるとき、入る前の要素数を持ち越さないこと。
    (
        "02-loop/container_size.cpp",
        "c++17",
        {"only": ["drain_but_one", "grow_then_read"], "check_all": True},
        0,
        ["証明できた", "全正当性"],
    ),
    (
        "02-loop/container_size.cpp",
        "c++17",
        {"only": ["drain_all"], "check_all": True},
        1,
        ["`std::vector::operator[]` の事前条件"],
    ),
    # クラスをヘッダとソースに分けた構成。構築子の契約と、宣言したメンバの並び。
    (
        "29-class/stack.cpp",
        "c++17",
        {"only": ["Stack::Stack", "Stack::push"], "check_all": True},
        0,
        ["証明できた"],
    ),
    # 外から来たオブジェクトの不変条件は、行き先を追えないポインタのメンバを
    # 名前で参照できないので当てられない。黙って落とさずに報告する。
    (
        "29-class/stack.cpp",
        "c++17",
        {"only": ["push_then_pop"], "check_all": True},
        1,
        ["`Stack` の契約の `invariant", "この節は効いていない"],
    ),
    (
        "29-class/stack.cpp",
        "c++17",
        {"only": ["push_twice_unchecked"], "check_all": True},
        1,
        ["`Stack::push` の事前条件"],
    ),
    # 単位の取り違え。
    (
        "30-units/milliseconds.cpp",
        "c++17",
        {"only": ["to_milliseconds", "wait_seconds"]},
        0,
        ["証明できた"],
    ),
    (
        "30-units/milliseconds.cpp",
        "c++17",
        {"only": ["to_milliseconds_broken", "wait_seconds_broken"]},
        1,
        ["事後条件 `result ≡ seconds * 1000`", "`wait_for` の事前条件"],
    ),
    # 固定長リングバッファ。巻き戻しを忘れると領域の外へ書く。
    (
        "31-ringbuffer/ring.cpp",
        "c++17",
        {"only": ["ring_size", "ring_full", "ring_push"]},
        0,
        ["証明できた"],
    ),
    (
        "31-ringbuffer/ring.cpp",
        "c++17",
        {"only": ["ring_push_broken"]},
        1,
        ["範囲外アクセス"],
    ),
    # 二分探索。止まることまで証明する。
    (
        "32-search/binary_search.cpp",
        "c++17",
        {"only": ["binary_search"]},
        0,
        ["全正当性"],
    ),
    (
        "32-search/binary_search.cpp",
        "c++17",
        {"only": ["binary_search_stuck"]},
        1,
        ["測度 `hi - lo` が反復で減る"],
    ),
    # 状態機械。遷移が取りうる状態の囲いを出ない。
    (
        "33-state/transition.cpp",
        "c++17",
        {"only": ["step"]},
        0,
        ["証明できた"],
    ),
    (
        "33-state/transition.cpp",
        "c++17",
        {"only": ["step_broken"]},
        1,
        ["事後条件 `0 ≤ result × result ≤ 3`"],
    ),
    # 自前の RAII ガード。
    (
        "34-raii/guard.cpp",
        "c++17",
        {"only": ["with_guard", "FileGuard::FileGuard"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "34-raii/guard.cpp",
        "c++17",
        {"only": ["by_hand"], "check_all": True},
        1,
        ["資源の解放忘れ"],
    ),
    # デストラクタの本体。宣言どおり手放しているかを、本体だけを見て確かめる。
    (
        "34-raii/guard.cpp",
        "c++17",
        {"only": ["FileGuard::~FileGuard"], "check_all": True},
        0,
        ["証明できた"],
    ),
    (
        "34-raii/guard.cpp",
        "c++17",
        {"only": ["LeakyGuard::~LeakyGuard"], "check_all": True},
        1,
        ["資源の解放忘れ"],
    ),
    (
        "34-raii/guard.cpp",
        "c++17",
        {"only": ["DoubleGuard::~DoubleGuard"], "check_all": True},
        1,
        ["二重解放"],
    ),
    # 構築子が握ると宣言しているのに、どこも手放すと宣言していないクラス。
    (
        "34-raii/guard.cpp",
        "c++17",
        {"only": ["with_forgotten"], "check_all": True},
        1,
        ["どのメンバ関数も手放すと宣言していない", "資源の解放忘れ"],
    ),
    # memcpy の長さが領域に収まること、ヒープの範囲外、終端イテレータの参照外し。
    (
        "18-cmemory/memcpy.cpp",
        "c++17",
        {"only": ["copy_apart", "shift_left_ok", "copy_halves"]},
        0,
        ["証明できた"],
    ),
    # テンプレート。実体化したものだけが検証できる。実引数を書かない契約は
    # 実体化したものすべてに、書けばその実体だけに当たる。
    (
        "36-template/generic.cpp",
        "c++17",
        {
            "only": [
                "twice<int>",
                "twice<long>",
                "Ring<int, 4>::push",
                "Ring<int, 4>::at",
                "fill_ring",
            ],
            "check_all": True,
        },
        0,
        ["証明できた", "全正当性"],
    ),
    (
        "36-template/generic.cpp",
        "c++17",
        {"only": ["overfill_ring"], "check_all": True},
        1,
        ["`Ring<int, 4>::push` の事前条件"],
    ),
    (
        "36-template/generic.cpp",
        "c++17",
        {"only": ["twice_unchecked<int>"], "check_all": True},
        1,
        ["符号付き整数のオーバーフロー"],
    ),
    # 仕様のなかだけで使う関数と、帰納法で証明する補題。
    (
        "37-ghost/summation.cpp",
        "c++17",
        {"only": ["sum_loop", "sum_closed"]},
        1,
        [
            "帰納法: 引数 `n` について",
            "証明できた。以後の関数ではこの補題を仮定として使う",
            "証明できた: 未定義動作が起きず、事後条件を満たす",
        ],
    ),
    (
        "37-ghost/summation.cpp",
        "c++17",
        {"only": ["sum_loop_broken"]},
        1,
        ["ループ不変条件（保存）"],
    ),
    # 値に依存する型。契約は書かず、処理系が知っているものだけで証明する。
    (
        "38-dependent/dependent.cpp",
        "c++17",
        {
            "extra_args": ["-Iinclude"],
            "only": ["clamp_to_percent", "sum_of_two", "third_element", "first_of"],
        },
        0,
        ["処理系が知っている、値に依存する型", "proof::ranged<int, 0, 100>"],
    ),
    # 添字の型が範囲を持っているので、`at` は事前条件なしで境界が証明できる。
    (
        "38-dependent/dependent.cpp",
        "c++17",
        {
            "extra_args": ["-Iinclude"],
            "check_all": True,
            "only": ["proof::vec<int, 4>::at"],
        },
        0,
        ["未定義動作: 範囲外アクセス: 2 件"],
    ),
    # 範囲を確かめずに型へ入れると、構築の事前条件で止まる。
    (
        "38-dependent/dependent.cpp",
        "c++17",
        {"extra_args": ["-Iinclude"], "only": ["unchecked_percent"]},
        1,
        ["`proof::ranged<int, 0, 100>::ranged` の事前条件"],
    ),
    # ビットフィールド。幅から決まる値域、切り捨て、隣の欄が変わらないこと。
    (
        "39-bitfield/flags.cpp",
        "c++17",
        {},
        0,
        ["red_of", "neighbour_kept", "signed_range"],
    ),
    # 共用体。書いたメンバを読む形は通り、別のメンバを読む形は反例になる。
    (
        "40-union/variant.cpp",
        "c++17",
        {"only": ["round_trip", "integer_of"]},
        0,
        ["round_trip", "integer_of"],
    ),
    (
        "40-union/variant.cpp",
        "c++17",
        {"only": ["punned"]},
        1,
        ["活性でないメンバ `i` を読み出している"],
    ),
    # 契約の無い関数を通したあとは、活性なメンバが分からなくなる。
    (
        "40-union/variant.cpp",
        "c++17",
        {"only": ["after_opaque"]},
        1,
        ["どのメンバが活性か分からなくなっている"],
    ),
    # 使われていない実体を、ソースを書き換えずに実体化して検証する。short で
    # 実体化すると、整数昇格のあとで切り詰められるので契約が破れる。
    (
        "36-template/generic.cpp",
        "c++17",
        {"instantiate": ["twice<short>"], "only": ["twice"]},
        1,
        ["実体化して検証する（関数テンプレート）", "twice<short>"],
    ),
    # クラステンプレートの新しい実体を、契約を 1 行も足さずに検証する。処理系が
    # 知っている型なら、実体ごとの契約もそのたびに組み立てられる。
    (
        "38-dependent/dependent.cpp",
        "c++17",
        {
            "extra_args": ["-Iinclude"],
            "instantiate": ["proof::ranged<int, -5, 5>"],
            "check_all": True,
            "only": ["proof::ranged<int, -5, 5>::add"],
        },
        0,
        [
            "実体化して検証する（クラステンプレート）",
            "proof::ranged<int, -5, 5>",
            "中身は -5 以上 5 以下の int である",
        ],
    ),
    # 仮想呼び出し。基底の契約で要約し、派生がその契約を満たすことを確かめる。
    # 抽象基底の参照を通した呼び出し。行き先が引けないので、関数ごと諦めずに
    # 「確かめていない」として先へ進む。
    (
        "42-virtual/shape.cpp",
        "c++17",
        {"only": ["through_abstract"]},
        1,
        ["仮想呼び出しの行き先が引けないため"],
    ),
    (
        "42-virtual/shape.cpp",
        "c++17",
        {"only": ["double_area", "square_area", "Square::area"]},
        0,
        [
            "基底に書かれた契約を引き継いで検証する",
            "仮想呼び出し（静的な型に書かれた契約だけで要約",
            "Square::area ← Shape::area",
        ],
    ),
    (
        "42-virtual/shape.cpp",
        "c++17",
        {"only": ["Broken::area"]},
        1,
        ["契約の出どころ: 基底クラスに書かれた契約（引き継ぎ）", "事後条件"],
    ),
    # 多重継承。2 つめの基底の契約も、上書きしている実装の証明義務になる。
    (
        "42-virtual/shape.cpp",
        "c++17",
        {"only": ["bytes_of"]},
        0,
        ["Record::bytes ← Sized::bytes"],
    ),
    (
        "42-virtual/shape.cpp",
        "c++17",
        {"only": ["Record::bytes"]},
        1,
        ["契約の出どころ: 基底クラスに書かれた契約（引き継ぎ）", "事後条件 `1 ≤ result`"],
    ),
    # 仮想継承。基底の部分オブジェクトも vptr も読み飛ばして基底を拾う。
    (
        "42-virtual/shape.cpp",
        "c++17",
        {"only": ["read_twice", "Scaled::read", "scaled_reading"]},
        0,
        ["Scaled::read ← Reading::read"],
    ),
    # 空でない列・null でないポインタ・0 でない除数。検査が型へ移る。
    (
        "41-nonempty/head.cpp",
        "c++17",
        {
            "extra_args": ["-Iinclude"],
            "only": ["first_and_last", "through", "divide"],
        },
        0,
        ["proof::non_empty<int>", "proof::not_null<int>", "proof::nonzero<int>"],
    ),
    (
        "41-nonempty/head.cpp",
        "c++17",
        {"extra_args": ["-Iinclude"], "only": ["unchecked_front"]},
        1,
        ["`proof::non_empty<int>::non_empty` の事前条件"],
    ),
    (
        "43-goto/jump.cpp",
        "c++17",
        {"only": ["find_first", "two_buffers"]},
        0,
        ["ループ不変条件（保存）", "停止性（測度の減少）"],
    ),
    (
        "43-goto/jump.cpp",
        "c++17",
        {"only": ["double_release"]},
        1,
        ["二重解放"],
    ),
    (
        "43-goto/jump.cpp",
        "c++17",
        {"only": ["skips_init"]},
        1,
        ["不定値の読み出し"],
    ),
    (
        "44-funcptr/dispatch.cpp",
        "c++17",
        {
            "only": [
                "through_pointer",
                "chosen",
                "callback_field",
                "pick_member",
                "virtual_member",
                "tagged_kind",
            ]
        },
        0,
        ["add_one", "Counter::twice", "仮想呼び出し（静的な型に書かれた契約だけで要約"],
    ),
    (
        "44-funcptr/dispatch.cpp",
        "c++17",
        {"only": ["call_null"]},
        1,
        ["null の関数ポインタを呼び出している"],
    ),
    (
        "45-ctor/forgot.cpp",
        "c++17",
        {"only": ["both_initialised", "assigned_later"]},
        0,
        ["Both::Both", "Pair::Pair"],
    ),
    (
        "45-ctor/forgot.cpp",
        "c++17",
        {"only": ["read_member", "read_through_member"]},
        1,
        [
            "未初期化の `p.b_` を読み出している",
            "未初期化の `p.b_` を `Pair::sum` が読み出している",
        ],
    ),
    (
        "46-aliasing/punning.cpp",
        "c++17",
        {
            "only": [
                "as_signed",
                "by_memcpy",
                "first_byte",
                "second_byte",
                "byte_at",
                "shifted_by_four",
                "last_byte",
            ]
        },
        0,
        [],
    ),
    (
        "46-aliasing/punning.cpp",
        "c++17",
        {"only": ["eight_bytes_on", "one_byte_past"]},
        1,
        ["範囲外アクセス"],
    ),
    (
        "46-aliasing/punning.cpp",
        "c++17",
        {"only": ["shifted_by_one"]},
        1,
        ["配置の境界に乗っていないアクセス"],
    ),
    (
        "46-aliasing/punning.cpp",
        "c++17",
        {"only": ["past_the_end"]},
        1,
        ["要素数 1 × 4 バイト"],
    ),
    (
        "46-aliasing/punning.cpp",
        "c++17",
        {"only": ["punned_write", "read_as_int"]},
        1,
        ["型を読み替えたアクセス", "[basic.lval]/11"],
    ),
]


def run_case(name: str, std: str, options: dict) -> tuple[int, str]:
    source = EXAMPLES / name
    spec_path = next(
        (p for p in (source.with_suffix(".proof"), source.with_suffix(".antt")) if p.exists()),
        source.with_suffix(".proof"),
    )
    buffer = io.StringIO()
    # 警告は stderr に出る。契約が使われていないことの見張りはそれを見るので、
    # どちらも同じところへ集める。
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        code = verify_file(
            source,
            [EXAMPLES / options["spec"]]
            if options.get("spec")
            else (spec_path if spec_path.exists() else None),
            std=std,
            clang=CLANG,
            unroll=options.get("unroll", 8),
            timeout_ms=options.get("timeout_ms", 20000),
            only=options.get("only"),
            show_cir=False,
            show_env=False,
            check_all=options.get("check_all", False),
            check_nan=options.get("check_nan", False),
            extra_args=options.get("extra_args"),
            instantiate=options.get("instantiate"),
        )
    return code, buffer.getvalue()


# 成果物の往復を確かめる例。検証条件の種別が互いに違うものを選んである。
# 書き出せない種別があると、成果物の意味（検証器を通さずに解き直せること）が
# その分だけ崩れるので、種別ごとに一度は通しておきたい。
_CERTIFICATE_CASES = [
    ("01-integer/add.cpp", "c++17"),      # 桁あふれ、事後条件
    ("50-range/algorithm.cpp", "c++23"),  # 範囲にならないイテレータの対
    ("46-aliasing/punning.cpp", "c++17"), # 型を読み替えたアクセス
    ("40-union/variant.cpp", "c++17"),    # 活性でないメンバ
    ("43-goto/jump.cpp", "c++17"),        # ラベルを切れ目にした不変条件
]


def check_certificate() -> int:
    """証明の成果物を書き出し、検証器を通さずに解き直せることを確かめる。

    ここで見たいのは、書き出した問いだけでソルバが同じ答えを出すことである。
    記号実行が C++ の意味を写せているかはここでは問わない（それは上の例が見る）。
    """
    for name, std in _CERTIFICATE_CASES:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "proof"
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(
                io.StringIO()
            ):
                driver_main(
                    [
                        str(EXAMPLES / name),
                        "--clang",
                        CLANG,
                        "--std",
                        std,
                        "--all",
                        "--emit-proof",
                        str(out),
                    ]
                )
            if not (out / "manifest.json").exists():
                print(f"NG  証明の成果物: {name} で書き出せなかった")
                print(buffer.getvalue())
                return 1
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = driver_main(["--recheck", str(out)])
            text = buffer.getvalue()
            if code != 0 or "書き出した証明をすべて解き直せた" not in text:
                print(f"NG  証明の成果物: {name} を解き直せなかった")
                print(text)
                return 1
    print(f"OK  証明の成果物を書き出して解き直す（{len(_CERTIFICATE_CASES)} 例）")
    return 0


def check_baseline() -> int:
    """既知の未証明を基準線に残し、新しい失敗はそれでも落ちることを確かめる。

    基準線は失敗を黙らせる仕組みなので、広く当たりすぎると新しい失敗まで飲み
    込む。既存のコードに当て始めるときに頼る機能で、ここが緩いと「通っている」
    ことに意味がなくなる。
    """
    source = EXAMPLES / "01-integer" / "undefined_behavior.cpp"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "baseline.txt"
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            driver_main(
                [str(source), "--clang", CLANG, "--all", "--write-baseline", str(path)]
            )
        if not path.exists() or not path.read_text(encoding="utf-8").strip():
            print("NG  基準線: 書き出せなかった")
            print(buffer.getvalue())
            return 1
        lines = [
            line
            for line in path.read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")
        ]
        if not lines:
            print("NG  基準線: 中身が空だった")
            return 1

        # 挙げたものは失敗に数えない。
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = driver_main(
                [str(source), "--clang", CLANG, "--all", "--baseline", str(path)]
            )
        if code != 0:
            print("NG  基準線: 挙げた未証明が失敗のままだった")
            print(buffer.getvalue())
            return 1

        # 1 行減らせば、その分はまた失敗になる。黙らせているのが「挙げたものだけ」
        # であることの裏返しである。
        path.write_text("\n".join(lines[1:]) + "\n", encoding="utf-8")
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = driver_main(
                [str(source), "--clang", CLANG, "--all", "--baseline", str(path)]
            )
        if code == 0:
            print("NG  基準線: 挙げていない未証明まで飲み込んでいる")
            print(buffer.getvalue())
            return 1
        print("OK  基準線に挙げた未証明だけを失敗から外す")
        return 0


def check_json() -> int:
    """CI から読む JSON が、読める形で、位置まで入っていること。

    この出力は人ではなく道具が読む。鍵の名前や入れ子が変わると、読む側が黙って
    壊れる。落ちた条件の位置（ファイル・行・列）が入っていることまで見る。
    """
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "report.json"
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
            driver_main(
                [
                    str(EXAMPLES / "01-integer" / "undefined_behavior.cpp"),
                    "--clang",
                    CLANG,
                    "--all",
                    "--json",
                    str(out),
                ]
            )
        if not out.exists():
            print("NG  JSON: 書き出されなかった")
            print(buffer.getvalue())
            return 1
        try:
            report = json.loads(out.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"NG  JSON: 読めない（{exc}）")
            return 1
        for key in ("source", "std", "functions"):
            if key not in report:
                print(f"NG  JSON: 最上位に {key} が無い")
                return 1
        refuted = [
            ob
            for func in report["functions"]
            for ob in func.get("obligations", [])
            if ob.get("status") == "refuted"
        ]
        if not refuted:
            print("NG  JSON: 反例が 1 件も入っていない（この例には必ずある）")
            return 1
        for key in ("kind", "label", "message", "status", "file", "line", "column"):
            if key not in refuted[0]:
                print(f"NG  JSON: 反例に {key} が無い")
                return 1
        if not isinstance(refuted[0]["line"], int):
            print("NG  JSON: 行が数で入っていない")
            return 1
        print("OK  CI から読む JSON に、落ちた条件が位置つきで入る")
        return 0


def check_emit_llvm() -> int:
    """検証を通ったときだけ LLVM IR を書き出し、印を付けても壊れないこと。

    印は後段の道具が読むものなので、付けた結果が LLVM IR として読めなくなって
    いれば本末転倒である。アセンブルできるところまで確かめる。
    """
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out.ll"
        proof = Path(tmp) / "proof"
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = driver_main(
                [
                    str(EXAMPLES / "01-integer" / "add.cpp"),
                    "--clang",
                    CLANG,
                    "--emit-proof",
                    str(proof),
                    "--emit-llvm",
                    str(out),
                ]
            )
        if code != 0 or not out.exists():
            print("NG  LLVM IR: 検証を通ったのに書き出されなかった")
            print(buffer.getvalue())
            return 1
        text = out.read_text(encoding="utf-8")
        for marker in ("!proof_cpp.verified", "!proof_cpp.manifest", "_Z3addii"):
            if marker not in text:
                print(f"NG  LLVM IR: 印に {marker} が無い")
                return 1
        built = subprocess.run(
            [CLANG, "-x", "ir", "-c", str(out), "-o", str(Path(tmp) / "out.o")],
            capture_output=True,
            text=True,
        )
        if built.returncode != 0:
            print("NG  LLVM IR: 印を付けたものがアセンブルできない")
            print(built.stdout + built.stderr)
            return 1

        # 検証を通らなければ書き出さない。未証明のコードが後段へ流れない。
        missing = Path(tmp) / "never.ll"
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(io.StringIO()):
            code = driver_main(
                [
                    str(EXAMPLES / "01-integer" / "undefined_behavior.cpp"),
                    "--clang",
                    CLANG,
                    "--all",
                    "--emit-llvm",
                    str(missing),
                ]
            )
        if code == 0 or missing.exists():
            print("NG  LLVM IR: 検証を通らないのに書き出してしまった")
            return 1
        print("OK  検証を通った分だけ LLVM IR を書き出す")
        return 0


def check_dependent_repo() -> int:
    """値に依存する型のライブラリが、単体で配れる形に組み立つことを確かめる。

    ヘッダと、検証器が持っているその知識は、食い違うと利用側が気づけない。
    別リポジトリとして配るときは写しを置かずにここから組み立てるので、その
    組み立てが通ること、そして組み立てたものが素のコンパイラだけで動くことを
    見る（proof_cpp を使わなくてもライブラリとして成り立っている、という主張の
    裏付けになる）。
    """
    script = ROOT / "tools" / "dependent-repo" / "make.sh"
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "proof_cpp_dependent"
        built = subprocess.run(
            [str(script), str(out)], capture_output=True, text=True
        )
        if built.returncode != 0:
            print("NG  ライブラリの切り出し: 組み立てに失敗した")
            print(built.stdout + built.stderr)
            return 1
        shipped = out / "include" / "proof" / "dependent.hpp"
        source = ROOT / "include" / "proof" / "dependent.hpp"
        if shipped.exists() and shipped.read_text() != source.read_text():
            print("NG  ライブラリの切り出し: 配るヘッダが原本と違う")
            return 1
        missing = [
            name
            for name in (
                "include/proof/dependent.hpp",
                ".github/workflows/build.yml",
                "README.md",
                "README.ja.md",
                "LICENSE",
                "CMakeLists.txt",
                "tests/standalone.cpp",
            )
            if not (out / name).exists()
        ]
        if missing:
            print("NG  ライブラリの切り出し: " + "、".join(missing) + " が無い")
            return 1
        binary = out / "standalone"
        compiled = subprocess.run(
            [
                CLANG,
                "-std=c++17",
                "-Wall",
                "-Wextra",
                f"-I{out / 'include'}",
                str(out / "tests" / "standalone.cpp"),
                "-o",
                str(binary),
            ],
            capture_output=True,
            text=True,
        )
        if compiled.returncode != 0:
            print("NG  ライブラリの切り出し: 素のコンパイラで通らなかった")
            print(compiled.stdout + compiled.stderr)
            return 1
        ran = subprocess.run([str(binary)], capture_output=True, text=True)
        if ran.returncode != 0:
            print("NG  ライブラリの切り出し: 組み立てたものが走らなかった")
            print(ran.stdout + ran.stderr)
            return 1
        print("OK  ライブラリを単体で配れる形に組み立てる")
        return 0


def main() -> int:
    failures = 0
    # 書いた契約が、どの関数にも付かないまま終わっていないか。名前の綴り違いや
    # 多重定義の取り違えで起きる。検証器は警告を出すが例そのものは通るので、
    # 見落としやすい（実際に `Box::operator int` で見落とした）。`--only` で
    # 絞っても、この警告は出ない作りなので、ここで見れば足りる。
    unused: list[str] = []
    for name, std, options, want_code, want_text in CASES:
        code, output = run_case(name, std, options)
        for line in output.splitlines():
            if "この契約は使われていない" in line:
                unused.append(f"{name}: {line.strip()}")
        problems = []
        if code != want_code:
            problems.append(f"終了コード {code}（期待 {want_code}）")
        for text in want_text:
            if text not in output:
                problems.append(f"出力に {text!r} が無い")
        label = f"{name} [{std}]" + (" --all" if options.get("check_all") else "")
        if problems:
            failures += 1
            print(f"NG  {label}: " + "、".join(problems))
            print(output)
        else:
            print(f"OK  {label}")
    if unused:
        print("NG  書いた契約が、どれも使われている")
        for line in sorted(set(unused))[:5]:
            print(f"    {line}")
        failures += 1
    else:
        print("OK  書いた契約が、どれも使われている")

    extra = check_certificate()
    extra += check_baseline()
    extra += check_emit_llvm()
    extra += check_json()
    extra += check_dependent_repo()
    print()
    print(f"{len(CASES) - failures}/{len(CASES)} 件が期待どおり")
    return 1 if (failures or extra) else 0


if __name__ == "__main__":
    sys.exit(main())
