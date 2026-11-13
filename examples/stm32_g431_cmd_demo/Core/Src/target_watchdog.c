#include "target_watchdog.h"

#include "main.h"

#include <string.h>

#define TARGET_WATCHDOG_LSI_HZ 32000u
#define TARGET_WATCHDOG_PRESCALER 256u
#define TARGET_WATCHDOG_TIMEOUT_MS 1000u
#define TARGET_WATCHDOG_RELOAD \
    ((TARGET_WATCHDOG_LSI_HZ * TARGET_WATCHDOG_TIMEOUT_MS) / \
     (TARGET_WATCHDOG_PRESCALER * 1000u) - 1u)

#define TARGET_FAULT_HISTORY_MAGIC 0x45465748u
#define TARGET_FAULT_HISTORY_CAPACITY 4u
#define TARGET_FAULT_HISTORY_RESET 1u
#define TARGET_FAULT_HISTORY_SCHEDULER 2u
#define TARGET_RESET_FLAGS \
    (RCC_CSR_OBLRSTF | RCC_CSR_PINRSTF | RCC_CSR_BORRSTF | \
     RCC_CSR_SFTRSTF | RCC_CSR_IWDGRSTF | RCC_CSR_WWDGRSTF | RCC_CSR_LPWRRSTF)

typedef struct {
    uint32_t sequence;
    uint32_t kind;
    uint32_t flags;
    int32_t status;
    uint32_t now_ms;
    uint32_t task_hash;
} target_fault_history_entry_t;

typedef struct {
    uint32_t magic;
    uint32_t next;
    uint32_t count;
    target_fault_history_entry_t entries[TARGET_FAULT_HISTORY_CAPACITY];
} target_fault_history_t;

__attribute__((section(".noinit"), used))
static target_fault_history_t g_fault_history;

static volatile uint32_t g_watchdog_reset_flags;
static volatile uint32_t g_watchdog_feed_count;
static volatile uint8_t g_watchdog_active;
static volatile uint8_t g_watchdog_feed_enabled;

static uint32_t target_watchdog_task_hash(const char *name)
{
    uint32_t hash = 2166136261u;
    uint32_t count = 0u;

    if (!name) return 0u;
    while (*name != '\0' && count < 64u) {
        hash ^= (uint8_t)*name++;
        hash *= 16777619u;
        ++count;
    }
    return hash;
}

static void target_watchdog_history_prepare(void)
{
    if (g_fault_history.magic == TARGET_FAULT_HISTORY_MAGIC &&
        g_fault_history.next < TARGET_FAULT_HISTORY_CAPACITY &&
        g_fault_history.count <= TARGET_FAULT_HISTORY_CAPACITY) {
        return;
    }
    memset(&g_fault_history, 0, sizeof(g_fault_history));
    g_fault_history.magic = TARGET_FAULT_HISTORY_MAGIC;
}

static void target_watchdog_history_append(uint32_t kind,
                                           uint32_t flags,
                                           int32_t status,
                                           uint32_t now_ms,
                                           uint32_t task_hash)
{
    target_fault_history_entry_t *entry;
    uint32_t index;

    target_watchdog_history_prepare();
    index = g_fault_history.next;
    entry = &g_fault_history.entries[index];
    entry->sequence = g_fault_history.count == 0u ? 1u :
        g_fault_history.entries[(index + TARGET_FAULT_HISTORY_CAPACITY - 1u) %
                                TARGET_FAULT_HISTORY_CAPACITY].sequence + 1u;
    entry->kind = kind;
    entry->flags = flags;
    entry->status = status;
    entry->now_ms = now_ms;
    entry->task_hash = task_hash;
    g_fault_history.next = (index + 1u) % TARGET_FAULT_HISTORY_CAPACITY;
    if (g_fault_history.count < TARGET_FAULT_HISTORY_CAPACITY) {
        ++g_fault_history.count;
    }
}

static const target_fault_history_entry_t *target_watchdog_latest_fault(void)
{
    uint32_t offset;
    uint32_t index;

    if (g_fault_history.count == 0u) return 0;
    for (offset = 0u; offset < g_fault_history.count; ++offset) {
        index = (g_fault_history.next + TARGET_FAULT_HISTORY_CAPACITY - 1u - offset) %
            TARGET_FAULT_HISTORY_CAPACITY;
        if (g_fault_history.entries[index].kind == TARGET_FAULT_HISTORY_SCHEDULER) {
            return &g_fault_history.entries[index];
        }
    }
    return 0;
}

efw_status_t target_watchdog_init(void)
{
    g_watchdog_reset_flags = RCC->CSR & TARGET_RESET_FLAGS;
    g_watchdog_feed_count = 0u;
    g_watchdog_active = 0u;
    g_watchdog_feed_enabled = 1u;
    target_watchdog_history_prepare();
    target_watchdog_history_append(TARGET_FAULT_HISTORY_RESET,
                                   g_watchdog_reset_flags,
                                   EFW_OK,
                                   HAL_GetTick(),
                                   0u);
    RCC->CSR |= RCC_CSR_RMVF;
    return EFW_OK;
}

efw_status_t target_watchdog_start(void)
{
    uint32_t guard = 10000000u;

    IWDG->KR = 0xCCCCu;
    IWDG->KR = 0x5555u;
    IWDG->PR = 6u;
    IWDG->RLR = TARGET_WATCHDOG_RELOAD;
    while ((IWDG->SR & (IWDG_SR_PVU | IWDG_SR_RVU)) != 0u && guard != 0u) {
        --guard;
    }
    if (guard == 0u) return EFW_ERR_IO;
    IWDG->KR = 0xAAAAu;
    g_watchdog_active = 1u;
    return EFW_OK;
}

void target_watchdog_feed(void)
{
    if (g_watchdog_active == 0u || g_watchdog_feed_enabled == 0u) return;
    IWDG->KR = 0xAAAAu;
    if (g_watchdog_feed_count != UINT32_MAX) ++g_watchdog_feed_count;
}

efw_status_t target_watchdog_trip(void)
{
    if (g_watchdog_active == 0u) return EFW_ERR_UNSUPPORTED;
    g_watchdog_feed_enabled = 0u;
    return EFW_OK;
}

void target_watchdog_scheduler_fault(const efw_scheduler_fault_event_t *event,
                                     void *user)
{
    EFW_UNUSED(user);
    if (!event) return;
    target_watchdog_history_append(TARGET_FAULT_HISTORY_SCHEDULER,
                                   event->flags,
                                   event->status,
                                   event->now_ms,
                                   event->slot ?
                                       target_watchdog_task_hash(event->slot->def.name) : 0u);
}

uint32_t target_watchdog_reset_flags(void)
{
    return g_watchdog_reset_flags;
}

uint32_t target_watchdog_history_count(void)
{
    return g_fault_history.count;
}

uint32_t target_watchdog_feed_count(void)
{
    return g_watchdog_feed_count;
}

uint32_t target_watchdog_last_fault_flags(void)
{
    const target_fault_history_entry_t *entry = target_watchdog_latest_fault();
    return entry ? entry->flags : 0u;
}

int32_t target_watchdog_last_fault_status(void)
{
    const target_fault_history_entry_t *entry = target_watchdog_latest_fault();
    return entry ? entry->status : EFW_OK;
}

uint32_t target_watchdog_last_task_hash(void)
{
    const target_fault_history_entry_t *entry = target_watchdog_latest_fault();
    return entry ? entry->task_hash : 0u;
}

uint8_t target_watchdog_is_active(void)
{
    return g_watchdog_active;
}
