/* 由 EFW Studio 生成 —— generated/ 归工具管理，请勿手改。 */
#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>
#include "app.h"

int main(void) {
    app_init();
    /* EFW USER BEGIN main_loop */
    for (;;) {
        app_tick();
    }
    /* EFW USER END main_loop */
    return 0;
}
