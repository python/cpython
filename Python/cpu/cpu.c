/* Run-time detection of CPU features declared in pycore_cpu.h. */

#include "Python.h"
#include "pycore_cpu.h"

struct _Py_cpu_features _Py_cpu;

/* Select the backend by architecture. Each backend handles compiler and
 * OS differences.
 *
 * Check AArch64 before x86-64. When targeting ARM64EC, Clang emits
 * ARM64 instructions but also defines __x86_64__ for ABI compatibility.
 *
 * TODO: Extend the architecture macro checks below for other toolchains
 * (e.g., MSVC _M_X64 / _M_ARM64). For MSVC, use _Py_M_X64 and _Py_M_ARM64
 * from PC/pyconfig.h to distinguish x64 from ARM64EC.
 */
#if defined(__aarch64__) || defined(_M_ARM64EC)
#  include "cpu_aarch64.h"
#elif defined(__x86_64__)
#  include "cpu_x86.h"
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
