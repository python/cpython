/* statement.c - the statement type
 *
 * Copyright (C) 2005-2010 Gerhard Häring <gh@ghaering.de>
 *
 * This file is part of pysqlite.
 *
 * This software is provided 'as-is', without any express or implied
 * warranty.  In no event will the authors be held liable for any damages
 * arising from the use of this software.
 *
 * Permission is granted to anyone to use this software for any purpose,
 * including commercial applications, and to alter it and redistribute it
 * freely, subject to the following restrictions:
 *
 * 1. The origin of this software must not be misrepresented; you must not
 *    claim that you wrote the original software. If you use this software
 *    in a product, an acknowledgment in the product documentation would be
 *    appreciated but is not required.
 * 2. Altered source versions must be plainly marked as such, and must not be
 *    misrepresented as being the original software.
 * 3. This notice may not be removed or altered from any source distribution.
 */

#ifndef Py_BUILD_CORE_BUILTIN
#  define Py_BUILD_CORE_MODULE 1
#endif

#include "connection.h"
#include "statement.h"
#include "util.h"

#include "pycore_object.h"        // _PyObject_VisitType()


#define _pysqlite_Statement_CAST(op)    ((pysqlite_Statement *)(op))

/* prototypes */
static const char *lstrip_sql(const char *sql);

pysqlite_Statement *
pysqlite_statement_create(pysqlite_Connection *connection, PyObject *sql)
{
    pysqlite_state *state = connection->state;
    assert(PyUnicode_Check(sql));
    Py_ssize_t size;
    const char *sql_cstr = PyUnicode_AsUTF8AndSize(sql, &size);
    if (sql_cstr == NULL) {
        return NULL;
    }

#ifdef Py_GIL_DISABLED
    // Bound the number of statements waiting to be finalized.
    pysqlite_pending_stmts_finalize(connection->pending_stmts);
#endif

    sqlite3 *db = connection->db;
    int max_length = sqlite3_limit(db, SQLITE_LIMIT_SQL_LENGTH, -1);
    if (size > max_length) {
        PyErr_SetString(connection->DataError,
                        "query string is too large");
        return NULL;
    }
    if (strlen(sql_cstr) != (size_t)size) {
        PyErr_SetString(connection->ProgrammingError,
                        "the query contains a null character");
        return NULL;
    }

    sqlite3_stmt *stmt;
    const char *tail;
    int rc;
    Py_BEGIN_ALLOW_THREADS
    rc = sqlite3_prepare_v2(db, sql_cstr, (int)size + 1, &stmt, &tail);
    Py_END_ALLOW_THREADS

    if (rc != SQLITE_OK) {
        set_error_from_db(state, db);
        return NULL;
    }

    if (lstrip_sql(tail) != NULL) {
        PyErr_SetString(connection->ProgrammingError,
                        "You can only execute one statement at a time.");
        goto error;
    }

    /* Determine if the statement is a DML statement.
       SELECT is the only exception. See #9924. */
    int is_dml = 0;
    const char *p = lstrip_sql(sql_cstr);
    if (p != NULL) {
        is_dml = (PyOS_strnicmp(p, "insert", 6) == 0)
                  || (PyOS_strnicmp(p, "update", 6) == 0)
                  || (PyOS_strnicmp(p, "delete", 6) == 0)
                  || (PyOS_strnicmp(p, "replace", 7) == 0);
    }

    pysqlite_Statement *self = PyObject_GC_New(pysqlite_Statement,
                                               state->StatementType);
    if (self == NULL) {
        goto error;
    }

    self->st = stmt;
    self->is_dml = is_dml;
#ifdef Py_GIL_DISABLED
    assert(connection->pending_stmts != NULL);
    self->pending = connection->pending_stmts;
    _Py_atomic_add_ssize(&self->pending->refcnt, 1);
    self->next_pending = NULL;
#endif

    PyObject_GC_Track(self);
    return self;

error:
    assert(PyErr_Occurred());
    if (sqlite3_finalize(stmt) != SQLITE_OK) {
        PyObject *exc = PyErr_GetRaisedException();
        PyErr_SetString(connection->InternalError, "cannot finalize statement");
        _PyErr_ChainExceptions1(exc);
    }
    return NULL;
}

#ifndef Py_GIL_DISABLED

static void
stmt_dealloc(PyObject *op)
{
    pysqlite_Statement *self = _pysqlite_Statement_CAST(op);
    PyTypeObject *tp = Py_TYPE(self);
    PyObject_GC_UnTrack(op);
    if (self->st) {
        int rc;
        Py_BEGIN_ALLOW_THREADS
        rc = sqlite3_finalize(self->st);
        Py_END_ALLOW_THREADS
        self->st = NULL;
        if (rc != SQLITE_OK) {
            pysqlite_state *state = PyType_GetModuleState(Py_TYPE(op));
            PyErr_SetString(state->InternalError, "cannot finalize statement");
            PyErr_FormatUnraisable("Exception ignored in stmt_dealloc()");
        }
    }
    tp->tp_free(self);
    Py_DECREF(tp);
}

#else  // Py_GIL_DISABLED

/*
 * Finalizing a statement needs the mutex of its database connection.  If
 * another thread is using the connection, that mutex can be held for a long
 * time: for example, while sqlite3_step() waits in the busy handler for a
 * file lock.  If the thread that deallocates the statement is the one holding
 * that file lock (through another connection), blocking on the mutex stalls
 * both threads until the busy timeout expires.  On the free-threaded build
 * this happens in normal use: when a thread that does not own the statement
 * drops the last reference (e.g. evicts it from the statement cache), the
 * decref is queued and the owning thread deallocates the statement later, at
 * an arbitrary point.  So stmt_dealloc() must not wait for the mutex.
 *
 * Instead, the dead statement is put on a list shared with the connection and
 * is finalized only if the mutex can be taken without blocking.  Statements
 * left on the list are finalized the next time the connection prepares or
 * executes a statement, or when it is closed.  Delaying sqlite3_finalize() is
 * harmless: the statement has normally been reset already and holds no locks.
 *
 * SQLite can also run without a connection mutex ("multi-thread" mode, used
 * by the system SQLite on Apple platforms).  A connection may then be used by
 * several threads, but only by one at a time, and it is up to the application
 * to ensure that.  The application cannot know when a statement is
 * deallocated, so in this mode stmt_dealloc() must not call into SQLite at
 * all while the connection is open: it could run at the same time as the
 * thread that is using the connection.  The statement is always left on the
 * list, to be finalized by a thread that is using the connection.
 */

pysqlite_pending_stmts *
pysqlite_pending_stmts_new(void)
{
    pysqlite_pending_stmts *pending = PyMem_Calloc(1, sizeof(*pending));
    if (pending == NULL) {
        PyErr_NoMemory();
        return NULL;
    }
    pending->refcnt = 1;
    return pending;
}

static void
pending_stmts_decref(pysqlite_pending_stmts *pending)
{
    if (_Py_atomic_add_ssize(&pending->refcnt, -1) == 1) {
        assert(pending->head == NULL);
        PyMem_Free(pending);
    }
}

/* Finalize a dead statement and free it.  If 'mutex' is not NULL, it is the
 * mutex of the statement's database, held by the caller; it is released. */
static void
stmt_destroy(pysqlite_Statement *self, sqlite3_mutex *mutex)
{
    PyTypeObject *tp = Py_TYPE(self);
    int rc;
    // Release the database mutex before re-attaching the thread state: a
    // thread waiting for that mutex may be attached.
    Py_BEGIN_ALLOW_THREADS
    rc = sqlite3_finalize(self->st);
    sqlite3_mutex_leave(mutex);
    Py_END_ALLOW_THREADS
    self->st = NULL;
    if (rc != SQLITE_OK) {
        pysqlite_state *state = PyType_GetModuleState(tp);
        PyErr_SetString(state->InternalError, "cannot finalize statement");
        PyErr_FormatUnraisable("Exception ignored in stmt_dealloc()");
    }
    pending_stmts_decref(self->pending);
    tp->tp_free(self);
    Py_DECREF(tp);
}

static void
stmt_destroy_list(pysqlite_Statement *head)
{
    while (head != NULL) {
        pysqlite_Statement *next = head->next_pending;
        stmt_destroy(head, NULL);
        head = next;
    }
}

/* Finalize the statements waiting on the list.  The caller must be using the
 * connection, so that waiting for the database mutex is fine. */
void
pysqlite_pending_stmts_finalize(pysqlite_pending_stmts *pending)
{
    if (_Py_atomic_load_ptr_relaxed(&pending->head) == NULL) {
        return;
    }
    PyMutex_Lock(&pending->mutex);
    pysqlite_Statement *head = pending->head;
    _Py_atomic_store_ptr_relaxed(&pending->head, NULL);
    PyMutex_Unlock(&pending->mutex);
    stmt_destroy_list(head);
}

/* Called when the connection is closed: finalize the waiting statements and
 * drop the connection's reference.  After that nothing can hold the database
 * mutex for long, so statements deallocated later are finalized directly. */
void
pysqlite_pending_stmts_close(pysqlite_pending_stmts *pending)
{
    PyMutex_Lock(&pending->mutex);
    pending->closed = 1;
    pysqlite_Statement *head = pending->head;
    _Py_atomic_store_ptr_relaxed(&pending->head, NULL);
    PyMutex_Unlock(&pending->mutex);
    stmt_destroy_list(head);
    pending_stmts_decref(pending);
}

/* Remove the first statement from the list if the mutex of its database can
 * be taken without blocking.  Return the statement, with the mutex held and
 * stored in *mutex.  Return NULL if the list is empty or the mutex is not
 * available. */
static pysqlite_Statement *
pending_stmts_try_pop(pysqlite_pending_stmts *pending, sqlite3_mutex **mutex)
{
    pysqlite_Statement *stmt = NULL;
    PyMutex_Lock(&pending->mutex);
    pysqlite_Statement *head = pending->head;
    if (head != NULL) {
        // The database stays valid while the statement is on the list.
        // The mutex is NULL in multi-thread mode: leave the statement on
        // the list (sqlite3_mutex_try(NULL) would report success).
        *mutex = sqlite3_db_mutex(sqlite3_db_handle(head->st));
        if (*mutex != NULL && sqlite3_mutex_try(*mutex) == SQLITE_OK) {
            _Py_atomic_store_ptr_relaxed(&pending->head, head->next_pending);
            stmt = head;
        }
    }
    PyMutex_Unlock(&pending->mutex);
    return stmt;
}

static void
stmt_dealloc(PyObject *op)
{
    pysqlite_Statement *self = _pysqlite_Statement_CAST(op);
    PyObject_GC_UnTrack(op);

    pysqlite_pending_stmts *pending = self->pending;
    if (self->st == NULL) {
        // Empty statement (no SQL): nothing to finalize.
        stmt_destroy(self, NULL);
        return;
    }
    PyMutex_Lock(&pending->mutex);
    if (pending->closed) {
        PyMutex_Unlock(&pending->mutex);
        stmt_destroy(self, NULL);
        return;
    }
    // Keep the list alive for the loop below.  This must be done before the
    // statement is put on the list: once it is there, another thread can
    // destroy it and close the connection, dropping the last references.
    _Py_atomic_add_ssize(&pending->refcnt, 1);
    self->next_pending = pending->head;
    _Py_atomic_store_ptr_relaxed(&pending->head, self);
    PyMutex_Unlock(&pending->mutex);

    // Finalize the statements on the list (normally just this one) for as
    // long as the database mutex is free.  Checking the list again after
    // each one also picks up statements added by threads that found the
    // database mutex held by us.
    pysqlite_Statement *stmt;
    sqlite3_mutex *mutex;
    while ((stmt = pending_stmts_try_pop(pending, &mutex)) != NULL) {
        stmt_destroy(stmt, mutex);
    }
    pending_stmts_decref(pending);
}

#endif  // Py_GIL_DISABLED

/*
 * Strip leading whitespace and comments from incoming SQL (null terminated C
 * string) and return a pointer to the first non-whitespace, non-comment
 * character.
 *
 * This is used to check if somebody tries to execute more than one SQL query
 * with one execute()/executemany() command, which the DB-API don't allow.
 *
 * It is also used to harden DML query detection.
 */
static inline const char *
lstrip_sql(const char *sql)
{
    // This loop is borrowed from the SQLite source code.
    for (const char *pos = sql; *pos; pos++) {
        switch (*pos) {
            case ' ':
            case '\t':
            case '\f':
            case '\n':
            case '\r':
                // Skip whitespace.
                break;
            case '-':
                // Skip line comments.
                if (pos[1] == '-') {
                    pos += 2;
                    while (pos[0] && pos[0] != '\n') {
                        pos++;
                    }
                    if (pos[0] == '\0') {
                        return NULL;
                    }
                    continue;
                }
                return pos;
            case '/':
                // Skip C style comments.
                if (pos[1] == '*') {
                    pos += 2;
                    while (pos[0] && (pos[0] != '*' || pos[1] != '/')) {
                        pos++;
                    }
                    if (pos[0] == '\0') {
                        return NULL;
                    }
                    pos++;
                    continue;
                }
                return pos;
            default:
                return pos;
        }
    }

    return NULL;
}

static PyType_Slot stmt_slots[] = {
    {Py_tp_dealloc, stmt_dealloc},
    {Py_tp_traverse, _PyObject_VisitType},
    {0, NULL},
};

static PyType_Spec stmt_spec = {
    .name = MODULE_NAME ".Statement",
    .basicsize = sizeof(pysqlite_Statement),
    .flags = (Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC |
              Py_TPFLAGS_IMMUTABLETYPE | Py_TPFLAGS_DISALLOW_INSTANTIATION),
    .slots = stmt_slots,
};

int
pysqlite_statement_setup_types(PyObject *module)
{
    PyObject *type = PyType_FromModuleAndSpec(module, &stmt_spec, NULL);
    if (type == NULL) {
        return -1;
    }
    pysqlite_state *state = pysqlite_get_state(module);
    state->StatementType = (PyTypeObject *)type;
    return 0;
}
