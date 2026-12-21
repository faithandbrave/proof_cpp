// ポインタの有効性と寿命。
// Pointer validity and lifetime.

// 呼び出し元では x の寿命が尽きている。
// By the time the caller sees it, the lifetime of x has ended.
int* dangling()
{
    int x = 42;
    return &x;
}

// y の寿命は内側のスコープで尽きた。
// The lifetime of y ended with the inner scope.
int use_after_scope()
{
    int* p = nullptr;
    {
        int y = 1;
        p = &y;
    }
    return *p;
}

// y は生きているので、これは正しい。
// y is still alive, so this one is correct.
int ok_scope()
{
    int y = 1;
    int* p = &y;
    return *p;
}

int deref_null()
{
    int* p = nullptr;
    return *p;
}

int uninitialized_pointer()
{
    int* p;
    return *p;
}
