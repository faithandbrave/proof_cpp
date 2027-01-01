// 照合していない `std::smatch` から取り出す。
//
// `std::match_results` から結果を取り出すには、先に照合していなければならない
// （[re.results.acc] の Preconditions: `ready() == true`）。既定で構築したものは
// 未準備で、そこから `str` や `position` を呼ぶのは未定義動作である。
//
// 「regex は投げる側が主なので未定義動作は無い」と決めつけていたが、実際に試したら
// これが出た。決めつけずに当ててみるほうが早い。
//
// Taking a result out of a `std::smatch` that has not matched.
//
// Taking a result out of a `std::match_results` requires having matched first
// ([re.results.acc], Preconditions: `ready() == true`). A default-constructed
// one is not ready, and calling `str` or `position` on it is undefined.
//
// "regex mostly throws, so there is no undefined behaviour" was an assumption;
// trying it turned this up. Trying beats assuming.
//
//   .venv/bin/python -m cirproof examples/82-regex/ready.cpp --std c++17
#include <regex>
#include <string>

// 照合せずに取り出す。反例が出る。
// Taken without matching: a counterexample.
std::string from_unready()
{
    std::smatch m;
    return m.str(0);
}

// 照合してから取り出す。見つからなくても ready にはなるので、通る。
// Taken after matching: it becomes ready even when nothing is found, so it goes
// through.
std::string from_matched(const std::string& s)
{
    std::smatch m;
    std::regex r("a");
    if (!std::regex_search(s, m, r)) {
        return "";
    }
    return m.str(0);
}

// 見つからなくても取り出せる（空の結果が入っている）。
// It can be taken even when nothing was found: an empty result is in there.
std::string from_searched(const std::string& s)
{
    std::smatch m;
    std::regex r("a");
    std::regex_search(s, m, r);
    return m.str(0);
}

// `ready()` で確かめてから取り出す。
// Checked with `ready()` before taking.
std::string from_checked(std::smatch& m)
{
    if (!m.ready()) {
        return "";
    }
    return m.str(0);
}

// 確かめずに取り出す。反例が出る。
// Taken unchecked: a counterexample.
std::string from_unchecked(std::smatch& m)
{
    return m.str(0);
}
