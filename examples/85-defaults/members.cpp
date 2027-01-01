// 既定のメンバ初期化子の値。
//
// `struct Plain { int a = 1; };` と書いても、`Plain p;` のあとに `p.a` が 1 で
// あることは出てこない。構築は別の関数で、そこから読み取っているのは効果
// （どこを書き換えたか）だけで、書いた値ではないからである。
//
// 安全側に外れているので嘘にはならないが、既定値を持つ構造体はそのままでは
// 何も言えない。構築に契約を書けば、そこから先は使える。
//
// The values of default member initialisers.
//
// Writing `struct Plain { int a = 1; };` does not make `p.a` known to be 1 after
// `Plain p;`. Construction is a separate function, and what is read off it is
// the effect -- which storage was written -- and not the value written.
//
// That errs on the safe side, so it is no lie, but a struct with default values
// says nothing on its own. A contract on the construction makes it usable from
// there on.
//
//   .venv/bin/python -m cirproof examples/85-defaults/members.cpp --std c++17

struct Plain {
    int a = 1;
    int b = 2;
};

// 契約を書いた構築。そのあとの足し算は、桁あふれしないことまで言える。
// Construction with a contract: the addition after it can be shown not to
// overflow.
int with_contract()
{
    Plain p;
    return p.a + p.b;
}

struct Bare {
    int a = 1;
    int b = 2;
};

// 契約を書いていない構築。値が分からないので、足し算が桁あふれしうる。
// Construction without a contract: the values are unknown, so the addition may
// overflow.
int without_contract()
{
    Bare p;
    return p.a + p.b;
}

// 自分で入れ直せば、契約が無くても分かる。
// Putting the values in by hand makes them known without a contract.
int assigned()
{
    Bare p;
    p.a = 1;
    p.b = 2;
    return p.a + p.b;
}
