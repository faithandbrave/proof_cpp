// 制約つきテンプレート。コンセプトと requires 節のどちらでも、実体化した
// 名前で契約を書ける。
// Constrained templates: a contract names the instantiation, with a concept
// or with a requires clause alike.
#include <concepts>

// コンセプトで制約 / constrained with a concept
template <class T> concept Small = sizeof(T) <= 4;

template <Small T>
T twice(T x) { return x + x; }

int use_concept() { return twice(3); }

// requires 節で制約 / constrained with a requires clause
template <class T> requires std::integral<T>
T negate_it(T x) { return -x; }

int use_requires() { return negate_it(5); }

// 畳み込み式 / a fold expression
template <class... Ts>
int sum_all(Ts... xs) { return (xs + ... + 0); }

int use_fold() { return sum_all(1, 2, 3); }
