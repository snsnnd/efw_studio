typedef struct {
    char text[EFW_DEBUG_LITETUNE_TRACE_TEXT_SIZE];
    uint16_t event_id;
    uint16_t name_id;
    int32_t status;
    uint32_t mcu_time_ms;
    uint32_t duration_ms;
} efw_debug_litetune_trace_record_t;

static efw_debug_litetune_trace_record_t g_trace_queue[EFW_DEBUG_LITETUNE_TRACE_QUEUE_SIZE];
static uint8_t g_trace_head;
static uint8_t g_trace_tail;
static uint8_t g_trace_count;
static efw_debug_litetune_perf_t g_litetune_perf;
static uint16_t g_trace_event_id;
static uint16_t g_trace_name_id;
static int32_t g_trace_status;
static uint32_t g_trace_mcu_time_ms;
static uint32_t g_trace_duration_ms;

static const lt_log_field_desc_t g_trace_fields[] = {
    { EFW_DEBUG_LITETUNE_TRACE_EVENT_FIELD_ID, (uint8_t)LT_VALUE_U16, "trace.event_id", "", &g_trace_event_id },
    { EFW_DEBUG_LITETUNE_TRACE_NAME_FIELD_ID, (uint8_t)LT_VALUE_U16, "trace.name_id", "", &g_trace_name_id },
    { EFW_DEBUG_LITETUNE_TRACE_STATUS_FIELD_ID, (uint8_t)LT_VALUE_I32, "trace.status", "", &g_trace_status },
    { EFW_DEBUG_LITETUNE_TRACE_TIME_FIELD_ID, (uint8_t)LT_VALUE_U32, "trace.mcu_time_ms", "ms", &g_trace_mcu_time_ms },
    { EFW_DEBUG_LITETUNE_TRACE_DURATION_FIELD_ID, (uint8_t)LT_VALUE_U32, "trace.duration_ms", "ms", &g_trace_duration_ms },
};

static uint8_t bounded_cstr_len_u8(const char *text)
{
    uint8_t len = 0u;
    if (!text) {
        return 0u;
    }
    while (len < 255u && text[len] != '\0') {
        len++;
    }
    return len;
}

static uint16_t trace_dict_id(const char *text)
{
    uint32_t hash = 2166136261u;
    const unsigned char *cursor = (const unsigned char *)(text ? text : "");
    while (*cursor) {
        hash ^= (uint32_t)(*cursor++);
        hash *= 16777619u;
    }
    hash ^= (hash >> 16);
    return (uint16_t)(hash & 0xFFFFu);
}

/* Parse "prefix=<number>" without sscanf(): sscanf is flagged as unsafe by
 * MSVC /W4 /WX, and the fields are simple decimal integers.  A value that does
 * not start with a digit (for example "duration_ms=unknown") keeps fallback. */
static long parse_long_field_(const char *detail, const char *prefix, long fallback)
{
    const char *cursor;
    char *end = (char *)0;
    long parsed;

    if (!detail || !prefix) return fallback;
    cursor = strstr(detail, prefix);
    if (!cursor) return fallback;
    cursor += strlen(prefix);
    parsed = strtol(cursor, &end, 10);
    return end == cursor ? fallback : parsed;
}

static unsigned long parse_ulong_field_(const char *detail, const char *prefix,
                                         unsigned long fallback)
{
    const char *cursor;
    char *end = (char *)0;
    unsigned long parsed;

    if (!detail || !prefix) return fallback;
    cursor = strstr(detail, prefix);
    if (!cursor) return fallback;
    cursor += strlen(prefix);
    parsed = strtoul(cursor, &end, 10);
    return end == cursor ? fallback : parsed;
}

static void parse_trace_detail(const char *detail, int32_t *status, uint32_t *mcu_time_ms, uint32_t *duration_ms)
{
    if (status) {
        *status = (int32_t)parse_long_field_(detail, "status=", 0l);
    }
    if (mcu_time_ms) {
        *mcu_time_ms = (uint32_t)parse_ulong_field_(detail, "mcu_time_ms=", 0ul);
    }
    if (duration_ms) {
        *duration_ms = (uint32_t)parse_ulong_field_(detail, "duration_ms=",
                                                    0xFFFFFFFFul);
    }
}

static void trace_queue_reset(void)
{
    g_trace_head = 0u;
    g_trace_tail = 0u;
    g_trace_count = 0u;
    (void)memset(&g_litetune_perf, 0, sizeof(g_litetune_perf));
}

static void trace_queue_push(const char *event, const char *name, const char *detail, const char *text)
{
    efw_debug_litetune_trace_record_t *record;
    litetune_counter_inc(&g_litetune_perf.events_received);
    if (!text) {
        litetune_counter_inc(&g_litetune_perf.events_dropped);
        return;
    }
    if (g_trace_count >= (uint8_t)EFW_DEBUG_LITETUNE_TRACE_QUEUE_SIZE) {
        litetune_counter_inc(&g_litetune_perf.events_dropped);
        return;
    }
    record = &g_trace_queue[g_trace_tail];
    snprintf(record->text, EFW_DEBUG_LITETUNE_TRACE_TEXT_SIZE, "%s", text);
    record->event_id = trace_dict_id(event);
    record->name_id = trace_dict_id(name);
    parse_trace_detail(detail, &record->status, &record->mcu_time_ms, &record->duration_ms);
    g_trace_tail = (uint8_t)((g_trace_tail + 1u) % (uint8_t)EFW_DEBUG_LITETUNE_TRACE_QUEUE_SIZE);
    g_trace_count++;
    litetune_counter_inc(&g_litetune_perf.events_queued);
    g_litetune_perf.current_queue_depth = g_trace_count;
    if (g_litetune_perf.max_queue_depth < g_trace_count) {
        g_litetune_perf.max_queue_depth = g_trace_count;
    }
}

static uint8_t trace_queue_pop(efw_debug_litetune_trace_record_t *out)
{
    if (!out || g_trace_count == 0u) {
        return 0u;
    }
    *out = g_trace_queue[g_trace_head];
    g_trace_head = (uint8_t)((g_trace_head + 1u) % (uint8_t)EFW_DEBUG_LITETUNE_TRACE_QUEUE_SIZE);
    g_trace_count--;
    g_litetune_perf.current_queue_depth = g_trace_count;
    return 1u;
}

static void litetune_debug_event_sink(const char *event, const char *name, const char *detail, void *user)
{
    char text[EFW_DEBUG_LITETUNE_TRACE_TEXT_SIZE];
    (void)user;
    if (!g_litetune_ready) {
        return;
    }
    snprintf(text, sizeof(text), "%s name=%s %s", event ? event : "event", name ? name : "", detail ? detail : "");
    trace_queue_push(event, name, detail, text);
}
