#ifndef Py_CPU_H
#define Py_CPU_H

#include "pycore_cpu.h"

static void
doinit(struct _Py_cpu_features *cpu)
{
    /* No architecture-specific backend. Leave all feature flags false. */
    (void)cpu;
}

#endif  /* !Py_CPU_H */
