// move したあとのオブジェクトを使っていないか。
// Using an object after it has been moved from.
//
// 規格は moved-from を「有効だが未規定の状態」としているので、読むこと自体は
// 未定義動作ではない。未定義動作になるのは、規格が事前条件を課している操作
// （unique_ptr::operator* は get() != nullptr が事前条件）である。検証器は
// 両者を分けて報告する。
//
// The standard leaves a moved-from object in a valid but unspecified state, so
// reading it is not itself undefined. What is undefined is an operation the
// standard gives a precondition -- unique_ptr::operator* requires
// get() != nullptr. The verifier reports the two separately.
//
// CIR は move コンストラクタを func_info<#cir.cxx_ctor<T, move>> として持ち、
// 宣言だけの関数にも付けるので、マングル名を推測せずに copy と区別できる。
// CIR carries func_info<#cir.cxx_ctor<T, move>>, even on a declaration, so move
// is told from copy without guessing at mangled names.
//
//   .venv/bin/python -m cirproof examples/25-move/after_move.cpp --all

#include <memory>
#include <utility>

struct Buf {
    int* p;
    Buf(Buf&&);
    Buf& operator=(Buf&&);
    int get() const;
};

// 移動元を読んでいる。規格違反ではないが、値は未規定。
// Reads the source of the move. Not a violation, but the value is unspecified.
int use_after_move(Buf a) {
    Buf b = std::move(a);
    return a.get();
}

// move 代入でも同じ。
// Move assignment is the same.
int use_after_move_assign(Buf a, Buf b) {
    b = std::move(a);
    return a.get();
}

// unique_ptr の参照外しには事前条件があるので、こちらは未定義動作。
// Dereferencing a unique_ptr has a precondition, so this one is undefined.
int deref_after_move(std::unique_ptr<int> p) {
    auto q = std::move(p);
    return *p;
}

// 移動先を使うのはよい。ただし移動元が値を持っていたときに限る。空の
// unique_ptr を移動しても、移動先は空のままなので、ここでは持っていることが
// 分かる形で作っている。
// Using the destination is fine -- as long as the source held a value. Moving
// an empty unique_ptr leaves the destination empty too, so here it is built in
// a form where it is known to hold one.
int use_destination() {
    std::unique_ptr<int> p(new int(3));
    auto q = std::move(p);
    return *q;
}
