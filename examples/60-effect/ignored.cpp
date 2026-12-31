// 当てられなかった節は、黙って落とさずに伝える。
// A clause that could not be applied is reported, not dropped in silence.
//
// 契約は「書いたことが効く」ことが前提である。書き方を間違えた節を黙って
// 落とすと、書いた本人は効いているつもりのままになり、通らない理由が
// 分からない。効かなかったことと、その理由を出す。
//
// A contract rests on what is written taking effect. Dropping a misspelt
// clause in silence leaves its author believing it works and with no way to
// see why nothing goes through, so what failed to apply is reported, with the
// reason.
//
//   .venv/bin/python -m cirproof examples/60-effect/ignored.cpp --std c++17
struct Box {
    int n;
};

void misspelt_clear(Box* b);
void misspelt_swap(Box* a, Box* b);
bool misspelt_returns(const Box* b);
int misspelt_counts(const Box* b);

void caller(Box* a, Box* b)
{
    misspelt_clear(a);
    misspelt_swap(a, b);
    (void)misspelt_returns(a);
    (void)misspelt_counts(a);
}
