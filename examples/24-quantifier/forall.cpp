// 配列の全要素についての性質。量化子がないと、この種の事後条件は書けない。
// Properties of every element. Without quantifiers no such postcondition can
// be stated at all.
//
//   .venv/bin/python -m cirproof examples/24-quantifier/forall.cpp --all

// 全要素をゼロで埋める。埋まったことを証明する。
// Fills with zero, and proves that it is filled.
void fill_zero(int* a, int n) {
    for (int i = 0; i < n; ++i) {
        a[i] = 0;
    }
}

// 1 つおきにしか埋めていない。全要素がゼロにはならない。
// Only every other element is written, so not all of them are zero.
void fill_every_other(int* a, int n) {
    for (int i = 0; i < n; i += 2) {
        a[i] = 0;
    }
}

// 与えた値で埋める。値が何であれ、全要素がその値になることを証明する。
// Fills with the given value, proving every element takes it whatever it is.
void fill_with(int* a, int n, int v) {
    for (int i = 0; i < n; ++i) {
        a[i] = v;
    }
}

// 全要素を 1 増やす。入口で全要素がゼロなら、出口では全要素が 1 になる。
//
// 要素ごとに `old (a[j])` との関係を述べる形も書けるが、量化子のもとで記憶域の
// 入口と出口を突き合わせるとソルバが解けなくなる。入口の形を決め打ちすれば済む。
//
// Increments every element: all zero at entry means all one at exit.
//
// The relation to `old (a[j])` can be written element by element, but matching
// entry against exit storage under a quantifier puts it out of the solver's
// reach. Pinning down the shape at entry avoids that.
void increment_all(int* a, int n) {
    for (int i = 0; i < n; ++i) {
        a[i] = a[i] + 1;
    }
}
