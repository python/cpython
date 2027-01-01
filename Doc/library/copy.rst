:mod:`!copy` --- Shallow and deep copy operations
=================================================

.. module:: copy
   :synopsis: Shallow and deep copy operations.

**Source code:** :source:`Lib/copy.py`

--------------

Assignment statements in Python do not copy objects, they create bindings
between a target and an object. For collections that are mutable or contain
mutable items, a copy is sometimes needed so one can change one copy without
changing the other. This module provides generic shallow and deep copy
operations, and a function to create a modified copy of an object.

For example, after assigning a list to a second name, both names refer to
the same list, so a change made through one name is visible through the
other:

.. doctest::

   >>> colors = ['red', 'green']
   >>> same_list = colors
   >>> same_list is colors
   True
   >>> colors.append('blue')
   >>> same_list
   ['red', 'green', 'blue']

To get a separate list, use :func:`copy.copy`:

.. doctest::

   >>> import copy
   >>> new_list = copy.copy(colors)
   >>> new_list is colors
   False
   >>> colors.append('yellow')
   >>> new_list
   ['red', 'green', 'blue']

:func:`copy.copy` makes a *shallow* copy: the new list is a separate object,
but it contains the same items as the original.
This matters when the items can themselves be changed:

.. doctest::

   >>> rows = [[1, 2], [3, 4]]
   >>> shallow = copy.copy(rows)
   >>> shallow[0] is rows[0]
   True
   >>> rows[0].append('new')
   >>> shallow
   [[1, 2, 'new'], [3, 4]]

To copy the inner lists as well, use :func:`copy.deepcopy`:

.. doctest::

   >>> rows = [[1, 2], [3, 4]]
   >>> deep = copy.deepcopy(rows)
   >>> deep[0] is rows[0]
   False
   >>> rows[0].append('new')
   >>> deep
   [[1, 2], [3, 4]]


Functions
---------

.. function:: copy(obj)

   Return a :ref:`shallow copy <shallow_vs_deep_copy>` of *obj*.


.. function:: deepcopy(obj, memo=None)

   Return a :ref:`deep copy <shallow_vs_deep_copy>` of *obj*.

   The *memo* dictionary records the objects already copied.
   It should only be passed by an :meth:`~object.__deepcopy__` method.


.. function:: replace(obj, /, **changes)

   Return a new object of the same type as *obj*, replacing fields with values
   from *changes*.

   This function is more limited than :func:`copy` and :func:`deepcopy`.
   It only supports classes which define the :meth:`~object.__replace__`
   method, including :mod:`dataclasses` and named tuples created by
   :func:`collections.namedtuple`.
   A :exc:`TypeError` is raised for other objects.

   .. doctest::

      >>> from collections import namedtuple
      >>> Point = namedtuple('Point', ['x', 'y'])
      >>> copy.replace(Point(1, 2), y=5)
      Point(x=1, y=5)

   .. versionadded:: 3.13


.. exception:: Error

   Raised for module specific errors.


.. _shallow_vs_deep_copy:

Shallow and deep copies
-----------------------

The difference between shallow and deep copying is only relevant for compound
objects (objects that contain other objects, like lists or class instances):

* A *shallow copy* constructs a new compound object and then (to the extent
  possible) inserts *references* into it to the objects found in the original.

* A *deep copy* constructs a new compound object and then, recursively, inserts
  *copies* into it of the objects found in the original.

Two problems often exist with deep copy operations that don't exist with shallow
copy operations:

* Recursive objects (compound objects that, directly or indirectly, contain a
  reference to themselves) may cause a recursive loop.

* Because deep copy copies everything it may copy too much, such as data
  which is intended to be shared between copies.

The :func:`deepcopy` function avoids these problems by:

* keeping a ``memo`` dictionary of objects already copied during the current
  copying pass; and

* letting user-defined classes override the copying operation or the set of
  components copied.

This module does not copy types like module, stack trace, stack frame,
file, socket, window, or any similar types.  It does "copy" functions and
classes (shallow and deeply), by returning the original object unchanged; this
is compatible with the way these are treated by the :mod:`pickle` module.
Immutable built-in objects like numbers and strings are also returned
unchanged.

Shallow copies of many collections can be made using the corresponding
:meth:`!copy` method (such as :meth:`list.copy`, :meth:`dict.copy` or
:meth:`set.copy`), and of sequences (such as lists or bytearrays) by making
a slice of the entire sequence (``sequence[:]``).
However, these methods and slicing can create an instance of the base type
when copying an instance of a subclass, whereas :func:`copy.copy` normally
returns an instance of the same type.


.. _copy-protocol:

Customizing copying
-------------------

.. currentmodule:: None


Implementing shallow and deep copies
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. index::
   single: __copy__() (copy protocol)
   single: __deepcopy__() (copy protocol)

In order for a class to define its own copy implementation, it can define
special methods :meth:`~object.__copy__` and :meth:`~object.__deepcopy__`.

.. method:: object.__copy__(self)
   :noindexentry:

   Called to implement the shallow copy operation;
   no additional arguments are passed.

.. method:: object.__deepcopy__(self, memo)
   :noindexentry:

   Called to implement the deep copy operation; it is passed one
   argument, the *memo* dictionary.  If the ``__deepcopy__`` implementation needs
   to make a deep copy of a component, it should call the :func:`~copy.deepcopy` function
   with the component as first argument and the *memo* dictionary as second argument.
   The *memo* dictionary should be treated as an opaque object.

In the following example, a shallow copy of a ``Playlist`` gets its own list
of songs, and a deep copy shares the ``library`` with the original:

.. testcode::

   import copy

   class Playlist:
       def __init__(self, songs, library):
           self.songs = songs
           self.library = library

       def __copy__(self):
           return type(self)(list(self.songs), self.library)

       def __deepcopy__(self, memo):
           songs = copy.deepcopy(self.songs, memo)
           return type(self)(songs, self.library)

.. doctest::

   >>> library = {'Brave Sir Robin': 'robin.mp3'}
   >>> original = Playlist(['Brave Sir Robin'], library)
   >>> shallow = copy.copy(original)
   >>> shallow.songs is original.songs
   False
   >>> deep = copy.deepcopy(original)
   >>> deep.library is original.library
   True


Copying with the pickle interfaces
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. index:: pair: module; pickle

Shallow copies of objects whose class does not define
:meth:`~object.__copy__`, and deep copies of objects whose class does not
define :meth:`~object.__deepcopy__`, are made using the same interfaces that
control pickling.
A class which defines only one of the two methods still uses these
interfaces for the other operation.
The :mod:`!copy` module first looks for a function registered for the class
with :func:`copyreg.pickle`, and otherwise calls the object's
:meth:`~object.__reduce_ex__` method.
The new object is then created from the returned value, and its state is
restored with :meth:`~object.__setstate__` if the class defines it.
A deep copy also deep copies the arguments and state in the returned value.
This means that the :meth:`~object.__getnewargs_ex__`,
:meth:`~object.__getstate__` and :meth:`~object.__setstate__` methods
customize both pickling and copying.
See the description of module :mod:`pickle` for information on these methods.


Supporting ``copy.replace()``
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. index::
   single: __replace__() (replace protocol)

In order for a class to support :func:`copy.replace`,
it can define the special method :meth:`~object.__replace__`.

.. method:: object.__replace__(self, /, **changes)
   :noindexentry:

   Called to implement :func:`copy.replace`.
   This method should create a new object of the same type,
   replacing fields with values from *changes*.

   .. versionadded:: 3.13

In the following example, ``copy.replace()`` works for instances of ``Point``:

.. testcode::

   import copy

   class Point:
       def __init__(self, x, y):
           self.x = x
           self.y = y

       def __replace__(self, /, **changes):
           fields = {'x': self.x, 'y': self.y} | changes
           return type(self)(**fields)

.. doctest::

   >>> point = copy.replace(Point(1, 2), y=5)
   >>> point.x, point.y
   (1, 5)


.. seealso::

   Module :mod:`pickle`
      Discussion of the special methods used to support object state retrieval and
      restoration.
