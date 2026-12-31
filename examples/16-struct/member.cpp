// 構造体のメンバごとの追跡。
// Tracking a struct member by member.
//
// メンバは別々の記憶域として扱う。どのメンバが初期化済みで、どのメンバが書き
// 換えられたかを個別に追えるので、一部だけ初期化した構造体も見分けられる。
// Each member is treated as its own storage, so which members are initialised
// and which were written is tracked individually, and a partly initialised
// struct is told apart.

struct Point {
    int x;
    int y;
};

// 片方しか初期化していない。
// Only one member was initialised.
int partly_initialised()
{
    Point p;
    p.x = 1;
    return p.x + p.y;
}

// 両方初期化してある。
// Both members were initialised.
int fully_initialised()
{
    Point p;
    p.x = 1;
    p.y = 2;
    return p.x + p.y;
}

// 参照で受け取ったものは、呼び出し元が初期化しているものとして扱う。
// What arrives by reference is taken as initialised by the caller.
int from_reference(Point& p)
{
    return p.x;
}

// メンバへのポインタを返している。呼び出し元では寿命が尽きている。
// Returns a pointer to a member, whose lifetime has ended at the caller.
int* member_of_local()
{
    Point p;
    p.x = 1;
    p.y = 2;
    return &p.x;
}

// 値渡しの構造体のメンバを、事前条件から名指しする。
//
// 値渡しの構造体は本体の先頭で局所変数へ写される。事前条件は入口の状態で
// 評価するので、素朴にやると写し先がまだ無い。写しは alloca と格納だけででき
// ていて証明義務を生まないので、そこまで流してから事前条件を仮定している。
//
// Naming a member of a by-value struct from a precondition.
//
// Such a struct is copied into a local at the head of the body, and a
// precondition is evaluated in the entry state, where that copy does not yet
// exist. The copy is nothing but an alloca and a store, which carry no proof
// obligation, so those are run first and the precondition assumed after.
struct Pair {
    int a;
    int b;
};

int sum_members(Pair q)
{
    return q.a + q.b;
}
