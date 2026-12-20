#include "sensing_context.h"

static SensingContext sensing_context;

void SensingContext_Init(void)
{
  sensing_context.line_mask = 0U;
}

SensingContext *SensingContext_Global(void)
{
  return &sensing_context;
}
