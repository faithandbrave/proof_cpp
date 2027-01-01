// 契約の無い関数から、本体を読んで効果を読み取る。
// Reading effects off the body of a function that carries no contract.
//
// 契約を書いていない関数でも、本体がこの翻訳単位にあるなら、何をするかは読める。
// 読み取るのは効果（何を無効にするか、何を確保・解放するか、どの状態を立てるか）
// だけで、事前条件と事後条件は推論しない。本体から導いた条件を証明に使うと、
// 書いていない仕様を勝手に強めることになるからである。
// A function with no contract still has a body in this translation unit, so
// what it does can be read off. Only its effects are read -- what it
// invalidates, allocates, frees, or sets -- never its pre- or postconditions:
// a condition derived from a body would strengthen a specification nobody
// wrote.
#include <optional>
#include <vector>

// --- 読み切れた関数 / Functions read through --------------------------------

// 本体の中の呼び出しがすべて既知なら、読み取った効果がすべてだと言ってよい。
// 列を伸ばすので、呼び出し側のイテレータは無効になる。
// When every call inside the body is known, the effects read off it are all of
// them. This one grows the sequence, so the caller's iterator goes stale.
void append(std::vector<int>& v, int x)
{
    v.push_back(x);
}

int grown(std::vector<int>& v)
{
    int& r = v[0];
    append(v, 1);
    return r;
}

// 追加したあとに取り直せば、参照はそのまま使える。`push_back` は要素を1つ
// 増やすので、取り直しの添字も範囲に収まる。
// Taking the reference after the append keeps it good. `push_back` adds one
// element, so the index is still in range.
int taken_after(std::vector<int>& v)
{
    append(v, 1);
    int& r = v[0];
    return r;
}

// --- 読み切れていない関数 / Functions not read through ----------------------

// 外部の関数を呼んでいるので、本体を読み切れていない。読み取れた効果のほかに
// 何をするか分からないので、呼び出し側は届く記憶域をすべて捨てる。
// This body calls out to a function with no body here, so it is not read to
// the end. Beyond the effects that could be read, what it does is unknown, so
// the caller drops everything the call can reach.
void unknown();

void grow_and_more(int* p, std::vector<int>& v)
{
    *p = 0;
    v.push_back(1);
    unknown();
}

int divide_after(std::vector<int>& v)
{
    int x = 1;
    grow_and_more(&x, v);
    return 10 / x;
}

// --- 枝の片方でしか起きない効果 / Effects on one branch only ----------------

// 効果はパスごとに読み取り、全パスに共通のものだけを契約にする。全パスの和を
// とると、通らなかった枝の効果まで起きたことになってしまう。
// Effects are read per path, and only those common to every path become the
// contract. Taking the union over paths would make an effect from a branch
// that was never taken count as having happened.
void set_if(std::optional<int>& o, bool c)
{
    if (c) {
        o = 1;
    }
}

int read_after_maybe(std::optional<int>& o)
{
    set_if(o, false);
    return *o;
}

// どのパスでも値を入れるなら、読み取った効果はすべてのパスに共通になる。
// When every path sets the value, the effect is common to all of them.
void always_set(std::optional<int>& o)
{
    o = 1;
}

int read_after_always(std::optional<int>& o)
{
    always_set(o);
    return *o;
}

// 契約も本体も無い関数に渡したオブジェクトは、呼び出し先が初期化したものとして
// 扱う。出力引数に渡す書き方を咎めないための選択で、本当に初期化しなかった
// 場合は見落とす（README の「信頼の置きどころ」に挙げてある）。渡していない
// オブジェクトは未初期化のままなので、そちらは捕まる。
// An object handed to a call with neither a contract nor a body is taken to have
// been initialised by it. That is the choice which keeps the out-parameter idiom
// from being held at fault, and it misses the case where nothing was in fact
// initialised (it is listed under "where trust is placed" in the README). An
// object that was not handed over stays uninitialised, and that is caught.
struct Pair { int a_; int b_; };

void fill(Pair* p);

int after_fill()
{
    Pair p;
    fill(&p);
    return p.a_;         // fill が初期化したものとして扱う
}

int beside_fill()
{
    Pair p;
    Pair q;
    fill(&p);
    return q.a_;         // q は誰も触っていないので反例
}
