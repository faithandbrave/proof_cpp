#include <array>
#include <deque>
#include <forward_list>
#include <list>
#include <map>
#include <set>
#include <span>
#include <string>
#include <string_view>
#include <unordered_map>
#include <unordered_set>
#include <vector>

// 契約の当たる型を、ひととおり触る。
//
// 契約の節は型ごとに当たり方が違う。ある型のために書いた節が別の型でも当たると、
// そこで「未対応」になってその関数ごと検証できなくなる。偽の証明と違って、
// 通ってはいけない例を書いても出てこない。通るはずの例を広く並べるしかない。
//
// Every type the contracts match, touched in one place.
//
// A clause matches differently from type to type, and one written for one type
// that also matches another stops that function from being verifiable. Unlike a
// false proof, it does not show up in a case that should fail; only in a broad
// set of cases that should pass.
//
//   .venv/bin/python -m cirproof examples/65-byvalue/containers.cpp --std c++23
std::size_t touch_all(std::vector<int>& v, std::deque<int>& d, std::list<int>& l,
                      std::forward_list<int>& f, std::string& s,
                      std::map<int, int>& m, std::set<int>& t,
                      std::unordered_map<int, int>& um, std::unordered_set<int>& us,
                      const std::array<int, 4>& a, std::span<const int> sp,
                      std::string_view sv) {
    v.push_back(1);
    v.assign(2, 3);
    d.push_front(4);
    d.push_back(5);
    l.push_back(6);
    l.push_front(7);
    f.push_front(8);
    s.push_back(57);
    s.assign(2, 58);
    m.insert_or_assign(9, 10);
    m.try_emplace(11, 12);
    t.insert(13);
    um.insert_or_assign(14, 15);
    us.insert(16);
    return v.size() + d.size() + l.size() + s.size() + m.size() + t.size()
         + um.size() + us.size() + a.size() + sp.size() + sv.size();
}
