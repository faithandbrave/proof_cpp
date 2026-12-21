// short 同士の加算。整数昇格により int で計算されるため桁あふれしない。
// Adding two shorts. Integer promotion makes the arithmetic happen in int, so
// it cannot overflow.
int add_short(short a, short b)
{
    return a + b;
}
