#ifndef Py_CPU_AARCH64_H
#define Py_CPU_AARCH64_H

#include "pycore_cpu.h"

/* AArch64 ISA ID registers are EL1-privileged, so runtime detection delegates
 * to an OS-specific backend. Add cpu_aarch64_<os>.h headers here for new OSes.
 */
#if defined(__linux__) && defined(HAVE_SYS_AUXV_H)
#  include "cpu_aarch64_linux.h"
#else
/* TODO: Add OS-specific AArch64 backends (cpu_aarch64_<os>.h) here before the
 * fallback, e.g., macOS, Windows, FreeBSD, OpenBSD.
 */
static void
osinit(struct _Py_cpu_aarch64 *aarch64)
{
    /* No OS-specific detection backend: leave all feature flags as false so
     * callers safely fall back to baseline AArch64 or generic code.
     */
    (void)aarch64;
}
#endif

static void
doinit(struct _Py_cpu_features *cpu)
{
    osinit(&cpu->aarch64);
}

#endif  /* !Py_CPU_AARCH64_H */
