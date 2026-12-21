// イテレータの有効性。
// Iterator validity.
//
// 参照と違って、イテレータは値で返る。`__wrap_iter`（libc++）や
// `__normal_iterator`（libstdc++）というラッパのオブジェクトなので、場所に印を
// 付けられない。入れ物となる変数のほうに「どの列のどの世代から取り出したか」を
// 覚えておき、参照外しの演算子でそこから引き継ぐ。
// Unlike a reference, an iterator comes back by value, as a wrapper object
// (`__wrap_iter` in libc++, `__normal_iterator` in libstdc++), so there is no
// place to mark. The variable holding it remembers which sequence and which
// generation it came from, and the dereference operators inherit that.

#include <vector>

// 変更していないので有効。
// Not modified, so still valid.
int plain(std::vector<int>& v)
{
    if (v.empty()) {
        return 0;
    }
    auto it = v.begin();
    return *it;
}

// 取り出したあとで列が伸びている。再確保が起きうるので無効。
// The sequence grows after the iterator was taken. A reallocation may happen,
// so it is invalid.
int grown(std::vector<int>& v)
{
    auto it = v.begin();
    v.push_back(1);
    return *it;
}

// 変更したあとで取り直している。
// Taken again after the modification.
int retaken(std::vector<int>& v)
{
    auto it = v.begin();
    v.push_back(1);
    it = v.begin();
    return *it;
}

// 代入で別の列のイテレータに入れ替えたあと、入れ替え先の列を変更する。
// 代入が由来を引き継ぐので、見るべきは v ではなく w の世代になる。
// Reassigned to an iterator of another sequence, which is then modified.
// Assignment carries the origin over, so it is w's generation that matters,
// not v's.
int reassigned(std::vector<int>& v, std::vector<int>& w)
{
    auto it = v.begin();
    it = w.begin();
    w.push_back(1);
    return *it;
}
