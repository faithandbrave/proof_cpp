// 終端の `directory_iterator` を参照外しする。
//
// 終端のものには適用できない（[fs.dir.itr.members] の Preconditions）。既定で
// 構築したものが終端で、パスから作ったものは終端かどうか分からない。ディレクトリ
// が空なら終端になるからである。
//
// 「filesystem は投げる側が主なので未定義動作は無い」と決めつけていたが、regex と
// 同じく、実際に当ててみたら出てきた。2 度続けて外したので、残りの型も当ててから
// 言うことにした。
//
// Dereferencing a `directory_iterator` that is at the end.
//
// It does not apply to one at the end ([fs.dir.itr.members], Preconditions). A
// default-constructed one is at the end, and one made from a path is not known
// either way, an empty directory putting it at the end.
//
// "filesystem mostly throws, so there is no undefined behaviour" was an
// assumption, and like regex it turned out wrong when tried. Having been wrong
// twice, the remaining types get tried before anything is said about them.
//
//   .venv/bin/python -m cirproof examples/83-filesystem/entries.cpp --std c++17
#include <filesystem>

// 終端かどうか確かめずに参照外しする。反例が出る。
// Dereferenced without checking against the end: a counterexample.
std::filesystem::path first_entry(const std::filesystem::path& p)
{
    std::filesystem::directory_iterator it(p);
    return it->path();
}

// 終端と比べてから参照外しする。通る。
// Compared against the end first, and it goes through.
std::filesystem::path first_checked(const std::filesystem::path& p)
{
    std::filesystem::directory_iterator it(p);
    if (it == std::filesystem::directory_iterator()) {
        return {};
    }
    return it->path();
}

// 既定で構築したものは終端である。参照外しすると反例が出る。
// A default-constructed one is at the end, and dereferencing is refuted.
std::filesystem::path from_end()
{
    std::filesystem::directory_iterator it;
    return it->path();
}
