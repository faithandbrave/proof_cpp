"""ライブラリ専用の節を持つ項目が、例のどれかで当たっているかを数える。

報告の行は項目名と注記を「、」でつないで並べるが、注記にも「、」が入る。
行を割るのではなく、出力ぜんたいから項目名を探す。
"""
import pathlib
import re
import subprocess
import sys

root = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))

from cirproof import spec, stdlib  # noqa: E402

lib = set(spec._LIBRARY_ONLY_KINDS)
wanted: dict[str, set[str]] = {}
for e in stdlib.ENTRIES:
    for k, _ in e.clauses:
        if k in lib:
            wanted.setdefault(k, set()).add(e.name)

tests = (root / "tests" / "test_examples.py").read_text()
paths = sorted(set(re.findall(r'"(\d\d-[\w-]+/[\w.]+\.cpp)"', tests)))
stds = dict(re.findall(r'"(\d\d-[\w-]+/[\w.]+\.cpp)",\s*\n\s*"(c\+\+\d+)"', tests))
blob: list[str] = []
for rel in paths:
    out = subprocess.run(
        [str(root / "verify"), f"examples/{rel}", "--std", stds.get(rel, "c++17"), "--all"],
        capture_output=True, text=True, cwd=root).stdout
    for line in out.splitlines():
        if "既知の契約を使った呼び出し" in line or "契約を使って置き換えた呼び出し" in line:
            blob.append(line)
text = "\n".join(blob)
bad = 0
for k in sorted(wanted):
    missing = sorted(n for n in wanted[k] if n not in text)
    bad += len(missing)
    print(f"{'○' if not missing else '—'} {k:<22} 当たらない: {missing if missing else 'なし'}")
if bad:
    print(f"\n例のどれも当てていない契約が {bad} 項目ある。"
          "当たっていない契約は、壊れても気づけない")
    raise SystemExit(1)
print("\nライブラリ専用の節を持つ契約は、すべて例から当たっている")
