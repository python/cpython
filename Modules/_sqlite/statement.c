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
    pysqlite_pending_stmts_process(connection->pending_stmts);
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
    self->on_reset_list = 0;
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
 * On the free-threaded build, a statement can be deallocated by any thread
 * at any point: a decref from a thread that does not own the object is
 * queued and the owner deallocates it later; decrefs can also be delayed
 * until a quiescent state, or done by the GC.  The deallocating thread may
 * not be allowed to use the connection at that moment:
 *
 * - In serialized mode, sqlite3_finalize() waits for the connection mutex.
 *   Another thread can hold it for a long time, e.g. while sqlite3_step()
 *   waits in the busy handler for a file lock.  If the deallocating thread
 *   holds that file lock (through another connection), both threads stall
 *   until the busy timeout expires.
 *
 * - In multi-thread mode (the system SQLite on Apple platforms), a connection
 *   must only be used by one thread at a time, and it is up to the
 *   application to ensure that.  The application cannot know when a statement
 *   is deallocated.
 *
 * So while the connection is open, stmt_dealloc() does not call into SQLite.
 * It puts the dead statement on a list shared with the connection, and the
 * statements on it are finalized the next time the connection prepares or
 * executes a statement, or when it is closed: by a thread that is using the
 * connection.  Delaying sqlite3_finalize() is harmless: the statement has
 * been reset already and holds no locks.
 *
 * The same applies to the reset done when a cursor that still uses a
 * statement is deallocated (see cursor_clear()), except that resetting a
 * statement can release a lock on the database, so it is done directly when
 * that is known to be safe.  Otherwise the live statement is put on a second
 * list and reset by a thread that is using the connection.
 *
 * Once the connection is closed, nobody uses it anymore, and statements are
 * reset and finalized by whichever thread deallocates them.  In multi-thread
 * mode these calls must not overlap, so one thread at a time "processes" the
 * lists (pending->processing).  A deallocator that finds another thread
 * processing, or its own thread further up the stack (Python code can run
 * inside sqlite3_reset(), e.g. an aggregate's finalize()), puts the statement
 * on a list and returns.  The processing thread empties the lists before it
 * clears the flag.  So deallocators never wait for each other, and never
 * wait for themselves.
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
        assert(pending->reset_head == NULL);
        assert(!pending->processing);
        PyMem_Free(pending);
    }
}

/* Finalize a dead statement and free it. */
static void
stmt_destroy(pysqlite_Statement *self)
{
    PyTypeObject *tp = Py_TYPE(self);
    int rc;
    Py_BEGIN_ALLOW_THREADS
    rc = sqlite3_finalize(self->st);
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
        stmt_destroy(head);
        head = next;
    }
}

/* Reset live statements and drop the references of the list.  A statement
 * is taken off the list before it is reset: if a cursor that uses it is
 * deallocated after that, the statement is put on the list again. */
static void
stmt_reset_list(pysqlite_Statement *head)
{
    while (head != NULL) {
        pysqlite_pending_stmts *pending = head->pending;
        PyMutex_Lock(&pending->mutex);
        pysqlite_Statement *next = head->next_pending;
        head->next_pending = NULL;
        head->on_reset_list = 0;
        PyMutex_Unlock(&pending->mutex);
        // The result is that of the last sqlite3_step(), which nobody is
        // interested in anymore.
        Py_BEGIN_ALLOW_THREADS
        (void)sqlite3_reset(head->st);
        Py_END_ALLOW_THREADS
        Py_DECREF(head);
        head = next;
    }
}

/* Detach both lists.  The caller holds pending->mutex. */
static void
pending_stmts_take_locked(pysqlite_pending_stmts *pending,
                          pysqlite_Statement **reset_head,
                          pysqlite_Statement **head)
{
    *reset_head = pending->reset_head;
    _Py_atomic_store_ptr_relaxed(&pending->reset_head, NULL);
    *head = pending->head;
    _Py_atomic_store_ptr_relaxed(&pending->head, NULL);
}

/* Reset and finalize the statements waiting on the lists.  The caller must be
 * using the connection. */
void
pysqlite_pending_stmts_process(pysqlite_pending_stmts *pending)
{
    if (_Py_atomic_load_ptr_relaxed(&pending->reset_head) == NULL &&
        _Py_atomic_load_ptr_relaxed(&pending->head) == NULL)
    {
        return;
    }
    pysqlite_Statement *reset_head, *head;
    PyMutex_Lock(&pending->mutex);
    pending_stmts_take_locked(pending, &reset_head, &head);
    PyMutex_Unlock(&pending->mutex);
    stmt_reset_list(reset_head);
    stmt_destroy_list(head);
    // Statements released by the resets above are now on the list.
    PyMutex_Lock(&pending->mutex);
    pending_stmts_take_locked(pending, &reset_head, &head);
    PyMutex_Unlock(&pending->mutex);
    stmt_reset_list(reset_head);
    stmt_destroy_list(head);
}

typedef enum {
    // 'stmt' was put on a list; it now owns the caller's reference.
    PENDING_PUSHED,
    // The caller is the processing thread and holds a reference to 'pending',
    // which it drops after pending_stmts_drain().
    PENDING_PROCESS,
    // 'stmt' is on the reset list already; the caller only drops its
    // reference.
    PENDING_ALREADY_QUEUED,
} pending_push_result;

/* Push 'stmt' on the reset list ('reset' is true) or on the dead list, unless
 * the connection is closed and nobody is processing the lists.  In that case,
 * the caller becomes the processing thread (PENDING_PROCESS).
 *
 * Two cursors can use the same statement (a failed executemany() resets a
 * cached statement that another cursor is using, and a third cursor can then
 * take it from the cache), so 'stmt' can be on the reset list already
 * (PENDING_ALREADY_QUEUED).  It will be reset. */
static pending_push_result
pending_stmts_push_or_process(pysqlite_pending_stmts *pending,
                              pysqlite_Statement *stmt, int reset)
{
    PyMutex_Lock(&pending->mutex);
    if (reset && stmt->on_reset_list) {
        PyMutex_Unlock(&pending->mutex);
        return PENDING_ALREADY_QUEUED;
    }
    if (pending->closed && !pending->processing) {
        pending->processing = 1;
        _Py_atomic_add_ssize(&pending->refcnt, 1);
        PyMutex_Unlock(&pending->mutex);
        return PENDING_PROCESS;
    }
    assert(stmt->next_pending == NULL);
    if (reset) {
        stmt->on_reset_list = 1;
        stmt->next_pending = pending->reset_head;
        _Py_atomic_store_ptr_relaxed(&pending->reset_head, stmt);
    }
    else {
        stmt->next_pending = pending->head;
        _Py_atomic_store_ptr_relaxed(&pending->head, stmt);
    }
    PyMutex_Unlock(&pending->mutex);
    return PENDING_PUSHED;
}

/* Process the lists until they are empty.  The caller is the processing
 * thread and holds a reference to 'pending'.  If 'release' is true, clear the
 * processing flag: this is done with the mutex held and the lists empty, so
 * a statement pushed by another thread cannot be left behind. */
static void
pending_stmts_drain(pysqlite_pending_stmts *pending, int release)
{
    for (;;) {
        pysqlite_Statement *reset_head, *head;
        PyMutex_Lock(&pending->mutex);
        assert(pending->processing);
        pending_stmts_take_locked(pending, &reset_head, &head);
        if (reset_head == NULL && head == NULL) {
            if (release) {
                pending->processing = 0;
            }
            PyMutex_Unlock(&pending->mutex);
            return;
        }
        PyMutex_Unlock(&pending->mutex);
        stmt_reset_list(reset_head);
        stmt_destroy_list(head);
    }
}

/* Reset a statement that is still in use by a cursor being deallocated, and
 * drop the cursor's reference to it ('stmt' is stolen).  Used when the
 * caller may not be allowed to use the connection: if the connection is
 * open, the statement is reset later by a thread that is using it. */
void
pysqlite_statement_reset_later(pysqlite_Statement *stmt)
{
    pysqlite_pending_stmts *pending = stmt->pending;
    if (stmt->st == NULL) {
        Py_DECREF(stmt);
        return;
    }
    switch (pending_stmts_push_or_process(pending, stmt, 1)) {
    case PENDING_PUSHED:
        return;
    case PENDING_ALREADY_QUEUED:
        // Not the last reference: the list holds one.
        Py_DECREF(stmt);
        return;
    case PENDING_PROCESS:
        break;
    }
    stmt_reset_list(stmt);
    pending_stmts_drain(pending, 1);
    pending_stmts_decref(pending);
}

/* Close the connection's database: process the waiting statements, call
 * sqlite3_close_v2() and drop the connection's reference.
 *
 * The database stays open (as a "zombie") until its last statement is
 * finalized.  From now on, statements are reset and finalized by the thread
 * processing the lists (see above). */
void
pysqlite_pending_stmts_close(pysqlite_pending_stmts *pending, sqlite3 *db)
{
    PyMutex_Lock(&pending->mutex);
    assert(!pending->closed);
    assert(!pending->processing);
    pending->closed = 1;
    pending->processing = 1;
    PyMutex_Unlock(&pending->mutex);

    // The connection's reference to 'pending' is the processing reference.
    pending_stmts_drain(pending, 0);
    Py_BEGIN_ALLOW_THREADS
    /* The v2 close call always returns SQLITE_OK if given a valid database
     * pointer (which we do), so we can safely ignore the return value */
    (void)sqlite3_close_v2(db);
    Py_END_ALLOW_THREADS
    pending_stmts_drain(pending, 1);
    pending_stmts_decref(pending);
}

static void
stmt_dealloc(PyObject *op)
{
    pysqlite_Statement *self = _pysqlite_Statement_CAST(op);
    PyObject_GC_UnTrack(op);

    pysqlite_pending_stmts *pending = self->pending;
    if (self->st == NULL) {
        // Empty statement (no SQL): nothing to finalize.
        stmt_destroy(self);
        return;
    }
    pending_push_result res = pending_stmts_push_or_process(pending, self, 0);
    assert(res != PENDING_ALREADY_QUEUED);  // only for the reset list
    if (res == PENDING_PUSHED) {
        return;
    }
    stmt_destroy(self);
    pending_stmts_drain(pending, 1);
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
