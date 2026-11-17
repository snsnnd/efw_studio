#ifndef RECORD_HOOKS_CTX_H
#define RECORD_HOOKS_CTX_H

#include "msg.h"

typedef struct {
    int base;
} Ctx;

Ctx *Ctx_Global(void);
void Sample_FromContext(Sample *message, const Ctx *context);
void Sample_ToContext(const Sample *message, Ctx *context);

#endif
