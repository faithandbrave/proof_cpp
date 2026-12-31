// 列の要素の値を契約に書く。
// Writing the values of a sequence's elements in a contract.
//
// 要素数だけでは `v[0] + v[1]` の桁あふれを排除できない。要素の値を縛るには、
// 全要素についての量化子が要る。`elem v j` と書けば、添字 j の要素の値を指せる。
//
// 書き換えたら捨てる。契約の無い関数へ渡したとき、列から取り出した参照へ書いた
// ときの両方で捨てる。捨てないと「`v[0] = 999999` のあとも要素はすべて
// [-10, 10] の中」という嘘を証明できてしまう。
//
// The count alone cannot rule out the overflow of `v[0] + v[1]`; bounding the
// values needs a quantifier over every element, and `elem v j` names the value
// at index j.
//
// What is written is forgotten: both when the sequence is handed to a function
// without a contract and when something writes through a reference taken out of
// it. Without that, "every element is still within [-10, 10] after
// `v[0] = 999999`" could be proved, which is a lie.
//
//   .venv/bin/python -m cirproof examples/64-element/values.cpp --std c++23
#include <algorithm>
#include <deque>
#include <string>
#include <vector>

void mutate(std::vector<int>& v);

// 全要素が範囲内なら、足しても桁あふれしない。添字アクセスでも `at` でも同じ。
// `std::array` と `std::span` でも同じように書ける。
// With every element in range, the sum does not overflow, through the subscript
// or through `at`. A `std::array` and a `std::span` take the same shape.
int first_two(const std::vector<int>& v)
{
    return v[0] + v[1];
}

int first_two_at(const std::vector<int>& v)
{
    return v.at(0) + v.at(1);
}

// 契約の無い関数を通したあとは、要素の値を覚えていない。
// After a function without a contract, the values are no longer known.
int after_unknown(std::vector<int>& v)
{
    mutate(v);
    return v[0];
}

// 取り出した参照へ書いたあとも、覚えていない。
// Nor after something is written through a reference taken out of it.
int after_write(std::vector<int>& v)
{
    v[0] = 999999;
    return v[0];
}

// 入れ替える操作のあとも、覚えていない。末尾に足す・削るだけの操作は覚えている
// が、`assign` のように入れ替えるものは捨てる。
// Nor after an operation that replaces them: appending and dropping from the
// end keep the values, while one that replaces them -- `assign` -- does not.
int after_assign(std::vector<int>& v)
{
    v.assign(3, 999999);
    return v[0];
}

// 並べ替えたあとも、添字ごとの値は覚えていない。値の集まりは同じでも、どの添字に
// どの値が来るかは変わる。
// Nor after a sort: the multiset is the same, but which value sits at which
// index is not.
int after_sort(std::vector<int>& v)
{
    std::sort(v.begin(), v.end());
    return v[0];
}

// `front` は 0 番目、`back` は `size - 1` 番目の要素である。別々の添字なので、
// 一般には同じ値とは言えない。
// `front` is the element at 0 and `back` the one at `size - 1`: different
// indices, so in general they are not the same value.
int ends_differ(const std::vector<int>& v)
{
    return v.front() - v.back();
}

// 要素がひとつなら、どちらも 0 番目を指す。差は 0 である。
// With one element both name index 0, and the difference is zero.
int one_element(const std::vector<int>& v)
{
    return v.front() - v.back();
}

// 足した要素の値は分かる。ほかの添字は、足すときに捨てるので分からない。
// 捨てたうえで足したところだけを置き直すので、`v[0]` の値は言えない。
// The value just appended is known; the other indices are not, having been
// forgotten by the append. Only the place appended to is put back, so nothing
// can be said about `v[0]`.
int push_then_back(std::vector<int>& v, int x)
{
    v.push_back(x);
    return v.back();
}

int push_then_front(std::vector<int>& v, int x)
{
    v.push_back(x);
    return v[0];
}

// 入れ替えたあとは、全要素が渡した値になる。これも捨ててから置き直す形である。
// After replacing them, every element holds the value given -- again by
// forgetting and then putting back.
int assigned(std::vector<int>& v)
{
    v.assign(3, 7);
    return v[0] + v[1];
}

// 文字列の文字も同じように指せる。`pos == size()` のときだけは終端の NUL を
// 指すと規格が定めている（[string.access]/2）ので、場合を分けて結んである。
// The characters of a string are named the same way. Only at `pos == size()`
// does the standard have it name the terminating null ([string.access]/2), so
// the two cases are tied apart.
char string_end(const std::string& s)
{
    return s[s.size()];
}

int string_chars(const std::string& s)
{
    return s[0] + s[1];
}

// 先頭に足す操作では、入るのは 0 番目である。末尾に足す操作とまとめて「末尾が
// 渡した値」と書くと、`push_front` のあとに `back()` を読む形で嘘になる。
// An operation that prepends puts the value at index 0. One contract covering
// both, saying the last element holds the value given, would lie about reading
// `back()` after a `push_front`.
int prepend_front(std::deque<int>& d, int x)
{
    d.push_front(x);
    return d.front();
}

int prepend_back(std::deque<int>& d, int x)
{
    d.push_front(x);
    return d.back();
}
