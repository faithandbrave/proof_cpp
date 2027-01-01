"""照合表の項目ごとに、通る例と落ちる例の両方があるかを数える。

落ちる例しか無い項目は、誤った反例を入れても気づけない。実際、`iter_swap` を
「同じ列から」の検査に入れて、正しい使い方が反例になっていた。

検証条件の種別でも同じことを数えてみたが、そちらは当てにならない。事前条件で
安全になる場合は検証条件を立てないので、未定義動作の検査の多くは反例としてしか
成果物に出てこない（数えると 22 種が「反例しか無い」と出る）。安全な使い方は、
検証条件を立てずに通っている。項目の側で数えるのが当たりだった。

The same count over the kinds of verification condition is not informative: a
case made safe by a precondition raises no condition at all, so most checks for
undefined behaviour appear in the artifact only as counterexamples.
"""
from __future__ import annotations

import collections
import pathlib
import re
import subprocess
import sys

root = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
from cirproof import stdlib  # noqa: E402

passing = collections.defaultdict(set)
failing = collections.defaultdict(set)
for src in sorted((root / "examples").rglob("*.cpp")):
    if "cmake-project" in str(src):
        continue
    rel = src.relative_to(root)
    out = subprocess.run(
        [str(root / "verify"), str(rel), "--std", "c++23", "--all"],
        capture_output=True, text=True, cwd=root).stdout
    for block in re.split(r"^── 関数 ", out, flags=re.M)[1:]:
        name = block.split()[0]
        used = re.search(r"契約を使って置き換えた呼び出し: (.*)", block)
        if not used:
            continue
        proved = "→ 証明できた" in block or "検証条件はすべて成立した" in block
        for entry in used.group(1).split("、"):
            entry = entry.strip()
            if not entry:
                continue
            (passing if proved else failing)[entry].add(f"{rel.name}::{name}")

# 通る例を書けないもの。理由つきで並べる。
# Entries for which a passing example cannot be written, with the reason.
CANNOT_PASS = {
    "strnlen": (
        "macOS の `<cstring>` が `_LIBC_COUNT` 付きで宣言していて、"
        "ClangIR が読めずコンパイルが通らない"
    ),
}

names = {e.name for e in stdlib.ENTRIES} - set(CANNOT_PASS)
used_at_all = (set(passing) | set(failing)) & names
only_failing = sorted(n for n in used_at_all if n not in passing)
print(f"例で当たった項目: {len(used_at_all)} / 照合表 {len(names)} 項目")
if not used_at_all:
    raise SystemExit("NG  例から当たった項目が 1 つも無い（読み取りが壊れている）")
for name in only_failing:
    print(f"    {name[:70]}")
if only_failing:
    print(
        f"\n落ちる例しか無い項目が {len(only_failing)} ある。"
        "誤った反例を入れても気づけないので、通る例を足していく"
    )
    raise SystemExit(1)
print(
    "\n照合表の項目は、どれも通る例と落ちる例の両方から当たっている"
    f"（通る例を書けないものが {len(CANNOT_PASS)} 件。理由は CANNOT_PASS にある）"
)
