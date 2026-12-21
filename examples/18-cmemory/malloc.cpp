// C の確保関数は失敗すると null を返す。
// The C allocation functions return null on failure.
//
// operator new は失敗すると例外を投げるので、戻り値は null にならない。malloc は
// null を返すので、確かめずに使えば null ポインタの参照外しになる。
// operator new throws on failure, so its result is never null. malloc returns
// null, so using it unchecked is a null pointer dereference.
//
// 確保の種別も分けてある。malloc で確保した記憶域を delete で解放するのは
// 取り違えであり、その逆も同じ。
// The kinds of acquisition are kept apart as well: releasing malloc'd storage
// with delete is a mismatch, and so is the other way round.
#include <cstdlib>

// 確かめずに使っている。
// Used without checking.
int unchecked(unsigned long n)
{
    int* p = (int*)std::malloc(n * sizeof(int));
    p[0] = 1;
    std::free(p);
    return 0;
}

// 確かめてから使っている。
// Checked before use.
int checked(unsigned long n)
{
    int* p = (int*)std::malloc(n * sizeof(int));
    if (p == nullptr) {
        return -1;
    }
    p[0] = 1;
    std::free(p);
    return 0;
}

// 途中で抜ける経路で解放を忘れている。
// One path leaves without releasing.
int leaked_on_error(unsigned long n)
{
    int* p = (int*)std::malloc(n * sizeof(int));
    if (p == nullptr) {
        return -1;
    }
    if (n > 100) {
        return -2;
    }
    std::free(p);
    return 0;
}

// malloc で確保したものを delete で解放している。
// malloc'd storage released with delete.
int mismatched(unsigned long n)
{
    int* p = (int*)std::malloc(n * sizeof(int));
    if (p == nullptr) {
        return -1;
    }
    delete p;
    return 0;
}
