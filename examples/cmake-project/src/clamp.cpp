#include "geometry.h"

namespace geometry {

int clamp_to(int v, int hi) {
    if (v < 0) {
        return 0;
    }
    return v > hi ? hi : v;
}

}  // namespace geometry
