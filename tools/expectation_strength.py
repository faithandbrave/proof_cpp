"""登録が、出ているいちばん強い判定まで確かめているかを数える。

終了コードや「証明できた」だけを見ていると、判定が下がっても通ってしまう。
全正当性（必ず停止する）が出ているのに部分正当性へ落ちても気づけない。
落ちる側の理由を見ていない登録は、単体テストのほうで見張っている。
"""
import ast
import pathlib
import subprocess

# 全正当性まで確かめたいが、確かめると不安定になる登録。理由つきで除外する。
# Registrations where asserting total correctness would make the suite flaky.
DELIBERATE = {
    # 到達可能性の問い合わせが時間切れになると注意が付き、判定が
    # 「検証条件はすべて成立した（注意つき）」へ下がる。走らせ方（`-m` か
    # スクリプトか）で結果が変わったので、判定の字面は見ずに、検証条件の
    # 内訳（15 件すべて証明）を確かめている。
    # A reachability query that times out adds a note and weakens the verdict,
    # which then depends on how the suite is run, so the breakdown of the
    # conditions is checked instead of the verdict's wording.
    ("24-quantifier/forall.cpp", ("increment_all",)),
}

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
weak: list[str] = []
for element in cases:
    if not isinstance(element, ast.Tuple) or len(element.elts) < 5:
        continue
    try:
        path = ast.literal_eval(element.elts[0])
        std = ast.literal_eval(element.elts[1])
        opts = ast.literal_eval(element.elts[2])
        code = ast.literal_eval(element.elts[3])
        texts = ast.literal_eval(element.elts[4])
    except ValueError:
        # `-I{…}` のように組み立てている登録は読み飛ばす。
        continue
    if code != 0 or any("全正当性" in t for t in texts):
        continue
    if (path, tuple(opts.get("only", []))) in DELIBERATE:
        # 判定が走らせ方で変わるもの。理由は下の表に書いてある。
        continue
    args = [str(root / "verify"), f"examples/{path}", "--std", std]
    for name in opts.get("only", []):
        args += ["--only", name]
    out = subprocess.run(
        args, capture_output=True, text=True, cwd=root
    ).stdout
    if "全正当性" in out:
        weak.append(f"{path} {opts.get('only')}")
for line in weak:
    print(f"    {line}")
if weak:
    print(
        f"\n全正当性が出ているのに確かめていない登録が {len(weak)} 件ある。"
        "判定が下がっても通ってしまう"
    )
    raise SystemExit(1)
print("登録は、出ているいちばん強い判定まで確かめている")
