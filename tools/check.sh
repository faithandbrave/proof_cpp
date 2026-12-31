#!/bin/sh
# push の前に回す検査を、ひととおり通す。
#
# ruff、単体テスト、例の回帰テストの順に走らせる。例のテストには ClangIR 入りの
# clang が要るので、GitHub の CI では回せない（lint と単体テストだけが回る）。
# 手元で通してから push する。
#
#     ./tools/check.sh [--roundtrip]
#
# --roundtrip を付けると、証明の成果物の掃き出し（tools/roundtrip.py）も回す。
# 例を 102 件ぶん 2 回通すので数分かかる。検証条件の種別を足したときに使う。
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
fi

echo
echo "ぜんぶ通った"
