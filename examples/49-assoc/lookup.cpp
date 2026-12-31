// 連想コンテナから引く。
// Looking a key up in an associative container.
//
// `std::map::at` は、要素が無ければ `std::out_of_range` を投げる（[map.access]）。
// 未定義動作ではないので事前条件にはできないが、投げないと宣言した関数の中で
// 飛べば `std::terminate` が呼ばれる。
// `std::map::at` throws `std::out_of_range` when the element is not there
// ([map.access]). That is not undefined behaviour, so it cannot be a
// precondition, but a throw inside a function declared not to throw calls
// `std::terminate`.
//
// 鍵が整数なら、どの鍵を持っているかを鍵ごとに追える。`contains` で確かめてから
// `at` を呼べば、投げないことが証明できる。別の鍵を確かめた形は通らない。
// With an integer key, which keys are held is followed key by key: checking with
// `contains` before calling `at` proves it does not throw, while checking a
// different key does not go through.
//
// 鍵が文字列などのときは追えないので、`at` に投げうるという契約も付けない。
// 追えないまま「投げうる」とだけ言うと、正しく守ったコードまで咎めてしまう。
// With a key that cannot be followed -- a string, say -- no contract saying it
// can throw is attached either: saying only that much, while unable to follow
// the guard, would hold correctly guarded code at fault.
#include <map>

// 確かめずに引いている。
// Looked up without checking.
int unchecked(const std::map<int, int>& m, int k) noexcept
{
    return m.at(k);
}

// 確かめてから引いている。
// Checked first.
int checked(const std::map<int, int>& m, int k) noexcept
{
    if (m.contains(k)) {
        return m.at(k);
    }
    return 0;
}

// 入れてから引いている。`operator[]` は要素が無ければ挿入する。
// Inserted, then looked up: `operator[]` inserts when the element is not there.
int inserted(std::map<int, int>& m, int k) noexcept
{
    m[k] = 1;
    return m.at(k);
}

// 取り除いてから引いている。
// Erased, then looked up.
int erased(std::map<int, int>& m, int k) noexcept
{
    m[k] = 1;
    m.erase(k);
    return m.at(k);
}

// 契約の無い関数を通したあとは、どの鍵を持っているか当てにできない。呼び出し先が
// 入れたり取り除いたりしているかもしれないので、覚えていたことを捨てる。
// After a call with no contract, which keys are held cannot be relied on: the
// callee may have inserted or erased, so what was known is dropped.
void opaque(std::map<int, int>& m);

int after_opaque(std::map<int, int>& m, int k) noexcept
{
    m[k] = 1;
    opaque(m);
    return m.at(k);
}

// `set` は値そのものが鍵なので、`insert(k)` で持つようになる。`map` では
// `try_emplace(k, ...)` と `insert_or_assign(k, ...)` が鍵を先に取るので、
// どの鍵を入れたかが分かる（`insert(pair)` は鍵が組の中なので分からない）。
// In a `set` the value is the key, so `insert(k)` makes it held. In a `map`,
// `try_emplace(k, ...)` and `insert_or_assign(k, ...)` take the key first, so
// which key went in is known; `insert(pair)` keeps it inside the pair, where it
// is not.
#include <set>

bool in_set(std::set<int>& s, int k) noexcept
{
    s.insert(k);
    return s.contains(k);
}

int by_try_emplace(std::map<int, int>& m, int k) noexcept
{
    m.try_emplace(k, 1);
    return m.at(k);
}

// `count(k)` が 0 かどうかでも守れる。C++20 より前の定番で、`contains` と同じ
// ように効く（multimap / multiset でも「1 つ以上持っているか」として読める）。
// Guarding with whether `count(k)` is zero works too. That is the idiom from
// before C++20 and reads the same as `contains` (and as "holds at least one" for
// a multimap or multiset).
int by_count(const std::map<int, int>& m, int k) noexcept
{
    if (m.count(k)) {
        return m.at(k);
    }
    return 0;
}

// `find` で引いたイテレータは、鍵を持っていなければ終端である。終端を参照外し
// すると未定義動作なので、`it != m.end()` で守る必要がある。守らない形と、逆の
// 枝で参照外しする形は、どちらも反例が出る。
// An iterator from `find` is the end when the key is not held. Dereferencing the
// end is undefined, so it has to be guarded with `it != m.end()`. Leaving it
// unguarded, and dereferencing on the other branch, are both refuted.
int by_find(const std::map<int, int>& m, int k) noexcept
{
    auto it = m.find(k);
    if (it != m.end()) {
        return it->second;
    }
    return 0;
}

int unchecked_find(const std::map<int, int>& m, int k) noexcept
{
    auto it = m.find(k);
    return it->second;          // 終端かもしれない / may be the end
}

// 契約に `contains` と書いて、鍵を持っていることを呼び出し側の責任にする。
// 鍵の幅は、呼び出しの場（`int` のまま）と仕様の場（仕様の幅へ広げたもの）とで
// 食い違う。幅ごとに別の表を持つと、同じ鍵についての問いが別々の未知になり、
// 契約に書いた `contains` が本体の `contains` とつながらない。
// Writing `contains` in a contract makes holding the key the caller's duty.
// The width of a key differs between the call, where it stays an `int`, and the
// specification, where it is widened; a separate table per width would make one
// question about the same key into two unknowns, and the `contains` written in
// the contract would not meet the one in the body.
bool holds(const std::map<int, int>& m, int k)
{
    return m.contains(k);
}

// `find` と終端の比較でも同じことが言える。
// The same holds through `find` compared against the end.
bool holds_via_find(const std::map<int, int>& m, int k)
{
    return m.find(k) != m.end();
}

// 鍵に対応づいた値も、契約から指せる。列で添字から値への対応に使う `elem` を、
// 連想コンテナでは鍵から値への対応として使う。鍵を持っていることを確かめてから
// 引けば投げないので、値についてもそのまま言える。
// The value a key maps to can be named from a contract as well: `elem`, which
// names an element by index in a sequence, names it by key here. Looking up a
// key known to be held does not throw, so what it maps to can be stated too.
int bounded_value(const std::map<int, int>& m, int k)
{
    return m.at(k);
}

// `insert_or_assign(k, v)` は鍵があってもなくても値を v にするので、入れた値を
// そのまま読み直せる。`try_emplace(k, v)` は鍵があれば何もしないので、値に
// ついては言えない。まとめて1つの契約にしていると、既にある鍵へ try_emplace
// したときに嘘になる。
// `insert_or_assign(k, v)` makes the value `v` whether or not the key was
// there, so it can be read straight back. `try_emplace(k, v)` does nothing when
// the key is there, so nothing can be said about the value; one contract for
// both would lie about a try_emplace onto a key already held.
int assigned_value(std::map<int, int>& m, int k)
{
    m.insert_or_assign(k, 5);
    return m.at(k);
}

int tried_value(std::map<int, int>& m, int k)
{
    m.try_emplace(k, 5);
    return m.at(k);
}

// multimap にも同じ契約が当たる。`count` は鍵を持っていれば 0 でない値を返す
// ので、真偽として使うぶんには同じである。個数そのものは言わない。map だけが
// 一意な鍵を持つ（[map.overview]/1）ので、1 だと書くと multimap で嘘になる。
// The same contract matches a multimap. `count` returns a non-zero value when
// the key is held, so using it as a truth value is the same; the number itself
// is not stated. Only a map has unique keys ([map.overview]/1), so writing 1
// would lie about a multimap.
bool held_in_multi(const std::multimap<int, int>& m, int k)
{
    return m.count(k) != 0;
}
