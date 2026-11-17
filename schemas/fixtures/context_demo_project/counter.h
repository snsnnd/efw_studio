#ifndef COUNTER_H
#define COUNTER_H

typedef struct {
    int count;
} CounterContext;

int bump(CounterContext *context);

#endif
