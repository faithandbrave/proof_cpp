// `catch (...)` は飛んできた例外をすべて捕まえるので、そこから外へは出ていかない。
// 型を並べた catch は、どれが当たるかを見ていないので「確かめていない」と報告する。
//
// 捕まえ先が確かでも、catch の本体は実際に実行する。投げ直しや、捕まえたあとに
// また投げる形を見落とさないためである。登録しないと `catch (...) { throw; }` が
// 「投げない」を通してしまう。
//
// `catch (...)` catches whatever arrives, so nothing leaves through it. A catch
// listing types is reported as unchecked: which handler applies is not looked at.
//
// Even where the destination is certain, the handler's body is executed, so that
// a rethrow, or a fresh throw after catching, is not missed. Without that,
// `catch (...) { throw; }` would pass for not throwing.
//
//   .venv/bin/python -m cirproof examples/15-exception/catch_all.cpp --std c++17
struct Failure {};

// すべて捕まえる。例外は出ていかない。
// Everything is caught: no exception leaves.
int caught_by_all()
{
    try {
        throw Failure{};
    } catch (...) {
        return 1;
    }
    return 0;
}

// 捕まえてから投げ直す。出ていく。
// Caught and rethrown: it leaves.
int rethrown()
{
    try {
        throw Failure{};
    } catch (...) {
        throw;
    }
    return 0;
}

// 捕まえたあと、また投げる。出ていく。
// Caught, then thrown again: it leaves.
int thrown_again()
{
    try {
        throw Failure{};
    } catch (...) {
        throw Failure{};
    }
    return 0;
}

// 内側で捕まえきる。外の catch には届かない。
// Caught by the inner handler: it never reaches the outer one.
int caught_inside()
{
    try {
        try {
            throw Failure{};
        } catch (...) {
            return 1;
        }
    } catch (...) {
        return 2;
    }
    return 0;
}

// 型を並べた catch。当たるかどうかを見ていないので、確かめていないと報告する。
// A catch listing a type: whether it applies is not looked at, so it is reported
// as unchecked.
int caught_by_type()
{
    try {
        throw Failure{};
    } catch (const Failure&) {
        return 1;
    }
    return 0;
}
