#ifndef Py_INTERNAL_COMPILE_SCOPEMAP_H
#define Py_INTERNAL_COMPILE_SCOPEMAP_H
#ifdef __cplusplus
extern "C" {
#endif

#ifndef Py_BUILD_CORE
#  error "this header requires Py_BUILD_CORE define"
#endif

#include <stdbool.h>
#include <stdint.h>

#include "pycore_ast.h"       // mod_ty
#include "pycore_symtable.h"  // _PyFutureFeatures

/*
 * _PyCompile_ScopeMap provides an immutable, compiler-internal API for scope
 * and name-binding queries used during bytecode compilation (Python/compile.c,
 * Python/codegen.c).
 *
 * _PyCompile_ResolveScopes() runs symbol table analysis (Python/symtable.c),
 * resolves all compiler-facing scope metadata into a read-only
 * _PyCompile_ScopeMap, and frees struct symtable before instruction sequence
 * generation begins. This keeps bytecode compilation decoupled from
 * struct symtable and PySTEntryObject, whose block types and raw symbol flags
 * are part of the public Lib/symtable.py API:
 *
 * - Pre-resolved scope metadata: each scope is represented by a
 *   _PyCompile_ScopeInfo carrying its _PyCompile_ScopeKind, execution flavor,
 *   class-lookup and qualname policies, pre-computed code flags and
 *   co_qualname, _PyCompile_NameOpKind symbol bindings, and PEP 709
 *   inlined-comprehension plans.
 * - Typed multi-scope AST keys: scopes are looked up by
 *   (ast_ptr, _PyCompile_ScopeSlot) when a single AST node owns multiple
 *   scopes (such as annotations or PEP 695 type parameters).
 */

/* Compiler-internal scope classification (distinct from public _symtable block types). */
typedef enum {
    _PY_SCOPE_MODULE = 0,
    _PY_SCOPE_CLASS,
    _PY_SCOPE_FUNCTION,          /* def, async def, lambda */
    _PY_SCOPE_COMPREHENSION,     /* genexp or out-of-line [/{ comp */
    _PY_SCOPE_INLINED_COMP,      /* PEP 709 inlined comp (no separate CodeUnit) */
    _PY_SCOPE_ANNOTATE,          /* PEP 649 __annotate__(format) */
    _PY_SCOPE_TYPE_PARAMS,       /* PEP 695 [T, ...] wrapper scope */
    _PY_SCOPE_TYPE_ALIAS,        /* PEP 695/749 type X = ... (lazy value(format)) */
    _PY_SCOPE_TYPE_VAR_EXPR,     /* PEP 695/749 T: bound or T = default(format) */
} _PyCompile_ScopeKind;

/* Scope execution flavor. */
typedef enum {
    _PY_EXEC_SYNC = 0,
    _PY_EXEC_GENERATOR,
    _PY_EXEC_COROUTINE,
    _PY_EXEC_ASYNC_GENERATOR,
} _PyCompile_ExecFlavor;

/* Class-scope lookup and private-name mangling policy. */
typedef enum {
    _PY_CLASS_LOOKUP_NONE = 0,           /* Normal lexical lookup */
    _PY_CLASS_LOOKUP_BODY,               /* Direct ClassBlock: LOAD_NAME / LOAD_FROM_DICT_OR_DEREF */
    _PY_CLASS_LOOKUP_VIA_CLASSDICT,      /* __annotate__ / TypeParams / TypeAlias / TypeVar in class */
} _PyCompile_ClassLookup;

/* Qualified name (co_qualname) computation policy. */
typedef enum {
    _PY_QUALNAME_NONE = 0,           /* Module */
    _PY_QUALNAME_NESTED,             /* p.<locals>.name or top-level name */
    _PY_QUALNAME_TRANSPARENT_SKIP,   /* TypeParameters (skips self for children) */
    _PY_QUALNAME_FUNC_ANNOTATE,      /* f.__annotate__ */
    _PY_QUALNAME_CLASS_MEMBER,       /* C.name */
} _PyCompile_QualnamePolicy;

/* Slot key distinguishing multiple scopes attached to a single AST node. */
typedef enum {
    _PY_SLOT_PRIMARY = 0,
    _PY_SLOT_ANNOTATE = 1,
    _PY_SLOT_TYPE_PARAMS = 2,
    _PY_SLOT_TYPEVAR_BOUND = 3,
    _PY_SLOT_TYPEVAR_DEFAULT = 4,
    _PY_SLOT_UNEVALUATED_ANNOT = 5,
} _PyCompile_ScopeSlot;

/* Pre-resolved name operation kind for bytecode generation. */
typedef enum {
    _PY_NAMEOP_FAST = 0,
    _PY_NAMEOP_GLOBAL,
    _PY_NAMEOP_DEREF_CELL,
    _PY_NAMEOP_DEREF_FREE,
    _PY_NAMEOP_NAME,
    _PY_NAMEOP_CLASSDICT_OR_DEREF,
    _PY_NAMEOP_CLASSDICT_OR_GLOBAL,
} _PyCompile_NameOpKind;

/* Bit-packing for symbol_map values (stored in PyLong):
 * bits 0..3: _PyCompile_NameOpKind
 * bit  4:    is_global_implicit (for super() optimization & VIA_CLASSDICT)
 * bit  5:    is_explicit_global
 */
#define _PY_SYM_OP_MASK         0x0F
#define _PY_SYM_GLOBAL_IMPLICIT (1 << 4)
#define _PY_SYM_GLOBAL_EXPLICIT (1 << 5)
#define _PY_SYM_PACK(op, is_gi, is_ge) \
    (((long)(op) & _PY_SYM_OP_MASK) | ((is_gi) ? _PY_SYM_GLOBAL_IMPLICIT : 0) | ((is_ge) ? _PY_SYM_GLOBAL_EXPLICIT : 0))
#define _PY_SYM_UNPACK_OP(v)    ((_PyCompile_NameOpKind)((v) & _PY_SYM_OP_MASK))
#define _PY_SYM_IS_GLOBAL_IMPLICIT(v) (((v) & _PY_SYM_GLOBAL_IMPLICIT) != 0)
#define _PY_SYM_IS_GLOBAL_EXPLICIT(v) (((v) & _PY_SYM_GLOBAL_EXPLICIT) != 0)

typedef struct {
    PyObject *local_name;           /* Mangled name in enclosing unit's varnames */
    bool needs_cell_recreation;     /* Make fresh cell inside comprehension */
} _PyCompile_CompSavedLocal;

typedef struct {
    _PyCompile_CompSavedLocal *saved_locals;
    Py_ssize_t n_saved_locals;
    PyObject *overrides;            /* Dict: mangled name -> packed _PY_SYM_* long */
} _PyCompile_InlinedCompPlan;

typedef struct {
    int32_t id;
    int32_t parent_id;              /* -1 for module */
    int32_t owner_func_id;          /* For _PY_SCOPE_ANNOTATE on FunctionDef: func scope id, else -1 */
    void *ast_ptr;                  /* Owning AST node pointer */
    _PyCompile_ScopeKind kind;
    _PyCompile_ExecFlavor exec_flavor;
    _PyCompile_ClassLookup class_lookup;
    _PyCompile_QualnamePolicy qualname_policy;

    PyObject *name;                 /* Code object co_name */
    PyObject *qualname;             /* Pre-computed co_qualname (NULL for module) */
    PyObject *private_class;        /* Enclosing class name for mangling, or NULL */
    PyObject *mangled_whitelist;    /* PySet or NULL (only generic class TypeParams/TypeVar) */

    int code_flags;                 /* CO_OPTIMIZED, CO_NEWLOCALS, CO_METHOD, ... (excl PyCF_MASK) */
    Py_ssize_t argcount;
    Py_ssize_t posonlyargcount;
    Py_ssize_t kwonlyargcount;
    Py_ssize_t n_params;            /* Number of params (ste_varnames size before inlined comps) */

    PyObject *varnames_dict;        /* PyDict: name -> index */
    PyObject *cellvars_dict;        /* PyDict: name -> index */
    PyObject *freevars_dict;        /* PyDict: name -> n_cellvars + index */

    PyObject *fast_hidden;          /* PySet of CO_FAST_HIDDEN names for Module/Class, or NULL */
    PyObject *symbol_map;           /* PyDict: mangled name -> packed _PY_SYM_* long */

    _PyCompile_InlinedCompPlan *inlined_comp;

    bool needs_class_closure;
    bool needs_classdict;
    bool has_conditional_annots;
    bool has_docstring;
    bool has_annotations;
    bool is_inlined_comp;
} _PyCompile_ScopeInfo;

typedef struct {
    void *ast_ptr;
    uint8_t slot;
    int32_t scope_id;
} _PyCompile_ScopeMapEntry;

/* Immutable scope map produced by symbol table analysis and consumed read-only
 * during bytecode compilation; allows struct symtable to be freed early. */
typedef struct _PyCompile_ScopeMap {
    _PyCompile_ScopeInfo *scopes;
    Py_ssize_t n_scopes;
    Py_ssize_t cap_scopes;

    _PyCompile_ScopeMapEntry *scope_map;
    Py_ssize_t scope_map_mask;      /* power-of-2 size minus 1 */
    Py_ssize_t scope_map_used;

    PyObject *module_symbols;       /* Frozen PyDict from root ModuleBlock (for super/import checks) */
} _PyCompile_ScopeMap;

/* Run symbol table analysis, build the immutable _PyCompile_ScopeMap for the
 * compiler, and free the temporary struct symtable before returning. */
extern _PyCompile_ScopeMap *_PyCompile_ResolveScopes(
    struct _mod *mod,
    PyObject *filename,
    _PyFutureFeatures *future);

extern void _PyCompile_ScopeMap_Free(_PyCompile_ScopeMap *map);

extern const _PyCompile_ScopeInfo *_PyCompile_LookupScope(
    const _PyCompile_ScopeMap *map,
    void *ast_ptr,
    _PyCompile_ScopeSlot slot);

extern const _PyCompile_ScopeInfo *_PyCompile_LookupScopeOptional(
    const _PyCompile_ScopeMap *map,
    void *ast_ptr,
    _PyCompile_ScopeSlot slot);

extern const _PyCompile_ScopeInfo *_PyCompile_RootScope(
    const _PyCompile_ScopeMap *map);

extern PyObject *_PyCompile_ScopeMapMaybeMangle(
    const _PyCompile_ScopeInfo *scope,
    PyObject *name);

extern int _PyCompile_ScopeMapResolveName(
    const _PyCompile_ScopeInfo *scope,
    const _PyCompile_InlinedCompPlan *const *inlined_stack,
    int inlined_depth,
    PyObject *mangled,
    _PyCompile_NameOpKind *out_op,
    bool *out_is_global_implicit);

extern int _PyCompile_ScopeMapModuleIsImported(
    const _PyCompile_ScopeMap *map,
    PyObject *name);

extern int _PyCompile_ScopeMapModuleHasSymbol(
    const _PyCompile_ScopeMap *map,
    PyObject *name);

static inline bool
_PyCompile_ScopeIsFunctionLike(const _PyCompile_ScopeInfo *scope)
{
    return scope->kind != _PY_SCOPE_MODULE && scope->kind != _PY_SCOPE_CLASS;
}

#ifdef __cplusplus
}
#endif
#endif /* !Py_INTERNAL_COMPILE_SCOPEMAP_H */
