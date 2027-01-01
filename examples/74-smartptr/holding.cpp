// スマートポインタが中身を持っているかどうか。
//
// 既定で構築したものは空である。`make_shared` や `make_unique` で作ったものは
// 持っている。空のものを参照外しするのは未定義動作で、`operator bool` や `get`
// で確かめれば安全であることを示せる。
//
// `shared_ptr::get` が返す生のポインタは、元の `shared_ptr` から出たものである。
// 元が手放したあとにその生ポインタを使うと、解放済みの記憶域に触ることになる。
//
// Whether a smart pointer is holding something.
//
// Default-constructed, it is empty; made with `make_shared` or `make_unique`, it
// holds. Dereferencing an empty one is undefined, and checking with
// `operator bool` or `get` shows it to be safe.
//
// The raw pointer `shared_ptr::get` returns came out of that `shared_ptr`. Using
// it after the owner has let go touches released storage.
//
//   .venv/bin/python -m cirproof examples/74-smartptr/holding.cpp --std c++17
#include <memory>

// 既定で構築したものは空である。参照外しすると反例が出る。
// Default-constructed it is empty, and dereferencing is refuted.
int deref_empty_shared()
{
    std::shared_ptr<int> p;
    return *p;
}

int deref_empty_unique()
{
    std::unique_ptr<int> p;
    return *p;
}

// 作ったものは持っている。通る。
// Made, it holds, and this goes through.
int deref_made_shared()
{
    std::shared_ptr<int> p = std::make_shared<int>(7);
    return *p;
}

// 空かどうかを確かめてから参照外しする。通る。
// Checked for emptiness before dereferencing, and it goes through.
int checked_shared(const std::shared_ptr<int>& p)
{
    if (!p) {
        return 0;
    }
    return *p;
}

int checked_unique(const std::unique_ptr<int>& p)
{
    if (!p) {
        return 0;
    }
    return *p;
}

// 確かめずに参照外しする。反例が出る。
// Dereferenced unchecked: a counterexample.
int unchecked_shared(const std::shared_ptr<int>& p)
{
    return *p;
}

// `get` が返すのは生のポインタで、null でありうる。確かめれば通る。
// `get` returns a raw pointer that may be null; checked, it goes through.
int through_get(const std::shared_ptr<int>& p)
{
    int* raw = p.get();
    if (raw == nullptr) {
        return 0;
    }
    return *raw;
}

// 確かめずに使う。反例が出る。
// Used unchecked: a counterexample.
int through_get_unchecked(const std::shared_ptr<int>& p)
{
    return *p.get();
}
