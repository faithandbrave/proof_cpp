// 関数をまたいだ無効化と所有権。
// Invalidation and ownership across function calls.
//
// 契約の書かれていない関数を呼ぶと、呼び出し側は呼び先が何をしたのかを何も
// 言えなくなる。確保して返す関数も、引数を解放する関数も、列を変更して
// イテレータを無効にする関数も、呼び出し側からは素通りに見えてしまう。
// だが本体はそこにあるのだから、何をするかは読み取れる。
// Calling a function with no contract leaves the caller unable to say anything
// about what happened inside. A function that allocates and returns, one that
// frees its argument, one that modifies a sequence and invalidates iterators --
// all of them look like nothing from the outside. But the body is right there,
// so what it does can be read off it.
//
// ここで読み取るのは、実引数に置き換えられる形の効果だけである。事前条件や
// 事後条件は推論しない。本体から推論した条件を証明に使うと、書いていない仕様を
// 勝手に強めることになり、どこまでが宣言でどこからが偶然かが分からなくなる。
// Only effects that can be substituted for actual arguments are read off.
// Preconditions and postconditions are not inferred: using a condition read
// from a body would quietly strengthen a specification nobody wrote, blurring
// what is declared and what merely happens to hold.

#include <vector>

// ---- 無効化が呼び出しを越える / Invalidation crosses a call ----------------

// 契約を書かない補助関数。中で列を変更している。
// A helper with no contract. It modifies the sequence inside.
void append(std::vector<int>& v)
{
    v.push_back(1);
}

// 要素数を返すだけ。列は変更しない。
// Only reports the size. It does not modify the sequence.
int count_of(std::vector<int>& v)
{
    return static_cast<int>(v.size());
}

// append の中で push_back が呼ばれているので、it はそこで無効になる。
// push_back runs inside append, so it is invalidated there.
int use_after_append(std::vector<int>& v)
{
    auto it = v.begin();
    append(v);
    return *it;
}

// count_of は列を変更しない。本体を読み切れているので、イテレータは有効なまま。
// count_of does not modify the sequence. Its body was read in full, so the
// iterator stays valid.
int use_after_count(std::vector<int>& v)
{
    if (v.empty()) {
        return 0;
    }
    auto it = v.begin();
    count_of(v);
    return *it;
}

// ---- 取り出した参照を返す / Returning a reference taken from an argument ----

// 引数から参照を取り出して返す。呼び出し側では、その引数が変更されたときに
// 無効になる。
// Takes a reference out of the argument and returns it. In the caller it goes
// stale when that argument is modified.
int* head(std::vector<int>& v)
{
    return &v[0];
}

int use_after_grow(std::vector<int>& v)
{
    int* p = head(v);
    v.push_back(1);
    return *p;
}

// ---- 所有権が呼び出しを越える / Ownership crosses a call -------------------

// 確保して返す。解放の義務は呼び出し元に移る。
// Allocates and returns. The duty to free moves to the caller.
int* make()
{
    return new int(0);
}

// 引数を解放する。呼び出し側が持っていることを求める、という意味になる。
// Frees its argument, which amounts to requiring that the caller owns it.
void dispose(int* p)
{
    delete p;
}

// 確保と解放が別の関数に分かれていても、対応が取れていれば証明できる。
// The pair is proved even though the allocation and the release sit in
// different functions.
void round_trip()
{
    int* p = make();
    dispose(p);
}

// 解放していない。make が確保して返すと分かるので、解放漏れになる。
// Never freed. Since make is known to allocate and return, this leaks.
void leaked()
{
    int* p = make();
    (void)p;
}

// 確保の種別も読み取る。new[] で確保したものを delete で解放するのは未定義動作
// （[expr.delete]/2）。
// The kind of allocation is read off as well. Releasing new[] storage with
// plain delete is undefined ([expr.delete]/2).
int* make_array()
{
    return new int[4];
}

void mismatched()
{
    int* p = make_array();
    delete p;
}
