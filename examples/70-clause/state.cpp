// 状態と戻り値の節を、人が書いた契約で使う。
//
// `sets` / `clears` / `returns` / `sets_result` / `clears_result` / `counts` は、
// 標準ライブラリの表では使っているが、例のどれもが人の契約として書いていなかった。
// 自分の型にも同じ仕組みを当てられるはずなので、当たることを確かめる。
//
// State and result clauses written by hand.
//
// `sets`, `clears`, `returns`, `sets_result`, `clears_result` and `counts` are
// used in the standard library's table, but no example wrote one as a
// hand-written contract. The same machinery should apply to one's own type, and
// here it is shown to.
//
//   .venv/bin/python -m cirproof examples/70-clause/state.cpp --std c++17

// 開いているかどうかを持つ道具。中身は見せず、状態の名前だけで話を進める。
// A handle that holds whether it is open. The innards are not shown, and the
// talk goes by the name of the state alone.
struct Handle {
    int fd;
};

void open_it(Handle* h);
void close_it(Handle* h);
bool is_open(const Handle* h);
int size_of(const Handle* h);

// 開いた直後は開いている。`sets` で立てた旗を `returns` で読み出せる。
// Just after opening it is open: the flag raised by `sets` is read back by
// `returns`.
bool open_then_check(Handle* h)
{
    open_it(h);
    return is_open(h);
}

// 閉じた直後は開いていない。
// Just after closing it is not open.
bool close_then_check(Handle* h)
{
    close_it(h);
    return is_open(h);
}

// 開いてから閉じると、開いていない。順に当たることを見る。
// Opened and then closed, it is not open: the clauses apply in turn.
bool open_close_check(Handle* h)
{
    open_it(h);
    close_it(h);
    return is_open(h);
}

// 何もしていない道具は、開いているかどうか分からない。分からないことを言おうと
// すると反例が出る。
// A handle nothing has been done to is not known to be open or not, and claiming
// to know is refuted.
bool unknown_state(Handle* h)
{
    return is_open(h);
}

// 大きさを数える。`counts` で結んだ数は、事後条件から指せる。
// Counts the size: the number tied by `counts` can be named in a postcondition.
int size_twice(const Handle* h)
{
    return size_of(h) + size_of(h);
}

// 戻り値に旗を立てる。終端を指すかどうかを、返したものに付ける。
// Raises a flag on the result: whether it points at the end is put on what came
// back.
struct Cursor {
    int* at;
};

Cursor end_cursor(Handle* h);
Cursor first_cursor(Handle* h);
bool at_end(Cursor c);

// 終端を返す関数の結果は、終端である。
// The result of the function that returns the end is the end.
bool end_is_end(Handle* h)
{
    return at_end(end_cursor(h));
}

// 先頭を返す関数の結果は、終端ではない。
// The result of the function that returns the first is not the end.
bool first_is_not_end(Handle* h)
{
    return at_end(first_cursor(h));
}
