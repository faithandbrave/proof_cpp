// テンプレートに契約を書く。
// Contracts on templates.
//
// ClangIR に現れるのは実体化されたものだけで、テンプレートそのものは現れない。
// そのため証明できるのも実体化されたものだけになる。契約は `twice<int>` の
// ように実引数まで書けばその実体ひとつに、`twice` と書けば実体化されたものすべて
// に当たる。すべてに当てるときは、引数の型を `auto` と書く。
// Only instantiations appear in ClangIR, never the template itself, so only
// instantiations can be proved. A contract written as `twice<int>` attaches to
// that one instantiation; written as `twice` it attaches to every instantiation,
// in which case the parameter types are written `auto`.
#include <cstddef>

// 関数テンプレート。int と long の 2 つに実体化される。
// A function template, instantiated here at int and at long.
template <class T>
T twice(T v)
{
    return v + v;
}

// 契約を書かない実体。桁あふれを止めるものが何もない。
// An instantiation with no contract: nothing stops the overflow.
template <class T>
T twice_unchecked(T v)
{
    return v + v;
}

int twice_int(int v)
{
    return twice(v);
}

long twice_long(long v)
{
    return twice(v);
}

int twice_unchecked_int(int v)
{
    return twice_unchecked(v);
}

// クラステンプレート。要素数を非型テンプレート引数で受け取る。
// A class template that takes its capacity as a non-type template parameter.
template <class T, int Cap>
class Ring {
public:
    Ring() : len_(0) {}

    int size() const { return len_; }
    bool full() const { return len_ == Cap; }

    void push(T v)
    {
        data_[len_] = v;
        ++len_;
    }

    T at(int i) const { return data_[i]; }

private:
    T data_[Cap];
    int len_;
};

// 明示的実体化を書くと、そのクラスのメンバ関数がすべて ClangIR に現れる。
// 呼び出すコードを書かなくても、API を一通り検証できる。
// An explicit instantiation emits every member function, so the whole API can be
// verified without writing code that calls it.
template class Ring<int, 4>;

// 埋まっているかを確かめてから積む。型の不変条件が入口で仮定される。
// Checks whether it is full before pushing. The type invariant is assumed at the
// entry of the member function.
int fill_ring()
{
    Ring<int, 4> r;
    for (int i = 0; i < 4; ++i) {
        if (!r.full()) {
            r.push(i);
        }
    }
    return r.at(0);
}

// 確かめずに積むと、5 つ目で領域の外へ書く。
// Pushing without checking writes past the end on the fifth one.
int overfill_ring()
{
    Ring<int, 4> r;
    for (int i = 0; i < 5; ++i) {
        r.push(i);
    }
    return r.size();
}
