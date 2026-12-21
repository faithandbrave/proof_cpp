// new と delete の対応。
// Pairing new with delete.
//
// operator new / operator delete にも注釈は書かない。検証器が既知の契約として
// 持っているので、確保したまま返らない経路や、解放後のアクセスを検出できる。
// operator new and operator delete are not annotated either: the verifier
// carries their contracts, so it can find paths that return without releasing,
// and accesses after the release.

// 確保して解放する。
// Acquires and releases.
void balanced()
{
    int* p = new int(1);
    delete p;
}

// 解放を忘れている。
// The release is missing.
void leaked()
{
    int* p = new int(1);
    *p = 2;
}

// 二度解放している。
// Deletes it twice.
void deleted_twice()
{
    int* p = new int(1);
    delete p;
    delete p;
}

// 解放したあとに読んでいる。
// Reads it after the release.
int use_after_delete()
{
    int* p = new int(7);
    delete p;
    return *p;
}

// 早期 return の経路だけ解放を忘れている。
// Only the early-return path forgets the release.
void early_return(int x)
{
    int* p = new int(0);
    if (x < 0) {
        return;
    }
    *p = x;
    delete p;
}
