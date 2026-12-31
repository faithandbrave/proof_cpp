// 自前の RAII ガード。
// A hand-written RAII guard.
//
// 標準の `lock_guard` と同じことを、自分の型でも宣言できる。構築で資源を握り
// (`owns`)、破棄でそれを手放す (`frees(owned)`) と書けば、どの経路でも手放す
// ことを確かめられる。手で閉じる版は、途中で返る経路で閉じ忘れる。
// The same thing `lock_guard` does can be declared for one's own type: taking
// the resource in the constructor (`owns`) and releasing it in the destructor
// (`frees(owned)`) is enough to check that every path releases it. The version
// that closes by hand misses the early return.
#include <cstdio>

struct FileGuard {
    std::FILE* f;

    explicit FileGuard(std::FILE* handle) pre(arg1 != nullptr) owns(arg1) : f(handle) {}
    ~FileGuard() frees(owned) { std::fclose(f); }
};

// ガードに預ける。途中で返っても、破棄で閉じられる。
// Hands it to the guard. An early return still closes it.
int with_guard(const char* path, int flag)
{
    std::FILE* f = std::fopen(path, "r");
    if (f == nullptr) {
        return -1;
    }
    FileGuard guard(f);
    if (flag < 0) {
        return -2;
    }
    return 0;
}

// 手で閉じている。途中で返る経路で閉じ忘れる。
// Closes by hand, and the early return leaks.
int by_hand(const char* path, int flag)
{
    std::FILE* f = std::fopen(path, "r");
    if (f == nullptr) {
        return -1;
    }
    if (flag < 0) {
        return -2;
    }
    std::fclose(f);
    return 0;
}

// 破棄で手放し忘れている。デストラクタの本体だけを見て分かる。
// The destructor forgets to release. It shows from the body of the destructor
// alone.
struct LeakyGuard {
    std::FILE* f;

    explicit LeakyGuard(std::FILE* handle) pre(arg1 != nullptr) owns(arg1) : f(handle) {}
    ~LeakyGuard() frees(owned) {}
};

// 破棄で 2 回手放している。
// The destructor releases it twice.
struct DoubleGuard {
    std::FILE* f;

    explicit DoubleGuard(std::FILE* handle) pre(arg1 != nullptr) owns(arg1) : f(handle) {}
    ~DoubleGuard() frees(owned) { std::fclose(f); std::fclose(f); }
};

// 壊れたガードを使う側。ガードそのものの検証とは別に、ここでも見える。
// The side that uses the broken guards. It shows here too, apart from the
// verification of the guards themselves.
int with_leaky(const char* path)
{
    std::FILE* f = std::fopen(path, "r");
    if (f == nullptr) {
        return -1;
    }
    LeakyGuard guard(f);
    return 0;
}

int with_double(const char* path)
{
    std::FILE* f = std::fopen(path, "r");
    if (f == nullptr) {
        return -1;
    }
    DoubleGuard guard(f);
    return 0;
}

// 構築子で握ると宣言しているのに、どこも手放すと宣言していない。このクラスの
// オブジェクトが死ぬたびに資源が残るので、注意として出る。`release()` のように
// 別のメンバ関数へ所有権を渡す設計もあるので、クラスのどのメンバ関数も手放すと
// 宣言していないときだけ言う。
// Declared as taking the resource in the constructor, with nothing declared to
// release it. An object of this class leaves the resource behind every time it
// dies, so a note is raised. Handing ownership to another member -- a
// `release()` -- is a design too, so this is only said where no member of the
// class declares a release at all.
struct ForgottenGuard {
    std::FILE* f;

    explicit ForgottenGuard(std::FILE* handle) pre(arg1 != nullptr) owns(arg1) : f(handle) {}
    ~ForgottenGuard() {}
};

int with_forgotten(const char* path)
{
    std::FILE* f = std::fopen(path, "r");
    if (f == nullptr) {
        return -1;
    }
    ForgottenGuard guard(f);
    return 0;
}
