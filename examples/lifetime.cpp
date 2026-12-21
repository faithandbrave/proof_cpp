// ポインタの有効性と寿命。
int* dangling()
{
    int x = 42;
    return &x;          // 呼び出し元では x の寿命が尽きている
}

int use_after_scope()
{
    int* p = nullptr;
    {
        int y = 1;
        p = &y;
    }
    return *p;          // y の寿命は内側のスコープで尽きた
}

int ok_scope()
{
    int y = 1;
    int* p = &y;
    return *p;          // y は生きている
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
