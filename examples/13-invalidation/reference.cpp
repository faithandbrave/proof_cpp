// 参照とイテレータの有効性。
// Validity of references and iterators.
//
// 列から取り出した参照は、その列が変更されると無効になる。検証器は取り出した
// ときの世代を覚えておき、使うときに現在の世代と照合する。
// A reference taken from a sequence becomes invalid once the sequence is
// modified. The verifier remembers the generation it was taken at and compares
// it against the current one at each use.
#include <vector>

// push_back のあとに、前に取り出した参照を使っている。
// Uses a reference taken before a push_back.
int dangling_reference(std::vector<int>& v)
{
    int& r = v[0];
    v.push_back(1);
    return r;
}

// 変更していないので、参照はそのまま使える。
// Nothing was modified, so the reference is still good.
int safe_reference(std::vector<int>& v)
{
    int& r = v[0];
    return r;
}

// 変更したあとに取り直せば問題ない。
// Taking it again after the modification is fine.
int taken_again(std::vector<int>& v)
{
    v.push_back(1);
    int& r = v[0];
    return r;
}

// 先頭への参照も同じように無効になる。
// A reference to the front goes the same way.
int front_then_clear(std::vector<int>& v)
{
    int& r = v.front();
    v.clear();
    return r;
}
