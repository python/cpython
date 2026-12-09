#ifndef Py_CPU_X86_H
#define Py_CPU_X86_H

#include "pycore_cpu.h"

/* x86-64 detection uses CPUID/XGETBV directly and is OS-independent.
 * Only the CPUID/XGETBV primitives vary by compiler; doinit() below is shared.
 * TODO: Add other toolchains (e.g., Windows MSVC x64):
 *
 * #elif defined(_MSC_VER) && defined(_M_X64) && !defined(_M_ARM64EC)
 * static void
 * cpuid(uint32_t eax_arg, uint32_t ecx_arg, uint32_t regs[4]) { ... }
 *
 * static uint32_t
 * xgetbv(void) { ... }
 */
#if defined(__x86_64__)

#include <cpuid.h>                // __cpuid_count()

/* Execute CPUID with the given EAX and ECX inputs and store EAX..EDX. */
static void
cpuid(uint32_t eax_arg, uint32_t ecx_arg, uint32_t regs[4])
{
    __cpuid_count(eax_arg, ecx_arg, regs[0], regs[1], regs[2], regs[3]);
}

/* Execute XGETBV with ECX = 0 and return EAX (low 32 bits of XCR0). */
static uint32_t
xgetbv(void)
{
    /* Inline assembly avoids requiring -mxsave for _xgetbv(). */
    uint32_t eax, edx;
    __asm__("xgetbv" : "=a" (eax), "=d" (edx) : "c" (0));
    return eax;
}

#endif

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
is_set(uint32_t hwc, uint32_t value)
{
    return (hwc & value) != 0;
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

    bool has_avx = is_set(xcr0, XCR0_XMM) &&
                   is_set(xcr0, XCR0_YMM) &&
                   is_set(ecx1, CPUID_AVX);
    x86->avx2 = has_avx && is_set(ebx7, CPUID_AVX2);

    x86->ssse3 = is_set(ecx1, CPUID_SSSE3);
    x86->avx2 = is_set(ebx7, CPUID_AVX2) && has_avx;
}

#endif  /* !Py_CPU_X86_H */
