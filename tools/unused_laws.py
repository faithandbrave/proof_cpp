#!/usr/bin/env python3
"""コンセプトから導く法則のうち、どの例でも要らないものを数える。

法則を表に書いても、それを使う例が無ければ、壊れていても気づけない。実際、
同値関係の 3 法則を入れたとき、最初の例は反射性だけで通っていた。対称性を
表から外しても例は通ったままで、置物になっていた。

各法則を 1 つずつ表から外し、落ちる例があるかを見る。落ちる例が無ければ、
その法則は誰にも使われていない。

    .venv/bin/python tools/unused_laws.py

例ごとのコンパイル引数は、回帰テストの一覧（`tests/test_examples.py` の
`CASES`）から読む。
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from cirproof import axioms  # noqa: E402

#: 意図して例を置いていない法則。理由を書く。
NO_EXAMPLE_NEEDED = {
    "deterministic": (
        "未解釈関数にした時点で成り立つので、論理式を足していない。外しても"
        "何も変わらないのが正しい"
    ),
}


def examples_using_concepts() -> list[tuple[str, str, list[str]]]:
    """コンセプトを使う例を、回帰テストの一覧から拾う。"""
    import test_examples as te

    out = []
    for case in te.CASES:
        rel, std, opts = case[0], case[1], case[2]
        if not rel.startswith("90-ordering/"):
            continue
        only = list(opts.get("only", []))
        if only:
            out.append((rel, std, only))
    return out


def run(rel: str, std: str, only: list[str]) -> bool:
    """その例が通るか。"""
    args = [str(ROOT / "verify"), str(ROOT / "examples" / rel), "--std", std]
    for name in only:
        args += ["--only", name]
    done = subprocess.run(args, capture_output=True, text=True)
    return "証明できなかった" not in done.stdout


def main() -> int:
    cases = examples_using_concepts()
    if not cases:
        print("NG: コンセプトを使う例が 1 つも無い。測れていない。")
        return 1
    print(f"コンセプトを使う例: {len(cases)} 件")

    source = ROOT / "cirproof" / "axioms.py"
    original = source.read_text(encoding="utf-8")
    laws = sorted({p for r in axioms.CONCEPT_REQUIREMENTS for p in r.properties})
    unused = []
    try:
        for law in laws:
            if law in NO_EXAMPLE_NEEDED:
                print(f"    {law}: 例は要らない（{NO_EXAMPLE_NEEDED[law]}）")
                continue
            # その法則だけを表から抜く。
            broken = original.replace(f'"{law}", ', "").replace(f', "{law}"', "")
            if broken == original:
                print(f"NG: `{law}` を表から抜けなかった。数え方が合っていない。")
                return 1
            source.write_text(broken, encoding="utf-8")
            fell = [rel for rel, std, only in cases if not run(rel, std, only)]
            if fell:
                print(f"    {law}: {len(fell)} 件の例が落ちる")
            else:
                unused.append(law)
                print(f"    {law}: どの例も落ちない")
    finally:
        source.write_text(original, encoding="utf-8")

    if unused:
        print(
            f"\nNG: どの例にも要らない法則が {len(unused)} 件ある: "
            + "、".join(unused)
        )
        print("その法則を使う例を足すこと。使われない法則は、壊れても気づけない。")
        return 1
    print("\nどの法則も、少なくとも 1 つの例で要る。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
