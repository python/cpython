#ifndef Py_CPU_H
#define Py_CPU_H

#include "pycore_cpu.h"

static void
doinit(struct _Py_cpu_features *cpu)
{
    /* No architecture-specific detection backend: leave all feature flags as
     * false so callers safely fall back to generic code.
     */
    (void)cpu;
}

#endif  /* !Py_CPU_H */
