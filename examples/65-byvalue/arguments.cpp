#include <deque>
#include <list>
#include <map>
#include <optional>
#include <string>
#include <vector>

// 契約が引数を参照外しする操作を、ひととおり通す。
//
// 要素を受け取る操作は、コンテナでは `const T&`、文字列では `charT` を値で取る。
// 契約にはその違いが出る。コンテナ向けに `*arg1` と書いた節を文字列にも当てると
// 「`*` を書けるのはポインタに対してだけ」となり、その関数ごと検証できなくなる。
// 要素の値を追うようにしたときに、`push_back` と `assign` の両方で実際に作り
// 込んだ。嘘にはならないが、使えなくなるほうの壊れ方である。
//
// Operations whose contract dereferences an argument, exercised in one place.
//
// An operation taking an element takes it as `const T&` in a container and as a
// `charT` by value in a string, and a contract shows the difference. A clause
// written as `*arg1` for containers, applied to a string, gives "`*` may only be
// written on a pointer" and the whole function stops being verifiable. Both
// `push_back` and `assign` were built that way when element values were first
// tracked: not a lie, but the kind of break that takes the tool away.
//
//   .venv/bin/python -m cirproof examples/65-byvalue/arguments.cpp --std c++23
int uses(std::deque<int>& d, std::list<int>& l, std::map<int, int>& m,
         std::vector<int>& v, std::string& s, std::optional<int>& o) {
    d.push_front(1);
    d.push_back(2);
    l.push_back(3);
    m.insert_or_assign(4, 5);
    v.assign(2, 6);
    s.assign(2, 55);
    s.push_back(56);
    return o.value_or(7);
}
