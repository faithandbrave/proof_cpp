"""examples/ の各例が期待どおりの結果になることを確かめる回帰テスト。

    .venv/bin/python -m tests.test_examples
"""

from __future__ import annotations

import io
import contextlib
import sys
import os
from pathlib import Path

from cirproof.driver import DEFAULT_CLANG, verify_file

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
CLANG = DEFAULT_CLANG

# (ソース, 言語バージョン, 追加引数, 期待する終了コード, 出力に含まれるべき文字列)
CASES = [
    ("add.cpp", "c++17", {}, 0, ["証明できた"]),
    ("abs.cpp", "c++17", {}, 0, ["証明できた"]),
    ("max2.cpp", "c++17", {}, 0, ["証明できた"]),
    ("divide.cpp", "c++17", {}, 0, ["証明できた"]),
    ("add_short.cpp", "c++17", {}, 0, ["証明できた"]),
    ("at.cpp", "c++17", {}, 0, ["証明できた"]),
    ("sum_to.cpp", "c++17", {}, 0, ["ループ不変条件（保存）", "証明できた"]),
    ("contract_in_source.cpp", "c++17", {}, 0, ["ソース内の契約", "証明できた"]),
    # 左シフトは C++17 では未定義動作、C++20 以降は定義された動作。
    ("shift.cpp", "c++17", {}, 1, ["負の値の左シフト", "左シフトの桁あふれ"]),
    ("shift.cpp", "c++20", {}, 0, ["証明できた"]),
    # 中点計算は素朴な実装だけが落ちる。
    ("midpoint.cpp", "c++17", {}, 1, ["midpoint_naive", "符号付き整数の加算"]),
    # 関数をまたいだ検証。呼び出し側で事前条件を証明する。
    ("pipeline.cpp", "c++17", {"only": ["percentage", "safe_report"]}, 0, ["証明できた"]),
    ("pipeline.cpp", "c++17", {"only": ["report"]}, 1, ["呼び出し先の事前条件", "whole = 0"]),
    # 外部入力の扱い。
    (
        "input_validation.cpp",
        "c++17",
        {"only": ["apply_checked", "apply_trusted", "pick_masked"]},
        0,
        ["信頼の置きどころ", "証明できた"],
    ),
    (
        "input_validation.cpp",
        "c++17",
        {"only": ["apply_unchecked"]},
        1,
        ["呼び出し先の事前条件", "外部関数として扱った呼び出し"],
    ),
    ("input_validation.cpp", "c++17", {"only": ["pick_raw"], "check_all": True}, 1,
     ["範囲外アクセス", "read_byte() の戻り値"]),
    # 契約なしの未定義動作検査。
    (
        "undefined_behavior.cpp",
        "c++17",
        {"check_all": True},
        1,
        ["不定値の読み出し", "範囲外アクセス", "0 による剰余算", "符号付き整数の乗算"],
    ),
    # C++26 では不定値の読み出しはエラー性動作として区別される。
    (
        "undefined_behavior.cpp",
        "c++26",
        {"check_all": True, "only": ["read_uninitialized"]},
        1,
        ["エラー性動作"],
    ),
]


def run_case(name: str, std: str, options: dict) -> tuple[int, str]:
    source = EXAMPLES / name
    spec_path = source.with_suffix(".proof")
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = verify_file(
            source,
            spec_path if spec_path.exists() else None,
            std=std,
            clang=CLANG,
            unroll=options.get("unroll", 8),
            timeout_ms=options.get("timeout_ms", 20000),
            only=options.get("only"),
            show_cir=False,
            show_env=False,
            check_all=options.get("check_all", False),
        )
    return code, buffer.getvalue()


def main() -> int:
    failures = 0
    for name, std, options, want_code, want_text in CASES:
        code, output = run_case(name, std, options)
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
    print()
    print(f"{len(CASES) - failures}/{len(CASES)} 件が期待どおり")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
