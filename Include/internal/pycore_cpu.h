#ifndef Py_INTERNAL_CPU_H
#define Py_INTERNAL_CPU_H

#ifndef Py_BUILD_CORE
#  error "this header requires Py_BUILD_CORE define"
#endif

#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Runtime CPU feature detection for CPython internals.
 *
 * All target-architecture optimized code paths are built into the binary;
 * execution is gated purely at run time by reading fields of _Py_cpu, e.g.:
 *
 *     // xxx_aarch64.c
 *     #if defined(__aarch64__)
 *     _Py_CPU_TARGET("+crc")
 *     int func_aarch64_with_crc32(...) { ... }
 *     #endif
 *
 *     // xxx.c
 *     int func(...) {
 *     #if defined(__aarch64__)
 *         if (_Py_cpu.aarch64.crc32) {
 *             return func_aarch64_with_crc32(...);
 *         }
 *     #endif
 *         return func_generic(...);
 *     }
 *
 * Mandatory architectural baselines (such as SSE2/CMOV on x86-64 or NEON on
 * AArch64) are guaranteed by the target ABI and are not checked at run time.
 */

/* Function-level ISA targeting helper.
 * Enables emitting ISA-specific instructions inside a single function without
 * passing file-wide ISA compiler flags (such as -mavx2 or -march=...).
 * MSVC accepts intrinsics regardless of /arch and does not use __attribute__.
 */
#if defined(__GNUC__) || defined(__clang__)
#  define _Py_CPU_TARGET(attr) __attribute__((target(attr)))
#else
#  define _Py_CPU_TARGET(attr)
#endif

/* Architecture-specific runtime feature structs.
 * Only optional features used by CPython internals are listed.
 * All fields default to false before initialization, on unsupported OSes,
 * or for non-matching architectures.
 */
struct _Py_cpu_x86 {
    bool ssse3;
    bool avx2;
};

struct _Py_cpu_aarch64 {
    /* Currently unused by CPython internals; included to demonstrate
     * AArch64 runtime feature detection.
     */
    bool crc32;
};

struct _Py_cpu_features {
    struct _Py_cpu_x86 x86;
    struct _Py_cpu_aarch64 aarch64;
};

/* Populated once during _PyRuntime_Initialize() and strictly read-only
 * afterwards. Before initialization, all fields are false, so callers
 * safely fall back to the generic code path.
 */
PyAPI_DATA(struct _Py_cpu_features) _Py_cpu;

/* Called once when the runtime is first initialized. */
extern void _Py_cpu_init(void);

#ifdef __cplusplus
}
#endif
#endif /* !Py_INTERNAL_CPU_H */
