#!/usr/bin/env python3
"""例に出る関数名のうち、綴りへ戻せないものを数えて種別に分ける。

マングル名を綴りへ戻せないと、利用者はその関数に契約を書けない。警告は出るが
「この翻訳単位に見つからない」としか言わないので、綴りの問題だとは読めない。

実際に 2 件見つかっている。

  制約つきテンプレート  `Tk`（コンセプト）と `Q`（requires 節）を読めず、
                        `twice<int>` と綴り直せなかった
  ラムダ                綴れないわけではなく、マングル名で指せた。それを
                        案内に出していなかった

綴りへ戻せない名前そのものは大量にある（libc++ の内部）。問題になるのは、
利用者が契約を書きたい相手だけである。そこで、扱いが決まっている 3 種類に
分け、どれにも当たらないものを挙げる。

    .venv/bin/python tools/unspelled_names.py

例ごとのコンパイル引数は、回帰テストの一覧（`tests/test_examples.py` の
`CASES`）から読む。手で並べると `-Iinclude` が要る例を取りこぼす。
"""

from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from cirproof.driver import _default_clang, emit_cir  # noqa: E402
from cirproof.parse import demangle  # noqa: E402

#: 扱いが決まっている種別。ここに当たらない名前が出たら、利用者が契約を
#: 書きたいのに指し方が分からない、という形かもしれない。
KINDS = (
    # 呼び出し調整のための中継。見出しの直後に行き先を書いている。
    ("thunk", re.compile(r"^_ZT[hv]")),
    # libc++ の中で作られたラムダ。利用者が契約を書く対象ではない。
    ("std の内部に作られたラムダ", re.compile(r"^_ZZ+(?:NSt|St)")),
    # std のメンバ関数そのもの。綴りへ戻せないのは ABI タグ（`B11n240000qe23`）
    # や、深く入れ子になったテンプレートのためである。契約は照合表が
    # マングル名の断片で引くので、綴りへ戻せなくても効く。
    ("std のメンバ関数", re.compile(r"^_ZN?K?S[tio]")),
    # 利用者が書いたラムダ。手がかりでマングル名をそのまま出す。
    ("利用者のラムダ", re.compile(r"(?:\$_\d+|Ul.*?E_)\d*cl")),
)

#: 読み取りの下限。これを下回ったら、測れていないのに「きれい」と言っている。
#: 道具 4 つが読み取り 0 件で通っていたことがある。
LEAST_NAMES = 1000


def classify(symbol: str) -> str | None:
    for name, pattern in KINDS:
        if pattern.search(symbol):
            return name
    return None


def main() -> int:
    import test_examples as te

    clang = _default_clang()

    # 例ごとの追加引数も登録から読む。`-Iexamples/cmake-project/include` が
    # 要る例があり、手で並べると取りこぼす。
    wanted: dict[tuple[str, str], list[str]] = {}
    for case in te.CASES:
        key = (case[0], case[1])
        extra = list(case[2].get("extra_args", []))
        if key not in wanted or len(extra) > len(wanted[key]):
            wanted[key] = extra

    seen: set[str] = set()
    unspelled: dict[str, str] = {}
    failed: list[str] = []
    for (rel, std), extra in sorted(wanted.items()):
        src = ROOT / "examples" / rel
        try:
            cir = emit_cir(src, std, clang, ["-Iinclude", "-I."] + extra)
        except Exception as exc:  # noqa: BLE001
            failed.append(f"{rel}: {str(exc).splitlines()[0][:60]}")
            continue
        for sym in re.findall(r"cir\.func[^@]*@(\S+?)\(", cir):
            if sym in seen:
                continue
            seen.add(sym)
            if sym.startswith("_Z") and demangle(sym) == sym:
                unspelled.setdefault(sym, rel)

    print(f"見た関数名: {len(seen)}")
    print(f"綴りへ戻せない: {len(unspelled)}")
    if failed:
        print(f"ClangIR を作れなかった例: {len(failed)} 件")
        for line in failed[:5]:
            print(f"    {line}")

    tally: dict[str, int] = {}
    unknown: list[tuple[str, str]] = []
    for sym, rel in sorted(unspelled.items()):
        kind = classify(sym)
        if kind is None:
            unknown.append((sym, rel))
        else:
            tally[kind] = tally.get(kind, 0) + 1
    for name, _ in KINDS:
        print(f"    {name}: {tally.get(name, 0)} 件")

    if len(seen) < LEAST_NAMES:
        print(
            f"\nNG: 関数名を {len(seen)} 件しか読めていない"
            f"（下限 {LEAST_NAMES}）。測れていない。"
        )
        return 1
    if unknown:
        print(f"\nNG: どの種別にも当たらない名前が {len(unknown)} 件ある。")
        for sym, rel in unknown[:20]:
            print(f"    {sym[:70]}  ({rel})")
        print(
            "利用者が契約を書きたい相手なら、指し方を案内するか、綴りへ"
            "戻せるようにすること。"
        )
        return 1
    print("\nどの名前も、扱いの決まった種別に収まっている。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
