// 値渡しの構造体のメンバを、契約から名指しする。
//
// 値渡しの構造体は、本体の先頭で局所変数へ写される。写したあとのメンバは値が
// 分からないが、呼び出し側が作ったものなので「読める未知」として扱う。読めない
// 扱いにすると、契約からメンバを名指しできない。
//
// ただし事前条件は入口の状態で評価される。写しはまだ起きていないので、値渡しの
// 構造体のメンバを事前条件に書くことはできない。書けないということは、
// 「`p` は null でなく、1 要素以上ある」を言えないということで、`v.p[0]` は
// 反例になる。参照で受け取れば書けて、同じ本体が証明できる。
//
// Naming a member of a by-value struct from a contract.
//
// Such a struct is copied into a local at the head of the body. After the copy
// the members have no known value, but the caller built them, so they count as
// an unknown that can still be read; treating them as unreadable would stop a
// contract from naming them.
//
// A precondition, though, is evaluated in the entry state, before that copy, so
// a member of a by-value struct cannot appear in one. Not being able to write
// it means not being able to say "p is not null and has at least one element",
// and `v.p[0]` is refuted. Taken by reference it can be said, and the same body
// goes through.
struct View {
    int* p;
    int n;
};

int view_first(View v)
{
    return v.p[0];
}

int view_first_ref(const View& v)
{
    return v.p[0];
}
