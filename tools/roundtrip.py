#!/usr/bin/env python3
"""全部の例について、証明の成果物を書き出してから解き直す。

`--emit-proof` で書き出した `.smt2` を `--recheck` で解き直し、検証器を通さずに
同じ答えが出ることを確かめる。これが通らない種別があると、成果物の意味——
「別のソルバにかけ直せる」——がその分だけ崩れる。

例ごとのコンパイル引数は、回帰テストの一覧（`tests/test_examples.py` の
`CASES`）から読む。手で並べると、`-Iinclude` が要る例を取りこぼす（実際に
2 度やった）。

    .venv/bin/python tools/roundtrip.py [--keep]
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from test_examples import CASES, EXAMPLES  # noqa: E402

from cirproof.driver import KIND_LABEL  # noqa: E402

# 一覧に挙げてはいるが、例では出せない種別とその理由。
_NOT_DEMONSTRABLE = {
    # CIR が「折り返してはならない」と印を付けた符号なし演算でだけ検査する。
    # C++ の符号なし算術は折り返しが定義された動作なので、Clang はこの印を
    # 付けない。印が付くようになれば効く、という置き方である。
    "unsigned-overflow",
}


def options_for(name: str) -> tuple[str, list[str], bool]:
    """その例を通すのに要る言語バージョンと追加引数。

    `--check-nan` も拾う。これを渡さないと `nan` と `fp-overflow` の 2 種別が
    どの例からも出ず、掃き出しの数え方がその分だけ少なくなる。
    """
    std = "c++23"
    extra: list[str] = []
    check_nan = False
    for case_name, case_std, options, _code, _text in CASES:
        if case_name != name:
            continue
        std = case_std
        check_nan = check_nan or bool(options.get("check_nan"))
        found = [str(arg) for arg in (options.get("extra_args") or [])]
        if found:
            extra = found
            break
    return std, extra, check_nan


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="書き出した成果物を残す")
    args = parser.parse_args()

    workdir = Path(tempfile.mkdtemp(prefix="proof_cpp-roundtrip-"))
    verify = str(ROOT / "verify")
    kinds: set[str] = set()
    failures: list[str] = []
    sources = sorted(EXAMPLES.glob("*/*.cpp"))

    for source in sources:
        name = str(source.relative_to(EXAMPLES))
        std, extra, check_nan = options_for(name)
        out = workdir / name.replace("/", "_")
        base = [verify, str(source), "--all", "--std", std]
        # `-X=` は clang へ渡す引数。検証器自身の旗はそのまま並べる。
        base += [f"-X={arg}" for arg in extra]
        if check_nan:
            base.append("--check-nan")
        emitted = subprocess.run(
            [*base, "--emit-proof", str(out)], capture_output=True, text=True
        )
        manifest = out / "manifest.json"
        if not manifest.exists():
            failures.append(f"{name}: 成果物が出ていない\n{emitted.stdout[-400:]}")
            continue
        kinds |= {
            kind for kind in re.findall(r'"kind"\s*:\s*"([a-z_.-]+)"',
                                        manifest.read_text(encoding="utf-8"))
        }
        again = subprocess.run(
            [*base, "--recheck", str(out)], capture_output=True, text=True
        )
        if "すべて解き直せた" not in again.stdout:
            failures.append(f"{name}: 解き直せない\n{again.stdout[-400:]}")

    print(f"例 {len(sources)} 件、種別 {len(kinds)} 種")
    print("種別: " + " ".join(sorted(kinds)))
    for line in failures:
        print("NG " + line)
    if not args.keep:
        shutil.rmtree(workdir, ignore_errors=True)
    else:
        print(f"成果物: {workdir}")
    if failures:
        print(f"\n食い違い {len(failures)} 件")
        return 1
    print("\nすべて解き直せた")
    # README が書いている種別数と突き合わせる。
    stated = re.search(
        r"(\d+) 種別の検証条件がすべて解き直せた",
        (ROOT / "README.ja.md").read_text(encoding="utf-8"),
    )
    if stated is not None and int(stated.group(1)) != len(kinds):
        print(f"README の種別数が古い: {stated.group(1)} → {len(kinds)}")
        return 1

    # `--list-kinds` に挙げている種別のうち、どの例からも出ないもの。挙げたまま
    # 例が無いと、壊れても気づけない。出せない理由があるものだけを除く。
    missing = sorted(set(KIND_LABEL) - kinds - _NOT_DEMONSTRABLE)
    if missing:
        print("一覧に挙げているのに、どの例からも出ない種別: " + " ".join(missing))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
