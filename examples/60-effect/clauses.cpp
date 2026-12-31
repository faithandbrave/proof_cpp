// 自分の型に効果を書いて、呼び出し側で使う。
// Writing the effects of your own type, and using them at the call site.
//
// 標準ライブラリの型について処理系が知っていることは、自分の型にも書ける。
// `clears` で状態を落とし、`copies` で相手の状態を受け取り、`swaps` で入れ替える。
// 書けば、呼び出し側はその関数の中を見ずに結果を使える。
//
// `modifies` と並べて書く点に気をつける。`modifies { b }` は「b については
// 何も分からなくなる」という意味なので、同じ契約の `clears { engaged }` を
// 打ち消しうる。打ち消さないよう、効果は忘却のあとに置いている。
//
// What the verifier knows about the standard library can be written for your
// own types: `clears` drops a state, `copies` takes the other's, `swaps`
// exchanges them. Written down, the caller uses the result without looking
// inside.
//
// Note how these sit beside `modifies`. `modifies { b }` says that nothing is
// known about `b` any more, which could undo the `clears { engaged }` of the
// same contract; the effects are applied after that forgetting so that it does
// not.
//
//   .venv/bin/python -m cirproof examples/60-effect/clauses.cpp --std c++17
struct Box {
    int* p;
    int n;
};

void clear_box(Box* b);
void copy_len(Box* d, const Box* s);
void swap_len(Box* a, Box* b);

// 落とした状態が、呼び出し側に伝わる。
// The state dropped is known to the caller.
bool after_clear(Box* b)
{
    clear_box(b);
    return true;
}

// 受け取った状態が、呼び出し側に伝わる。
// The state taken over is known to the caller.
bool after_copy(Box* d, const Box* s)
{
    copy_len(d, s);
    return true;
}

// 入れ替えた状態が、呼び出し側に伝わる。
// The exchange is known to the caller.
bool after_swap(Box* a, Box* b)
{
    swap_len(a, b);
    return true;
}

// 鍵の在否も、自分の型について書ける。
// Which keys are held can be written for one's own type too.
struct Table {
    int* keys;
    int n;
};

void take_out(Table* t, int k);
bool holds_key(const Table* t, int k);

// 取り除いたあとは持っていない。`modifies` を並べても打ち消されない。
// Not held after being taken out, and `modifies` beside it does not undo that.
bool after_remove(Table* t, int k)
{
    take_out(t, k);
    return holds_key(t, k);
}
