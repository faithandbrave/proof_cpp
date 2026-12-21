// ポインタ引数の有効性。呼び出し元が null を渡しうることを前提に検査する。
int deref(int* p)
{
    return *p;
}

int deref_safe(int* p)
{
    return *p;
}

int deref_checked(int* p)
{
    if (p == nullptr) {
        return 0;
    }
    return *p;
}

int add_to(int* p, int d)
{
    *p = *p + d;
    return *p;
}
