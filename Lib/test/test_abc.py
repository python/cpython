# Copyright 2007 Google, Inc. All Rights Reserved.
# Licensed to PSF under a Contributor Agreement.

# Note: each test is run with Python and C versions of ABCMeta. Except for
# test_ABC_helper(), which assures that abc.ABC is an instance of abc.ABCMeta.

"""Unit tests for abc.py."""

import unittest
import weakref

import abc
import _py_abc
from inspect import isabstract
from test.support import gc_collect, warnings_helper

def test_factory(abc_ABCMeta, abc_get_cache_token):
    class TestLegacyAPI(unittest.TestCase):

        def test_abstractproperty_basics(self):
            with self.assertWarnsRegex(
                DeprecationWarning,
                'abstractproperty',
            ):
                @abc.abstractproperty
                def foo(self): pass

            self.assertTrue(foo.__isabstractmethod__)
            def bar(self): pass
            self.assertNotHasAttr(bar, "__isabstractmethod__")

            with self.assertWarnsRegex(
                DeprecationWarning,
                'abstractproperty',
            ):
                class C(metaclass=abc_ABCMeta):
                    @abc.abstractproperty
                    def foo(self): return 3
            self.assertRaises(TypeError, C)
            class D(C):
                @property
                def foo(self): return super().foo
            self.assertEqual(D().foo, 3)
            self.assertFalse(getattr(D.foo, "__isabstractmethod__", False))

        def test_abstractclassmethod_basics(self):
            with self.assertWarnsRegex(
                DeprecationWarning,
                'abstractclassmethod',
            ):
                @abc.abstractclassmethod
                def foo(cls): pass

            self.assertTrue(foo.__isabstractmethod__)
            @classmethod
            def bar(cls): pass
            self.assertFalse(getattr(bar, "__isabstractmethod__", False))

            with self.assertWarnsRegex(
                DeprecationWarning,
                'abstractclassmethod',
            ):
                class C(metaclass=abc_ABCMeta):
                    @abc.abstractclassmethod
                    def foo(cls): return cls.__name__

            self.assertRaises(TypeError, C)
            class D(C):
                @classmethod
                def foo(cls): return super().foo()
            self.assertEqual(D.foo(), 'D')
            self.assertEqual(D().foo(), 'D')

        def test_abstractstaticmethod_basics(self):
            with self.assertWarnsRegex(
                DeprecationWarning,
                'abstractstaticmethod',
            ):
                @abc.abstractstaticmethod
                def foo(): pass

            self.assertTrue(foo.__isabstractmethod__)
            @staticmethod
            def bar(): pass
            self.assertFalse(getattr(bar, "__isabstractmethod__", False))

            with self.assertWarnsRegex(
                DeprecationWarning,
                'abstractstaticmethod',
            ):
                class C(metaclass=abc_ABCMeta):
                    @abc.abstractstaticmethod
                    def foo(): return 3

            self.assertRaises(TypeError, C)
            class D(C):
                @staticmethod
                def foo(): return 4
            self.assertEqual(D.foo(), 4)
            self.assertEqual(D().foo(), 4)


    class TestABC(unittest.TestCase):

        def test_ABC_helper(self):
            # create an ABC using the helper class and perform basic checks
            class C(abc.ABC):
                @classmethod
                @abc.abstractmethod
                def foo(cls): return cls.__name__
            self.assertEqual(type(C), abc.ABCMeta)
            self.assertRaises(TypeError, C)
            class D(C):
                @classmethod
                def foo(cls): return super().foo()
            self.assertEqual(D.foo(), 'D')

        def test_abstractmethod_basics(self):
            @abc.abstractmethod
            def foo(self): pass
            self.assertTrue(foo.__isabstractmethod__)
            def bar(self): pass
            self.assertNotHasAttr(bar, "__isabstractmethod__")

        def test_abstractproperty_basics(self):
            @property
            @abc.abstractmethod
            def foo(self): pass
            self.assertTrue(foo.__isabstractmethod__)
            def bar(self): pass
            self.assertFalse(getattr(bar, "__isabstractmethod__", False))

            class C(metaclass=abc_ABCMeta):
                @property
                @abc.abstractmethod
                def foo(self): return 3
            self.assertRaises(TypeError, C)
            class D(C):
                @C.foo.getter
                def foo(self): return super().foo
            self.assertEqual(D().foo, 3)

        def test_abstractclassmethod_basics(self):
            @classmethod
            @abc.abstractmethod
            def foo(cls): pass
            self.assertTrue(foo.__isabstractmethod__)
            @classmethod
            def bar(cls): pass
            self.assertFalse(getattr(bar, "__isabstractmethod__", False))

            class C(metaclass=abc_ABCMeta):
                @classmethod
                @abc.abstractmethod
                def foo(cls): return cls.__name__
            self.assertRaises(TypeError, C)
            class D(C):
                @classmethod
                def foo(cls): return super().foo()
            self.assertEqual(D.foo(), 'D')
            self.assertEqual(D().foo(), 'D')

        def test_abstractstaticmethod_basics(self):
            @staticmethod
            @abc.abstractmethod
            def foo(): pass
            self.assertTrue(foo.__isabstractmethod__)
            @staticmethod
            def bar(): pass
            self.assertFalse(getattr(bar, "__isabstractmethod__", False))

            class C(metaclass=abc_ABCMeta):
                @staticmethod
                @abc.abstractmethod
                def foo(): return 3
            self.assertRaises(TypeError, C)
            class D(C):
                @staticmethod
                def foo(): return 4
            self.assertEqual(D.foo(), 4)
            self.assertEqual(D().foo(), 4)

        def test_object_new_with_one_abstractmethod(self):
            class C(metaclass=abc_ABCMeta):
                @abc.abstractmethod
                def method_one(self):
                    pass
            msg = r"class .*\.C without an implementation for abstract method 'method_one'"
            self.assertRaisesRegex(TypeError, msg, C)

        def test_object_new_with_many_abstractmethods(self):
            class C(metaclass=abc_ABCMeta):
                @abc.abstractmethod
                def method_one(self):
                    pass
                @abc.abstractmethod
                def method_two(self):
                    pass
            msg = r"class .*\.C without an implementation for abstract methods 'method_one', 'method_two'"
            self.assertRaisesRegex(TypeError, msg, C)

        @warnings_helper.ignore_warnings(category=DeprecationWarning)
        def test_abstractmethod_integration(self):
            for abstractthing in [abc.abstractmethod, abc.abstractproperty,
                                  abc.abstractclassmethod,
                                  abc.abstractstaticmethod]:
                class C(metaclass=abc_ABCMeta):
                    @abstractthing
                    def foo(self): pass  # abstract
                    def bar(self): pass  # concrete
                self.assertEqual(C.__abstractmethods__, {"foo"})
                self.assertRaises(TypeError, C)  # because foo is abstract
                self.assertTrue(isabstract(C))
                class D(C):
                    def bar(self): pass  # concrete override of concrete
                self.assertEqual(D.__abstractmethods__, {"foo"})
                self.assertRaises(TypeError, D)  # because foo is still abstract
                self.assertTrue(isabstract(D))
                class E(D):
                    def foo(self): pass
                self.assertEqual(E.__abstractmethods__, set())
                E()  # now foo is concrete, too
                self.assertFalse(isabstract(E))
                class F(E):
                    @abstractthing
                    def bar(self): pass  # abstract override of concrete
                self.assertEqual(F.__abstractmethods__, {"bar"})
                self.assertRaises(TypeError, F)  # because bar is abstract now
                self.assertTrue(isabstract(F))

        def test_descriptors_with_abstractmethod(self):
            class C(metaclass=abc_ABCMeta):
                @property
                @abc.abstractmethod
                def foo(self): return 3
                @foo.setter
                @abc.abstractmethod
                def foo(self, val): pass
            self.assertRaises(TypeError, C)
            class D(C):
                @C.foo.getter
                def foo(self): return super().foo
            self.assertRaises(TypeError, D)
            class E(D):
                @D.foo.setter
                def foo(self, val): pass
            self.assertEqual(E().foo, 3)
            # check that the property's __isabstractmethod__ descriptor does the
            # right thing when presented with a value that fails truth testing:
            class NotBool(object):
                def __bool__(self):
                    raise ValueError()
                __len__ = __bool__
            with self.assertRaises(ValueError):
                class F(C):
                    def bar(self):
                        pass
                    bar.__isabstractmethod__ = NotBool()
                    foo = property(bar)


        def test_customdescriptors_with_abstractmethod(self):
            class Descriptor:
                def __init__(self, fget, fset=None):
                    self._fget = fget
                    self._fset = fset
                def getter(self, callable):
                    return Descriptor(callable, self._fget)
                def setter(self, callable):
                    return Descriptor(self._fget, callable)
                @property
                def __isabstractmethod__(self):
                    return (getattr(self._fget, '__isabstractmethod__', False)
                            or getattr(self._fset, '__isabstractmethod__', False))
            class C(metaclass=abc_ABCMeta):
                @Descriptor
                @abc.abstractmethod
                def foo(self): return 3
                @foo.setter
                @abc.abstractmethod
                def foo(self, val): pass
            self.assertRaises(TypeError, C)
            class D(C):
                @C.foo.getter
                def foo(self): return super().foo
            self.assertRaises(TypeError, D)
            class E(D):
                @D.foo.setter
                def foo(self, val): pass
            self.assertFalse(E.foo.__isabstractmethod__)

        def test_metaclass_abc(self):
            # Metaclasses can be ABCs, too.
            class A(metaclass=abc_ABCMeta):
                @abc.abstractmethod
                def x(self):
                    pass
            self.assertEqual(A.__abstractmethods__, {"x"})
            class meta(type, A):
                def x(self):
                    return 1
            class C(metaclass=meta):
                pass

        def test_registration_basics(self):
            class A(metaclass=abc_ABCMeta):
                pass
            class B(object):
                pass
            b = B()
            self.assertNotIsSubclass(B, A)
            self.assertNotIsSubclass(B, (A,))
            self.assertNotIsInstance(b, A)
            self.assertNotIsInstance(b, (A,))
            B1 = A.register(B)
            self.assertIsSubclass(B, A)
            self.assertIsSubclass(B, (A,))
            self.assertIsInstance(b, A)
            self.assertIsInstance(b, (A,))
            self.assertIs(B1, B)
            class C(B):
                pass
            c = C()
            self.assertIsSubclass(C, A)
            self.assertIsSubclass(C, (A,))
            self.assertIsInstance(c, A)
            self.assertIsInstance(c, (A,))

        def test_register_as_class_deco(self):
            class A(metaclass=abc_ABCMeta):
                pass
            @A.register
            class B(object):
                pass
            b = B()
            self.assertIsSubclass(B, A)
            self.assertIsSubclass(B, (A,))
            self.assertIsInstance(b, A)
            self.assertIsInstance(b, (A,))
            @A.register
            class C(B):
                pass
            c = C()
            self.assertIsSubclass(C, A)
            self.assertIsSubclass(C, (A,))
            self.assertIsInstance(c, A)
            self.assertIsInstance(c, (A,))
            self.assertIs(C, A.register(C))

        def test_isinstance_invalidation(self):
            class A(metaclass=abc_ABCMeta):
                pass
            class B:
                pass
            b = B()
            self.assertNotIsInstance(b, A)
            self.assertNotIsInstance(b, (A,))
            token_old = abc_get_cache_token()
            A.register(B)
            token_new = abc_get_cache_token()
            self.assertGreater(token_new, token_old)
            self.assertIsInstance(b, A)
            self.assertIsInstance(b, (A,))

        def test_registration_builtins(self):
            class A(metaclass=abc_ABCMeta):
                pass
            A.register(int)
            self.assertIsInstance(42, A)
            self.assertIsInstance(42, (A,))
            self.assertIsSubclass(int, A)
            self.assertIsSubclass(int, (A,))
            class B(A):
                pass
            B.register(str)
            class C(str): pass
            self.assertIsInstance("", A)
            self.assertIsInstance("", (A,))
            self.assertIsSubclass(str, A)
            self.assertIsSubclass(str, (A,))
            self.assertIsSubclass(C, A)
            self.assertIsSubclass(C, (A,))

        def test_instancecheck_class_changes_in_subclasscheck(self):
            class Original:
                def __getattribute__(self, name):
                    if name == '__class__':
                        return int
                    return object.__getattribute__(self, name)

            class Replacement:
                pass

            instance = Original()
            original = weakref.ref(Original)
            del Original

            class Meta(abc_ABCMeta):
                def __subclasscheck__(cls, candidate):
                    if candidate is int:
                        instance.__class__ = Replacement
                        gc_collect()
                        self.assertIsNotNone(original())
                    return False

            class Interface(metaclass=Meta):
                pass

            self.assertNotIsInstance(instance, Interface)

        def test_instancecheck_no_class(self):
            # gh-153772: __instancecheck__ must fall back to type(instance)
            # when the instance has no __class__, matching isinstance().
            class NoClass:
                def __getattribute__(self, name):
                    if name == "__class__":
                        raise AttributeError(name)
                    return super().__getattribute__(name)

            class A(metaclass=abc_ABCMeta):
                pass

            obj = NoClass()
            # Must return False rather than propagating the AttributeError.
            self.assertNotIsInstance(obj, A)
            # Registering the actual type makes the fallback report a match.
            A.register(NoClass)
            self.assertIsInstance(obj, A)

        def test_unhashable_class(self):
            # gh-129589: the Python implementation must bypass its weak
            # sets for unhashable classes. The C caches key by identity.
            class UnhashableMeta(type):
                def __eq__(self, other):
                    return self is other

            class U(metaclass=UnhashableMeta):
                pass

            self.assertRaises(TypeError, hash, U)

            class A(metaclass=abc_ABCMeta):
                pass

            # Check with cold caches.
            self.assertNotIsSubclass(U, A)
            self.assertNotIsInstance(U(), A)
            # Repeat after caching a negative answer for a hashable class.
            class Plain:
                pass
            self.assertNotIsInstance(Plain(), A)
            self.assertNotIsSubclass(U, A)
            self.assertNotIsInstance(U(), A)

            # Check both answers from __subclasshook__.
            class B(metaclass=abc_ABCMeta):
                @classmethod
                def __subclasshook__(cls, subclass):
                    return True

            self.assertIsSubclass(U, B)
            self.assertIsInstance(U(), B)

            class C(metaclass=abc_ABCMeta):
                @classmethod
                def __subclasshook__(cls, subclass):
                    return False

            self.assertNotIsSubclass(U, C)
            self.assertNotIsInstance(U(), C)

            # Same for a real subclass of an ABC.
            class UnhashableABCMeta(abc_ABCMeta):
                def __eq__(self, other):
                    return self is other

            class D(A, metaclass=UnhashableABCMeta):
                pass

            self.assertRaises(TypeError, hash, D)
            self.assertIsSubclass(D, A)
            self.assertIsInstance(D(), A)

        def test_unhashable_class_recursive_walk(self):
            # gh-129589: same for an answer found by the recursive walk over
            # __subclasses__(), which caches the result on the outer ABC too.
            class UnhashableMeta(type):
                def __eq__(self, other):
                    return self is other

            class Base(metaclass=abc_ABCMeta):
                pass

            class Derived(Base):
                pass

            class Mixin:
                pass

            Derived.register(Mixin)

            class U(Mixin, metaclass=UnhashableMeta):
                pass

            self.assertRaises(TypeError, hash, U)
            self.assertIsSubclass(U, Base)
            self.assertIsInstance(U(), Base)

        def test_unhashable_class_broken_hash(self):
            # gh-129589: a class is unhashable whenever hashing it fails, not
            # only when its metaclass sets __hash__ to None.  The caches are
            # bypassed in those cases too, rather than letting an error about
            # weak references escape from the check.
            class RaisingHashMeta(type):
                def __hash__(cls):
                    raise TypeError('no hash for you')

            class NotCallableHashMeta(type):
                __hash__ = 42

            for meta in (RaisingHashMeta, NotCallableHashMeta):
                with self.subTest(metaclass=meta.__name__):
                    class U(metaclass=meta):
                        pass

                    self.assertRaises(TypeError, hash, U)

                    class A(metaclass=abc_ABCMeta):
                        pass

                    self.assertNotIsSubclass(U, A)
                    self.assertNotIsInstance(U(), A)
                    self.assertNotIsSubclass(U, A)

                    class B(metaclass=abc_ABCMeta):
                        @classmethod
                        def __subclasshook__(cls, subclass):
                            return True

                    self.assertIsSubclass(U, B)
                    self.assertIsInstance(U(), B)

        def test_unhashable_class_registry(self):
            # gh-129589: the registry is not a cache, so unlike the caches it
            # cannot silently skip an unhashable class.
            class UnhashableMeta(type):
                def __eq__(self, other):
                    return self is other

            class U(metaclass=UnhashableMeta):
                pass

            class A(metaclass=abc_ABCMeta):
                pass

            if abc_ABCMeta is _py_abc.ABCMeta:
                self.assertRaises(TypeError, A.register, U)
                self.assertNotIsSubclass(U, A)
            else:
                A.register(U)
                self.assertIsSubclass(U, A)

            # Registering a hashable base still makes the unhashable class a
            # virtual subclass.
            class Base:
                pass

            class Derived(Base, metaclass=UnhashableMeta):
                pass

            A.register(Base)
            self.assertIsSubclass(Derived, A)
            self.assertIsInstance(Derived(), A)

        def test_registration_edge_cases(self):
            class A(metaclass=abc_ABCMeta):
                pass
            A.register(A)  # should pass silently
            class A1(A):
                pass
            self.assertRaises(RuntimeError, A1.register, A)  # cycles not allowed
            class B(object):
                pass
            A1.register(B)  # ok
            A1.register(B)  # should pass silently
            class C(A):
                pass
            A.register(C)  # should pass silently
            self.assertRaises(RuntimeError, C.register, A)  # cycles not allowed
            C.register(B)  # ok

        def test_register_non_class(self):
            class A(metaclass=abc_ABCMeta):
                pass
            self.assertRaisesRegex(TypeError, "Can only register classes",
                                   A.register, 4)

        def test_registration_transitiveness(self):
            class A(metaclass=abc_ABCMeta):
                pass
            self.assertIsSubclass(A, A)
            self.assertIsSubclass(A, (A,))
            class B(metaclass=abc_ABCMeta):
                pass
            self.assertNotIsSubclass(A, B)
            self.assertNotIsSubclass(A, (B,))
            self.assertNotIsSubclass(B, A)
            self.assertNotIsSubclass(B, (A,))
            class C(metaclass=abc_ABCMeta):
                pass
            A.register(B)
            class B1(B):
                pass
            self.assertIsSubclass(B1, A)
            self.assertIsSubclass(B1, (A,))
            class C1(C):
                pass
            B1.register(C1)
            self.assertNotIsSubclass(C, B)
            self.assertNotIsSubclass(C, (B,))
            self.assertNotIsSubclass(C, B1)
            self.assertNotIsSubclass(C, (B1,))
            self.assertIsSubclass(C1, A)
            self.assertIsSubclass(C1, (A,))
            self.assertIsSubclass(C1, B)
            self.assertIsSubclass(C1, (B,))
            self.assertIsSubclass(C1, B1)
            self.assertIsSubclass(C1, (B1,))
            C1.register(int)
            class MyInt(int):
                pass
            self.assertIsSubclass(MyInt, A)
            self.assertIsSubclass(MyInt, (A,))
            self.assertIsInstance(42, A)
            self.assertIsInstance(42, (A,))

        def test_issubclass_bad_arguments(self):
            class A(metaclass=abc_ABCMeta):
                pass

            with self.assertRaises(TypeError):
                issubclass({}, A)  # unhashable

            with self.assertRaises(TypeError):
                issubclass(42, A)  # No __mro__

            # Python version supports any iterable as __mro__.
            # But it's implementation detail and don't emulate it in C version.
            class C:
                __mro__ = 42  # __mro__ is not tuple

            with self.assertRaises(TypeError):
                issubclass(C(), A)

            # bpo-34441: Check that issubclass() doesn't crash on bogus
            # classes.
            bogus_subclasses = [
                None,
                lambda x: [],
                lambda: 42,
                lambda: [42],
            ]

            for i, func in enumerate(bogus_subclasses):
                class S(metaclass=abc_ABCMeta):
                    __subclasses__ = func

                with self.subTest(i=i):
                    with self.assertRaises(TypeError):
                        issubclass(int, S)

            # Also check that issubclass() propagates exceptions raised by
            # __subclasses__.
            class CustomError(Exception): ...
            exc_msg = "exception from __subclasses__"

            def raise_exc():
                raise CustomError(exc_msg)

            class S(metaclass=abc_ABCMeta):
                __subclasses__ = raise_exc

            with self.assertRaisesRegex(CustomError, exc_msg):
                issubclass(int, S)

        def test_subclasshook(self):
            class A(metaclass=abc.ABCMeta):
                @classmethod
                def __subclasshook__(cls, C):
                    if cls is A:
                        return 'foo' in C.__dict__
                    return NotImplemented
            self.assertNotIsSubclass(A, A)
            self.assertNotIsSubclass(A, (A,))
            class B:
                foo = 42
            self.assertIsSubclass(B, A)
            self.assertIsSubclass(B, (A,))
            class C:
                spam = 42
            self.assertNotIsSubclass(C, A)
            self.assertNotIsSubclass(C, (A,))

        def test_subclasshook_of_subclass(self):
            # The hook of a subclass of an ABC applies to the ABC too.
            class A(metaclass=abc_ABCMeta):
                pass
            class B(A):
                @classmethod
                def __subclasshook__(cls, C):
                    if cls is B:
                        return 'foo' in C.__dict__
                    return NotImplemented
            class C:
                foo = 42
            class D:
                spam = 42
            self.assertIsSubclass(C, A)
            self.assertIsSubclass(C, B)
            self.assertNotIsSubclass(D, A)
            self.assertNotIsSubclass(D, B)
            self.assertIsInstance(C(), A)
            self.assertNotIsInstance(D(), A)

        def test_subclasscheck_of_subclass_metaclass(self):
            # A __subclasscheck__ override on the metaclass of a subclass
            # is honoured when walking the subclass tree of an ABC.
            class Meta(abc_ABCMeta):
                def __subclasscheck__(cls, subclass):
                    if subclass is int:
                        return True
                    return super().__subclasscheck__(subclass)
            class A(metaclass=abc_ABCMeta):
                pass
            class B(A, metaclass=Meta):
                pass
            self.assertIsSubclass(int, B)
            self.assertIsSubclass(int, A)
            self.assertNotIsSubclass(str, A)
            self.assertIsInstance(1, A)
            self.assertNotIsInstance('', A)

        def test_subclasses_override_of_subclass(self):
            # A __subclasses__ override in a subclass is honoured.
            class Other:
                pass
            class A(metaclass=abc_ABCMeta):
                pass
            class B(A):
                @classmethod
                def __subclasses__(cls):
                    return [Other]
            self.assertIsSubclass(Other, B)
            self.assertIsSubclass(Other, A)
            self.assertNotIsSubclass(int, A)

        def test_registration_in_subclass_tree(self):
            class A(metaclass=abc_ABCMeta):
                pass
            class B(A):
                pass
            class C(B):
                pass
            class D:
                pass
            class E(D):
                pass
            self.assertNotIsSubclass(E, A)
            C.register(D)
            self.assertIsSubclass(D, C)
            self.assertIsSubclass(D, B)
            self.assertIsSubclass(D, A)
            self.assertIsSubclass(E, A)
            self.assertIsInstance(E(), A)
            self.assertNotIsSubclass(int, A)

        def test_instancecheck_class_attribute(self):
            class A(metaclass=abc_ABCMeta):
                pass
            class B(A):
                pass
            class ClassProperty:
                @property
                def __class__(self):
                    return B
            class GetAttribute:
                def __getattribute__(self, name):
                    if name == '__class__':
                        return B
                    return object.__getattribute__(self, name)
            class ClassAttributeNotAType:
                __class__ = 42
            self.assertIsInstance(ClassProperty(), A)
            self.assertIsInstance(GetAttribute(), A)
            self.assertNotIsInstance(ClassProperty(), int)
            with self.assertRaises(TypeError):
                isinstance(ClassAttributeNotAType(), A)

        def test_cache_with_transient_classes(self):
            # Classes come and go, and their addresses get reused; the
            # caches must never confuse a dead class with a new one.
            import gc
            class A(metaclass=abc_ABCMeta):
                pass
            for i in range(50):
                class Sub(A):
                    pass
                class NotSub:
                    pass
                self.assertIsSubclass(Sub, A)
                self.assertNotIsSubclass(NotSub, A)
                self.assertIsInstance(Sub(), A)
                self.assertNotIsInstance(NotSub(), A)
                A.register(NotSub)
                self.assertIsSubclass(NotSub, A)
                del Sub, NotSub
                gc.collect()

        def test_negative_cache_not_populated_in_subclass_tree(self):
            # gh-92810: checking a class against an ABC must not add it to
            # the negative cache of every subclass of that ABC.
            if abc_ABCMeta is not abc.ABCMeta:
                self.skipTest('C implementation only')
            try:
                from _abc import _get_dump
            except ImportError:
                self.skipTest('C implementation only')
            class A(metaclass=abc_ABCMeta):
                pass
            subclasses = [type(f'B{i}', (A,), {}) for i in range(10)]
            class C:
                pass
            self.assertNotIsSubclass(C, A)
            self.assertEqual(len(_get_dump(A)[2]), 1)
            for B in subclasses:
                self.assertEqual(_get_dump(B)[2], set())
            # Results are cached at the top level only.
            self.assertNotIsSubclass(C, A)
            self.assertNotIsSubclass(C, subclasses[0])
            self.assertEqual(len(_get_dump(subclasses[0])[2]), 1)

        def test_all_new_methods_are_called(self):
            class A(metaclass=abc_ABCMeta):
                pass
            class B(object):
                counter = 0
                def __new__(cls):
                    B.counter += 1
                    return super().__new__(cls)
            class C(A, B):
                pass
            self.assertEqual(B.counter, 0)
            C()
            self.assertEqual(B.counter, 1)

        def test_ABC_has___slots__(self):
            self.assertHasAttr(abc.ABC, '__slots__')

        def test_tricky_new_works(self):
            def with_metaclass(meta, *bases):
                class metaclass(type):
                    def __new__(cls, name, this_bases, d):
                        return meta(name, bases, d)
                return type.__new__(metaclass, 'temporary_class', (), {})
            class A: ...
            class B: ...
            class C(with_metaclass(abc_ABCMeta, A, B)):
                pass
            self.assertEqual(C.__class__, abc_ABCMeta)

        def test_update_del(self):
            class A(metaclass=abc_ABCMeta):
                @abc.abstractmethod
                def foo(self):
                    pass

            del A.foo
            self.assertEqual(A.__abstractmethods__, {'foo'})
            self.assertNotHasAttr(A, 'foo')

            abc.update_abstractmethods(A)

            self.assertEqual(A.__abstractmethods__, set())
            A()


        def test_update_new_abstractmethods(self):
            class A(metaclass=abc_ABCMeta):
                @abc.abstractmethod
                def bar(self):
                    pass

            @abc.abstractmethod
            def updated_foo(self):
                pass

            A.foo = updated_foo
            abc.update_abstractmethods(A)
            self.assertEqual(A.__abstractmethods__, {'foo', 'bar'})
            msg = r"class .*\.A without an implementation for abstract methods 'bar', 'foo'"
            self.assertRaisesRegex(TypeError, msg, A)

        def test_update_implementation(self):
            class A(metaclass=abc_ABCMeta):
                @abc.abstractmethod
                def foo(self):
                    pass

            class B(A):
                pass

            msg = r"class .*\.B without an implementation for abstract method 'foo'"
            self.assertRaisesRegex(TypeError, msg, B)
            self.assertEqual(B.__abstractmethods__, {'foo'})

            B.foo = lambda self: None

            abc.update_abstractmethods(B)

            B()
            self.assertEqual(B.__abstractmethods__, set())

        def test_update_as_decorator(self):
            class A(metaclass=abc_ABCMeta):
                @abc.abstractmethod
                def foo(self):
                    pass

            def class_decorator(cls):
                cls.foo = lambda self: None
                return cls

            @abc.update_abstractmethods
            @class_decorator
            class B(A):
                pass

            B()
            self.assertEqual(B.__abstractmethods__, set())

        def test_update_non_abc(self):
            class A:
                pass

            @abc.abstractmethod
            def updated_foo(self):
                pass

            A.foo = updated_foo
            abc.update_abstractmethods(A)
            A()
            self.assertNotHasAttr(A, '__abstractmethods__')

        def test_update_del_implementation(self):
            class A(metaclass=abc_ABCMeta):
                @abc.abstractmethod
                def foo(self):
                    pass

            class B(A):
                def foo(self):
                    pass

            B()

            del B.foo

            abc.update_abstractmethods(B)

            msg = r"class .*\.B without an implementation for abstract method 'foo'"
            self.assertRaisesRegex(TypeError, msg, B)

        def test_update_layered_implementation(self):
            class A(metaclass=abc_ABCMeta):
                @abc.abstractmethod
                def foo(self):
                    pass

            class B(A):
                pass

            class C(B):
                def foo(self):
                    pass

            C()

            del C.foo

            abc.update_abstractmethods(C)

            msg = r"class .*\.C without an implementation for abstract method 'foo'"
            self.assertRaisesRegex(TypeError, msg, C)

        def test_update_multi_inheritance(self):
            class A(metaclass=abc_ABCMeta):
                @abc.abstractmethod
                def foo(self):
                    pass

            class B(metaclass=abc_ABCMeta):
                def foo(self):
                    pass

            class C(B, A):
                @abc.abstractmethod
                def foo(self):
                    pass

            self.assertEqual(C.__abstractmethods__, {'foo'})

            del C.foo

            abc.update_abstractmethods(C)

            self.assertEqual(C.__abstractmethods__, set())

            C()


    class TestABCWithInitSubclass(unittest.TestCase):
        def test_works_with_init_subclass(self):
            class abc_ABC(metaclass=abc_ABCMeta):
                __slots__ = ()
            saved_kwargs = {}
            class ReceivesClassKwargs:
                def __init_subclass__(cls, **kwargs):
                    super().__init_subclass__()
                    saved_kwargs.update(kwargs)
            class Receiver(ReceivesClassKwargs, abc_ABC, x=1, y=2, z=3):
                pass
            self.assertEqual(saved_kwargs, dict(x=1, y=2, z=3))

        def test_positional_only_and_kwonlyargs_with_init_subclass(self):
            saved_kwargs = {}

            class A:
                def __init_subclass__(cls, **kwargs):
                    super().__init_subclass__()
                    saved_kwargs.update(kwargs)

            class B(A, metaclass=abc_ABCMeta, name="test"):
                pass
            self.assertEqual(saved_kwargs, dict(name="test"))


    class TestAbstractClassErrorMessage(unittest.TestCase):

        class MyAbstractClass(metaclass=abc_ABCMeta):
            @abc.abstractmethod
            def my_method(self):
                pass

        def test_error_contains_class_name(self):
            with self.assertRaises(TypeError) as cm:
                self.MyAbstractClass()
            self.assertIn("MyAbstractClass", str(cm.exception))

        def test_error_contains_module_when_not_main(self):
            original_module = self.MyAbstractClass.__module__

            try:
                self.MyAbstractClass.__module__ = "test_module"

                with self.assertRaises(TypeError) as cm:
                    self.MyAbstractClass()

                self.assertRegex(str(cm.exception), r"test_module\..*\.MyAbstractClass")
            finally:
                self.MyAbstractClass.__module__ = original_module

        def test_error_without_module_when_main(self):
            original_module = self.MyAbstractClass.__module__

            try:
                self.MyAbstractClass.__module__ = "__main__"

                with self.assertRaises(TypeError) as cm:
                    self.MyAbstractClass()

                self.assertRegex(str(cm.exception), r"MyAbstractClass")
                self.assertNotRegex(str(cm.exception), r"__main__\.")
            finally:
                self.MyAbstractClass.__module__ = original_module

    return TestLegacyAPI, TestABC, TestABCWithInitSubclass, TestAbstractClassErrorMessage

TestLegacyAPI_Py, TestABC_Py, TestABCWithInitSubclass_Py, TestAbstractClassErrorMessage_Py = test_factory(_py_abc.ABCMeta,
                                                                                                         _py_abc.get_cache_token)
TestLegacyAPI_C, TestABC_C, TestABCWithInitSubclass_C, TestAbstractClassErrorMessage_C = test_factory(abc.ABCMeta,
                                                                                                    abc.get_cache_token)

# gh-130095: The _py_abc tests are not thread-safe when run with
# `--parallel-threads`
TestLegacyAPI_Py.__unittest_thread_unsafe__ = True
TestABC_Py.__unittest_thread_unsafe__ = True
TestABCWithInitSubclass_Py.__unittest_thread_unsafe__ = True
TestAbstractClassErrorMessage_Py.__unittest_thread_unsafe__ = True

if __name__ == "__main__":
    unittest.main()
