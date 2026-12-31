// 構造化されていない制御フロー（goto）。
// Unstructured control flow (goto).
//
// goto のある関数は、本体が複数の基本ブロックに分かれ、跳び先が前にも後ろにも
// なりうる。演算を上から順に流すだけでは追えないので、検証器はラベルで段に切り、
// 跳躍を追って回す。
// A function with a goto has a body split into basic blocks, and a jump can go
// forwards or backwards. Running the operations from top to bottom is not
// enough, so the verifier cuts the body at the labels and follows the jumps.
//
// 後ろ向きの goto はループである。ラベルに `invariant` と `decreases` を書けば、
// for 文のループとまったく同じように証明できる。書かなければ、展開して調べる。
// A backward goto is a loop. Write `invariant` and `decreases` on the label and
// it is proved exactly as a for loop is; without them it is unrolled.
#include <cstdlib>

// 後ろ向きの goto で書いた線形探索。ラベル `loop` に不変条件と測度を与える。
// A linear search written with a backward goto. The label `loop` carries the
// invariant and the measure.
int find_first(const int* a, int n, int key)
{
    int i = 0;
loop:
    if (i >= n) goto done;
    if (a[i] == key) goto done;
    i = i + 1;
    goto loop;
done:
    return i;
}

// C 由来の後始末のイディオム。確保に失敗した段に応じて、解放すべきものだけを
// 通る。どの経路でも漏れず、二重に解放しない。
// The cleanup idiom inherited from C: each path passes only the releases it
// owes. Nothing leaks on any path, and nothing is released twice.
int two_buffers(unsigned long n)
{
    int* a = nullptr;
    int* b = nullptr;
    int r = -1;
    a = (int*)std::malloc(n * sizeof(int));
    if (a == nullptr) goto done;
    b = (int*)std::malloc(n * sizeof(int));
    if (b == nullptr) goto free_a;
    a[0] = 1;
    b[0] = 2;
    r = 0;
    std::free(b);
free_a:
    std::free(a);
done:
    return r;
}

// 段を飛ばしたつもりが、解放のある段へ跳んでいる。n ≤ 100 の経路は free を
// 2 回通る。
// The jump was meant to skip a step, but it lands on the step that releases.
// The path with n <= 100 passes free twice.
int double_release(unsigned long n)
{
    int* p = (int*)std::malloc(n * sizeof(int));
    if (p == nullptr) return -1;
    if (n > 100) goto release;
    std::free(p);
release:
    std::free(p);
    return 0;
}

// 代入を飛び越している。x > 0 の経路では r が不定のまま読まれる。
// The jump goes over the assignment: on the path with x > 0, r is read while
// it still holds an indeterminate value.
int skips_init(int x)
{
    int r;
    if (x > 0) goto body;
    r = 1;
body:
    return r;
}
