#ifndef SENSING_CONTEXT_H
#define SENSING_CONTEXT_H

#include <stdint.h>

/* 循迹模块内部共享数据；其他模块不能直接访问。 */
typedef struct {
  uint8_t line_mask;
} SensingContext;

void SensingContext_Init(void);
SensingContext *SensingContext_Global(void);

#endif
