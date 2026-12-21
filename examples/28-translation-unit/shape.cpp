// 定義のある側。ヘッダの契約が定義にそのまま付く。
// The defining side: the header's contract attaches to the definition.
#include "shape.hpp"

namespace shape {

int clamp_to(int value, int hi)
{
    if (value < 0) {
        return 0;
    }
    return value > hi ? hi : value;
}

int area(int w, int h)
{
    return w * h;
}

}  // namespace shape
