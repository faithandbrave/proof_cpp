// 鍵の在否について、知っていること以上を言っていないか。
// Not saying more about which keys are held than is known.
//
// 契約に書いた `contains` が本体とつながるようにした。つなぐのは知識を増やす
// ことなので、増やしすぎると偽の証明になる。どれも「証明できない」が正しい。
//
// The `contains` written in a contract was made to meet the one in the body.
// Connecting is adding knowledge, and adding too much is a false proof: every
// function here should fail to prove.
//
//   .venv/bin/python -m cirproof examples/59-unknown/assoc.cpp --std c++23
#include <map>

// (1) 受け取った連想コンテナが鍵を持っているとは限らない。
// (1) One received need not hold the key.
bool holds_anything(const std::map<int, int>& m, int k)
{
    return m.contains(k);
}

// (2) ある鍵を持っていても、別の鍵を持つとは言えない。
// (2) Holding one key does not make it hold another.
bool other_key(const std::map<int, int>& m, int k)
{
    return m.contains(k + 1);
}

// (3) 取り除いたのだから、持っていない。
// (3) It was erased, so it is not held.
bool after_erase(std::map<int, int>& m, int k)
{
    m.erase(k);
    return m.contains(k);
}
