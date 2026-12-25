"""
Test the API of the symtable module.
"""

import ast
import symtable
import warnings
import unittest

from test import support
from test.support import os_helper
from test.support.script_helper import assert_python_ok


TEST_CODE = """
import sys

glob = 42
some_var = 12
some_non_assigned_global_var: int
some_assigned_global_var = 11

class Mine:
    instance_var = 24
    def a_method(p1, p2):
        pass

def spam(a, b, *var, **kw):
    global bar
    global some_assigned_global_var
    some_assigned_global_var = 12
    bar = 47
    some_var = 10
    x = 23
    glob
    def internal():
        return x
    def other_internal():
        nonlocal some_var
        some_var = 3
        return some_var
    return internal

def foo():
    pass

def namespace_test(): pass
def namespace_test(): pass

type Alias = int
type GenericAlias[T] = list[T]

def generic_spam[T](a):
    pass

class GenericMine[T: int, U: (int, str) = int]:
    pass
"""

TEST_COMPLEX_CLASS_CODE = """
# The following symbols are defined in ComplexClass
# without being introduced by a 'global' statement.
glob_unassigned_meth: Any
glob_unassigned_meth_pep_695: Any

glob_unassigned_async_meth: Any
glob_unassigned_async_meth_pep_695: Any

def glob_assigned_meth(): pass
def glob_assigned_meth_pep_695[T](): pass

async def glob_assigned_async_meth(): pass
async def glob_assigned_async_meth_pep_695[T](): pass

# The following symbols are defined in ComplexClass after
# being introduced by a 'global' statement (and therefore
# are not considered as local symbols of ComplexClass).
glob_unassigned_meth_ignore: Any
glob_unassigned_meth_pep_695_ignore: Any

glob_unassigned_async_meth_ignore: Any
glob_unassigned_async_meth_pep_695_ignore: Any

def glob_assigned_meth_ignore(): pass
def glob_assigned_meth_pep_695_ignore[T](): pass

async def glob_assigned_async_meth_ignore(): pass
async def glob_assigned_async_meth_pep_695_ignore[T](): pass

class ComplexClass:
    a_var = 1234
    a_genexpr = (x for x in [])
    a_lambda = lambda x: x

    type a_type_alias = int
    type a_type_alias_pep_695[T] = list[T]

    class a_class: pass
    class a_class_pep_695[T]: pass

    def a_method(self): pass
    def a_method_pep_695[T](self): pass

    async def an_async_method(self): pass
    async def an_async_method_pep_695[T](self): pass

    @classmethod
    def a_classmethod(cls): pass
    @classmethod
    def a_classmethod_pep_695[T](self): pass

    @classmethod
    async def an_async_classmethod(cls): pass
    @classmethod
    async def an_async_classmethod_pep_695[T](self): pass

    @staticmethod
    def a_staticmethod(): pass
    @staticmethod
    def a_staticmethod_pep_695[T](self): pass

    @staticmethod
    async def an_async_staticmethod(): pass
    @staticmethod
    async def an_async_staticmethod_pep_695[T](self): pass

    # These ones will be considered as methods because of the 'def' although
    # they are *not* valid methods at runtime since they are not decorated
    # with @staticmethod.
    def a_fakemethod(): pass
    def a_fakemethod_pep_695[T](): pass

    async def an_async_fakemethod(): pass
    async def an_async_fakemethod_pep_695[T](): pass

    # Check that those are still considered as methods
    # since they are not using the 'global' keyword.
    def glob_unassigned_meth(): pass
    def glob_unassigned_meth_pep_695[T](): pass

    async def glob_unassigned_async_meth(): pass
    async def glob_unassigned_async_meth_pep_695[T](): pass

    def glob_assigned_meth(): pass
    def glob_assigned_meth_pep_695[T](): pass

    async def glob_assigned_async_meth(): pass
    async def glob_assigned_async_meth_pep_695[T](): pass

    # The following are not picked as local symbols because they are not
    # visible by the class at runtime (this is equivalent to having the
    # definitions outside of the class).
    global glob_unassigned_meth_ignore
    def glob_unassigned_meth_ignore(): pass
    global glob_unassigned_meth_pep_695_ignore
    def glob_unassigned_meth_pep_695_ignore[T](): pass

    global glob_unassigned_async_meth_ignore
    async def glob_unassigned_async_meth_ignore(): pass
    global glob_unassigned_async_meth_pep_695_ignore
    async def glob_unassigned_async_meth_pep_695_ignore[T](): pass

    global glob_assigned_meth_ignore
    def glob_assigned_meth_ignore(): pass
    global glob_assigned_meth_pep_695_ignore
    def glob_assigned_meth_pep_695_ignore[T](): pass

    global glob_assigned_async_meth_ignore
    async def glob_assigned_async_meth_ignore(): pass
    global glob_assigned_async_meth_pep_695_ignore
    async def glob_assigned_async_meth_pep_695_ignore[T](): pass
"""


def find_block(block, name):
    for ch in block.get_children():
        if ch.get_name() == name:
            return ch


class SymtableTest(unittest.TestCase):

    top = symtable.symtable(TEST_CODE, "?", "exec")
    # These correspond to scopes in TEST_CODE
    Mine = find_block(top, "Mine")

    a_method = find_block(Mine, "a_method")
    spam = find_block(top, "spam")
    internal = find_block(spam, "internal")
    other_internal = find_block(spam, "other_internal")
    foo = find_block(top, "foo")
    Alias = find_block(top, "Alias")
    GenericAlias = find_block(top, "GenericAlias")
    GenericAlias_inner = find_block(GenericAlias, "GenericAlias")
    generic_spam = find_block(top, "generic_spam")
    generic_spam_inner = find_block(generic_spam, "generic_spam")
    GenericMine = find_block(top, "GenericMine")
    GenericMine_inner = find_block(GenericMine, "GenericMine")
    T = find_block(GenericMine, "T")
    U = find_block(GenericMine, "U")

    def test_type(self):
        self.assertEqual(self.top.get_type(), "module")
        self.assertEqual(self.Mine.get_type(), "class")
        self.assertEqual(self.a_method.get_type(), "function")
        self.assertEqual(self.spam.get_type(), "function")
        self.assertEqual(self.internal.get_type(), "function")
        self.assertEqual(self.foo.get_type(), "function")
        self.assertEqual(self.Alias.get_type(), "type alias")
        self.assertEqual(self.GenericAlias.get_type(), "type parameters")
        self.assertEqual(self.GenericAlias_inner.get_type(), "type alias")
        self.assertEqual(self.generic_spam.get_type(), "type parameters")
        self.assertEqual(self.generic_spam_inner.get_type(), "function")
        self.assertEqual(self.GenericMine.get_type(), "type parameters")
        self.assertEqual(self.GenericMine_inner.get_type(), "class")
        self.assertEqual(self.T.get_type(), "type variable")
        self.assertEqual(self.U.get_type(), "type variable")

    def test_id(self):
        self.assertGreater(self.top.get_id(), 0)
        self.assertGreater(self.Mine.get_id(), 0)
        self.assertGreater(self.a_method.get_id(), 0)
        self.assertGreater(self.spam.get_id(), 0)
        self.assertGreater(self.internal.get_id(), 0)
        self.assertGreater(self.foo.get_id(), 0)
        self.assertGreater(self.Alias.get_id(), 0)
        self.assertGreater(self.GenericAlias.get_id(), 0)
        self.assertGreater(self.generic_spam.get_id(), 0)
        self.assertGreater(self.GenericMine.get_id(), 0)

    def test_optimized(self):
        self.assertFalse(self.top.is_optimized())

        self.assertTrue(self.spam.is_optimized())

    def test_nested(self):
        self.assertFalse(self.top.is_nested())
        self.assertFalse(self.Mine.is_nested())
        self.assertFalse(self.spam.is_nested())
        self.assertTrue(self.internal.is_nested())

    def test_children(self):
        self.assertTrue(self.top.has_children())
        self.assertTrue(self.Mine.has_children())
        self.assertFalse(self.foo.has_children())

    def test_lineno(self):
        self.assertEqual(self.top.get_lineno(), 0)
        self.assertEqual(self.spam.get_lineno(), 14)

    def test_function_info(self):
        func = self.spam
        self.assertEqual(sorted(func.get_parameters()), ["a", "b", "kw", "var"])
        expected = ['a', 'b', 'internal', 'kw', 'other_internal', 'some_var', 'var', 'x']
        self.assertEqual(sorted(func.get_locals()), expected)
        self.assertEqual(sorted(func.get_globals()), ["bar", "glob", "some_assigned_global_var"])
        self.assertEqual(self.internal.get_frees(), ("x",))
        self.assertEqual(self.spam.get_cells(), ("some_var", "x",))

    def test_globals(self):
        self.assertTrue(self.spam.lookup("glob").is_global())
        self.assertFalse(self.spam.lookup("glob").is_declared_global())
        self.assertTrue(self.spam.lookup("bar").is_global())
        self.assertTrue(self.spam.lookup("bar").is_declared_global())
        self.assertFalse(self.internal.lookup("x").is_global())
        self.assertFalse(self.Mine.lookup("instance_var").is_global())
        self.assertTrue(self.spam.lookup("bar").is_global())
        # Module-scope globals are both global and local
        self.assertTrue(self.top.lookup("some_non_assigned_global_var").is_global())
        self.assertTrue(self.top.lookup("some_assigned_global_var").is_global())

    def test_nonlocal(self):
        self.assertFalse(self.spam.lookup("some_var").is_nonlocal())
        self.assertTrue(self.other_internal.lookup("some_var").is_nonlocal())
        expected = ("some_var",)
        self.assertEqual(self.other_internal.get_nonlocals(), expected)

    def test_local(self):
        self.assertTrue(self.spam.lookup("x").is_local())
        self.assertFalse(self.spam.lookup("bar").is_local())
        # Module-scope globals are both global and local
        self.assertTrue(self.top.lookup("some_non_assigned_global_var").is_local())
        self.assertTrue(self.top.lookup("some_assigned_global_var").is_local())

    def test_free(self):
        self.assertTrue(self.internal.lookup("x").is_free())

    def test_cells(self):
        self.assertTrue(self.spam.lookup("x").is_cell())

    def test_referenced(self):
        self.assertTrue(self.internal.lookup("x").is_referenced())
        self.assertTrue(self.spam.lookup("internal").is_referenced())
        self.assertFalse(self.spam.lookup("x").is_referenced())

    def test_parameters(self):
        for sym in ("a", "var", "kw"):
            self.assertTrue(self.spam.lookup(sym).is_parameter())
        self.assertFalse(self.spam.lookup("x").is_parameter())

    def test_symbol_lookup(self):
        self.assertEqual(len(self.top.get_identifiers()),
                         len(self.top.get_symbols()))

        self.assertRaises(KeyError, self.top.lookup, "not_here")

    def test_namespaces(self):
        self.assertTrue(self.top.lookup("Mine").is_namespace())
        self.assertTrue(self.Mine.lookup("a_method").is_namespace())
        self.assertTrue(self.top.lookup("spam").is_namespace())
        self.assertTrue(self.spam.lookup("internal").is_namespace())
        self.assertTrue(self.top.lookup("namespace_test").is_namespace())
        self.assertFalse(self.spam.lookup("x").is_namespace())

        self.assertTrue(self.top.lookup("spam").get_namespace() is self.spam)
        ns_test = self.top.lookup("namespace_test")
        self.assertEqual(len(ns_test.get_namespaces()), 2)
        self.assertRaises(ValueError, ns_test.get_namespace)

        ns_test_2 = self.top.lookup("glob")
        self.assertEqual(len(ns_test_2.get_namespaces()), 0)
        self.assertRaises(ValueError, ns_test_2.get_namespace)

    def test_assigned(self):
        self.assertTrue(self.spam.lookup("x").is_assigned())
        self.assertTrue(self.spam.lookup("bar").is_assigned())
        self.assertTrue(self.top.lookup("spam").is_assigned())
        self.assertTrue(self.Mine.lookup("a_method").is_assigned())
        self.assertFalse(self.internal.lookup("x").is_assigned())

    def test_annotated(self):
        st1 = symtable.symtable('def f():\n    x: int\n', 'test', 'exec')
        st2 = st1.get_children()[1]
        self.assertEqual(st2.get_type(), "function")
        self.assertTrue(st2.lookup('x').is_local())
        self.assertTrue(st2.lookup('x').is_annotated())
        self.assertFalse(st2.lookup('x').is_global())
        st3 = symtable.symtable('def f():\n    x = 1\n', 'test', 'exec')
        st4 = st3.get_children()[1]
        self.assertEqual(st4.get_type(), "function")
        self.assertTrue(st4.lookup('x').is_local())
        self.assertFalse(st4.lookup('x').is_annotated())

        # Test that annotations in the global scope are valid after the
        # variable is declared as nonlocal.
        st5 = symtable.symtable('global x\nx: int', 'test', 'exec')
        self.assertTrue(st5.lookup("x").is_global())

        # Test that annotations for nonlocals are valid after the
        # variable is declared as nonlocal.
        st6 = symtable.symtable('def g():\n'
                                '    x = 2\n'
                                '    def f():\n'
                                '        nonlocal x\n'
                                '    x: int',
                                'test', 'exec')

    def test_imported(self):
        self.assertTrue(self.top.lookup("sys").is_imported())

    def test_name(self):
        self.assertEqual(self.top.get_name(), "top")
        self.assertEqual(self.spam.get_name(), "spam")
        self.assertEqual(self.spam.lookup("x").get_name(), "x")
        self.assertEqual(self.Mine.get_name(), "Mine")

    def test_filename_correct(self):
        ### Bug tickler: SyntaxError file name correct whether error raised
        ### while parsing or building symbol table.
        def checkfilename(brokencode, offset):
            try:
                symtable.symtable(brokencode, "spam", "exec")
            except SyntaxError as e:
                self.assertEqual(e.filename, "spam")
                self.assertEqual(e.lineno, 1)
                self.assertEqual(e.offset, offset)
            else:
                self.fail("no SyntaxError for %r" % (brokencode,))
        checkfilename("def f(x): foo)(", 14)  # parse-time
        checkfilename("def f(x): global x", 11)  # symtable-build-time
        symtable.symtable("pass", b"spam", "exec")
        with self.assertRaises(TypeError):
            symtable.symtable("pass", bytearray(b"spam"), "exec")
        with self.assertRaises(TypeError):
            symtable.symtable("pass", memoryview(b"spam"), "exec")
        with self.assertRaises(TypeError):
            symtable.symtable("pass", list(b"spam"), "exec")

    def test_eval(self):
        symbols = symtable.symtable("42", "?", "eval")

    def test_single(self):
        symbols = symtable.symtable("42", "?", "single")

    def test_exec(self):
        symbols = symtable.symtable("def f(x): return x", "?", "exec")

    def test_bytes(self):
        top = symtable.symtable(TEST_CODE.encode('utf8'), "?", "exec")
        self.assertIsNotNone(find_block(top, "Mine"))

        code = b'# -*- coding: iso8859-15 -*-\nclass \xb4: pass\n'

        top = symtable.symtable(code, "?", "exec")
        self.assertIsNotNone(find_block(top, "\u017d"))

    def test_symtable_repr(self):
        self.assertEqual(str(self.top), "<SymbolTable for module ?>")
        self.assertEqual(str(self.spam), "<Function SymbolTable for spam in ?>")

    def test_symbol_repr(self):
        self.assertEqual(repr(self.spam.lookup("glob")),
                         "<symbol 'glob': GLOBAL_IMPLICIT, USE>")
        self.assertEqual(repr(self.spam.lookup("bar")),
                         "<symbol 'bar': GLOBAL_EXPLICIT, DEF_GLOBAL|DEF_LOCAL>")
        self.assertEqual(repr(self.spam.lookup("a")),
                         "<symbol 'a': LOCAL, DEF_PARAM>")
        self.assertEqual(repr(self.spam.lookup("internal")),
                         "<symbol 'internal': LOCAL, USE|DEF_LOCAL>")
        self.assertEqual(repr(self.spam.lookup("other_internal")),
                         "<symbol 'other_internal': LOCAL, DEF_LOCAL>")
        self.assertEqual(repr(self.internal.lookup("x")),
                         "<symbol 'x': FREE, USE>")
        self.assertEqual(repr(self.other_internal.lookup("some_var")),
                         "<symbol 'some_var': FREE, USE|DEF_NONLOCAL|DEF_LOCAL>")
        self.assertEqual(repr(self.GenericMine.lookup("T")),
                         "<symbol 'T': LOCAL, DEF_LOCAL|DEF_TYPE_PARAM>")

        st1 = symtable.symtable("[x for x in [1]]", "?", "exec")
        self.assertEqual(repr(st1.get_children()[0].lookup("x")),
                         "<symbol 'x': LOCAL, USE|DEF_LOCAL|DEF_COMP_ITER>")

        st2 = symtable.symtable("[(lambda: x) for x in [1]]", "?", "exec")
        self.assertEqual(repr(st2.get_children()[0].lookup("x")),
                         "<symbol 'x': CELL, DEF_LOCAL|DEF_COMP_ITER>")

        st3 = symtable.symtable("def f():\n"
                                "   x = 1\n"
                                "   class A:\n"
                                "       x = 2\n"
                                "       def method():\n"
                                "           return x\n",
                                "?", "exec")
        # child 0 is for __annotate__
        func_f = st3.get_children()[1]
        class_A = func_f.get_children()[0]
        self.assertEqual(repr(class_A.lookup('x')),
                         "<symbol 'x': LOCAL, DEF_LOCAL|DEF_FREE_CLASS>")

    def test_symbol_repr_lazy_imports(self):
        # See https://github.com/python/cpython/issues/160810.
        code = ("import symtable\n"
                "top = symtable.symtable('x = 1', '?', 'exec')\n"
                "print(repr(top.lookup('x')))\n")
        _, out, _ = assert_python_ok('-X', 'lazy_imports=all', '-c', code)
        self.assertEqual(out.strip(), b"<symbol 'x': LOCAL, DEF_LOCAL>")

    def test_symtable_entry_repr(self):
        expected = f"<symtable entry top({self.top.get_id()}), line {self.top.get_lineno()}>"
        self.assertEqual(repr(self.top._table), expected)

    def test_lambda(self):
        st = symtable.symtable("lambda x: x", "?", "exec")
        self.assertEqual(len(st.get_children()), 1)
        st = st.get_children()[0]
        self.assertIs(st.get_type(), symtable.SymbolTableType.FUNCTION)
        self.assertEqual(st.get_name(), "<lambda>")
        self.assertFalse(st.is_nested())
        self.assertEqual(sorted(st.get_identifiers()), ["x"])
        self.assertEqual(st.get_children(), [])

    def test_nested_lambda(self):
        st = symtable.symtable("lambda x: lambda y=x: y", "?", "exec")
        self.assertEqual(len(st.get_children()), 1)
        st = st.get_children()[0]
        self.assertIs(st.get_type(), symtable.SymbolTableType.FUNCTION)
        self.assertEqual(st.get_name(), "<lambda>")
        self.assertFalse(st.is_nested())
        self.assertEqual(sorted(st.get_identifiers()), ["x"])
        self.assertEqual(len(st.get_children()), 1)
        st = st.get_children()[0]
        self.assertIs(st.get_type(), symtable.SymbolTableType.FUNCTION)
        self.assertEqual(st.get_name(), "<lambda>")
        self.assertTrue(st.is_nested())
        self.assertEqual(sorted(st.get_identifiers()), ["y"])
        self.assertEqual(st.get_children(), [])

    def test_genexpr(self):
        st = symtable.symtable("(x for x in a)", "?", "exec")
        self.assertEqual(len(st.get_children()), 1)
        st = st.get_children()[0]
        self.assertIs(st.get_type(), symtable.SymbolTableType.FUNCTION)
        self.assertEqual(st.get_name(), "<genexpr>")
        self.assertFalse(st.is_nested())
        self.assertEqual(sorted(st.get_identifiers()), [".0", "x"])
        self.assertEqual(st.get_children(), [])

    def test_nested_genexpr(self):
        st = symtable.symtable("((y for y in x) for x in a)", "?", "exec")
        self.assertEqual(len(st.get_children()), 1)
        st = st.get_children()[0]
        self.assertIs(st.get_type(), symtable.SymbolTableType.FUNCTION)
        self.assertEqual(st.get_name(), "<genexpr>")
        self.assertFalse(st.is_nested())
        self.assertEqual(sorted(st.get_identifiers()), [".0", "x"])
        self.assertEqual(len(st.get_children()), 1)
        st = st.get_children()[0]
        self.assertIs(st.get_type(), symtable.SymbolTableType.FUNCTION)
        self.assertEqual(st.get_name(), "<genexpr>")
        self.assertTrue(st.is_nested())
        self.assertEqual(sorted(st.get_identifiers()), [".0", "y"])
        self.assertEqual(st.get_children(), [])

    def test_inlined_comprehension_in_genexpr(self):
        st = symtable.symtable("([y for y in x] for x in a)", "?", "exec")
        self.assertEqual(len(st.get_children()), 1)
        st = st.get_children()[0]
        self.assertIs(st.get_type(), symtable.SymbolTableType.FUNCTION)
        self.assertEqual(st.get_name(), "<genexpr>")
        self.assertFalse(st.is_nested())
        self.assertEqual(sorted(st.get_identifiers()), [".0", "x"])
        children = st.get_children()
        self.assertEqual(len(children), 1)
        self.check_inlined_listcomp(children[0], ["y"], nested=True)

    def check_inlined_listcomp(self, st, identifiers, *, nested, nchildren=0):
        self.assertIs(st.get_type(), symtable.SymbolTableType.INLINED_COMPREHENSION)
        self.assertEqual(st.get_name(), "<listcomp>")
        self.assertEqual(st.is_nested(), nested)
        self.assertEqual(sorted(st.get_identifiers()), identifiers)
        children = st.get_children()
        self.assertEqual(len(children), nchildren)
        return children

    def check_nested_inlined_listcomp(self, outer, outer_ids, inner_ids, *, nested):
        inner, = self.check_inlined_listcomp(
            outer, outer_ids, nested=nested, nchildren=1)
        self.check_inlined_listcomp(inner, inner_ids, nested=True)
        return inner

    def test_inlined_comprehension(self):
        st = symtable.symtable("[x for x in [1]]", "?", "exec")
        self.assertEqual(sorted(st.get_identifiers()), [])
        children = st.get_children()
        self.assertEqual(len(children), 1)
        self.check_inlined_listcomp(children[0], ["x"], nested=False)

    def test_inlined_nested_comprehension(self):
        st = symtable.symtable("[[y for y in x] for x in [1]]", "?", "exec")
        self.assertEqual(sorted(st.get_identifiers()), [])
        children = st.get_children()
        self.assertEqual(len(children), 1)
        self.check_nested_inlined_listcomp(
            children[0], ["x"], ["y"], nested=False)

    def test_inlined_comprehension_use_of_enclosing_free_in_function(self):
        # x is used only in the inlined listcomp; inner still reports USE.
        st = symtable.symtable(
            "def outer(x):\n"
            "    def inner():\n"
            "        return [x for y in ()]",
            "?", "exec")
        inner = find_block(find_block(st, "outer"), "inner")
        self.assertTrue(inner.lookup("x").is_free())
        self.assertTrue(inner.lookup("x").is_referenced())
        comp, = inner.get_children()
        self.assertTrue(comp.lookup("x").is_free())
        self.assertTrue(comp.lookup("x").is_referenced())

    def test_inlined_comprehension_use_of_nonlocal_in_function(self):
        st = symtable.symtable(
            "def outer():\n"
            "    x = 1\n"
            "    def inner():\n"
            "        nonlocal x\n"
            "        return [x for _ in ()]",
            "?", "exec")
        inner = find_block(find_block(st, "outer"), "inner")
        self.assertTrue(inner.lookup("x").is_nonlocal())
        self.assertTrue(inner.lookup("x").is_free())
        self.assertTrue(inner.lookup("x").is_referenced())
        comp, = inner.get_children()
        self.assertTrue(comp.lookup("x").is_free())
        self.assertTrue(comp.lookup("x").is_referenced())

    def test_inlined_comprehension_use_of_explicit_global_in_function(self):
        st = symtable.symtable(
            "def f():\n"
            "    global g\n"
            "    return [g for _ in ()]",
            "?", "exec")
        f = find_block(st, "f")
        self.assertTrue(f.lookup("g").is_global())
        self.assertTrue(f.lookup("g").is_declared_global())
        self.assertFalse(f.lookup("g").is_referenced())
        comp, = f.get_children()
        self.assertTrue(comp.lookup("g").is_global())
        self.assertTrue(comp.lookup("g").is_referenced())

    def test_inlined_comprehension_nested_function_use_not_on_enclosing(self):
        # The load of x is in the lambda's code object, not inner's.
        st = symtable.symtable(
            "def outer(x):\n"
            "    def inner():\n"
            "        return [(lambda: x) for y in ()]",
            "?", "exec")
        inner = find_block(find_block(st, "outer"), "inner")
        self.assertTrue(inner.lookup("x").is_free())
        self.assertFalse(inner.lookup("x").is_referenced())
        comp, = inner.get_children()
        self.assertTrue(comp.lookup("x").is_free())
        self.assertFalse(comp.lookup("x").is_referenced())
        lam, = comp.get_children()
        self.assertTrue(lam.lookup("x").is_free())
        self.assertTrue(lam.lookup("x").is_referenced())

    def test_inlined_comprehension_comp_cell_not_on_enclosing(self):
        st = symtable.symtable(
            "def f():\n"
            "    x = 1\n"
            "    return [(lambda: x) for x in [1]]",
            "?", "exec")
        f = find_block(st, "f")
        self.assertTrue(f.lookup("x").is_cell())
        self.assertFalse(f.lookup("x").is_comp_cell())
        comp, = (c for c in f.get_children()
                 if c.get_type() is symtable.SymbolTableType.INLINED_COMPREHENSION)
        self.assertTrue(comp.lookup("x").is_cell())
        self.assertTrue(comp.lookup("x").is_comp_cell())

    def test_inlined_comprehension_use_of_enclosing_free_in_class(self):
        st = symtable.symtable(
            "def f():\n"
            "    y = 1\n"
            "    class C:\n"
            "        y = 2\n"
            "        vals = [(x, y) for x in range(2)]",
            "?", "exec")
        f = find_block(st, "f")
        self.assertTrue(f.lookup("y").is_cell())
        C = find_block(f, "C")
        self.assertTrue(C.lookup("y").is_local())
        self.assertFalse(C.lookup("y").is_free())
        self.assertTrue(C.lookup("y").is_free_class())
        comp, = C.get_children()
        self.assertTrue(comp.lookup("y").is_free())
        self.assertTrue(comp.lookup("y").is_referenced())
        self.assertTrue(comp.lookup("x").is_local())

    def test_inlined_comprehension_class_closure_names_are_free(self):
        st = symtable.symtable(
            "class C:\n"
            "    [__class__ for x in [1]]",
            "?", "exec")
        C = find_block(st, "C")
        comp, = C.get_children()
        self.assertTrue(comp.lookup("__class__").is_free())
        self.assertTrue(comp.lookup("__class__").is_referenced())
        with self.assertRaises(KeyError):
            C.lookup("__class__")

    def test_inlined_nested_comprehension_class_iter_var(self):
        st = symtable.symtable(
            "class C:\n"
            "    x = 99\n"
            "    [[x for _ in (0,)] for x in (42,)]",
            "?", "exec")
        C = find_block(st, "C")
        children = C.get_children()
        self.assertEqual(len(children), 1)
        inner = self.check_nested_inlined_listcomp(
            children[0], ["x"], ["_", "x"], nested=False)
        self.assertFalse(C.lookup("x").is_free())
        self.assertTrue(C.lookup("x").is_local())
        self.assertFalse(C.lookup("x").is_comp_cell())
        self.assertFalse(children[0].lookup("x").is_free())
        self.assertTrue(children[0].lookup("x").is_local())
        self.assertFalse(children[0].lookup("x").is_cell())
        self.assertFalse(children[0].lookup("x").is_comp_cell())
        self.assertTrue(children[0].lookup("x").is_referenced())
        self.assertFalse(inner.lookup("_").is_free())
        self.assertTrue(inner.lookup("x").is_free())
        self.assertTrue(inner.lookup("x").is_referenced())

    def test_inlined_nested_comprehension_iter_var_is_fast_local(self):
        st = symtable.symtable(
            "def f():\n"
            "    return [[x for _ in (0,)] for x in (42,)]",
            "?", "exec")
        f = find_block(st, "f")
        with self.assertRaises(KeyError):
            f.lookup("x")
        outer, = f.get_children()
        inner = self.check_nested_inlined_listcomp(
            outer, ["x"], ["_", "x"], nested=True)
        self.assertTrue(outer.lookup("x").is_local())
        self.assertFalse(outer.lookup("x").is_cell())
        self.assertFalse(outer.lookup("x").is_comp_cell())
        self.assertTrue(outer.lookup("x").is_referenced())
        self.assertTrue(inner.lookup("x").is_free())
        self.assertTrue(inner.lookup("x").is_referenced())

    def test_inlined_nested_mixed_comprehension_iter_var_is_referenced(self):
        st = symtable.symtable(
            "def f():\n"
            "    return [{x for _ in (0,)} for x in (42,)]",
            "?", "exec")
        f = find_block(st, "f")
        with self.assertRaises(KeyError):
            f.lookup("x")
        outer, = f.get_children()
        self.assertTrue(outer.lookup("x").is_local())
        self.assertTrue(outer.lookup("x").is_referenced())
        inner, = outer.get_children()
        self.assertTrue(inner.lookup("x").is_free())
        self.assertTrue(inner.lookup("x").is_referenced())

    def test_inlined_nested_comprehension_captured_iter_is_cell(self):
        st = symtable.symtable(
            "def f():\n"
            "    return [[(lambda: x) for _ in (0,)] for x in (1, 2)]",
            "?", "exec")
        f = find_block(st, "f")
        with self.assertRaises(KeyError):
            f.lookup("x")
        outer, = (c for c in f.get_children()
                  if c.get_type() is symtable.SymbolTableType.INLINED_COMPREHENSION)
        inner, = (c for c in outer.get_children()
                  if c.get_type() is symtable.SymbolTableType.INLINED_COMPREHENSION)
        self.assertTrue(outer.lookup("x").is_cell())
        self.assertTrue(outer.lookup("x").is_comp_cell())
        self.assertTrue(inner.lookup("x").is_free())
        lam, = inner.get_children()
        self.assertTrue(lam.lookup("x").is_free())

    def test_inlined_sibling_nested_comprehensions(self):
        st = symtable.symtable(
            "def f(): [[y for y in x] for x in [1]]; [[w for w in z] for z in [2]]",
            "?", "exec")
        f = find_block(st, "f")
        self.assertIs(f.get_type(), symtable.SymbolTableType.FUNCTION)
        self.assertEqual(sorted(f.get_identifiers()), [])
        children = f.get_children()
        self.assertEqual(len(children), 2)
        self.check_nested_inlined_listcomp(
            children[0], ["x"], ["y"], nested=True)
        self.check_nested_inlined_listcomp(
            children[1], ["z"], ["w"], nested=True)

    def test_deeply_nested_inlined_comprehensions(self):
        depth = 24
        source = "[" * depth + "0" + " for x in ()]" * depth
        st = symtable.symtable(source, "?", "exec")
        cur = st
        for _ in range(depth):
            children = cur.get_children()
            self.assertEqual(len(children), 1)
            cur = children[0]
            self.assertIs(cur.get_type(),
                          symtable.SymbolTableType.INLINED_COMPREHENSION)
        self.assertEqual(cur.get_children(), [])

    def test__symtable_refleak(self):
        # Regression test for reference leak in PyUnicode_FSDecoder.
        # See https://github.com/python/cpython/issues/139748.
        mortal_str = 'this is a mortal string'
        # check error path when 'compile_type' AC conversion failed
        self.assertRaises(TypeError, symtable.symtable, '', mortal_str, 1)

    def test_filter_syntax_warnings_by_module(self):
        filename = support.findfile('test_import/data/syntax_warnings.py')
        with open(filename, 'rb') as f:
            source = f.read()
        module_re = r'test\.test_import\.data\.syntax_warnings\z'
        with warnings.catch_warnings(record=True) as wlog:
            warnings.simplefilter('error')
            warnings.filterwarnings('always', module=module_re)
            symtable.symtable(source, filename, 'exec')
        self.assertEqual(sorted(wm.lineno for wm in wlog), [4, 7, 10])
        for wm in wlog:
            self.assertEqual(wm.filename, filename)
            self.assertIs(wm.category, SyntaxWarning)

        with warnings.catch_warnings(record=True) as wlog:
            warnings.simplefilter('error')
            warnings.filterwarnings('always', module=r'package\.module\z')
            warnings.filterwarnings('error', module=module_re)
            symtable.symtable(source, filename, 'exec', module='package.module')
        self.assertEqual(sorted(wm.lineno for wm in wlog), [4, 7, 10])
        for wm in wlog:
            self.assertEqual(wm.filename, filename)
            self.assertIs(wm.category, SyntaxWarning)


class ComprehensionTests(unittest.TestCase):
    def get_identifiers_recursive(self, st, res):
        res.extend(st.get_identifiers())
        for ch in st.get_children():
            self.get_identifiers_recursive(ch, res)

    def test_loopvar_in_only_one_scope(self):
        # ensure that the loop variable appears only once in the symtable
        comps = [
            "[x for x in [1]]",
            "{x for x in [1]}",
            "{x:x*x for x in [1]}",
        ]
        for comp in comps:
            with self.subTest(comp=comp):
                st = symtable.symtable(comp, "?", "exec")
                ids = []
                self.get_identifiers_recursive(st, ids)
                self.assertEqual(len([x for x in ids if x == 'x']), 1)


class EntryAttributeTests(unittest.TestCase):
    """Scope attributes of the low-level symbol table entries."""

    @classmethod
    def setUpClass(cls):
        import _symtable
        cls.TYPE_ANNOTATION = _symtable.TYPE_ANNOTATION
        cls.top = _symtable.symtable(
            "async def agen(): yield\n"
            "def gen(): yield\n"
            "def f(): pass\n"
            "x: int = 1\n"
            "class C:\n"
            "    def m(self): return __class__\n"
            "    if x:\n"
            "        y: int = 2\n"
            "class P:\n"
            "    pass\n",
            "<test>", "exec")

    @staticmethod
    def find(table, name):
        return next(c for c in table.children if c.name == name)

    def test_is_generator(self):
        self.assertTrue(self.find(self.top, "agen").is_generator)
        self.assertTrue(self.find(self.top, "gen").is_generator)
        self.assertFalse(self.find(self.top, "f").is_generator)

    def test_is_coroutine(self):
        self.assertTrue(self.find(self.top, "agen").is_coroutine)
        self.assertFalse(self.find(self.top, "gen").is_coroutine)
        self.assertFalse(self.find(self.top, "f").is_coroutine)

    def test_has_annotations(self):
        self.assertTrue(self.top.has_annotations)
        self.assertTrue(self.find(self.top, "C").has_annotations)
        self.assertFalse(self.find(self.top, "f").has_annotations)

    def test_has_conditional_annotations(self):
        # Module annotations are always conditional.
        self.assertTrue(self.top.has_conditional_annotations)
        self.assertTrue(
            self.find(self.top, "C").has_conditional_annotations)
        self.assertFalse(
            self.find(self.top, "P").has_conditional_annotations)

    def test_needs_class_closure(self):
        self.assertTrue(self.find(self.top, "C").needs_class_closure)
        self.assertFalse(self.find(self.top, "P").needs_class_closure)

    def test_needs_classdict(self):
        self.assertTrue(self.find(self.top, "C").needs_classdict)
        self.assertFalse(self.find(self.top, "P").needs_classdict)

    def test_annotation_block(self):
        anno = self.top.annotation_block
        self.assertIsNotNone(anno)
        self.assertIn(anno, self.top.children)
        self.assertEqual(anno.type, self.TYPE_ANNOTATION)
        self.assertIsNone(self.find(self.top, "f").annotation_block)
        self.assertIsNotNone(self.find(self.top, "C").annotation_block)

    def test_can_see_class_scope(self):
        C = self.find(self.top, "C")
        self.assertTrue(C.annotation_block.can_see_class_scope)
        self.assertFalse(self.top.annotation_block.can_see_class_scope)
        self.assertFalse(self.find(self.top, "f").can_see_class_scope)


class ASTInputTests(unittest.TestCase):
    maxDiff = None

    def dump(self, table):
        return (table.get_name(), table.get_type(), table.get_lineno(),
                [repr(symbol) for symbol in table.get_symbols()],
                [self.dump(child) for child in table.get_children()])

    def test_exec(self):
        top = symtable.symtable(ast.parse(TEST_CODE), "?", "exec")
        self.assertIsNotNone(find_block(top, "Mine"))

    def test_eval(self):
        table = symtable.symtable(ast.parse("a + b", mode="eval"), "?", "eval")
        self.assertEqual(sorted(table.get_identifiers()), ["a", "b"])

    def test_single(self):
        table = symtable.symtable(ast.parse("x = 1", mode="single"),
                                  "?", "single")
        self.assertIn("x", table.get_identifiers())

    def test_same_result_as_string(self):
        cases = [
            (TEST_CODE, "exec"),
            ("from __future__ import annotations\n"
             "def f(x: int) -> int: return x\n", "exec"),
            ("[x*y for x in a]", "eval"),
            ("def f(): pass\n", "single"),
        ]
        for source, mode in cases:
            with self.subTest(source=source, mode=mode):
                from_str = symtable.symtable(source, "?", mode)
                from_ast = symtable.symtable(ast.parse(source, mode=mode),
                                             "?", mode)
                self.assertEqual(self.dump(from_ast), self.dump(from_str))

    def test_synthesized_ast(self):
        # An AST created programmatically, without any source.
        node = ast.Module(body=[
            ast.FunctionDef(
                name="f",
                args=ast.arguments(args=[ast.arg(arg="x")]),
                body=[ast.Return(ast.Name("x", ast.Load()))])])
        ast.fix_missing_locations(node)
        top = symtable.symtable(node, "?", "exec")
        f = find_block(top, "f")
        self.assertTrue(f.lookup("x").is_parameter())

    def test_mode_mismatch(self):
        tree = ast.parse("x = 1")
        for mode in ("eval", "single"):
            with self.subTest(mode=mode):
                with self.assertRaises(TypeError):
                    symtable.symtable(tree, "?", mode)
        with self.assertRaises(TypeError):
            symtable.symtable(ast.parse("x", mode="eval"), "?", "exec")

    def test_invalid_ast(self):
        node = ast.Expression(ast.Name("x", ast.Store()))
        ast.fix_missing_locations(node)
        with self.assertRaises(ValueError):
            symtable.symtable(node, "?", "eval")

    def test_misplaced_future_import(self):
        # The parser does not enforce the placement of future imports in
        # an existing AST; the symbol table construction does.
        tree = ast.parse("x = 1\nfrom __future__ import annotations\n")
        with self.assertRaises(SyntaxError):
            symtable.symtable(tree, "?", "exec")


class CommandLineTest(unittest.TestCase):
    maxDiff = None

    def test_file(self):
        filename = os_helper.TESTFN
        self.addCleanup(os_helper.unlink, filename)
        with open(filename, 'w') as f:
            f.write(TEST_CODE)
        with support.captured_stdout() as stdout:
            symtable.main([filename])
        out = stdout.getvalue()
        self.assertIn('\n\n', out)
        self.assertNotIn('\n\n\n', out)
        lines = out.splitlines()
        self.assertIn(f"symbol table for module from file {filename!r}:", lines)
        self.assertIn("    local symbol 'glob': def_local", lines)
        self.assertIn("        global_implicit symbol 'glob': use", lines)
        self.assertIn("    local symbol 'spam': def_local", lines)
        self.assertIn("    symbol table for function 'spam':", lines)

    def test_stdin(self):
        with support.captured_stdin() as stdin:
            stdin.write(TEST_CODE)
            stdin.seek(0)
            with support.captured_stdout() as stdout:
                symtable.main([])
            out = stdout.getvalue()
            stdin.seek(0)
            with support.captured_stdout() as stdout:
                symtable.main(['-'])
            self.assertEqual(stdout.getvalue(), out)
        lines = out.splitlines()
        self.assertIn("symbol table for module from file '<stdin>':", lines)


if __name__ == '__main__':
    unittest.main()
