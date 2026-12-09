/* Run-time detection of CPU features declared in pycore_cpu.h. */

#include "Python.h"
#include "pycore_cpu.h"

struct _Py_cpu_features _Py_cpu;

/* Dispatch by architecture only; OS-specific detection lives in cpu_<arch>.h.
 * TODO: Extend the architecture macro checks below for other toolchains
 * (e.g., MSVC _M_X64 / _M_ARM64).
 */
#if defined(__x86_64__)
#  include "cpu_x86.h"
#elif defined(__aarch64__)
#  include "cpu_aarch64.h"
#else
/* TODO: Add architecture backends (cpu_<arch>.h) here before the fallback
 * (e.g., RISC-V, PowerPC).
 */
#  include "cpu.h"
#endif

void
_Py_cpu_init(void)
{
    _Py_cpu = (struct _Py_cpu_features){0};
    doinit(&_Py_cpu);
}
