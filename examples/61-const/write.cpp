// const オブジェクトへの書き込み。
// Writing to a const object.
//
// const_cast で修飾を外しても、もとが const として宣言されたオブジェクトなら、
// 書き込みは未定義動作である（[dcl.type.cv]/4）。コンパイラは const の記憶域を
// 読み出し専用の区画に置けるので、実際に落ちることもある。
//
// 局所の `const` は、宣言の直後に 1 回だけ初期化される。その 1 回は書き込みでは
// なく初期化なので通し、それ以降を捕まえる。
//
// Casting the constness away does not help: if the object was declared const,
// writing to it is undefined ([dcl.type.cv]/4), and a compiler may place such
// storage in a read-only section, where it really does fail.
//
// A local `const` is initialised once, right after its declaration. That once is
// initialisation rather than a write, so it goes through, and what follows does
// not.
//
//   .venv/bin/python -m cirproof examples/61-const/write.cpp --std c++17

const int table[4] = {1, 2, 3, 4};

// 読むだけ。通る。
// Only read, so it goes through.
int read_table(int i)
{
    return table[i];
}

// const のグローバルへ書き込む。
// Writing to a const global.
void write_global()
{
    int* p = const_cast<int*>(&table[0]);
    *p = 9;
}

// const の局所オブジェクトへ書き込む。
// Writing to a const local.
int write_local()
{
    const int k = 3;
    int* p = const_cast<int*>(&k);
    *p = 4;
    return k;
}

// const のまま使う。初期化だけなので通る。
// Left const: only initialised, so it goes through.
int keep_const(int n)
{
    const int k = n * 2;
    const int j = k + 1;
    return j;
}
