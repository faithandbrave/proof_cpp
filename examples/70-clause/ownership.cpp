// 所有と無効化と仮定の節を、人が書いた契約で使う。
//
// `owns` / `invalidates` / `assume` は、標準ライブラリの表では使っているが、
// 例のどれもが人の契約として書いていなかった。
//
// Ownership, invalidation and assumption clauses written by hand.
//
// `owns`, `invalidates` and `assume` are used in the standard library's table,
// but no example wrote one as a hand-written contract.
//
//   .venv/bin/python -m cirproof examples/70-clause/ownership.cpp --std c++17
#include <cstdlib>

struct Buffer {
    int* data;
    int count;
};

int* element_at(Buffer* b, int index);
void grow(Buffer* b);
void release(Buffer* b);

// 取り出した参照を、育てたあとに使う。育てると無効になるので反例が出る。
// A reference taken out is used after growing. Growing invalidates it, so a
// counterexample comes out.
int stale_after_grow(Buffer* b)
{
    int* p = element_at(b, 0);
    grow(b);
    return *p;
}

// 育てる前に使う。通る。
// Used before growing, and it goes through.
int fresh_before_grow(Buffer* b)
{
    int* p = element_at(b, 0);
    int value = *p;
    grow(b);
    return value;
}

// 道具そのものを確保して返し、あとで手放す。`owns` は、その道具が持ち物を
// 抱えていることを表す。記憶域をメンバへ入れる形は、所有権が追跡の届かない
// ところへ移るので、この検証器では追えない（報告に出る）。
// The handle itself is allocated, returned and later let go. `owns` says the
// handle is holding something. Putting storage into a member moves ownership
// out of tracking, which this verifier cannot follow (and says so).
Buffer* make_buffer();

void owns_and_releases()
{
    Buffer* b = make_buffer();
    if (b == nullptr) {
        return;
    }
    release(b);
}

// 手放さずに抜ける。解放し忘れとして報告される。
// Leaves without letting go: reported as not released.
void owns_and_drops()
{
    Buffer* b = make_buffer();
    (void)b;
}

// `assume` は、確かめずに置く前提である。呼び出し側でも確かめないので、これを
// 書くと証明はその前提の上に立つ。報告と成果物に必ず残る。
// `assume` is a premise taken without checking. It is not checked at the call
// site either, so writing it puts the proof on top of that premise. It is always
// left in the report and in the artifact.
int divide_assumed(int d)
{
    return 100 / d;
}

// `requires` なら、呼び出し側が示す義務になる。
// With `requires` it becomes an obligation for the caller to show.
int divide_required(int d)
{
    return 100 / d;
}

// どちらも書かなければ、0 による除算が捕まる。
// With neither, division by zero is caught.
int divide_unguarded(int d)
{
    return 100 / d;
}
