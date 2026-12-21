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
