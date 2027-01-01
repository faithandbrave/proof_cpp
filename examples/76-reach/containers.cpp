// 照合表にあって、例のどれも当てていなかった契約（コンテナと文字列）。
//
// 当たっていない契約は、壊れても気づけない。実際、`std::make_optional` は正規表現
// が libc++ の綴りに当たっておらず、しかも節が取り違えてあった。どちらも、当てて
// みるまで表に出なかった。
//
// Contracts in the table that no example reached (containers and strings).
//
// A contract nothing reaches can break unnoticed. `std::make_optional` had a
// pattern that did not match libc++'s spelling and a mistaken clause besides,
// and neither surfaced until it was reached.
//
//   .venv/bin/python -m cirproof examples/76-reach/containers.cpp --std c++17
#include <algorithm>
#include <cstring>
#include <deque>
#include <string>
#include <string_view>
#include <variant>
#include <vector>

// 先頭から取り除くと 1 つ減る。空のときは未定義動作。
// Removing from the front takes one off; on an empty one it is undefined.
std::size_t pop_front_size(std::deque<int>& d)
{
    if (d.empty()) {
        return 0;
    }
    d.pop_front();
    return d.size();
}

std::size_t pop_front_unchecked(std::deque<int>& d)
{
    d.pop_front();
    return d.size();
}

// 容量を広げても要素数は変わらない。
// Reserving more capacity does not change the size.
std::size_t after_reserve(std::vector<int>& v)
{
    v.reserve(100);
    return v.size();
}

// `data` が返すポインタは、その列から出たものである。列を変更すると無効になる。
// The pointer `data` returns came out of that sequence, and changing it makes
// the pointer stale.
int data_then_grow(std::vector<int>& v)
{
    if (v.empty()) {
        return 0;
    }
    int* p = v.data();
    v.push_back(1);
    return *p;
}

int data_before_grow(std::vector<int>& v)
{
    if (v.empty()) {
        return 0;
    }
    int* p = v.data();
    int value = *p;
    v.push_back(1);
    return value;
}

// 前を削ると短くなる。削る長さは元の長さ以下でなければならない。
// Removing a prefix shortens it, by no more than its length.
std::size_t shrink_view(std::string_view s)
{
    if (s.size() < 2) {
        return s.size();
    }
    s.remove_prefix(2);
    return s.size();
}

std::size_t shrink_view_unchecked(std::string_view s)
{
    s.remove_prefix(2);
    return s.size();
}

std::size_t shrink_suffix(std::string_view s)
{
    if (s.size() < 3) {
        return s.size();
    }
    s.remove_suffix(3);
    return s.size();
}

// どの選択肢が入っているかを数で返す。
// Returns which alternative is held, as a number.
bool variant_is_first(const std::variant<int, double>& v)
{
    return v.index() == 0;
}

// バイトを埋める。null を渡すのは未定義動作。
// Fills bytes; passing null is undefined.
void fill_bytes(char* p, int n)
{
    std::memset(p, 0, static_cast<std::size_t>(n));
}

// 鍵が整数でない連想コンテナでも、探す操作は「その列から出たイテレータ」を返す。
// In an associative container whose key is not an integer, a lookup still
// returns an iterator that came out of that container.
#include <map>

bool has_name(const std::map<std::string, int>& m, const std::string& key)
{
    return m.count(key) != 0;
}

// イテレータの対で渡すアルゴリズム。同じ列から取っていれば通る。
// An algorithm taking a pair of iterators: taken from the same sequence, it
// goes through.
long count_ones(const std::vector<int>& v)
{
    return std::count(v.begin(), v.end(), 1);
}

// 埋める長さが領域を越える。組み込みの memset で捕まる。
// The length filled exceeds the region, caught by the built-in memset.
void fill_too_far()
{
    char a[8];
    std::memset(a, 0, 100);
}

void fill_fits()
{
    char a[8];
    std::memset(a, 0, 8);
}
