#!/bin/sh
# push の前に回す検査を、ひととおり通す。
#
# ruff、単体テスト、例の回帰テストの順に走らせる。例のテストには ClangIR 入りの
# clang が要るので、GitHub の CI では回せない（lint と単体テストだけが回る）。
# 手元で通してから push する。
#
#     ./tools/check.sh [--roundtrip]
#
# --roundtrip を付けると、証明の成果物の掃き出し（tools/roundtrip.py）、
# 契約が例から当たっているかの確認（tools/clause_coverage.py）、
# 契約の無い呼び出しが残っていないかの確認（tools/uncovered_calls.py）、
# 登録がいちばん強い判定まで確かめているかの確認
# （tools/expectation_strength.py）、登録がどれも確かめていない関数が
# 無いかの確認（tools/unchecked_functions.py）も回す。
# 例を 132 件ぶん何度か通すので数分かかる。検証条件の種別や契約の項目を足したときに使う。
set -e
cd "$(dirname "$0")/.."

python=.venv/bin/python
[ -x "$python" ] || python=python3

echo "== ruff =="
"$python" -m ruff check cirproof tests tools

echo "== 単体テスト =="
"$python" -m tests.test_units

echo "== 例の回帰テスト =="
"$python" -m tests.test_examples

if [ "$1" = "--roundtrip" ]; then
    echo "== 証明の成果物の掃き出し =="
    "$python" tools/roundtrip.py

    echo "== 契約の当たり具合 =="
    "$python" tools/clause_coverage.py

    echo "== 契約の無い呼び出し =="
    "$python" tools/uncovered_calls.py

    echo "== 登録が確かめている判定の強さ =="
    "$python" tools/expectation_strength.py

    echo "== 例で一度も立たない種別 =="
    "$python" tools/dead_kinds.py

    echo "== 通る例と落ちる例の両方があるか =="
    "$python" tools/both_sides.py

    echo "== 登録が確かめていない関数 =="
    "$python" tools/unchecked_functions.py

    echo "== 綴りへ戻せない名前 =="
    "$python" tools/unspelled_names.py

    echo "== どの例にも要らない法則 =="
    "$python" tools/unused_laws.py
fi

echo
echo "ぜんぶ通った"
