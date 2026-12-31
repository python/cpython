import pickle
import textwrap
import types
import unittest
import weakref
from test.support import check_syntax_error, gc_collect, run_code
from test.support.script_helper import assert_python_ok
from test.typinganndata import mod_generics_cache

from typing import (
    Callable, TypeAliasType, TypeVar, TypeVarTuple, ParamSpec, Unpack, get_args,
)

type GlobalTypeAlias = int

def get_type_alias():
    type TypeAliasInFunc = str
    return TypeAliasInFunc

class TypeParamsInvalidTest(unittest.TestCase):
    def test_name_collisions(self):
        check_syntax_error(self, 'type TA1[A, **A] = None', "duplicate type parameter 'A'")
        check_syntax_error(self, 'type T[A, *A] = None', "duplicate type parameter 'A'")
        check_syntax_error(self, 'type T[*A, **A] = None', "duplicate type parameter 'A'")

    def test_name_non_collision_02(self):
        ns = run_code("""type TA1[A] = lambda A: A""")
        self.assertIsInstance(ns["TA1"], TypeAliasType)
        self.assertTrue(callable(ns["TA1"].__value__))
        self.assertEqual("arg", ns["TA1"].__value__("arg"))

    def test_name_non_collision_03(self):
        ns = run_code("""
            class Outer[A]:
                type TA1[A] = None
            """
        )
        outer_A, = ns["Outer"].__type_params__
        inner_A, = ns["Outer"].TA1.__type_params__
        self.assertIsNot(outer_A, inner_A)


class TypeParamsAccessTest(unittest.TestCase):
    def test_alias_access_01(self):
        ns = run_code("type TA1[A, B] = dict[A, B]")
        alias = ns["TA1"]
        self.assertIsInstance(alias, TypeAliasType)
        self.assertEqual(alias.__type_params__, get_args(alias.__value__))

    def test_alias_access_02(self):
        ns = run_code("""
            type TA1[A, B] = TA1[A, B] | int
            """
        )
        alias = ns["TA1"]
        self.assertIsInstance(alias, TypeAliasType)
        A, B = alias.__type_params__
        self.assertEqual(alias.__value__, alias[A, B] | int)

    def test_alias_access_03(self):
        ns = run_code("""
            class Outer[A]:
                def inner[B](self):
                    type TA1[C] = TA1[A, B] | int
                    return TA1
            """
        )
        cls = ns["Outer"]
        A, = cls.__type_params__
        B, = cls.inner.__type_params__
        alias = cls.inner(None)
        self.assertIsInstance(alias, TypeAliasType)
        alias2 = cls.inner(None)
        self.assertIsNot(alias, alias2)
        self.assertEqual(len(alias.__type_params__), 1)

        self.assertEqual(alias.__value__, alias[A, B] | int)


class TypeParamsAliasValueTest(unittest.TestCase):
    type TypeAliasInClass = dict

    def test_alias_value_01(self):
        type TA1 = int

        self.assertIsInstance(TA1, TypeAliasType)
        self.assertEqual(TA1.__value__, int)
        self.assertEqual(TA1.__parameters__, ())
        self.assertEqual(TA1.__type_params__, ())

        type TA2 = TA1 | str

        self.assertIsInstance(TA2, TypeAliasType)
        a, b = TA2.__value__.__args__
        self.assertEqual(a, TA1)
        self.assertEqual(b, str)
        self.assertEqual(TA2.__parameters__, ())
        self.assertEqual(TA2.__type_params__, ())

    def test_alias_value_02(self):
        class Parent[A]:
            type TA1[B] = dict[A, B]

        self.assertIsInstance(Parent.TA1, TypeAliasType)
        self.assertEqual(len(Parent.TA1.__parameters__), 1)
        self.assertEqual(len(Parent.__parameters__), 1)
        a, = Parent.__parameters__
        b, = Parent.TA1.__parameters__
        self.assertEqual(Parent.__type_params__, (a,))
        self.assertEqual(Parent.TA1.__type_params__, (b,))
        self.assertEqual(Parent.TA1.__value__, dict[a, b])

    def test_alias_value_03(self):
        def outer[A]():
            type TA1[B] = dict[A, B]
            return TA1

        o = outer()
        self.assertIsInstance(o, TypeAliasType)
        self.assertEqual(len(o.__parameters__), 1)
        self.assertEqual(len(outer.__type_params__), 1)
        b = o.__parameters__[0]
        self.assertEqual(o.__type_params__, (b,))

    def test_alias_value_04(self):
        def more_generic[T, *Ts, **P]():
            type TA[T2, *Ts2, **P2] = tuple[Callable[P, tuple[T, *Ts]], Callable[P2, tuple[T2, *Ts2]]]
            return TA

        alias = more_generic()
        self.assertIsInstance(alias, TypeAliasType)
        T2, Ts2, P2 = alias.__type_params__
        self.assertEqual(alias.__parameters__, (T2, *Ts2, P2))
        T, Ts, P = more_generic.__type_params__
        self.assertEqual(alias.__value__, tuple[Callable[P, tuple[T, *Ts]], Callable[P2, tuple[T2, *Ts2]]])

    def test_reentrant_value_does_not_leak(self):
        class Value:
            pass

        refs = []

        def compute():
            value = Value()
            refs.append(weakref.ref(value))
            if len(refs) == 1:
                Alias.__value__
            return value

        type Alias = compute()
        self.assertIs(Alias.__value__, refs[0]())
        gc_collect()
        self.assertIsNone(refs[1]())

    def test_subscripting(self):
        type NonGeneric = int
        type Generic[A] = dict[A, A]
        type VeryGeneric[T, *Ts, **P] = Callable[P, tuple[T, *Ts]]

        with self.assertRaises(TypeError):
            NonGeneric[int]

        specialized = Generic[int]
        self.assertIsInstance(specialized, types.GenericAlias)
        self.assertIs(specialized.__origin__, Generic)
        self.assertEqual(specialized.__args__, (int,))

        specialized2 = VeryGeneric[int, str, float, [bool, range]]
        self.assertIsInstance(specialized2, types.GenericAlias)
        self.assertIs(specialized2.__origin__, VeryGeneric)
        self.assertEqual(specialized2.__args__,
                         (int, str, float, (bool, range)))

    def test_paramspec_arguments(self):
        type Alias[**P, *Ts, **Q] = tuple[
            Callable[P, tuple[*Ts]], Callable[Q, int]
        ]
        self.assertEqual(get_args(Alias[[int], []]), ((int,), ()))
        self.assertEqual(get_args(Alias[[int], str, [float], [bytes]]),
                         ((int,), str, [float], (bytes,)))

        # Only lists passed to a ParamSpec are converted.
        type Ordinary[T] = list[T]
        self.assertEqual(Ordinary[[int]].__args__, ([int],))
        self.assertEqual(list[[int]].__args__, ([int],))
        type Variadic[*Ts] = tuple[*Ts]
        args = (int, [str], bytes)
        self.assertIs(Variadic[args].__args__, args)

    def test_paramspec_after_unpack(self):
        type Fixed[T, U, **P] = Callable[P, tuple[T, U]]
        type Tail[*Ts, T, **P] = Callable[P, tuple[*Ts, T]]
        type Prefix[T, U, *Ts, **P] = Callable[P, tuple[T, U, *Ts]]

        class Params(list):
            @property
            def __typing_unpacked_tuple_args__(self):
                raise AssertionError("unexpected lookup on ParamSpec list")

        self.assertIn(Prefix[*tuple[int, ...], [str]],
                      {Prefix[*tuple[int, ...], (str,)]})
        self.assertEqual(get_args(Prefix[*tuple[int, ...], [str], [bytes]]),
                         (*tuple[int, ...], [str], (bytes,)))
        for origin, unpack in (
            (Fixed, tuple[int, str]),
            (Fixed, tuple[*tuple[int, str]]),
            (Tail, tuple[int, str, bytes]),
            (Prefix, tuple[int, ...]),
            (Prefix, tuple[*tuple[int, ...]]),
        ):
            for arg in (*unpack, Unpack[unpack]):
                with self.subTest(origin=origin, arg=arg):
                    alias = origin[arg, Params([bytes])]
                    self.assertIs(get_args(alias)[0], arg)
                    self.assertEqual(get_args(alias), (arg, (bytes,)))
                    self.assertEqual({alias: 42}[origin[arg, (bytes,)]], 42)
                    self.assertEndsWith(repr(alias), ', [bytes]]')

    def test_paramspec_with_unbounded_unpack(self):
        type Both[**P, T, *Ts, U, **Q] = tuple[Callable[P, T], Callable[Q, U]]
        self.assertEqual(get_args(Both[[str], *tuple[int, ...], [bytes]]),
                         ((str,), *tuple[int, ...], (bytes,)))
        # Extra explicit arguments next to the unpack still belong to Ts.
        type Tail[*Ts, **P, T, U] = Callable[P, tuple[*Ts, T, U]]
        self.assertEqual(get_args(Tail[[str], *tuple[int, ...], bytes]),
                         ([str], *tuple[int, ...], bytes))
        type Fixed[T, **P] = Callable[P, T]
        self.assertEqual(get_args(Fixed[*tuple[int, ...], [str]]),
                         (*tuple[int, ...], (str,)))

    def test_paramspec_unpack_cache_order(self):
        type Alias[T, U, **P] = Callable[P, tuple[T, U]]

        class MyAlias(types.GenericAlias):
            pass

        class CustomAlias(types.GenericAlias):
            def __getattribute__(self, name):
                if name in ('__origin__', '__args__'):
                    raise AssertionError(f"unexpected lookup of {name}")
                return super().__getattribute__(name)

        for cls in (MyAlias, CustomAlias):
            for subclass_first in (True, False):
                with self.subTest(cls=cls, subclass_first=subclass_first):
                    # Use a fresh type for each pair of equal cache keys.
                    class T:
                        pass

                    base = tuple[T, str]
                    sub = cls(tuple, (T, str))
                    pair = (sub, base) if subclass_first else (base, sub)
                    for item in pair:
                        arg = Unpack[item]
                        alias = Alias[arg, [bytes]]
                        self.assertEqual(get_args(alias), (arg, (bytes,)))
                        self.assertEqual({alias: 42}[Alias[arg, (bytes,)]], 42)

    def test_paramspec_after_typing_reload(self):
        # Reloading typing registers new atexit callbacks and pickle handlers.
        assert_python_ok('-c', textwrap.dedent("""
            import importlib
            import typing

            type Alias[T, U, **P] = typing.Callable[P, tuple[T, U]]
            old = typing.Tuple[int, str], typing.Tuple[bytes, str]
            args = [typing.Unpack[tuple[int, str]], typing.Unpack[old[0]]]
            importlib.reload(typing)
            # Equal Tuple instances share an Unpack cache entry. Try both
            # insertion orders, using distinct keys for the two pairs.
            for first, second in ((old[0], typing.Tuple[int, str]),
                                  (typing.Tuple[bytes, str], old[1])):
                args.extend((typing.Unpack[first], typing.Unpack[second]))
            for arg in args:
                alias = Alias[arg, [bytes]]
                assert alias.__args__[-1] == (bytes,), alias
                assert repr(alias).endswith(', [bytes]]'), alias
                hash(alias)
        """))

    def test_paramspec_after_empty_unpacks(self):
        type Alias[T, **P] = Callable[P, T]
        empty = tuple[()]
        for _ in range(12):
            empty = tuple[*empty, *empty]
        alias = Alias[int, *empty, [bytes]]
        self.assertEqual(get_args(alias)[-1], (bytes,))

    def test_paramspec_unrelated_arguments(self):
        class Other:
            __typing_is_unpacked_typevartuple__ = False

            def _unpacked_tuple_args(self):
                raise AssertionError("unexpected lookup")

            __typing_unpacked_tuple_args__ = property(_unpacked_tuple_args)
            __typing_is_unpack__ = property(_unpacked_tuple_args)
            __typing_is_generic_alias__ = property(_unpacked_tuple_args)

        class Uninitialized(Other):
            __slots__ = ('__typing_is_unpack__',)

        type Alias[T, **P, *Ts] = Callable[P, tuple[T, *Ts]]
        type Lazy = Missing
        for arg in (Other(), Uninitialized(), Unpack[Other()],
                    Unpack[list[int]], *Lazy):
            alias = Alias[arg, [int], *tuple[str, bytes], arg]
            self.assertEqual(get_args(alias),
                             (arg, (int,), *tuple[str, bytes], arg))
            self.assertIn('[int]', repr(alias))

    def test_paramspec_repr(self):
        class Arg:
            def __getattr__(self, name):
                raise AssertionError(f"unexpected lookup of {name}")

            def __repr__(self):
                return "Arg()"

        class Meta(type):
            def __getattribute__(self, name):
                if name in ('__origin__', '__args__',
                            '__qualname__', '__module__'):
                    raise RuntimeError(f"unexpected lookup of {name}")
                return super().__getattribute__(name)

        class C(metaclass=Meta):
            pass

        type Alias[**P] = Callable[P, int]
        main = type('C', (), {'__module__': '__main__'})
        a = type('Result', (), {'__module__': 'a'})
        b = type('Result', (), {'__module__': 'b'})
        P, = Alias.__type_params__
        qualname = type.__getattribute__(C, '__qualname__')
        for alias in (Alias[[C]], Alias[(C,),], Alias[P][[C]]):
            self.assertEndsWith(repr(alias), f'Alias[[{__name__}.{qualname}]]')
        alias = Alias[[main, a, b, int, Arg()]]
        expected = 'Alias[[__main__.C, a.Result, b.Result, int, Arg()]]'
        self.assertEndsWith(repr(alias), expected)

    def test_paramspec_repr_missing_module(self):
        type Alias[**P] = Callable[P, int]
        C = eval("type('C', (), {})", {})
        alias = Alias[[C]]
        self.assertEndsWith(repr(alias), "Alias[[<class 'C'>]]")
        with self.assertRaises(TypeError) as cm:
            alias[int]
        self.assertEqual(str(cm.exception), f"{alias!r} is not a generic class")

    def test_paramspec_repr_type_alias(self):
        type Alias[**P] = Callable[P, int]
        # Formatting an alias must not evaluate its value.
        a = run_code("type Result = Missing", {"__name__": "app.a"})
        b = run_code("type Result = Missing", {"__name__": "app.b"})
        self.assertEndsWith(repr(Alias[[a["Result"], b["Result"]]]),
                            "Alias[[app.a.Result, app.b.Result]]")

    def test___name__(self):
        type TypeAliasLocal = GlobalTypeAlias

        self.assertEqual(GlobalTypeAlias.__name__, 'GlobalTypeAlias')
        self.assertEqual(get_type_alias().__name__, 'TypeAliasInFunc')
        self.assertEqual(self.TypeAliasInClass.__name__, 'TypeAliasInClass')
        self.assertEqual(TypeAliasLocal.__name__, 'TypeAliasLocal')

        with self.assertRaisesRegex(
            AttributeError,
            "readonly attribute",
        ):
            setattr(TypeAliasLocal, '__name__', 'TA')

    def test___qualname__(self):
        type TypeAliasLocal = GlobalTypeAlias

        self.assertEqual(GlobalTypeAlias.__qualname__,
                         'GlobalTypeAlias')
        self.assertEqual(get_type_alias().__qualname__,
                         'get_type_alias.<locals>.TypeAliasInFunc')
        self.assertEqual(self.TypeAliasInClass.__qualname__,
                         'TypeParamsAliasValueTest.TypeAliasInClass')
        self.assertEqual(TypeAliasLocal.__qualname__,
                         'TypeParamsAliasValueTest.test___qualname__.<locals>.TypeAliasLocal')

        with self.assertRaisesRegex(
            AttributeError,
            "readonly attribute",
        ):
            setattr(TypeAliasLocal, '__qualname__', 'TA')

    def test_repr(self):
        type Simple = int
        self.assertEqual(repr(Simple), Simple.__qualname__)

        type VeryGeneric[T, *Ts, **P] = Callable[P, tuple[T, *Ts]]
        self.assertEqual(repr(VeryGeneric), VeryGeneric.__qualname__)
        fullname = f"{VeryGeneric.__module__}.{VeryGeneric.__qualname__}"
        self.assertEqual(repr(VeryGeneric[int, bytes, str, [float, object]]),
                         f"{fullname}[int, bytes, str, [float, object]]")
        self.assertEqual(repr(VeryGeneric[int, []]),
                         f"{fullname}[int, []]")
        self.assertEqual(repr(VeryGeneric[int, [VeryGeneric[int], list[str]]]),
                         f"{fullname}[int, [{fullname}[int], list[str]]]")

    def test_recursive_repr(self):
        type Recursive = Recursive
        self.assertEqual(repr(Recursive), Recursive.__qualname__)

        type X = list[Y]
        type Y = list[X]
        self.assertEqual(repr(X), X.__qualname__)
        self.assertEqual(repr(Y), Y.__qualname__)

        type GenericRecursive[X] = list[X | GenericRecursive[X]]
        self.assertEqual(repr(GenericRecursive), GenericRecursive.__qualname__)
        fullname = f"{GenericRecursive.__module__}.{GenericRecursive.__qualname__}"
        self.assertEqual(repr(GenericRecursive[int]), f"{fullname}[int]")
        self.assertEqual(repr(GenericRecursive[GenericRecursive[int]]),
                         f"{fullname}[{fullname}[int]]")

    def test_raising(self):
        type MissingName = list[_My_X]
        with self.assertRaisesRegex(
            NameError,
            "cannot access free variable '_My_X' where it is not associated with a value",
        ):
            MissingName.__value__
        _My_X = int
        self.assertEqual(MissingName.__value__, list[int])
        del _My_X
        # Cache should still work:
        self.assertEqual(MissingName.__value__, list[int])

        # Explicit exception:
        type ExprException = 1 / 0
        with self.assertRaises(ZeroDivisionError):
            ExprException.__value__


class TypeAliasConstructorTest(unittest.TestCase):
    def test_paramspec(self):
        P = ParamSpec('P')
        alias = TypeAliasType("Alias", Callable[P, int], type_params=(P,))
        self.assertEqual(get_args(alias[[int, str]]), ((int, str),))
        self.assertEqual({alias[[int, str]]: 42}[alias[P][[int, str]]], 42)

        class Meta(type):
            __hash__ = None

        class Unhashable(metaclass=Meta):
            pass

        with self.assertRaises(TypeError):
            hash(alias[[Unhashable]])

    def test_basic(self):
        TA = TypeAliasType("TA", int)
        self.assertEqual(TA.__name__, "TA")
        self.assertEqual(TA.__qualname__, "TA")
        self.assertIs(TA.__value__, int)
        self.assertEqual(TA.__type_params__, ())
        self.assertEqual(TA.__module__, __name__)

    def test_with_qualname(self):
        TA = TypeAliasType("TA", str, qualname="Class.TA")
        self.assertEqual(TA.__name__, "TA")
        self.assertEqual(TA.__qualname__, "Class.TA")
        self.assertIs(TA.__value__, str)
        self.assertEqual(TA.__type_params__, ())
        self.assertEqual(TA.__module__, __name__)

    def test_attributes_with_exec(self):
        ns = {}
        exec("type TA = int", ns, ns)
        TA = ns["TA"]
        self.assertEqual(TA.__name__, "TA")
        self.assertEqual(TA.__qualname__, "TA")
        self.assertIs(TA.__value__, int)
        self.assertEqual(TA.__type_params__, ())
        self.assertIs(TA.__module__, None)

    def test_generic(self):
        T = TypeVar("T")
        TA = TypeAliasType("TA", list[T], type_params=(T,))
        self.assertEqual(TA.__name__, "TA")
        self.assertEqual(TA.__qualname__, "TA")
        self.assertEqual(TA.__value__, list[T])
        self.assertEqual(TA.__type_params__, (T,))
        self.assertEqual(TA.__module__, __name__)
        self.assertIs(type(TA[int]), types.GenericAlias)

    def test_not_generic(self):
        TA = TypeAliasType("TA", list[int], type_params=())
        self.assertEqual(TA.__name__, "TA")
        self.assertEqual(TA.__qualname__, "TA")
        self.assertEqual(TA.__value__, list[int])
        self.assertEqual(TA.__type_params__, ())
        self.assertEqual(TA.__module__, __name__)
        with self.assertRaisesRegex(
            TypeError,
            "Only generic type aliases are subscriptable",
        ):
            TA[int]

    def test_type_params_order_with_defaults(self):
        HasNoDefaultT = TypeVar("HasNoDefaultT")
        WithDefaultT = TypeVar("WithDefaultT", default=int)

        HasNoDefaultP = ParamSpec("HasNoDefaultP")
        WithDefaultP = ParamSpec("WithDefaultP", default=HasNoDefaultP)

        HasNoDefaultTT = TypeVarTuple("HasNoDefaultTT")
        WithDefaultTT = TypeVarTuple("WithDefaultTT", default=HasNoDefaultTT)

        for type_params in [
            (HasNoDefaultT, WithDefaultT),
            (HasNoDefaultP, WithDefaultP),
            (HasNoDefaultTT, WithDefaultTT),
        ]:
            with self.subTest(type_params=type_params):
                TypeAliasType("A", int, type_params=type_params)  # ok

        msg = "follows default type parameter"
        for type_params in [
            (WithDefaultT, HasNoDefaultT),
            (WithDefaultP, HasNoDefaultP),
            (WithDefaultTT, HasNoDefaultTT),
            (WithDefaultT, HasNoDefaultP),  # different types
        ]:
            with self.subTest(type_params=type_params):
                with self.assertRaisesRegex(TypeError, msg):
                    TypeAliasType("A", int, type_params=type_params)

    def test_expects_type_like(self):
        T = TypeVar("T")

        msg = "Expected a type param"
        with self.assertRaisesRegex(TypeError, msg):
            TypeAliasType("A", int, type_params=(1,))
        with self.assertRaisesRegex(TypeError, msg):
            TypeAliasType("A", int, type_params=(1, 2))
        with self.assertRaisesRegex(TypeError, msg):
            TypeAliasType("A", int, type_params=(T, 2))

    def test_keywords(self):
        TA = TypeAliasType(name="TA", value=int, type_params=(), qualname=None)
        self.assertEqual(TA.__name__, "TA")
        self.assertEqual(TA.__qualname__, "TA")
        self.assertIs(TA.__value__, int)
        self.assertEqual(TA.__type_params__, ())
        self.assertEqual(TA.__module__, __name__)

    def test_errors(self):
        with self.assertRaises(TypeError):
            TypeAliasType()
        with self.assertRaises(TypeError):
            TypeAliasType("TA")
        with self.assertRaises(TypeError):
            TypeAliasType("TA", list, ())
        with self.assertRaises(TypeError):
            TypeAliasType("TA", list, type_params=42)
        with self.assertRaises(TypeError):
            TypeAliasType("TA", list, qualname=range(5))


class TypeAliasTypeTest(unittest.TestCase):
    def test_immutable(self):
        with self.assertRaises(TypeError):
            TypeAliasType.whatever = "not allowed"

    def test_no_subclassing(self):
        with self.assertRaisesRegex(TypeError, "not an acceptable base type"):
            class MyAlias(TypeAliasType):
                pass

    def test_union(self):
        type Alias1 = int
        type Alias2 = str
        union = Alias1 | Alias2
        self.assertIsInstance(union, types.UnionType)
        self.assertEqual(get_args(union), (Alias1, Alias2))
        union2 = Alias1 | list[float]
        self.assertIsInstance(union2, types.UnionType)
        self.assertEqual(get_args(union2), (Alias1, list[float]))
        union3 = list[range] | Alias1
        self.assertIsInstance(union3, types.UnionType)
        self.assertEqual(get_args(union3), (list[range], Alias1))

    def test_module(self):
        self.assertEqual(TypeAliasType.__module__, "typing")
        type Alias = int
        self.assertEqual(Alias.__module__, __name__)
        self.assertEqual(mod_generics_cache.Alias.__module__,
                         mod_generics_cache.__name__)
        self.assertEqual(mod_generics_cache.OldStyle.__module__,
                         mod_generics_cache.__name__)
        Alias.__module__ = "ham.spam.eggs"
        self.assertEqual(Alias.__module__, "ham.spam.eggs")

    def test_unpack(self):
        type Alias = tuple[int, int]
        unpacked = (*Alias,)[0]
        self.assertEqual(unpacked, Unpack[Alias])

        class Foo[*Ts]:
            pass

        x = Foo[str, *Alias]
        self.assertEqual(x.__args__, (str, Unpack[Alias]))


# All these type aliases are used for pickling tests:
T = TypeVar('T')
type SimpleAlias = int
type RecursiveAlias = dict[str, RecursiveAlias]
type GenericAlias[X] = list[X]
type GenericAliasMultipleTypes[X, Y] = dict[X, Y]
type RecursiveGenericAlias[X] = dict[str, RecursiveAlias[X]]
type BoundGenericAlias[X: int] = set[X]
type ConstrainedGenericAlias[LongName: (str, bytes)] = list[LongName]
type AllTypesAlias[A, *B, **C] = Callable[C, A] | tuple[*B]


class TypeAliasPickleTest(unittest.TestCase):
    def test_unpickle_paramspec_list(self):
        class OldAlias:
            def __reduce__(self):
                # Older versions stored ParamSpec arguments as lists.
                return types.GenericAlias, (AllTypesAlias, (int, [str, bytes]))

        expected = AllTypesAlias[int, [str, bytes]]
        restored = pickle.loads(pickle.dumps(OldAlias()))
        self.assertEqual(restored, expected)
        self.assertEqual(hash(restored), hash(expected))

    def test_pickling(self):
        things_to_test = [
            SimpleAlias,
            RecursiveAlias,

            GenericAlias,
            GenericAlias[T],
            GenericAlias[int],

            GenericAliasMultipleTypes,
            GenericAliasMultipleTypes[str, T],
            GenericAliasMultipleTypes[T, str],
            GenericAliasMultipleTypes[int, str],

            RecursiveGenericAlias,
            RecursiveGenericAlias[T],
            RecursiveGenericAlias[int],

            BoundGenericAlias,
            BoundGenericAlias[int],
            BoundGenericAlias[T],

            ConstrainedGenericAlias,
            ConstrainedGenericAlias[str],
            ConstrainedGenericAlias[T],

            AllTypesAlias,
            AllTypesAlias[int, str, T, [T, object]],
            AllTypesAlias[int, *tuple[*tuple[str]], ['list[Later]', None]],
            AllTypesAlias[int, (float,)],

            # Other modules:
            mod_generics_cache.Alias,
            mod_generics_cache.OldStyle,
        ]
        for thing in things_to_test:
            for proto in range(pickle.HIGHEST_PROTOCOL + 1):
                with self.subTest(thing=thing, proto=proto):
                    pickled = pickle.dumps(thing, protocol=proto)
                    self.assertEqual(pickle.loads(pickled), thing)

    type ClassLevel = str

    def test_pickling_local(self):
        type A = int
        things_to_test = [
            self.ClassLevel,
            A,
        ]
        for thing in things_to_test:
            for proto in range(pickle.HIGHEST_PROTOCOL + 1):
                with self.subTest(thing=thing, proto=proto):
                    with self.assertRaises(pickle.PickleError):
                        pickle.dumps(thing, protocol=proto)


class TypeParamsExoticGlobalsTest(unittest.TestCase):
    def test_exec_with_unusual_globals(self):
        class customdict(dict):
            def __missing__(self, key):
                return key

        code = compile("type Alias = undefined", "test", "exec")
        ns = customdict()
        exec(code, ns)
        Alias = ns["Alias"]
        self.assertEqual(Alias.__value__, "undefined")

        code = compile("class A: type Alias = undefined", "test", "exec")
        ns = customdict()
        exec(code, ns)
        Alias = ns["A"].Alias
        self.assertEqual(Alias.__value__, "undefined")
