// ロック以外の資源も、同じ機構で追う。
// Resources other than locks go through the same mechanism.
//
// std::thread は join も detach もしないまま破棄すると std::terminate が呼ばれる。
// fopen で開いたファイルは fclose で閉じる。どちらも「手放し忘れ」として検出する。
// A std::thread destroyed without join or detach calls std::terminate, and a
// file opened with fopen is closed with fclose. Both are caught as a resource
// left behind.
#include <thread>
#include <cstdio>

void run();

// join も detach もしていない。
// Neither joined nor detached.
void forgot_join()
{
    std::thread t(run);
}

// join している。
// Joined.
void joined()
{
    std::thread t(run);
    t.join();
}

// 閉じていない。
// Not closed.
int forgot_close(const char* path)
{
    std::FILE* f = std::fopen(path, "r");
    return f != nullptr;
}

// 閉じている。
// Closed.
int closed(const char* path)
{
    std::FILE* f = std::fopen(path, "r");
    std::fclose(f);
    return 0;
}
