#ifndef Py_CPU_X86_H
#define Py_CPU_X86_H

#include "pycore_cpu.h"

/* On x86-64, CPUID and XGETBV report CPU features and OS-enabled register
 * state without OS-specific APIs. Only cpuid() and xgetbv() vary by compiler;
 * doinit() is shared.
 * TODO: Add support for other compilers (e.g., MSVC):
 *
 * #elif defined(_MSC_VER)
 * #  include <intrin.h>
 * static void
 * cpuid(uint32_t eax_arg, uint32_t ecx_arg, uint32_t regs[4]) { ... }
 *
 * static uint32_t
 * xgetbv(void) { ... }
 */
#if defined(__GNUC__) || defined(__clang__)
#  include <cpuid.h>  // __cpuid_count()

/* Store CPUID results in EAX, EBX, ECX, EDX order. */
static void
cpuid(uint32_t eax_arg, uint32_t ecx_arg, uint32_t regs[4])
{
    __cpuid_count(eax_arg, ecx_arg, regs[0], regs[1], regs[2], regs[3]);
}

/* Read the low 32 bits of XCR0 without requiring -mxsave. */
static uint32_t
xgetbv(void)
{
    uint32_t eax, edx;
    __asm__("xgetbv" : "=a" (eax), "=d" (edx) : "c" (0));
    return eax;
}
#else
/* Report no CPU features on unsupported compilers. */
static void
cpuid(uint32_t eax_arg, uint32_t ecx_arg, uint32_t regs[4])
{
    (void)eax_arg;
    (void)ecx_arg;
    regs[0] = regs[1] = regs[2] = regs[3] = 0;
}

static uint32_t
xgetbv(void)
{
    return 0;
}
#endif  /* __GNUC__ || __clang__ */

/* ECX bits returned for CPUID EAX=0x1 ECX=0x0 */
#define CPUID_SSSE3     (1U << 9)
#define CPUID_OSXSAVE   (1U << 27)
#define CPUID_AVX       (1U << 28)

/* Extended feature flag bits returned in EBX for CPUID EAX=0x7 ECX=0x0 */
#define CPUID_AVX2      (1U << 5)

/* XCR0 bits returned in EAX for XGETBV ECX=0x0 */
#define XCR0_XMM        (1U << 1)
#define XCR0_YMM        (1U << 2)

static bool
is_set(uint32_t hwc, uint32_t mask)
{
    return (hwc & mask) == mask;
}

static void
doinit(struct _Py_cpu_features *cpu)
{
    struct _Py_cpu_x86 *x86 = &cpu->x86;
    uint32_t regs[4];
    uint32_t ecx1 = 0;
    uint32_t ebx7 = 0;
    uint32_t xcr0 = 0;

    /* Leaf 0 returns the highest supported standard CPUID leaf in EAX.
     * Check max_id before querying higher leaves:
     *   - leaf 1: basic feature flags (SSSE3, OSXSAVE, AVX)
     *   - leaf 7: extended feature flags (AVX2)
     */
    cpuid(0, 0, regs);
    uint32_t max_id = regs[0];
    if (max_id >= 1) {
        cpuid(1, 0, regs);
        ecx1 = regs[2];
    }
    if (max_id >= 7) {
        cpuid(7, 0, regs);
        ebx7 = regs[1];
    }

    /* OSXSAVE is required and sufficient before executing XGETBV.
     * It can be false on older OSes or when explicitly disabled
     * (e.g. setting the xsavedisable boot option on Windows).
     */
    if (is_set(ecx1, CPUID_OSXSAVE)) {
        xcr0 = xgetbv();
    }

    bool has_avx = is_set(xcr0, XCR0_XMM | XCR0_YMM) &&
                   is_set(ecx1, CPUID_AVX);
    x86->avx2 = has_avx && is_set(ebx7, CPUID_AVX2);
    x86->ssse3 = is_set(ecx1, CPUID_SSSE3);
}

#endif  /* !Py_CPU_X86_H */
