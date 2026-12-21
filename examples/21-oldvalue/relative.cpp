// 入口の値を指して、相対的な事後条件を書く。
// Relative postconditions, written against the value at entry.
//
//   .venv/bin/python -m cirproof examples/21-oldvalue/relative.cpp --all

// 1 増やす。old(*p) + 1 になることを証明する。
// Increment. We prove the result is old(*p) + 1.
void increment(int* p) { *p = *p + 1; }

// 入れ替え。この書き方では *a を上書きしたあとに読むので、両方が元の *b になる。
// Swap. This form overwrites *a and then reads it, so both end up as the old *b.
void swap_broken(int* a, int* b) {
    *a = *b;
    *b = *a;
}

// 入れ替え。控えてから書くので、正しく入れ替わる。
// Swap. Saving first, then writing, exchanges the two values.
void swap_ok(int* a, int* b) {
    int t = *a;
    *a = *b;
    *b = t;
}

// 足し込む。old(*total) + amount になること、桁あふれしないことを証明する。
// Accumulate. We prove the result is old(*total) + amount, without overflow.
void accumulate(int* total, int amount) { *total = *total + amount; }
