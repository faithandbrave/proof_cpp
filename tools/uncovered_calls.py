"""例のどこかで「契約の無い関数」として報告される呼び出しを数える。"""
import pathlib
import re
import subprocess

root = pathlib.Path(__file__).resolve().parent.parent
tests = (root / "tests" / "test_examples.py").read_text()
paths = sorted(set(re.findall(r'"(\d\d-[\w-]+/[\w.]+\.cpp)"', tests)))
# 読み取りが空のまま進むと、何も調べずに「きれい」と言ってしまう。
# Parsing nothing would report everything clean without checking anything.
if len(paths) < 100:
    raise SystemExit(f"NG  例の道筋を {len(paths)} 件しか読めていない（登録の書き方が変わった）")
stds = dict(re.findall(r'"(\d\d-[\w-]+/[\w.]+\.cpp)",\s*\n\s*"(c\+\+\d+)"', tests))
seen: dict[str, int] = {}
for rel in paths:
    out = subprocess.run(
        [str(root / "verify"), f"examples/{rel}", "--std", stds.get(rel, "c++17"), "--all"],
        capture_output=True, text=True, cwd=root).stdout
    for m in re.finditer(r"契約を書けば呼び出し側も検証できる: (.*)", out):
        for name in m.group(1).split("、"):
            name = name.strip()
            if name:
                seen[name] = seen.get(name, 0) + 1
for name, n in sorted(seen.items(), key=lambda kv: -kv[1])[:25]:
    print(f"{n:>3}  {name[:90]}")
if seen:
    print(
        f"\n契約の無い呼び出しが {len(seen)} 種ある。契約を書けば、"
        "呼び出し側の判定が「注意つき」から上がる"
    )
    raise SystemExit(1)
print("例のどの関数も、契約の無い呼び出しを残していない")
