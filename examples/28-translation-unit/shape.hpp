// ヘッダに宣言だけを置き、契約もそこに書く。
// The header holds only the declaration, and the contract with it.
//
// 契約をヘッダに書くと、定義のある翻訳単位でも、呼び出すだけの翻訳単位でも、
// 同じ一組の契約が使われる。引数は `arg0` / `arg1` と番号で指す。宣言には
// 仮引数の記憶域が無く、ClangIR に仮引数名が残らないため、名前で書くと呼び出し
// 側で解決できない。
// A contract written in the header is the same one contract for the
// translation unit that defines the function and for one that only calls it.
// Arguments are named `arg0`, `arg1` and so on by position: a declaration has
// no storage for its parameters, so ClangIR keeps no parameter names, and a
// name written here could not be resolved on the calling side.
#pragma once

namespace shape {

// 値を [0, hi] に収める。
// Clamps the value into [0, hi].
int clamp_to(int value, int hi)
    pre(0 <= arg1)
    post(r: 0 <= r && r <= arg1);

// 幅と高さから面積を返す。桁あふれしない範囲だけを受ける。
// Returns the area; only the range that cannot overflow is accepted.
int area(int w, int h)
    pre(0 <= arg0 && arg0 <= 10000)
    pre(0 <= arg1 && arg1 <= 10000)
    post(r: 0 <= r);

}  // namespace shape
