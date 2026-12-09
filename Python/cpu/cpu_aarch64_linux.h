#ifndef Py_CPU_AARCH64_LINUX_H
#define Py_CPU_AARCH64_LINUX_H

#if defined(__linux__) && defined(HAVE_SYS_AUXV_H)

#include "pycore_cpu.h"
#include <sys/auxv.h>             // getauxval(), AT_HWCAP

/* Linux AArch64 AT_HWCAP bits (from arch/arm64/include/uapi/asm/hwcap.h).
 * Defined locally so builds do not depend on kernel header versions.
 */
#define PY_HWCAP_CRC32      (1UL << 7)

static void
osinit(struct _Py_cpu_aarch64 *aarch64)
{
    unsigned long hwcap = getauxval(AT_HWCAP);
    aarch64->crc32 = (hwcap & PY_HWCAP_CRC32) != 0;
}

#endif  /* __linux__ && HAVE_SYS_AUXV_H */
#endif  /* !Py_CPU_AARCH64_LINUX_H */
