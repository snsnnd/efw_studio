/**
 * @file    pool.h
 * @brief   固定块内存池 —— 调用方提供存储，O(1) 分配/释放，零碎片
 *
 * 与 ds.h 同一哲学：不使用 malloc，存储由调用方静态提供。
 * 空闲链表内嵌在每个空闲块的前 2 字节里，因此不占用额外 RAM。
 *
 * 约束：
 *   - block_size ≥ 2（空闲链表需要 2 字节存“下一个空闲块索引”）
 *   - block_count ≤ 65534
 *   - 释放时校验指针范围与块对齐；tracked 初始化还会 O(1) 检测 double-free
 *   - 分配/释放均为 O(1)，无搜索
 *
 * 典型用途：游戏实体、消息对象、传感器帧缓冲等大小固定的对象复用。
 */

#ifndef EFW_POOL_H
#define EFW_POOL_H

#include "efw/core/common.h"
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

#define EFW_POOL_NONE 0xFFFFu
#define EFW_POOL_BITMAP_SIZE(block_count) \
    (((uint32_t)(block_count) + 7u) / 8u)

typedef struct {
    uint8_t *buf;           /* 调用方提供的存储区 */
    uint16_t block_size;    /* 每块字节数（≥2） */
    uint16_t block_count;   /* 块数（≤65534） */
    uint16_t free_head;     /* 空闲链表头索引 */
    uint16_t free_count;    /* 当前空闲块数 */
    uint8_t *allocation_bitmap; /* 可选：1 bit 表示该块已分配 */
    uint16_t allocation_bitmap_size;
    uint8_t initialized;    /* 1 表示已成功构建空闲链表 */
} efw_pool_t;

static inline bool efw_pool_is_initialized(const efw_pool_t *pool) {
    return pool && pool->initialized && pool->buf && pool->block_size >= 2u &&
           pool->block_count > 0u && pool->block_count != EFW_POOL_NONE &&
           pool->free_count <= pool->block_count &&
           ((!pool->allocation_bitmap && pool->allocation_bitmap_size == 0u) ||
            (pool->allocation_bitmap &&
             pool->allocation_bitmap_size >= EFW_POOL_BITMAP_SIZE(pool->block_count))) &&
           (pool->free_count == 0u || pool->free_head < pool->block_count);
}

static inline efw_status_t efw_pool_init_impl(efw_pool_t *pool, void *buf,
                                               uint16_t block_size,
                                               uint16_t block_count,
                                               uint8_t *allocation_bitmap,
                                               uint16_t allocation_bitmap_size) {
    uint32_t required_bitmap_size;
    if (!pool || !buf || block_size < 2u || block_count == 0u ||
        block_count == EFW_POOL_NONE) {
        return EFW_ERR_INVALID;
    }
    required_bitmap_size = EFW_POOL_BITMAP_SIZE(block_count);
    if ((allocation_bitmap == 0 && allocation_bitmap_size != 0u) ||
        (allocation_bitmap != 0 && allocation_bitmap_size < required_bitmap_size)) {
        return EFW_ERR_RANGE;
    }
    pool->buf = (uint8_t *)buf;
    pool->block_size = block_size;
    pool->block_count = block_count;
    pool->allocation_bitmap = allocation_bitmap;
    pool->allocation_bitmap_size = allocation_bitmap ? allocation_bitmap_size : 0u;
    pool->initialized = 0u;
    /* 空闲链表：块 i 的前 2 字节存“下一个空闲块索引”，尾块指向 NONE */
    for (uint16_t i = 0; i < block_count; ++i) {
        uint16_t next = (uint16_t)((i + 1u < block_count) ? (i + 1u) : EFW_POOL_NONE);
        memcpy(pool->buf + (uint32_t)i * block_size, &next, sizeof(next));
    }
    pool->free_head = 0u;
    pool->free_count = block_count;
    if (pool->allocation_bitmap) {
        memset(pool->allocation_bitmap, 0, required_bitmap_size);
    }
    pool->initialized = 1u;
    return EFW_OK;
}

/** @brief 初始化未跟踪池；double-free 仍由调用方负责避免。 */
static inline efw_status_t efw_pool_init(efw_pool_t *pool, void *buf,
                                          uint16_t block_size, uint16_t block_count) {
    return efw_pool_init_impl(pool, buf, block_size, block_count, 0, 0u);
}

/**
 * @brief 初始化带分配位图的池。
 *
 * bitmap 由调用方提供，所需字节数为 EFW_POOL_BITMAP_SIZE(block_count)。
 * 位图让释放路径在不遍历空闲链表的情况下拒绝非满池 double-free；池仍不
 * 负责跨线程/ISR 同步，调用方必须提供唯一 owner 或外部临界区。
 */
static inline efw_status_t efw_pool_init_tracked(efw_pool_t *pool, void *buf,
                                                  uint16_t block_size,
                                                  uint16_t block_count,
                                                  uint8_t *allocation_bitmap,
                                                  uint16_t allocation_bitmap_size) {
    if (!allocation_bitmap) return EFW_ERR_INVALID;
    return efw_pool_init_impl(pool, buf, block_size, block_count,
                              allocation_bitmap, allocation_bitmap_size);
}

/** @brief 分配一块；池空时返回 NULL。O(1)。 */
static inline void *efw_pool_alloc(efw_pool_t *pool) {
    if (!efw_pool_is_initialized(pool) || pool->free_count == 0u ||
        pool->free_head == EFW_POOL_NONE) return 0;
    uint16_t idx = pool->free_head;
    if (idx >= pool->block_count) return 0;
    uint8_t *p = pool->buf + (uint32_t)idx * pool->block_size;
    uint16_t next;
    memcpy(&next, p, sizeof(next));
    pool->free_head = next;
    pool->free_count--;
    if (pool->allocation_bitmap) {
        pool->allocation_bitmap[idx >> 3u] |= (uint8_t)(1u << (idx & 7u));
    }
    return p;
}

/**
 * @brief 释放一块（归还空闲链表头）。O(1)。
 * 校验指针落在池内且按块对齐。带位图的池还会拒绝未分配块的释放；未跟踪
 * 的 legacy 初始化仍要求调用方避免二次释放。
 */
static inline efw_status_t efw_pool_free(efw_pool_t *pool, void *ptr) {
    uintptr_t base;
    uintptr_t address;
    uintptr_t off;
    uintptr_t span;
    uint16_t idx;
    if (!efw_pool_is_initialized(pool) || !ptr) return EFW_ERR_INVALID;
    base = (uintptr_t)pool->buf;
    address = (uintptr_t)ptr;
    span = (uintptr_t)pool->block_size * (uintptr_t)pool->block_count;
    if (address < base) return EFW_ERR_RANGE;
    off = address - base;
    if (off >= span) return EFW_ERR_RANGE;
    if (off % pool->block_size) return EFW_ERR_RANGE;
    idx = (uint16_t)(off / pool->block_size);
    if (pool->allocation_bitmap &&
        (pool->allocation_bitmap[idx >> 3u] & (uint8_t)(1u << (idx & 7u))) == 0u) {
        return EFW_ERR_INVALID_STATE;
    }
    if (pool->free_count >= pool->block_count) return EFW_ERR_INVALID_STATE;
    memcpy(pool->buf + (uint32_t)idx * pool->block_size, &pool->free_head, sizeof(pool->free_head));
    pool->free_head = idx;
    pool->free_count++;
    if (pool->allocation_bitmap) {
        pool->allocation_bitmap[idx >> 3u] &= (uint8_t)~(uint8_t)(1u << (idx & 7u));
    }
    return EFW_OK;
}

/** @brief 当前空闲块数。 */
static inline uint16_t efw_pool_free_count(const efw_pool_t *pool) {
    return efw_pool_is_initialized(pool) ? pool->free_count : 0u;
}

#ifdef __cplusplus
}
#endif

#endif
