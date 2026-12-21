// 関数をまたいで値の範囲が保たれることを確かめる例。
int percentage(int part, int whole)
{
    return part * 100 / whole;
}

// 事前条件を満たさないまま呼ぶ。
int report(int part, int whole)
{
    return percentage(part, whole);
}

// 事前条件を呼び出し側へ転送する。
int safe_report(int part, int whole)
{
    return percentage(part, whole);
}
