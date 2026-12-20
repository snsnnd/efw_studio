#include "efw/core/config.h"
#include "efw/core/dependency.h"
#include "efw/core/lifecycle.h"
#include "../internal/registry.h"
#include "efw/platform/platform.h"

typedef struct {
    efw_dependency_kind_t dependent_kind;
    efw_dependency_kind_t dependency_kind;
    const char *dependent_name;
    const char *dependency_name;
} efw_dependency_edge_t;

typedef struct {
    efw_dependency_kind_t kind;
    const char *name;
} efw_dependency_node_t;

static efw_dependency_edge_t g_edges[EFW_MAX_DEPENDENCY_EDGES];
static size_t g_edge_count;
static uint32_t g_dependency_epoch;
static uint8_t g_dependency_initialized;

static bool dependency_is_current(void)
{
    return g_dependency_initialized != 0u &&
           g_dependency_epoch == efw_lifecycle_get_epoch();
}

static efw_status_t dependency_require_current(void)
{
    return dependency_is_current() ? EFW_OK : EFW_ERR_NOT_READY;
}

/* Configuration-time cycle search; no dynamic storage and a fixed bound. */
#define EFW_DEPENDENCY_SEARCH_NODE_CAP (2u * EFW_MAX_DEPENDENCY_EDGES + 2u)
static efw_dependency_node_t
    g_dependency_search_nodes[EFW_DEPENDENCY_SEARCH_NODE_CAP];

static bool dependency_kind_valid(efw_dependency_kind_t kind)
{
    return (uint32_t)kind <= (uint32_t)EFW_DEPENDENCY_CUSTOM;
}

static bool dependency_edge_matches(const efw_dependency_edge_t *edge,
                                    efw_dependency_kind_t dependent_kind,
                                    const char *dependent_name,
                                    efw_dependency_kind_t dependency_kind,
                                    const char *dependency_name)
{
    return edge->dependent_kind == dependent_kind &&
        edge->dependency_kind == dependency_kind &&
        efw_name_eq(edge->dependent_name, dependent_name) &&
        efw_name_eq(edge->dependency_name, dependency_name);
}

static bool dependency_node_matches(const efw_dependency_node_t *left,
                                    efw_dependency_kind_t kind,
                                    const char *name)
{
    return left->kind == kind && efw_name_eq(left->name, name);
}

static bool dependency_path_exists(efw_dependency_kind_t start_kind,
                                   const char *start_name,
                                   efw_dependency_kind_t target_kind,
                                   const char *target_name)
{
    size_t node_count = 1u;
    size_t cursor = 0u;

    g_dependency_search_nodes[0] = (efw_dependency_node_t){
        start_kind, start_name
    };
    while (cursor < node_count) {
        efw_dependency_node_t current = g_dependency_search_nodes[cursor++];
        if (dependency_node_matches(&current, target_kind, target_name)) {
            return true;
        }

        for (size_t i = 0u; i < g_edge_count; ++i) {
            efw_dependency_node_t next;
            bool seen = false;
            if (!dependency_node_matches(&current,
                                         g_edges[i].dependent_kind,
                                         g_edges[i].dependent_name)) {
                continue;
            }
            next.kind = g_edges[i].dependency_kind;
            next.name = g_edges[i].dependency_name;
            if (dependency_node_matches(&next, target_kind, target_name)) {
                return true;
            }
            for (size_t j = 0u; j < node_count; ++j) {
                if (g_dependency_search_nodes[j].kind == next.kind &&
                    efw_name_eq(g_dependency_search_nodes[j].name, next.name)) {
                    seen = true;
                    break;
                }
            }
            if (!seen && node_count < EFW_DEPENDENCY_SEARCH_NODE_CAP) {
                g_dependency_search_nodes[node_count++] = next;
            }
        }
    }
    return false;
}

efw_status_t efw_dependency_init(void)
{
    uint32_t epoch;
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    epoch = efw_lifecycle_get_epoch();
    if (g_dependency_initialized != 0u && g_dependency_epoch == epoch) {
        return EFW_ERR_BUSY;
    }
    g_edge_count = 0u;
    g_dependency_epoch = epoch;
    g_dependency_initialized = 1u;
    return EFW_OK;
}

efw_status_t efw_dependency_add(efw_dependency_kind_t dependent_kind,
                                const char *dependent_name,
                                efw_dependency_kind_t dependency_kind,
                                const char *dependency_name)
{
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    s = dependency_require_current();
    if (s != EFW_OK) return s;
    if (!dependency_kind_valid(dependent_kind) ||
        !dependency_kind_valid(dependency_kind) ||
        !efw_name_valid(dependent_name) || !efw_name_valid(dependency_name)) {
        return EFW_ERR_INVALID;
    }
    if (dependent_kind == dependency_kind &&
        efw_name_eq(dependent_name, dependency_name)) {
        return EFW_ERR_INVALID;
    }
    for (size_t i = 0; i < g_edge_count; ++i) {
        if (dependency_edge_matches(&g_edges[i], dependent_kind, dependent_name,
                                    dependency_kind, dependency_name)) {
            return EFW_ERR_ALREADY_EXISTS;
        }
    }
    /* The edge is dependent -> dependency.  Adding it is cyclic when the
     * dependency already reaches the dependent through existing edges. */
    if (dependency_path_exists(dependency_kind, dependency_name,
                               dependent_kind, dependent_name)) {
        return EFW_ERR_INVALID;
    }
    if (g_edge_count >= EFW_MAX_DEPENDENCY_EDGES) return EFW_ERR_FULL;
    g_edges[g_edge_count++] = (efw_dependency_edge_t){
        dependent_kind, dependency_kind, dependent_name, dependency_name
    };
    return EFW_OK;
}

bool efw_dependency_has_edge(efw_dependency_kind_t dependent_kind,
                             const char *dependent_name,
                             efw_dependency_kind_t dependency_kind,
                             const char *dependency_name)
{
    if (efw_platform_require_task_context() != EFW_OK) return false;
    if (!dependency_is_current()) return false;
    if (!dependency_kind_valid(dependent_kind) ||
        !dependency_kind_valid(dependency_kind) ||
        !efw_name_valid(dependent_name) || !efw_name_valid(dependency_name)) {
        return false;
    }
    for (size_t i = 0; i < g_edge_count; ++i) {
        if (dependency_edge_matches(&g_edges[i], dependent_kind, dependent_name,
                                    dependency_kind, dependency_name)) {
            return true;
        }
    }
    return false;
}

efw_status_t efw_dependency_remove(efw_dependency_kind_t dependent_kind,
                                   const char *dependent_name,
                                   efw_dependency_kind_t dependency_kind,
                                   const char *dependency_name)
{
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    s = dependency_require_current();
    if (s != EFW_OK) return s;
    if (!dependency_kind_valid(dependent_kind) ||
        !dependency_kind_valid(dependency_kind) ||
        !efw_name_valid(dependent_name) || !efw_name_valid(dependency_name)) {
        return EFW_ERR_INVALID;
    }
    for (size_t i = 0; i < g_edge_count; ++i) {
        if (dependency_edge_matches(&g_edges[i], dependent_kind, dependent_name,
                                    dependency_kind, dependency_name)) {
            g_edges[i] = g_edges[--g_edge_count];
            return EFW_OK;
        }
    }
    return EFW_ERR_NOT_FOUND;
}

efw_status_t efw_dependency_remove_for_dependent(efw_dependency_kind_t dependent_kind,
                                                 const char *dependent_name)
{
    efw_status_t s = efw_lifecycle_require_configuring();
    if (s != EFW_OK) return s;
    if (efw_platform_require_task_context() != EFW_OK) {
        return EFW_ERR_INVALID_STATE;
    }
    s = dependency_require_current();
    if (s != EFW_OK) return s;
    if (!dependency_kind_valid(dependent_kind) || !efw_name_valid(dependent_name)) {
        return EFW_ERR_INVALID;
    }
    for (size_t i = 0; i < g_edge_count;) {
        if (g_edges[i].dependent_kind == dependent_kind &&
            efw_name_eq(g_edges[i].dependent_name, dependent_name)) {
            g_edges[i] = g_edges[--g_edge_count];
        } else {
            ++i;
        }
    }
    return EFW_OK;
}

bool efw_dependency_has_dependents(efw_dependency_kind_t dependency_kind,
                                   const char *dependency_name)
{
    if (efw_platform_require_task_context() != EFW_OK) return false;
    if (!dependency_is_current()) return false;
    if (!dependency_kind_valid(dependency_kind) || !efw_name_valid(dependency_name)) {
        return false;
    }
    for (size_t i = 0; i < g_edge_count; ++i) {
        if (g_edges[i].dependency_kind == dependency_kind &&
            efw_name_eq(g_edges[i].dependency_name, dependency_name)) {
            return true;
        }
    }
    return false;
}

size_t efw_dependency_count(void)
{
    return efw_platform_require_task_context() == EFW_OK &&
           dependency_is_current() ? g_edge_count : 0u;
}
