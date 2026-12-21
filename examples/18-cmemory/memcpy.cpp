// memcpy はコピー元とコピー先が重なると未定義動作。重なってよいのは memmove だけ。
// memcpy leaves overlapping regions undefined; only memmove allows them.
//
// ISO C 7.26.2.1 (memcpy): "If copying takes place between objects that overlap,
// the behavior is undefined." 7.26.2.2 (memmove) にはこの制限がない。
// 7.26.2.2 places no such restriction on memmove.
//
//   .venv/bin/python -m cirproof examples/18-cmemory/memcpy.cpp --all

#include <cstring>

// 重ならないことを呼び出し側の義務にする。証明できる。
// Non-overlap is the caller's obligation here, and this is proved.
void copy_apart(int* dst, const int* src, int n) {
    std::memcpy(dst, src, n * sizeof(int));
}

// 同じ配列の中で 1 要素ずらしてコピーしている。領域が重なるので未定義動作。
// Copying one element along inside the same array: the regions overlap.
void shift_left_broken(int* a, int n) {
    std::memcpy(a, a + 1, (n - 1) * sizeof(int));
}

// memmove なら重なっていてよい。
// memmove allows the overlap.
void shift_left_ok(int* a, int n) {
    std::memmove(a, a + 1, (n - 1) * sizeof(int));
}

// 同じ配列でも、範囲が離れていれば重ならない。
// Within one array, regions far enough apart do not overlap.
void copy_halves(int* a) {
    std::memcpy(a, a + 8, 4 * sizeof(int));
}
