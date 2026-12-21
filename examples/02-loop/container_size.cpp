// ループの中で要素数が変わるとき。
// When the element count changes inside a loop.
//
// 任意の反復の先頭を表す状態では、ループの中で書き換えられるものを未知に戻す。
// 列の要素数も、ループの中で呼ぶ関数が変えうるなら未知になる。入る前に分かって
// いた要素数をそのまま使えてしまうと、空になった列を読む誤りを見逃す。
// The state that stands for an arbitrary iteration resets whatever the loop
// writes. A sequence's element count is reset too, when a function called in
// the loop can change it. Carrying the count from before the loop would hide a
// read from a sequence that has been emptied.
#include <vector>

// 不変条件に要素数を書けば、反復をまたいで追える。
// Writing the count into the invariant carries it across iterations.
int drain_but_one(std::vector<int>& v)
{
    for (int i = 0; i < 2; ++i) {
        v.pop_back();
    }
    return v[0];
}

// 同じ形で、空になるまで取り除いてから読んでいる。
// The same shape, but it reads after removing every element.
int drain_all(std::vector<int>& v)
{
    for (int i = 0; i < 3; ++i) {
        v.pop_back();
    }
    return v[0];
}

// 追加する側。要素数は増えるので、読み出しは安全である。
// The growing side: the count only goes up, so the read is safe.
int grow_then_read(std::vector<int>& v)
{
    for (int i = 0; i < 4; ++i) {
        v.push_back(i);
    }
    return v[0];
}
