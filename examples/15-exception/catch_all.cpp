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
struct FailureBase {};
struct Failure : FailureBase {};
struct Other {};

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

// 型を並べた catch。投げた型と一致するので、捕まえ先は確かである。
// A catch listing a type: it matches what is thrown, so the destination is
// certain.
int caught_by_type()
{
    try {
        throw Failure{};
    } catch (const Failure&) {
        return 1;
    }
    return 0;
}

// 2つ並べたうちの後ろが当たる。どれかに当たることは分かるので、例外が
// 出ていかないことは言える。ただし、どれが当たるかは見ていないので、catch は
// すべて実行する。当たらない側の経路も課されるため、`result ≡ 2` のような
// 事後条件は示せない。
// The second of two handlers applies. That one of them does is known, so it can
// be said that no exception leaves. Which one applies is not looked at, though,
// so every handler is executed: the path of the one that does not apply is
// required as well, and a postcondition such as `result ≡ 2` cannot be shown.
int second_handler()
{
    try {
        throw Failure{};
    } catch (const Other&) {
        return 1;
    } catch (const Failure&) {
        return 2;
    }
    return 0;
}

// 派生を投げて基底で受ける。公開の単一継承（仮想でない）なら、型情報から
// 基底をたどれるので確かだと言える。private 継承・仮想継承・多重継承は
// たどらないので、確かめていないと報告する（実際には捕まる場合も含む）。
// A derived object thrown and caught by its base: with public single
// non-virtual inheritance the base can be followed through the type info, so it
// is certain. Private, virtual and multiple inheritance are not followed and
// are reported as unchecked, including where it is caught in fact.
int caught_by_base()
{
    try {
        throw Failure{};
    } catch (const FailureBase&) {
        return 1;
    }
    return 0;
}

// 継承の関係が無い。例外は出ていく。
// No inheritance relation: the exception leaves.
int caught_by_other_type()
{
    try {
        throw Failure{};
    } catch (const Other&) {
        return 1;
    }
    return 0;
}

// 型は合うが投げ直す。出ていく。
// The type matches but it is rethrown: it leaves.
int typed_rethrow()
{
    try {
        throw Failure{};
    } catch (const Failure&) {
        throw;
    }
    return 0;
}
