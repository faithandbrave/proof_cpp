// ポインタ引数の有効性。呼び出し元が null を渡しうることを前提に検査する。
// Validity of pointer parameters, checked on the assumption that the caller may
// pass null.

int deref(int* p)
{
    return *p;
}

int deref_safe(int* p)
{
    return *p;
}

// 関数の中で null を弾いている。
// Null is ruled out inside the function.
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
