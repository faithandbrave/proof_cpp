"""例の関数のうち、登録がどれも確かめていないものを数える。

契約を書いた関数が登録から漏れていると、振る舞いが変わっても気づけない。
実際、`memcmp` の長さを確かめる修正を入れたときに足したはずの 2 件が、
登録に入っていなかった。

宣言だけの関数（呼び出し側へ契約を渡すためのもの）は、検証するものが無いので
数えない。`-I` のように組み立てた引数を持つ登録は読めないので、そのファイルは
まるごと飛ばす。
"""
import ast
import pathlib
import re

root = pathlib.Path(__file__).resolve().parent.parent
src = (root / "tests" / "test_examples.py").read_text(encoding="utf-8")
tree = ast.parse(src)
cases = max(
    (
        node.value.elts
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.List)
    ),
    key=len,
)
# 読み取りが空のまま進むと、何も調べずに「きれい」と言ってしまう。
# Parsing nothing would report everything clean without checking anything.
if len(cases) < 100:
    raise SystemExit(f"NG  登録を {len(cases)} 件しか読めていない（書き方が変わった）")
named: dict[str, set[str]] = {}
all_paths: set[str] = set()
unreadable: set[str] = set()
for element in cases:
    if not isinstance(element, ast.Tuple) or len(element.elts) < 5:
        continue
    try:
        path = ast.literal_eval(element.elts[0])
        opts = ast.literal_eval(element.elts[2])
    except ValueError:
        try:
            unreadable.add(ast.literal_eval(element.elts[0]))
        except ValueError:
            pass
        continue
    only = opts.get("only")
    if only:
        named.setdefault(path, set()).update(only)
    else:
        all_paths.add(path)

missing: list[str] = []
for proof in sorted((root / "examples").rglob("*.proof")):
    rel = str(proof.relative_to(root / "examples")).replace(".proof", ".cpp")
    if rel in all_paths or rel in unreadable:
        continue
    cpp = root / "examples" / rel
    if not cpp.exists():
        continue
    body = cpp.read_text(encoding="utf-8")
    declared = set(
        re.findall(
            r"^fn ([A-Za-z_][\w:]*(?:<[^>]*>(?:::\w+)?)?)",
            proof.read_text(encoding="utf-8"),
            re.M,
        )
    )
    with_body = {
        name
        for name in declared
        if re.search(
            r"\b" + re.escape(name.split("::")[-1]) + r"\s*\([^;]*\)[^;{]*\{", body
        )
    }
    for name in sorted(with_body - named.get(rel, set())):
        missing.append(f"{rel} {name}")

for line in missing:
    print(f"    {line}")
if missing:
    print(
        f"\n登録がどれも確かめていない関数が {len(missing)} 件ある。"
        "振る舞いが変わっても気づけない"
    )
    raise SystemExit(1)
print("例の関数は、どれも登録が確かめている")
