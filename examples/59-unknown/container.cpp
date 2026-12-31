// 要素数を結んだあと、結びすぎていないか。
// Having tied the sizes, not having tied too much.
//
// このセッションで、コンテナの代入とコピー構築で要素数を結んだ。結ぶというのは
// 知識を増やすことなので、増やしすぎると偽の証明になる。ここに並ぶのは、どれも
// 「証明できない」が正しい形である。
//
// Assignment and copy construction were made to tie the sizes of containers.
// Tying is adding knowledge, and adding too much is a false proof: every
// function here should fail to prove.
//
//   .venv/bin/python -m cirproof examples/59-unknown/container.cpp --std c++23
#include <cstddef>
#include <vector>

// (1) コピー構築したあとに足したのだから、元と同じ要素数ではない。
// (1) One was added after the copy, so the size is not the original.
std::size_t grown(const std::vector<int>& src)
{
    std::vector<int> dst(src);
    dst.push_back(1);
    return dst.size();
}

// (2) 無関係な 2 つ。どちらも分からないが、等しいとは言えない。
// (2) Two unrelated ones: each unknown, and that does not make them equal.
std::size_t unrelated(const std::vector<int>& a, const std::vector<int>& b)
{
    return a.size() + b.size();
}

// (3) 空にしたのだから、元の要素数ではない。
// (3) It was emptied, so the size is not what it was.
std::size_t cleared(std::vector<int>& v)
{
    v.clear();
    return v.size();
}

// (4) 代入したあとに足した。相手と同じ要素数ではない。
// (4) One was added after the assignment, so the size is not the other's.
std::size_t assigned_then_grown(std::vector<int>& d, const std::vector<int>& s)
{
    d = s;
    d.push_back(1);
    return d.size();
}
