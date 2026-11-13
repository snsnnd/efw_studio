#include "math.h"

uint16_t clamp_u16(uint16_t v, uint16_t lo, uint16_t hi) {
    return (v < lo) ? lo : ((v > hi) ? hi : v);
}
