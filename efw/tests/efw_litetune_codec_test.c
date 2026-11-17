/* LiteTune COBS codec / large-frame boundary test.
 *
 * The header-only implementation is emitted in this translation unit and the
 * test links no EFW library, so there is no symbol conflict with the debug
 * integration.  Do not use LITETUNE_STATIC here: the unused static API would
 * trip -Wunused-function under -Werror. */

#define LITETUNE_IMPLEMENTATION
#include "efw/debug/litetune/litetune.h"

#include <string.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

/* The codec API uses uint16_t lengths/capacities: keep the passed capacity
 * within 65535 or the cast would silently truncate.  g_input is deliberately
 * larger than the logical frame: the malformed-block test must give a
 * truncating implementation valid, non-zero memory to read after input_len so
 * the old check returns OK instead of accidentally hitting a zero. */
static uint8_t g_input[66000];
static uint8_t g_encoded[65535];
static uint8_t g_decoded[65535];

static int test_roundtrip(void)
{
    static const uint16_t lengths[] = { 0u, 1u, 2u, 10u, 254u, 255u, 256u, 512u };
    for (size_t i = 0u; i < sizeof(lengths) / sizeof(lengths[0]); ++i) {
        uint16_t len = lengths[i];
        uint16_t encoded_len = 0u;
        uint16_t decoded_len = 0u;

        for (uint16_t j = 0u; j < len; ++j) {
            /* Mix zeros and non-zero bytes to exercise block boundaries. */
            g_input[j] = (uint8_t)((j % 7u) == 3u ? 0u : (uint8_t)(j * 31u + 1u));
        }
        CHECK(lt_cobs_encode(g_input, len, g_encoded, (uint16_t)sizeof(g_encoded),
                             &encoded_len) == LT_STATUS_OK);
        CHECK(encoded_len <= lt_cobs_encoded_max_len(len));
        CHECK(lt_cobs_decode(g_encoded, encoded_len, g_decoded,
                             (uint16_t)sizeof(g_decoded), &decoded_len) == LT_STATUS_OK);
        CHECK(decoded_len == len);
        CHECK(len == 0u || memcmp(g_input, g_decoded, len) == 0);
    }
    return 0;
}

static int test_truncated_block_rejected(void)
{
    /* Walk the decoder to offset 65500, then place a code=255 byte with fewer
     * than 254 bytes left.  A uint16-truncated bounds check accepts the block
     * and consumes 254 bytes past input_len; because the backing store is
     * larger and non-zero, that old behaviour returns LT_STATUS_OK, while the
     * corrected 32-bit check returns BAD_PAYLOAD. */
    const uint16_t input_len = 65535u;
    const uint16_t walk_step = 255u;
    uint16_t pos;
    uint16_t encoded_len = 0u;

    memset(g_input, 0x55, sizeof(g_input));
    for (pos = 0u; (uint32_t)pos + (uint32_t)walk_step <= 65280u;
         pos = (uint16_t)(pos + walk_step)) {
        g_input[pos] = 255u;
    }
    g_input[65280] = 220u; /* next code lands exactly at 65500 */
    g_input[65500] = 255u; /* claims 254 data bytes, only 34 remain */

    CHECK(lt_cobs_decode(g_input, input_len, g_decoded,
                         (uint16_t)sizeof(g_decoded), &encoded_len) ==
          LT_STATUS_BAD_PAYLOAD);
    return 0;
}

int main(void)
{
    CHECK(test_roundtrip() == 0);
    CHECK(test_truncated_block_rejected() == 0);
    return 0;
}
