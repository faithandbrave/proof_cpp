#pragma once

namespace geometry {

// 値を 0 以上 hi 以下に収める。
// Clamps a value into [0, hi].
int clamp_to(int v, int hi);

// 範囲をゼロで埋める。
// Fills a range with zero.
void fill_zero(int* a, int n);

}  // namespace geometry
