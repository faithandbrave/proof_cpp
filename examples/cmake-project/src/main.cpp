#include "geometry.h"

#include <cstdio>

int main() {
    int buf[8];
    geometry::fill_zero(buf, 8);
    std::printf("%d\n", geometry::clamp_to(42, 10));
    return 0;
}
