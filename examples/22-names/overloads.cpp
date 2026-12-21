// 契約を書く相手の指し方。名前空間、クラス、const 修飾、オーバーロード。
// How to name what a contract is about: namespaces, classes, const, overloads.
//
//   .venv/bin/python -m cirproof examples/22-names/overloads.cpp --all

namespace geo {

// 同じ名前で引数の個数が違う。契約では引数の個数で見分ける。
// Same name, different arity. A contract tells them apart by how many.
int clamp_to(int v, int hi);
int clamp_to(int v, int lo, int hi);

// 同じ個数で型だけが違う。契約では引数の型で見分ける。
// Same arity, different types. A contract tells them apart by type.
int round_to(double v, int digits);
int round_to(int v, int digits);

}  // namespace geo

int geo::clamp_to(int v, int hi) { return v < 0 ? 0 : (v > hi ? hi : v); }

int geo::clamp_to(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

int geo::round_to(double v, int digits) { return digits <= 0 ? 0 : 1; }

int geo::round_to(int v, int digits) { return digits <= 0 ? 0 : 2; }

class Counter {
    int n;
    int limit;

public:
    Counter();
    // const 版と非 const 版が同じ名前で並ぶ。契約では const を書いて見分ける。
    // A const and a non-const overload share a name. A contract writes `const`.
    int value() const;
    int& value();
    void add(int d);
    bool full() const;
};

int Counter::value() const { return n; }

int& Counter::value() { return n; }

void Counter::add(int d) { n = n + d; }

bool Counter::full() const { return n >= limit; }
