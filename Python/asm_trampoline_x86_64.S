/* CPython copies this template into executable memory. */
#if defined(__ELF__)
    .section .rodata
#else
    .text
#endif
#ifdef __x86_64__
#if defined(__APPLE__)
    .globl	__Py_trampoline_func_start
__Py_trampoline_func_start:
#else
    .globl	_Py_trampoline_func_start
_Py_trampoline_func_start:
#endif
#if defined(__CET__) && (__CET__ & 1)
    endbr64
#endif
    push   %rbp
    mov    %rsp, %rbp
    call   *%rcx
    pop    %rbp
    ret
#if defined(__APPLE__)
    .globl	__Py_trampoline_func_end
__Py_trampoline_func_end:
    /* Give the end marker its own byte so post-link optimizers (e.g. BOLT)
       cannot move it independently of the trampoline template. */
    .byte 0
#else
    .globl	_Py_trampoline_func_end
_Py_trampoline_func_end:
    /* Give the end marker its own byte so post-link optimizers (e.g. BOLT)
       cannot move it independently of the trampoline template. */
    .byte 0
    .section        .note.GNU-stack,"",@progbits
#endif
# Note for indicating the assembly code supports CET
#if defined(__CET__) && (__CET__ & 1)
    .section    .note.gnu.property,"a"
    .align 8
    .long    1f - 0f
    .long    4f - 1f
    .long    5
0:
    .string  "GNU"
1:
    .align 8
    .long    0xc0000002
    .long    3f - 2f
2:
    .long    0x3
3:
    .align 8
4:
#endif
#endif // __x86_64__
