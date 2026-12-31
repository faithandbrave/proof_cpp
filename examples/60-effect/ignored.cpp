// 当てられなかった節は、黙って落とさずに伝える。
// A clause that could not be applied is reported, not dropped in silence.
//
// 契約は「書いたことが効く」ことが前提である。書き方を間違えた節を黙って
// 落とすと、書いた本人は効いているつもりのままになり、通らない理由が
// 分からない。効かなかったことと、その理由を出す。
//
// 状態の名前を 1 つ書く節（`sets` / `clears` / `returns` / `counts` /
// `swaps` / `copies`）に条件式を書いた場合は、読み込みの時点で行番号つきで
// 止まる。ここに残るのは、鍵の式を取る `inserts` / `removes` のように、
// 読み込みの時点では形だけで判断できないものである。
//
// A contract rests on what is written taking effect. Dropping a misspelt
// clause in silence leaves its author believing it works and with no way to
// see why nothing goes through, so what failed to apply is reported, with the
// reason.
//
// A clause that takes one name for a state is rejected at load time, with its
// line, when given a condition instead. What is left here is the kind whose
// shape alone cannot settle it at load time: `inserts` and `removes` take an
// expression for the key.
//
//   .venv/bin/python -m cirproof examples/60-effect/ignored.cpp --std c++17
struct Table {
    int* keys;
    int n;
};

void misspelt_remove(Table* t, int k);

void caller(Table* t, int k)
{
    misspelt_remove(t, k);
}
