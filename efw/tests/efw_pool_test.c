#include "internal/pool.h"

#include <stdint.h>

#define CHECK(condition) \
    do { \
        if (!(condition)) return 1; \
    } while (0)

int main(void)
{
    uint8_t storage[12] = { 0u };
    uint8_t allocation_bitmap[EFW_POOL_BITMAP_SIZE(3u)] = { 0u };
    uint8_t boundary_storage[18] = { 0u };
    uint8_t boundary_bitmap[EFW_POOL_BITMAP_SIZE(9u)] = { 0u };
    static uint8_t maximum_storage[2u * (EFW_POOL_NONE - 1u)];
    static uint8_t maximum_bitmap[EFW_POOL_BITMAP_SIZE(EFW_POOL_NONE - 1u)];
    uint8_t outside = 0u;
    efw_pool_t pool = { 0 };
    efw_pool_t boundary_pool = { 0 };
    efw_pool_t maximum_pool = { 0 };
    void *first;
    void *second;
    void *third;
    void *reused;

    CHECK(!efw_pool_is_initialized(&pool));
    CHECK(efw_pool_alloc(&pool) == 0);
    CHECK(efw_pool_free(&pool, storage) == EFW_ERR_INVALID);
    CHECK(efw_pool_free_count(&pool) == 0u);

    CHECK(efw_pool_init(0, storage, 4u, 3u) == EFW_ERR_INVALID);
    CHECK(efw_pool_init(&pool, 0, 4u, 3u) == EFW_ERR_INVALID);
    CHECK(efw_pool_init(&pool, storage, 1u, 3u) == EFW_ERR_INVALID);
    CHECK(efw_pool_init(&pool, storage, 4u, 0u) == EFW_ERR_INVALID);
    CHECK(efw_pool_init(&pool, storage, 4u, UINT16_MAX) == EFW_ERR_INVALID);
    CHECK(efw_pool_init_tracked(&pool, storage, 4u, 3u,
                                0, sizeof(allocation_bitmap)) == EFW_ERR_INVALID);
    CHECK(efw_pool_init_tracked(&pool, storage, 4u, 3u,
                                allocation_bitmap,
                                (uint16_t)(sizeof(allocation_bitmap) - 1u)) == EFW_ERR_RANGE);

    CHECK(efw_pool_init_tracked(&pool, storage, 4u, 3u,
                                allocation_bitmap,
                                sizeof(allocation_bitmap)) == EFW_OK);
    CHECK(efw_pool_is_initialized(&pool));
    CHECK(efw_pool_free_count(&pool) == 3u);
    CHECK(efw_pool_init_tracked(&pool, storage, 4u, 3u,
                                allocation_bitmap,
                                (uint16_t)(sizeof(allocation_bitmap) - 1u)) == EFW_ERR_RANGE);
    CHECK(efw_pool_is_initialized(&pool));
    CHECK(efw_pool_free_count(&pool) == 3u);

    first = efw_pool_alloc(&pool);
    second = efw_pool_alloc(&pool);
    third = efw_pool_alloc(&pool);
    CHECK(first && second && third);
    CHECK(first != second && first != third && second != third);
    CHECK(efw_pool_alloc(&pool) == 0);
    CHECK(efw_pool_free_count(&pool) == 0u);

    CHECK(efw_pool_free(&pool, 0) == EFW_ERR_INVALID);
    CHECK(efw_pool_free(&pool, (uint8_t *)first + 1u) == EFW_ERR_RANGE);
    CHECK(efw_pool_free(&pool, &outside) == EFW_ERR_RANGE);
    CHECK(efw_pool_free(&pool, storage + sizeof(storage)) == EFW_ERR_RANGE);
    CHECK(efw_pool_free(&pool, first) == EFW_OK);
    CHECK(efw_pool_free(&pool, first) == EFW_ERR_INVALID_STATE);
    CHECK(efw_pool_free_count(&pool) == 1u);

    reused = efw_pool_alloc(&pool);
    CHECK(reused == first);
    CHECK(efw_pool_free(&pool, reused) == EFW_OK);
    CHECK(efw_pool_free(&pool, second) == EFW_OK);
    CHECK(efw_pool_free(&pool, third) == EFW_OK);
    CHECK(efw_pool_free_count(&pool) == 3u);
    CHECK(efw_pool_free(&pool, first) == EFW_ERR_INVALID_STATE);

    CHECK(efw_pool_init_tracked(&boundary_pool, boundary_storage, 2u, 9u,
                                boundary_bitmap, sizeof(boundary_bitmap)) == EFW_OK);
    {
        void *blocks[9];
        for (uint16_t i = 0u; i < 9u; ++i) {
            blocks[i] = efw_pool_alloc(&boundary_pool);
            CHECK(blocks[i] != 0);
        }
        CHECK(efw_pool_alloc(&boundary_pool) == 0);
        CHECK(efw_pool_free(&boundary_pool, blocks[8]) == EFW_OK);
        CHECK(efw_pool_free(&boundary_pool, blocks[8]) == EFW_ERR_INVALID_STATE);
        CHECK(efw_pool_free(&boundary_pool, blocks[0]) == EFW_OK);
        CHECK(efw_pool_free_count(&boundary_pool) == 2u);
    }

    CHECK(efw_pool_init_tracked(&maximum_pool, maximum_storage, 2u,
                                (uint16_t)(EFW_POOL_NONE - 1u),
                                maximum_bitmap, sizeof(maximum_bitmap)) == EFW_OK);
    CHECK(efw_pool_free_count(&maximum_pool) == (uint16_t)(EFW_POOL_NONE - 1u));
    for (uint32_t i = 0u; i < (uint32_t)(EFW_POOL_NONE - 1u); ++i) {
        CHECK(efw_pool_alloc(&maximum_pool) != 0);
    }
    CHECK(efw_pool_alloc(&maximum_pool) == 0);
    CHECK(maximum_bitmap[sizeof(maximum_bitmap) - 1u] == 0x3Fu);
    for (uint32_t i = 0u; i < (uint32_t)(EFW_POOL_NONE - 1u); ++i) {
        CHECK(efw_pool_free(&maximum_pool, maximum_storage + (size_t)i * 2u) == EFW_OK);
    }
    CHECK(efw_pool_free_count(&maximum_pool) == (uint16_t)(EFW_POOL_NONE - 1u));
    CHECK(maximum_bitmap[sizeof(maximum_bitmap) - 1u] == 0u);
    return 0;
}
