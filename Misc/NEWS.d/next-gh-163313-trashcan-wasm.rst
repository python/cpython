.. date: 2026-12-08-00-00-00
.. gh-issue: TBD
.. nonce: wasmtrash1
.. section: Core and Builtins

Defer nested GC object deallocations at ~50 frames on Emscripten and WASI when
the machine-stack margin used by :c:func:`py_dealloc` stays high during long
:c:member:`~PyTypeObject.tp_dealloc` chains. Fixes stack overflows when releasing
deeply linked objects in WebAssembly builds.

..