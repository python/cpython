/*
 * OpenSSL built with `threads` compiles crypto/thread/arch/thread_posix.c,
 * which calls pthread_exit() from ossl_crypto_thread_native_exit().
 * wasi-libc does not declare pthread_exit() yet; the declaration is supplied
 * via `-include` to get OpenSSL through the compile step.
 *
 * Nothing needs to be linked: the function is never called and wasm-ld's
 * default --gc-sections drops it.
 *
 * Delete this header (and the `-include` in _build.py) once wasi-sdk ships
 * https://github.com/WebAssembly/wasi-libc/pull/944.
 */
#ifndef _Noreturn
#  define _Noreturn __attribute__((__noreturn__))
#endif

_Noreturn void pthread_exit(void *);
