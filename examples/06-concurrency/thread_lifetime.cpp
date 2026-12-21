// 切り離したスレッドへ、関数ローカルのアドレスを渡していないか。
// Whether a detached thread was handed the address of a local.
//
// detach したスレッドはこの関数を抜けたあとも動き続けるので、ローカルを渡すと
// そのスレッドは死んだフレームを読み書きする。Rust が thread::spawn のクロージャ
// に 'static 境界を課して防いでいる誤りで、サニタイザでも当たらないと出ない。
//
// A detached thread keeps running after the function returns, so a local handed
// to it leaves the thread reading and writing a dead frame. Rust prevents this
// with the 'static bound on thread::spawn; a sanitizer finds it only if the race
// happens to be hit.
//
//   .venv/bin/python -m cirproof examples/06-concurrency/thread_lifetime.cpp --all

#include <thread>

void work(int* p);

// ローカルを切り離したスレッドへ渡している。
// A local handed to a detached thread.
void detached_local() {
    int x = 0;
    std::thread t(work, &x);
    t.detach();
}

// join するので、x はスレッドが終わるまで生きている。
// join keeps x alive until the thread finishes.
void joined_local() {
    int x = 0;
    std::thread t(work, &x);
    t.join();
}

// 静的記憶域なら、スレッドより長生きするので問題ない。
// Static storage outlives the thread, so this is fine.
static int shared = 0;

void detached_static() {
    std::thread t(work, &shared);
    t.detach();
}
