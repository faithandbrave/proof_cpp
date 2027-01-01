// `std::flat_map` の鍵。
//
// 並べ方は違っても、鍵の在否と `at` の投げ方は `std::map` と同じである
// （[flat.map.defn]）。鍵を持っていないときの `at` は `out_of_range` を投げる
// ので、未定義動作ではない。
//
// よく使う型ごとに契約の項目数を数えて、`flat_map` に 1 つも無いことに気づいた。
// 連想コンテナの項目に綴りを足すだけで、`map` と同じだけ読めるようになる。
//
// The keys of a `std::flat_map`.
//
// However they are laid out, whether a key is held and how `at` throws are the
// same as for `std::map` ([flat.map.defn]). `at` on a key that is not held
// throws `out_of_range`, so it is not undefined.
//
// Counting contract entries per commonly used type is what showed that
// `flat_map` had none. Adding the spelling to the associative entries is enough
// to read it as well as a `map`.
//
//   .venv/bin/python -m cirproof examples/81-flat/keys.cpp --std c++23
#include <flat_map>

// 持っていることが前提なので、投げない。
// Being held is the premise, so it does not throw.
int at_held(const std::flat_map<int, int>& m, int key)
{
    return m.at(key);
}

// 持っているとは限らない。投げないと宣言したので反例が出る。
// It may not be held: having declared that it does not throw, this is refuted.
int at_unknown(const std::flat_map<int, int>& m, int key)
{
    return m.at(key);
}

// 鍵の在否を読み出す。
// Reads back whether the key is held.
bool holds(const std::flat_map<int, int>& m, int key)
{
    return m.contains(key);
}

// 入れた直後は持っている。
// Just after inserting, it is held.
bool insert_then_holds(std::flat_map<int, int>& m, int key)
{
    m.insert_or_assign(key, 7);
    return m.contains(key);
}
