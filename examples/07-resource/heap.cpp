// 記憶域の確保と解放。
// Acquiring and releasing storage.
//
// allocates / frees を宣言しておくと、解放忘れ・二重解放・解放後のアクセスを
// 同じ機構で検査できる。解放した記憶域は寿命が尽きたものとして扱われる。
// Declaring allocates / frees lets one mechanism cover forgotten releases,
// double frees and access after the release: freed storage is treated as
// storage whose lifetime has ended.

int* allocate_int() allocates(result);
void free_int(int* p) frees(p);

// 確保して解放する。
// Acquires and releases.
void balanced()
{
    int* p = allocate_int();
    free_int(p);
}

// 解放を忘れている。
// The release is missing.
void leaked()
{
    int* p = allocate_int();
    *p = 1;
}

// 同じ記憶域を二度解放している。
// Frees the same storage twice.
void freed_twice()
{
    int* p = allocate_int();
    free_int(p);
    free_int(p);
}

// 解放したあとに読んでいる。
// Reads it after the release.
int use_after_free()
{
    int* p = allocate_int();
    *p = 7;
    free_int(p);
    return *p;
}

// 呼び出し元へ渡す。自分で解放しないが、契約で宣言しているのでリークではない。
// Hands it to the caller. It is not released here, but the contract declares
// that, so it is not a leak.
int* hand_over() allocates(result)
{
    return allocate_int();
}

// 早期 return の経路だけ解放を忘れている。
// Only the early-return path forgets the release.
void early_return(int x)
{
    int* p = allocate_int();
    if (x < 0) {
        return;
    }
    *p = x;
    free_int(p);
}
