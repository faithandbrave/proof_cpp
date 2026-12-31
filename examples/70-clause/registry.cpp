// 鍵の出し入れと、同じ範囲を指す節を、人が書いた契約で使う。
//
// `inserts` / `removes` / `same_range` は、標準ライブラリの表では使っているが、
// 例のどれもが人の契約として書いていなかった。自分の型にも当たることを確かめる。
//
// Key insertion and removal, and the clause that says two iterators name the
// same range, written by hand.
//
// `inserts`, `removes` and `same_range` are used in the standard library's
// table, but no example wrote one as a hand-written contract. Here they are
// shown to apply to one's own type.
//
//   .venv/bin/python -m cirproof examples/70-clause/registry.cpp --std c++17

// 鍵を覚えておく台帳。中身は見せず、鍵を持っているかどうかだけで話を進める。
// A registry that remembers keys. The innards are not shown, and the talk goes
// by whether it holds a key.
struct Registry {
    int size;
};

void add(Registry* r, int key);
void remove_key(Registry* r, int key);
bool holds(const Registry* r, int key);
int value_of(const Registry* r, int key);

// 入れた直後は持っている。
// Just after putting it in, it is held.
bool add_then_holds(Registry* r, int key)
{
    add(r, key);
    return holds(r, key);
}

// 消した直後は持っていない。
// Just after removing it, it is not held.
bool remove_then_holds(Registry* r, int key)
{
    remove_key(r, key);
    return holds(r, key);
}

// 入れてから消すと、持っていない。
// Put in and then removed, it is not held.
bool add_remove_holds(Registry* r, int key)
{
    add(r, key);
    remove_key(r, key);
    return holds(r, key);
}

// 別の鍵を入れても、この鍵を持っているとは限らない。
// Putting in another key does not make this one held.
bool other_key(Registry* r, int key, int other)
{
    add(r, other);
    return holds(r, key);
}

// 入れてから取り出す。持っていることが事前条件なので通る。
// Put in and then taken out: being held is the precondition, so it goes
// through.
int add_then_value(Registry* r, int key)
{
    add(r, key);
    return value_of(r, key);
}

// 入れずに取り出す。持っているとは限らないので反例が出る。
// Taken out without putting in: it may not be held, so a counterexample comes
// out.
int value_without_add(Registry* r, int key)
{
    return value_of(r, key);
}

// 先頭と末尾を 2 つの引数で受け取る形。`same_range` を書くと、その 2 つが同じ列
// の正しい並びであることが呼び出し側の義務になる。
// Taking the first and the last as two arguments. Writing `same_range` makes it
// the caller's obligation that the two name the same sequence in the right
// order.
int count_between(const int* first, const int* last);

// 同じ配列の、正しい並び。通る。
// The same array in the right order, and it goes through.
int over_one_array()
{
    int a[4] = {1, 2, 3, 4};
    return count_between(a, a + 4);
}

// 逆に渡す。並びが違うので反例が出る。
// Passed the other way round: the order is wrong, so a counterexample.
int reversed_pair()
{
    int a[4] = {1, 2, 3, 4};
    return count_between(a + 4, a);
}

// 別々の配列から渡す。同じ列ではないので反例が出る。
// Taken from two different arrays: not the same sequence, so a counterexample.
int across_arrays()
{
    int a[4] = {1, 2, 3, 4};
    int b[4] = {5, 6, 7, 8};
    return count_between(a, b + 4);
}
