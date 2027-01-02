#!/usr/bin/env python3
"""宣言されている検証条件の種別のうち、例で一度も立たないものを数える。

立たない種別は、壊れていても気づけない。種別ごとの検査は、例が 1 つも無ければ
「書いたつもり」のままになる。

例ごとに、登録された言語バージョンで走らせる。左シフトの検査は C++20 で規定が
変わり、不定値の読み出しは C++26 でエラー性動作になるので、版を固定して数えると
取りこぼす（実際 c++23 だけで数えて 4 種が「立たない」と出た）。

Counts the declared kinds of verification condition that no example raises. Each
example runs under the language version its registration names: fixing one
version misses the checks whose wording changes with the standard.
"""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys
import tempfile

root = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
sys.path.insert(0, str(root / "tests"))

import test_examples  # noqa: E402

# 立ちようがない種別。理由つきで並べる。
# Kinds that cannot be raised, with the reason.
CANNOT_RAISE = {
    "unsigned-overflow": (
        "ClangIR が `nuw`（折り返しを起こさないという印）を付けた演算にだけ"
        "働くが、実測した範囲では ClangIR がその印を付けない"
    ),
}


def main() -> int:
    listed = set(
        re.findall(
            r"^  ([a-z][\w.-]+)\s",
            subprocess.run(
                [str(root / "verify"), "--list-kinds"],
                capture_output=True,
                text=True,
                cwd=root,
            ).stdout,
            re.M,
        )
    )
    if len(listed) < 40:
        return print_and_fail(f"NG  種別を {len(listed)} 個しか読めていない")

    stds: dict[str, set[str]] = {}
    for case in test_examples.CASES:
        path, std = case[0], case[1]
        stds.setdefault(path, set()).add(std)

    raised: set[str] = set()
    for path, versions in sorted(stds.items()):
        source = root / "examples" / path
        if not source.exists():
            continue
        for std in sorted(versions):
            with tempfile.TemporaryDirectory() as tmp:
                out = pathlib.Path(tmp) / "c"
                subprocess.run(
                    [
                        str(root / "verify"),
                        f"examples/{path}",
                        "--std",
                        std,
                        "--all",
                        "--check-nan",
                        "--emit-proof",
                        str(out),
                        "-X=-Iinclude",
                    ],
                    capture_output=True,
                    text=True,
                    cwd=root,
                )
                manifest = out / "manifest.json"
                if manifest.exists():
                    for entry in json.loads(manifest.read_text()).get("entries", []):
                        raised.add(entry.get("kind"))

    dead = sorted(listed - raised - set(CANNOT_RAISE))
    print(f"宣言されている種別: {len(listed)} ／ 例で立った種別: {len(raised & listed)}")
    for kind in dead:
        print(f"    {kind}")
    if dead:
        print(
            f"\n例で一度も立たない種別が {len(dead)} ある。"
            "立たない種別は、壊れていても気づけない"
        )
        return 1
    print(
        "\n宣言されている種別は、どれも例から立っている"
        f"（立ちようがないものが {len(CANNOT_RAISE)} 件。理由は CANNOT_RAISE にある）"
    )
    return 0


def print_and_fail(message: str) -> int:
    print(message)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
