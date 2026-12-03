/* ----------------------------------------------------------------------------
Copyright (c) 2018-2026, Microsoft Research, Daan Leijen, Alon Zakai
This is free software; you can redistribute it and/or modify it under the
terms of the MIT license. A copy of the license can be found in the file
"LICENSE" at the root of this distribution.
-----------------------------------------------------------------------------*/

// This file is included in `src/prim/prim.c`

#include "mimalloc.h"
#include "mimalloc/prim/prim.h"
#include "mimalloc/util/libc.h"
#include "mimalloc/heap/process.h"

#include <sched.h>   // sched_yield
#include <unistd.h>  // getentropy

// Design
// ======
//
// mimalloc is built on top of emmalloc. emmalloc is a minimal allocator on top
// of sbrk. The reason for having three layers here is that we want mimalloc to
// be able to allocate and release system memory properly, the same way it would
// when using VirtualAlloc on Windows or mmap on POSIX, and sbrk is too limited.
// Specifically, sbrk can only go up and down, and not "skip" over regions, and
// so we end up either never freeing memory to the system, or we can get stuck
// with holes.
//
// Atm wasm generally does *not* free memory back the system: once grown, we do
// not shrink back down (https://github.com/WebAssembly/design/issues/1397).
// However, that is expected to improve
// (https://github.com/WebAssembly/memory-control/blob/main/proposals/memory-control/Overview.md)
// and so we do not want to bake those limitations in here.
//
// Even without that issue, we want our system allocator to handle holes, that
// is, it should merge freed regions and allow allocating new content there of
// the full size, etc., so that we do not waste space. That means that the
// system allocator really does need to handle the general problem of allocating
// and freeing variable-sized chunks of memory in a random order, like malloc/
// free do. And so it makes sense to layer mimalloc on top of such an
// implementation.
//
// emmalloc makes sense for the lower level because it is small and simple while
// still fully handling merging of holes etc. It is not the most efficient
// allocator, but our assumption is that mimalloc needs to be fast while the
// system allocator underneath it is called much less frequently.
//

//---------------------------------------------
// init
//---------------------------------------------

void _mi_prim_mem_init( mi_os_mem_config_t* config) {
  config->page_size = 64*MI_KiB; // WebAssembly has a fixed page size: 64KiB
  config->alloc_granularity = 16;
  config->has_overcommit = false;
  config->has_partial_free = false;
  config->has_virtual_reserve = false;
  config->has_reset = false;
}

// Use the builtin allocator (dlmalloc by default) rather than requiring
// the program to link with -sMALLOC=emmalloc.
#include <emscripten/heap.h>  // emscripten_builtin_memalign, emscripten_builtin_free

int _mi_prim_free(void* addr, size_t size) {
  MI_UNUSED(size);
  emscripten_builtin_free(addr);
  return 0;
}


//---------------------------------------------
// Allocation
//---------------------------------------------

// The builtin allocator aborts on OOM by default (`-sABORTING_MALLOC`), so we fail early
// if the heap cannot grow enough (e.g. without `-sALLOW_MEMORY_GROWTH`) and let mimalloc fall back.
// (This is conservative as the builtin allocator may still have enough free space internally.)
static bool mi_prim_heap_has_room(size_t size, size_t alignment) {
  const uintptr_t top = *emscripten_get_sbrk_ptr();
  const size_t max = emscripten_get_heap_max();
  const size_t needed = size + alignment + 64*MI_KiB;  // allow for alignment, overhead, and sbrk granularity
  return (needed > size && top < max && needed <= max - top);
}

// Note: the `try_alignment` is just a hint and the returned pointer is not guaranteed to be aligned.
int _mi_prim_alloc(void* hint_addr, size_t size, size_t try_alignment, bool commit, bool allow_large, bool* is_large, bool* is_zero, void** addr) {
  MI_UNUSED(try_alignment); MI_UNUSED(allow_large); MI_UNUSED(commit); MI_UNUSED(hint_addr);
  *is_large = false;
  // todo: Track the highest address ever seen; first uses of it are zeroes.
  //       That assumes no one else uses sbrk but us (they could go up,
  //       scribble, and then down), but we could assert on that perhaps.
  *is_zero = false;
  // emmalloc has a minimum alignment size.
  #define MIN_EMMALLOC_ALIGN           8
  if (try_alignment < MIN_EMMALLOC_ALIGN) {
    try_alignment = MIN_EMMALLOC_ALIGN;
  }
  if (!mi_prim_heap_has_room(size, try_alignment)) {
    *addr = NULL;
    return ENOMEM;
  }
  void* p = emscripten_builtin_memalign(try_alignment, size);
  *addr = p;
  if (p == 0) {
    return ENOMEM;
  }
  return 0;
}


//---------------------------------------------
// Commit/Reset
//---------------------------------------------

int _mi_prim_commit(void* addr, size_t size, bool* is_zero) {
  MI_UNUSED(addr); MI_UNUSED(size);
  // See todo above.
  *is_zero = false;
  return 0;
}

int _mi_prim_decommit(void* addr, size_t size, bool* needs_recommit) {
  MI_UNUSED(addr); MI_UNUSED(size);
  *needs_recommit = false;
  return 0;
}

int _mi_prim_reset(void* addr, size_t size, bool eager) {
  MI_UNUSED(addr); MI_UNUSED(size); MI_UNUSED(eager);
  return 0;
}

int _mi_prim_guard(void* addr, size_t size, bool set_guard, bool is_committed) {
  MI_UNUSED(addr); MI_UNUSED(size); MI_UNUSED(set_guard); MI_UNUSED(is_committed);
  return 0;
}

int _mi_prim_protect(void* addr, size_t size, mi_protect_t protect) {
  MI_UNUSED(addr); MI_UNUSED(size); MI_UNUSED(protect);
  return 0;
}


//---------------------------------------------
// Huge pages and NUMA nodes
//---------------------------------------------

int _mi_prim_alloc_huge_os_pages(void* hint_addr, size_t size, int numa_node, bool* is_zero, void** addr) {
  MI_UNUSED(hint_addr); MI_UNUSED(size); MI_UNUSED(numa_node);
  *is_zero = true;
  *addr = NULL;
  return ENOSYS;
}

size_t _mi_prim_numa_node(void) {
  return 0;
}

size_t _mi_prim_numa_node_count(void) {
  return 1;
}


//----------------------------------------------------------------
// Clock
//----------------------------------------------------------------

#include <emscripten/html5.h>

mi_msecs_t _mi_prim_clock_now(void) {
  // todo: use a monotonic clock instead
  return emscripten_date_now();
}


//----------------------------------------------------------------
// Process info
//----------------------------------------------------------------

void _mi_prim_process_info(mi_process_info_t* pinfo)
{
  // use defaults
  MI_UNUSED(pinfo);
}


//----------------------------------------------------------------
// Output
//----------------------------------------------------------------

#include <stdio.h>  // fputs

void _mi_prim_out_stderr( const char* msg) {
  fputs(msg, stderr);  // not `emscripten_console_error` as that appends a newline
}


//----------------------------------------------------------------
// Environment
//----------------------------------------------------------------

// Under node, host environment variables are only visible when linking with `-sNODE_HOST_ENV=1`.
// (Define `MI_NO_GETENV` to exclude this code)
extern char** environ;

int _mi_prim_getenv(const char* name, char* result, size_t result_size) {
  return _mi_prim_getenv_by_visit(name, result, result_size);
}

bool _mi_prim_env_visit(mi_env_visit_fun* visit, void* arg) {
  char** env = environ;
  if (env == NULL) return false;  // not yet initialized
  for (int i = 0; i < 10000 && env[i] != NULL; i++) {
    visit(env[i], arg);
  }
  return true;
}


//----------------------------------------------------------------
// Random
//----------------------------------------------------------------

bool _mi_prim_random_buf(void* buf, size_t buf_len) {
  int err = getentropy(buf, buf_len);
  return !err;
}


//----------------------------------------------------------------
// Thread init/done
//----------------------------------------------------------------

#if MI_USE_PTHREADS

// use pthread local storage keys to detect thread ending
// (and used with MI_TLS_PTHREADS for the default theap)
// atomic as a thread may initialize while the process is exiting and deleting the key
static _Atomic(pthread_key_t) _mi_heap_default_key = MI_ATOMIC_VAR_INIT(MI_PTHREAD_KEY_INVALID);

static void mi_pthread_done(void* value) {
  if (value!=NULL) {
    _mi_thread_done(mi_ptr_signed_from_ptr(mi_theap_t,value));
  }
}

void _mi_prim_thread_init_auto_done(void) {
  mi_assert_internal(mi_atomic_load_relaxed(&_mi_heap_default_key) == MI_PTHREAD_KEY_INVALID);
  pthread_key_t key;
  if (pthread_key_create(&key, &mi_pthread_done) == 0) {
    mi_atomic_store_release(&_mi_heap_default_key, key);
  }
}

void _mi_prim_thread_done_auto_done(void) {
  pthread_key_t key = mi_atomic_exchange_relaxed(&_mi_heap_default_key, MI_PTHREAD_KEY_INVALID);
  if (key != MI_PTHREAD_KEY_INVALID) {  // do not leak the key, see issue #809
    pthread_key_delete(key);
  }
}

void _mi_prim_thread_associate_default_theap(mi_ptr_signed(mi_theap_t) theap) {
  pthread_key_t key = mi_atomic_load_relaxed(&_mi_heap_default_key);
  if (key != MI_PTHREAD_KEY_INVALID) {  // can happen during recursive invocation on freeBSD
    pthread_setspecific(key, mi_ptr_signed_as_ptr(void,theap));
  }
}

#else

void _mi_prim_thread_init_auto_done(void) {
  // nothing
}

void _mi_prim_thread_done_auto_done(void) {
  // nothing
}

void _mi_prim_thread_associate_default_theap(mi_ptr_signed(mi_theap_t) theap) {
  MI_UNUSED(theap);
}
#endif

void _mi_prim_thread_init(void) {
  // nothing
}

bool _mi_prim_thread_is_in_threadpool(void) {
  return false;
}

void _mi_prim_thread_yield(void) {
  sched_yield();
}

bool _mi_prim_process_is_killed(void) {
  return false;
}
