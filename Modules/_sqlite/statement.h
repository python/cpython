/* statement.h - definitions for the statement type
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

#ifndef PYSQLITE_STATEMENT_H
#define PYSQLITE_STATEMENT_H
#include "Python.h"

#include "connection.h"
#include "sqlite3.h"

typedef struct pysqlite_Statement
{
    PyObject_HEAD
    sqlite3_stmt* st;
    int is_dml;
#ifdef Py_GIL_DISABLED
    struct pysqlite_pending_stmts *pending;  // owned ref, shared with the connection
    struct pysqlite_Statement *next_pending;
    int on_reset_list;  // protected by pending->mutex
#endif
} pysqlite_Statement;

pysqlite_Statement *pysqlite_statement_create(pysqlite_Connection *connection, PyObject *sql);

#ifdef Py_GIL_DISABLED
/* Statements waiting to be reset or finalized by a thread that is using the
 * connection; see statement.c.  Shared by a connection and all of its
 * statements, since a statement can outlive the connection object. */
typedef struct pysqlite_pending_stmts
{
    Py_ssize_t refcnt;
    PyMutex mutex;
    int closed;                 // protected by mutex
    int processing;             // protected by mutex; see statement.c
    // Lists linked through next_pending, written with mutex held.
    pysqlite_Statement *head;       // dead statements, to finalize
    pysqlite_Statement *reset_head; // live statements (owned refs), to reset
} pysqlite_pending_stmts;

pysqlite_pending_stmts *pysqlite_pending_stmts_new(void);
void pysqlite_pending_stmts_close(pysqlite_pending_stmts *pending,
                                  sqlite3 *db);
void pysqlite_pending_stmts_process(pysqlite_pending_stmts *pending);
void pysqlite_statement_reset_later(pysqlite_Statement *stmt);
#endif

int pysqlite_statement_setup_types(PyObject *module);

#endif
