// クラスをヘッダで宣言し、定義を `.cpp` に置く構成。
// A class declared in a header, with the definitions in a `.cpp`.
//
// 契約は `.proof` の側に書く。構築子は `Stack::Stack`、破棄子は `Stack::~Stack`
// と書く。マングル名では同じ本体が C1/C2（破棄子は D0/D1/D2）と複数の実体として
// 現れるが、契約はそのすべてに当たる。
// The contracts live in the `.proof`. A constructor is written `Stack::Stack`
// and a destructor `Stack::~Stack`. The same body appears under several mangled
// names -- C1/C2 for a constructor, D0/D1/D2 for a destructor -- and the
// contract attaches to all of them.
#pragma once

class Stack {
public:
    Stack(int* storage, int capacity);

    int size() const;
    bool full() const;
    void push(int value);
    int pop();

private:
    int* data_;
    int cap_;
    int len_;
};
