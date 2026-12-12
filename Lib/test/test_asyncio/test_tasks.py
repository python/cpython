"""Tests for tasks.py."""

import _thread
import collections
import contextlib
import contextvars
import gc
import io
import random
import re
import select
import signal
import sys
import traceback
import types
import os
import threading
import unittest
import warnings
import weakref
import inspect
from unittest import mock
from types import GenericAlias

import asyncio
from asyncio import futures
from asyncio import tasks
from test.test_asyncio import utils as test_utils
from test import support
from test.support import threading_helper
from test.support import warnings_helper
from test.support.script_helper import assert_python_ok


def _close_coro(task):
    # A task the loop never steps leaves its coroutine open, and closing the
    # loop does not close it. Close it here so the suite does not warn about
    # coroutines that were never awaited.
    coro = task.get_coro()
    if coro.cr_frame is not None:
        coro.close()


def tearDownModule():
    asyncio.set_event_loop(None)


async def coroutine_function():
    pass


def format_coroutine(qualname, state, src, source_traceback, generator=False):
    if generator:
        state = '%s' % state
    else:
        state = '%s, defined' % state
    if source_traceback is not None:
        frame = source_traceback[-1]
        return ('coro=<%s() %s at %s> created at %s:%s'
                % (qualname, state, src, frame[0], frame[1]))
    else:
        return 'coro=<%s() %s at %s>' % (qualname, state, src)


def get_innermost_context(exc):
    """
    Return information about the innermost exception context in the chain.
    """
    depth = 0
    while True:
        context = exc.__context__
        if context is None:
            break

        exc = context
        depth += 1

    return (type(exc), exc.args, depth)


class Dummy:

    def __repr__(self):
        return '<Dummy>'

    def __call__(self, *args):
        pass


class CoroLikeObject:
    def send(self, v):
        raise StopIteration(42)

    def throw(self, *exc):
        pass

    def close(self):
        pass

    def __await__(self):
        return self


class BaseTaskTests:

    Task = None
    Future = None
    all_tasks = None

    def new_task(self, loop, coro, name='TestTask', context=None, eager_start=None):
        return self.__class__.Task(coro, loop=loop, name=name, context=context, eager_start=eager_start)

    def new_future(self, loop):
        return self.__class__.Future(loop=loop)

    def setUp(self):
        super().setUp()
        self.loop = self.new_test_loop()
        self.loop.set_task_factory(self.new_task)
        self.loop.create_future = lambda: self.new_future(self.loop)

    def test_generic_alias(self):
        task = self.__class__.Task[str]
        self.assertEqual(task.__args__, (str,))
        self.assertIsInstance(task, GenericAlias)

    def test_task_cancel_message_getter(self):
        async def coro():
            pass
        t = self.new_task(self.loop, coro())
        self.assertHasAttr(t, '_cancel_message')
        self.assertEqual(t._cancel_message, None)

        t.cancel('my message')
        self.assertEqual(t._cancel_message, 'my message')

        with self.assertRaises(asyncio.CancelledError) as cm:
            self.loop.run_until_complete(t)

        self.assertEqual('my message', cm.exception.args[0])

    def test_task_cancel_message_setter(self):
        async def coro():
            pass
        t = self.new_task(self.loop, coro())
        t.cancel('my message')
        t._cancel_message = 'my new message'
        self.assertEqual(t._cancel_message, 'my new message')

        with self.assertRaises(asyncio.CancelledError) as cm:
            self.loop.run_until_complete(t)

        self.assertEqual('my new message', cm.exception.args[0])

    def test_task_del_collect(self):
        class Evil:
            def __del__(self):
                gc.collect()

        async def run():
            return Evil()

        self.loop.run_until_complete(
            asyncio.gather(*[
                self.new_task(self.loop, run()) for _ in range(100)
            ]))

    def test_other_loop_future(self):
        other_loop = asyncio.new_event_loop()
        fut = self.new_future(other_loop)

        async def run(fut):
            await fut

        try:
            with self.assertRaisesRegex(RuntimeError,
                                        r'Task .* got Future .* attached'):
                self.loop.run_until_complete(run(fut))
        finally:
            other_loop.close()

    def test_task_awaits_on_itself(self):

        async def test():
            await task

        task = asyncio.ensure_future(test(), loop=self.loop)

        with self.assertRaisesRegex(RuntimeError,
                                    'Task cannot await on itself'):
            self.loop.run_until_complete(task)

    def test_task_class(self):
        async def notmuch():
            return 'ok'
        t = self.new_task(self.loop, notmuch())
        self.loop.run_until_complete(t)
        self.assertTrue(t.done())
        self.assertEqual(t.result(), 'ok')
        self.assertIs(t._loop, self.loop)
        self.assertIs(t.get_loop(), self.loop)

        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)
        t = self.new_task(loop, notmuch())
        self.assertIs(t._loop, loop)
        loop.run_until_complete(t)
        loop.close()

    def test_ensure_future_coroutine(self):
        async def notmuch():
            return 'ok'
        t = asyncio.ensure_future(notmuch(), loop=self.loop)
        self.assertIs(t._loop, self.loop)
        self.loop.run_until_complete(t)
        self.assertTrue(t.done())
        self.assertEqual(t.result(), 'ok')

        a = notmuch()
        self.addCleanup(a.close)
        with self.assertRaisesRegex(RuntimeError, 'no current event loop'):
            asyncio.ensure_future(a)

        async def test():
            return asyncio.ensure_future(notmuch())
        t = self.loop.run_until_complete(test())
        self.assertIs(t._loop, self.loop)
        self.loop.run_until_complete(t)
        self.assertTrue(t.done())
        self.assertEqual(t.result(), 'ok')

        # Deprecated in 3.10, undeprecated in 3.12
        asyncio.set_event_loop(self.loop)
        self.addCleanup(asyncio.set_event_loop, None)
        t = asyncio.ensure_future(notmuch())
        self.assertIs(t._loop, self.loop)
        self.loop.run_until_complete(t)
        self.assertTrue(t.done())
        self.assertEqual(t.result(), 'ok')

    def test_ensure_future_future(self):
        f_orig = self.new_future(self.loop)
        f_orig.set_result('ko')

        f = asyncio.ensure_future(f_orig)
        self.loop.run_until_complete(f)
        self.assertTrue(f.done())
        self.assertEqual(f.result(), 'ko')
        self.assertIs(f, f_orig)

        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)

        with self.assertRaises(ValueError):
            f = asyncio.ensure_future(f_orig, loop=loop)

        loop.close()

        f = asyncio.ensure_future(f_orig, loop=self.loop)
        self.assertIs(f, f_orig)

    def test_ensure_future_task(self):
        async def notmuch():
            return 'ok'
        t_orig = self.new_task(self.loop, notmuch())
        t = asyncio.ensure_future(t_orig)
        self.loop.run_until_complete(t)
        self.assertTrue(t.done())
        self.assertEqual(t.result(), 'ok')
        self.assertIs(t, t_orig)

        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)

        with self.assertRaises(ValueError):
            t = asyncio.ensure_future(t_orig, loop=loop)

        loop.close()

        t = asyncio.ensure_future(t_orig, loop=self.loop)
        self.assertIs(t, t_orig)

    def test_ensure_future_awaitable(self):
        class Aw:
            def __init__(self, coro):
                self.coro = coro
            def __await__(self):
                return self.coro.__await__()

        async def coro():
            return 'ok'

        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)
        fut = asyncio.ensure_future(Aw(coro()), loop=loop)
        loop.run_until_complete(fut)
        self.assertEqual(fut.result(), 'ok')

    def test_ensure_future_task_awaitable(self):
        class Aw:
            def __await__(self):
                return asyncio.sleep(0, result='ok').__await__()

        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)
        task = asyncio.ensure_future(Aw(), loop=loop)
        loop.run_until_complete(task)
        self.assertTrue(task.done())
        self.assertEqual(task.result(), 'ok')
        self.assertIsInstance(task.get_coro(), types.CoroutineType)
        loop.close()

    def test_ensure_future_neither(self):
        with self.assertRaises(TypeError):
            asyncio.ensure_future('ok')

    def test_ensure_future_error_msg(self):
        loop = asyncio.new_event_loop()
        f = self.new_future(self.loop)
        with self.assertRaisesRegex(ValueError, 'The future belongs to a '
                                    'different loop than the one specified as '
                                    'the loop argument'):
            asyncio.ensure_future(f, loop=loop)
        loop.close()

    def test_get_stack(self):
        T = None

        async def foo():
            await bar()

        async def bar():
            # test get_stack()
            f = T.get_stack(limit=1)
            try:
                self.assertEqual(f[0].f_code.co_name, 'foo')
            finally:
                f = None

            # test print_stack()
            file = io.StringIO()
            T.print_stack(limit=1, file=file)
            file.seek(0)
            tb = file.read()
            self.assertRegex(tb, r'foo\(\) running')

        async def runner():
            nonlocal T
            T = asyncio.ensure_future(foo(), loop=self.loop)
            await T

        self.loop.run_until_complete(runner())

    def test_print_stack_exception_lineno(self):
        # gh-161166
        async def coro():
            try:
                1 / 0
            finally:
                cleaned = True

        task = self.new_task(self.loop, coro())
        test_utils.run_briefly(self.loop)
        task.exception()
        file = io.StringIO()
        task.print_stack(file=file)
        self.assertIn('    1 / 0\n', file.getvalue())

    def test_get_stack_async_generator(self):
        # gh-161178
        async def gen():
            try:
                yield
            except ValueError:
                pass
            finally:
                await asyncio.sleep(0)
            yield

        async def runner(method, args):
            agen = gen()
            await anext(agen)
            task = self.new_task(self.loop, getattr(agen, method)(*args))
            await asyncio.sleep(0)
            frame = agen.ag_frame
            stack = task.get_stack()
            await task
            try:
                self.assertEqual(stack, [frame])
                self.assertEqual(task.get_stack(), [])
            finally:
                await agen.aclose()

        for method, args in (
            ('__anext__', ()),
            ('asend', (None,)),
            ('athrow', (ValueError(),)),
            ('aclose', ()),
        ):
            with self.subTest(method=method):
                self.loop.run_until_complete(runner(method, args))

    def test_task_repr(self):
        self.loop.set_debug(False)

        async def notmuch():
            return 'abc'

        # test coroutine function
        self.assertEqual(notmuch.__name__, 'notmuch')
        self.assertRegex(notmuch.__qualname__,
                         r'\w+.test_task_repr.<locals>.notmuch')
        self.assertEqual(notmuch.__module__, __name__)

        filename, lineno = test_utils.get_function_source(notmuch)
        src = "%s:%s" % (filename, lineno)

        # test coroutine object
        gen = notmuch()
        coro_qualname = 'BaseTaskTests.test_task_repr.<locals>.notmuch'
        self.assertEqual(gen.__name__, 'notmuch')
        self.assertEqual(gen.__qualname__, coro_qualname)

        # test pending Task
        t = self.new_task(self.loop, gen)
        t.add_done_callback(Dummy())

        coro = format_coroutine(coro_qualname, 'running', src,
                                t._source_traceback, generator=True)
        self.assertEqual(repr(t),
                         "<Task pending name='TestTask' %s cb=[<Dummy>()]>" % coro)

        # test cancelling Task
        t.cancel()  # Does not take immediate effect!
        self.assertEqual(repr(t),
                         "<Task cancelling name='TestTask' %s cb=[<Dummy>()]>" % coro)

        # test cancelled Task
        self.assertRaises(asyncio.CancelledError,
                          self.loop.run_until_complete, t)
        coro = format_coroutine(coro_qualname, 'done', src,
                                t._source_traceback)
        self.assertEqual(repr(t),
                         "<Task cancelled name='TestTask' %s>" % coro)

        # test finished Task
        t = self.new_task(self.loop, notmuch())
        self.loop.run_until_complete(t)
        coro = format_coroutine(coro_qualname, 'done', src,
                                t._source_traceback)
        self.assertEqual(repr(t),
                         "<Task finished name='TestTask' %s result='abc'>" % coro)

    def test_task_repr_autogenerated(self):
        async def notmuch():
            return 123

        t1 = self.new_task(self.loop, notmuch(), None)
        t2 = self.new_task(self.loop, notmuch(), None)
        self.assertNotEqual(repr(t1), repr(t2))

        match1 = re.match(r"^<Task pending name='Task-(\d+)'", repr(t1))
        self.assertIsNotNone(match1)
        match2 = re.match(r"^<Task pending name='Task-(\d+)'", repr(t2))
        self.assertIsNotNone(match2)

        # Autogenerated task names should have monotonically increasing numbers
        self.assertLess(int(match1.group(1)), int(match2.group(1)))
        self.loop.run_until_complete(t1)
        self.loop.run_until_complete(t2)

    def test_task_set_name_pylong(self):
        # test that setting the task name to a PyLong explicitly doesn't
        # incorrectly trigger the deferred name formatting logic
        async def notmuch():
            return 123

        t = self.new_task(self.loop, notmuch(), name=987654321)
        self.assertEqual(t.get_name(), '987654321')
        t.set_name(123456789)
        self.assertEqual(t.get_name(), '123456789')
        self.loop.run_until_complete(t)

    # The free-threaded GC publishes allocation counts in batches, so the
    # collection cannot be scheduled to run inside get_name().
    @support.requires_gil_enabled("needs precise GC scheduling")
    def test_task_get_name_reentered_during_formatting(self):
        # gh-158159: formatting the lazy default name can run the GC, and a
        # finalizer may call get_name() on the same task, replacing the name
        # the outer call is still formatting.
        loop = self.loop
        observed = {}
        keep = []
        task = None

        class Reenter:
            def __init__(self):
                self.cycle = self

            def __del__(self):
                observed['inner'] = task.get_name()
                # Reuse the memory of a counter that was freed too early.
                keep.extend(10**9 + i for i in range(8))

        async def notmuch():
            pass

        async def scenario():
            gc.collect()
            Reenter()
            old_threshold = gc.get_threshold()
            gc.set_threshold(1)
            try:
                scratch = [[0], [0], [0]]  # schedule a collection
                observed['outer'] = task.get_name()
            finally:
                gc.set_threshold(*old_threshold)
            del scratch

        # Names are only freeable once the counter is past the small ints.
        for _ in range(1100):
            loop.run_until_complete(self.new_task(loop, notmuch(), name=None))
        task = self.new_task(loop, scenario(), name=None)
        loop.run_until_complete(task)

        self.assertRegex(observed['outer'], r'^Task-\d+$')
        self.assertEqual(observed['outer'], observed['inner'])
        self.assertEqual(task.get_name(), observed['outer'])

    def test_task_repr_name_not_str(self):
        async def notmuch():
            return 123

        t = self.new_task(self.loop, notmuch())
        t.set_name({6})
        self.assertEqual(t.get_name(), '{6}')
        self.loop.run_until_complete(t)

    def test_task_repr_wait_for(self):
        self.loop.set_debug(False)

        async def wait_for(fut):
            return await fut

        fut = self.new_future(self.loop)
        task = self.new_task(self.loop, wait_for(fut))
        test_utils.run_briefly(self.loop)
        self.assertRegex(repr(task),
                         '<Task .* wait_for=%s>' % re.escape(repr(fut)))

        fut.set_result(None)
        self.loop.run_until_complete(task)

    def test_task_basics(self):

        async def outer():
            a = await inner1()
            b = await inner2()
            return a+b

        async def inner1():
            return 42

        async def inner2():
            return 1000

        t = outer()
        self.assertEqual(self.loop.run_until_complete(t), 1042)

    def test_exception_chaining_after_await(self):
        # Test that when awaiting on a task when an exception is already
        # active, if the task raises an exception it will be chained
        # with the original.
        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)

        async def raise_error():
            raise ValueError

        async def run():
            try:
                raise KeyError(3)
            except Exception as exc:
                task = self.new_task(loop, raise_error())
                try:
                    await task
                except Exception as exc:
                    self.assertEqual(type(exc), ValueError)
                    chained = exc.__context__
                    self.assertEqual((type(chained), chained.args),
                        (KeyError, (3,)))

        try:
            task = self.new_task(loop, run())
            loop.run_until_complete(task)
        finally:
            loop.close()

    def test_exception_chaining_after_await_with_context_cycle(self):
        # Check trying to create an exception context cycle:
        # https://bugs.python.org/issue40696
        has_cycle = None
        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)

        async def process_exc(exc):
            raise exc

        async def run():
            nonlocal has_cycle
            try:
                raise KeyError('a')
            except Exception as exc:
                task = self.new_task(loop, process_exc(exc))
                try:
                    await task
                except BaseException as exc:
                    has_cycle = (exc is exc.__context__)
                    # Prevent a hang if has_cycle is True.
                    exc.__context__ = None

        try:
            task = self.new_task(loop, run())
            loop.run_until_complete(task)
        finally:
            loop.close()
        # This also distinguishes from the initial has_cycle=None.
        self.assertEqual(has_cycle, False)


    def test_cancelling(self):
        loop = asyncio.new_event_loop()

        async def task():
            await asyncio.sleep(10)

        try:
            t = self.new_task(loop, task())
            self.assertFalse(t.cancelling())
            self.assertNotIn(" cancelling ", repr(t))
            self.assertTrue(t.cancel())
            self.assertTrue(t.cancelling())
            self.assertIn(" cancelling ", repr(t))

            # Since we commented out two lines from Task.cancel(),
            # this t.cancel() call now returns True.
            # self.assertFalse(t.cancel())
            self.assertTrue(t.cancel())

            with self.assertRaises(asyncio.CancelledError):
                loop.run_until_complete(t)
        finally:
            loop.close()

    def test_uncancel_basic(self):
        loop = asyncio.new_event_loop()

        async def task():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                self.current_task().uncancel()
                await asyncio.sleep(10)

        try:
            t = self.new_task(loop, task())
            loop.run_until_complete(asyncio.sleep(0.01))

            # Cancel first sleep
            self.assertTrue(t.cancel())
            self.assertIn(" cancelling ", repr(t))
            self.assertEqual(t.cancelling(), 1)
            self.assertFalse(t.cancelled())  # Task is still not complete
            loop.run_until_complete(asyncio.sleep(0.01))

            # after .uncancel()
            self.assertNotIn(" cancelling ", repr(t))
            self.assertEqual(t.cancelling(), 0)
            self.assertFalse(t.cancelled())  # Task is still not complete

            # Cancel second sleep
            self.assertTrue(t.cancel())
            self.assertEqual(t.cancelling(), 1)
            self.assertFalse(t.cancelled())  # Task is still not complete
            with self.assertRaises(asyncio.CancelledError):
                loop.run_until_complete(t)
            self.assertTrue(t.cancelled())  # Finally, task complete
            self.assertTrue(t.done())

            # uncancel is no longer effective after the task is complete
            t.uncancel()
            self.assertTrue(t.cancelled())
            self.assertTrue(t.done())
        finally:
            loop.close()

    def test_uncancel_structured_blocks(self):
        # This test recreates the following high-level structure using uncancel()::
        #
        #     async def make_request_with_timeout():
        #         try:
        #             async with asyncio.timeout(1):
        #                 # Structured block affected by the timeout:
        #                 await make_request()
        #                 await make_another_request()
        #         except TimeoutError:
        #             pass  # There was a timeout
        #         # Outer code not affected by the timeout:
        #         await unrelated_code()

        loop = asyncio.new_event_loop()

        async def make_request_with_timeout(*, sleep: float, timeout: float):
            task = self.current_task()
            loop = task.get_loop()

            timed_out = False
            structured_block_finished = False
            outer_code_reached = False

            def on_timeout():
                nonlocal timed_out
                timed_out = True
                task.cancel()

            timeout_handle = loop.call_later(timeout, on_timeout)
            try:
                try:
                    # Structured block affected by the timeout
                    await asyncio.sleep(sleep)
                    structured_block_finished = True
                finally:
                    timeout_handle.cancel()
                    if (
                        timed_out
                        and task.uncancel() == 0
                        and type(sys.exception()) is asyncio.CancelledError
                    ):
                        # Note the five rules that are needed here to satisfy proper
                        # uncancellation:
                        #
                        # 1. handle uncancellation in a `finally:` block to allow for
                        #    plain returns;
                        # 2. our `timed_out` flag is set, meaning that it was our event
                        #    that triggered the need to uncancel the task, regardless of
                        #    what exception is raised;
                        # 3. we can call `uncancel()` because *we* called `cancel()`
                        #    before;
                        # 4. we call `uncancel()` but we only continue converting the
                        #    CancelledError to TimeoutError if `uncancel()` caused the
                        #    cancellation request count go down to 0.  We need to look
                        #    at the counter vs having a simple boolean flag because our
                        #    code might have been nested (think multiple timeouts). See
                        #    commit 7fce1063b6e5a366f8504e039a8ccdd6944625cd for
                        #    details.
                        # 5. we only convert CancelledError to TimeoutError; for other
                        #    exceptions raised due to the cancellation (like
                        #    a ConnectionLostError from a database client), simply
                        #    propagate them.
                        #
                        # Those checks need to take place in this exact order to make
                        # sure the `cancelling()` counter always stays in sync.
                        #
                        # Additionally, the original stimulus to `cancel()` the task
                        # needs to be unscheduled to avoid re-cancelling the task later.
                        # Here we do it by cancelling `timeout_handle` in the `finally:`
                        # block.
                        raise TimeoutError
            except TimeoutError:
                self.assertTrue(timed_out)

            # Outer code not affected by the timeout:
            outer_code_reached = True
            await asyncio.sleep(0)
            return timed_out, structured_block_finished, outer_code_reached

        try:
            # Test which timed out.
            t1 = self.new_task(loop, make_request_with_timeout(sleep=10.0, timeout=0.1))
            timed_out, structured_block_finished, outer_code_reached = (
                loop.run_until_complete(t1)
            )
            self.assertTrue(timed_out)
            self.assertFalse(structured_block_finished)  # it was cancelled
            self.assertTrue(outer_code_reached)  # task got uncancelled after leaving
                                                 # the structured block and continued until
                                                 # completion
            self.assertEqual(t1.cancelling(), 0) # no pending cancellation of the outer task

            # Test which did not time out.
            t2 = self.new_task(loop, make_request_with_timeout(sleep=0, timeout=10.0))
            timed_out, structured_block_finished, outer_code_reached = (
                loop.run_until_complete(t2)
            )
            self.assertFalse(timed_out)
            self.assertTrue(structured_block_finished)
            self.assertTrue(outer_code_reached)
            self.assertEqual(t2.cancelling(), 0)
        finally:
            loop.close()

    def test_uncancel_resets_must_cancel(self):

        async def coro():
            await fut
            return 42

        loop = asyncio.new_event_loop()
        fut = asyncio.Future(loop=loop)
        task = self.new_task(loop, coro())
        loop.run_until_complete(asyncio.sleep(0))  # Get task waiting for fut
        fut.set_result(None)  # Make task runnable
        try:
            task.cancel()  # Enter cancelled state
            self.assertEqual(task.cancelling(), 1)
            self.assertTrue(task._must_cancel)

            task.uncancel()  # Undo cancellation
            self.assertEqual(task.cancelling(), 0)
            self.assertFalse(task._must_cancel)
        finally:
            res = loop.run_until_complete(task)
            self.assertEqual(res, 42)
            loop.close()

    def test_cancel(self):

        def gen():
            when = yield
            self.assertAlmostEqual(10.0, when)
            yield 0

        loop = self.new_test_loop(gen)

        async def task():
            await asyncio.sleep(10.0)
            return 12

        t = self.new_task(loop, task())
        loop.call_soon(t.cancel)
        with self.assertRaises(asyncio.CancelledError):
            loop.run_until_complete(t)
        self.assertTrue(t.done())
        self.assertTrue(t.cancelled())
        self.assertFalse(t.cancel())

    def test_cancel_with_message_then_future_result(self):
        # Test Future.result() after calling cancel() with a message.
        cases = [
            ((), ()),
            ((None,), ()),
            (('my message',), ('my message',)),
            # Non-string values should roundtrip.
            ((5,), (5,)),
        ]
        for cancel_args, expected_args in cases:
            with self.subTest(cancel_args=cancel_args):
                loop = asyncio.new_event_loop()
                self.set_event_loop(loop)

                async def sleep():
                    await asyncio.sleep(10)

                async def coro():
                    task = self.new_task(loop, sleep())
                    await asyncio.sleep(0)
                    task.cancel(*cancel_args)
                    done, pending = await asyncio.wait([task])
                    task.result()

                task = self.new_task(loop, coro())
                with self.assertRaises(asyncio.CancelledError) as cm:
                    loop.run_until_complete(task)
                exc = cm.exception
                self.assertEqual(exc.args, expected_args)

                actual = get_innermost_context(exc)
                self.assertEqual(actual,
                    (asyncio.CancelledError, expected_args, 0))

    def test_cancel_with_message_then_future_exception(self):
        # Test Future.exception() after calling cancel() with a message.
        cases = [
            ((), ()),
            ((None,), ()),
            (('my message',), ('my message',)),
            # Non-string values should roundtrip.
            ((5,), (5,)),
        ]
        for cancel_args, expected_args in cases:
            with self.subTest(cancel_args=cancel_args):
                loop = asyncio.new_event_loop()
                self.set_event_loop(loop)

                async def sleep():
                    await asyncio.sleep(10)

                async def coro():
                    task = self.new_task(loop, sleep())
                    await asyncio.sleep(0)
                    task.cancel(*cancel_args)
                    done, pending = await asyncio.wait([task])
                    task.exception()

                task = self.new_task(loop, coro())
                with self.assertRaises(asyncio.CancelledError) as cm:
                    loop.run_until_complete(task)
                exc = cm.exception
                self.assertEqual(exc.args, expected_args)

                actual = get_innermost_context(exc)
                self.assertEqual(actual,
                    (asyncio.CancelledError, expected_args, 0))

    def test_cancellation_exception_context(self):
        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)
        fut = loop.create_future()

        async def sleep():
            fut.set_result(None)
            await asyncio.sleep(10)

        async def coro():
            inner_task = self.new_task(loop, sleep())
            await fut
            loop.call_soon(inner_task.cancel, 'msg')
            try:
                await inner_task
            except asyncio.CancelledError as ex:
                raise ValueError("cancelled") from ex

        task = self.new_task(loop, coro())
        with self.assertRaises(ValueError) as cm:
            loop.run_until_complete(task)
        exc = cm.exception
        self.assertEqual(exc.args, ('cancelled',))

        actual = get_innermost_context(exc)
        self.assertEqual(actual,
            (asyncio.CancelledError, ('msg',), 1))

    def test_cancel_with_message_before_starting_task(self):
        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)

        async def sleep():
            await asyncio.sleep(10)

        async def coro():
            task = self.new_task(loop, sleep())
            # We deliberately leave out the sleep here.
            task.cancel('my message')
            done, pending = await asyncio.wait([task])
            task.exception()

        task = self.new_task(loop, coro())
        with self.assertRaises(asyncio.CancelledError) as cm:
            loop.run_until_complete(task)
        exc = cm.exception
        self.assertEqual(exc.args, ('my message',))

        actual = get_innermost_context(exc)
        self.assertEqual(actual,
            (asyncio.CancelledError, ('my message',), 0))

    def test_cancel_yield(self):
        async def task():
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            return 12

        t = self.new_task(self.loop, task())
        test_utils.run_briefly(self.loop)  # start coro
        t.cancel()
        self.assertRaises(
            asyncio.CancelledError, self.loop.run_until_complete, t)
        self.assertTrue(t.done())
        self.assertTrue(t.cancelled())
        self.assertFalse(t.cancel())

    def test_cancel_inner_future(self):
        f = self.new_future(self.loop)

        async def task():
            await f
            return 12

        t = self.new_task(self.loop, task())
        test_utils.run_briefly(self.loop)  # start task
        f.cancel()
        with self.assertRaises(asyncio.CancelledError):
            self.loop.run_until_complete(t)
        self.assertTrue(f.cancelled())
        self.assertTrue(t.cancelled())

    def test_cancel_both_task_and_inner_future(self):
        f = self.new_future(self.loop)

        async def task():
            await f
            return 12

        t = self.new_task(self.loop, task())
        test_utils.run_briefly(self.loop)

        f.cancel()
        t.cancel()

        with self.assertRaises(asyncio.CancelledError):
            self.loop.run_until_complete(t)

        self.assertTrue(t.done())
        self.assertTrue(f.cancelled())
        self.assertTrue(t.cancelled())

    def test_cancel_task_catching(self):
        fut1 = self.new_future(self.loop)
        fut2 = self.new_future(self.loop)

        async def task():
            await fut1
            try:
                await fut2
            except asyncio.CancelledError:
                return 42

        t = self.new_task(self.loop, task())
        test_utils.run_briefly(self.loop)
        self.assertIs(t._fut_waiter, fut1)  # White-box test.
        fut1.set_result(None)
        test_utils.run_briefly(self.loop)
        self.assertIs(t._fut_waiter, fut2)  # White-box test.
        t.cancel()
        self.assertTrue(fut2.cancelled())
        res = self.loop.run_until_complete(t)
        self.assertEqual(res, 42)
        self.assertFalse(t.cancelled())

    def test_cancel_task_ignoring(self):
        fut1 = self.new_future(self.loop)
        fut2 = self.new_future(self.loop)
        fut3 = self.new_future(self.loop)

        async def task():
            await fut1
            try:
                await fut2
            except asyncio.CancelledError:
                pass
            res = await fut3
            return res

        t = self.new_task(self.loop, task())
        test_utils.run_briefly(self.loop)
        self.assertIs(t._fut_waiter, fut1)  # White-box test.
        fut1.set_result(None)
        test_utils.run_briefly(self.loop)
        self.assertIs(t._fut_waiter, fut2)  # White-box test.
        t.cancel()
        self.assertTrue(fut2.cancelled())
        test_utils.run_briefly(self.loop)
        self.assertIs(t._fut_waiter, fut3)  # White-box test.
        fut3.set_result(42)
        res = self.loop.run_until_complete(t)
        self.assertEqual(res, 42)
        self.assertFalse(fut3.cancelled())
        self.assertFalse(t.cancelled())

    def test_cancel_current_task(self):
        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)

        async def task():
            t.cancel()
            self.assertTrue(t._must_cancel)  # White-box test.
            # The sleep should be cancelled immediately.
            await asyncio.sleep(100)
            return 12

        t = self.new_task(loop, task())
        self.assertFalse(t.cancelled())
        self.assertRaises(
            asyncio.CancelledError, loop.run_until_complete, t)
        self.assertTrue(t.done())
        self.assertTrue(t.cancelled())
        self.assertFalse(t._must_cancel)  # White-box test.
        self.assertFalse(t.cancel())

    def test_cancel_at_end(self):
        """coroutine end right after task is cancelled"""
        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)

        async def task():
            t.cancel()
            self.assertTrue(t._must_cancel)  # White-box test.
            return 12

        t = self.new_task(loop, task())
        self.assertFalse(t.cancelled())
        self.assertRaises(
            asyncio.CancelledError, loop.run_until_complete, t)
        self.assertTrue(t.done())
        self.assertTrue(t.cancelled())
        self.assertFalse(t._must_cancel)  # White-box test.
        self.assertFalse(t.cancel())

    def test_cancel_awaited_task(self):
        # This tests for a relatively rare condition when
        # a task cancellation is requested for a task which is not
        # currently blocked, such as a task cancelling itself.
        # In this situation we must ensure that whatever next future
        # or task the cancelled task blocks on is cancelled correctly
        # as well.  See also bpo-34872.
        loop = asyncio.new_event_loop()
        self.addCleanup(lambda: loop.close())

        task = nested_task = None
        fut = self.new_future(loop)

        async def nested():
            await fut

        async def coro():
            nonlocal nested_task
            # Create a sub-task and wait for it to run.
            nested_task = self.new_task(loop, nested())
            await asyncio.sleep(0)

            # Request the current task to be cancelled.
            task.cancel()
            # Block on the nested task, which should be immediately
            # cancelled.
            await nested_task

        task = self.new_task(loop, coro())
        with self.assertRaises(asyncio.CancelledError):
            loop.run_until_complete(task)

        self.assertTrue(task.cancelled())
        self.assertTrue(nested_task.cancelled())
        self.assertTrue(fut.cancelled())

    def assert_text_contains(self, text, substr):
        if substr not in text:
            raise RuntimeError(f'text {substr!r} not found in:\n>>>{text}<<<')

    def test_cancel_traceback_for_future_result(self):
        # When calling Future.result() on a cancelled task, check that the
        # line of code that was interrupted is included in the traceback.
        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)

        async def nested():
            # This will get cancelled immediately.
            await asyncio.sleep(10)

        async def coro():
            task = self.new_task(loop, nested())
            await asyncio.sleep(0)
            task.cancel()
            await task  # search target

        task = self.new_task(loop, coro())
        try:
            loop.run_until_complete(task)
        except asyncio.CancelledError:
            tb = traceback.format_exc()
            self.assert_text_contains(tb, "await asyncio.sleep(10)")
            # The intermediate await should also be included.
            self.assert_text_contains(tb, "await task  # search target")
        else:
            self.fail('CancelledError did not occur')

    def test_cancel_traceback_for_future_exception(self):
        # When calling Future.exception() on a cancelled task, check that the
        # line of code that was interrupted is included in the traceback.
        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)

        async def nested():
            # This will get cancelled immediately.
            await asyncio.sleep(10)

        async def coro():
            task = self.new_task(loop, nested())
            await asyncio.sleep(0)
            task.cancel()
            done, pending = await asyncio.wait([task])
            task.exception()  # search target

        task = self.new_task(loop, coro())
        try:
            loop.run_until_complete(task)
        except asyncio.CancelledError:
            tb = traceback.format_exc()
            self.assert_text_contains(tb, "await asyncio.sleep(10)")
            # The intermediate await should also be included.
            self.assert_text_contains(tb,
                "task.exception()  # search target")
        else:
            self.fail('CancelledError did not occur')

    def test_stop_while_run_in_complete(self):

        def gen():
            when = yield
            self.assertAlmostEqual(0.1, when)
            when = yield 0.1
            self.assertAlmostEqual(0.2, when)
            when = yield 0.1
            self.assertAlmostEqual(0.3, when)
            yield 0.1

        loop = self.new_test_loop(gen)

        x = 0

        async def task():
            nonlocal x
            while x < 10:
                await asyncio.sleep(0.1)
                x += 1
                if x == 2:
                    loop.stop()

        t = self.new_task(loop, task())
        with self.assertRaises(RuntimeError) as cm:
            loop.run_until_complete(t)
        self.assertEqual(str(cm.exception),
                         'Event loop stopped before Future completed.')
        self.assertFalse(t.done())
        self.assertEqual(x, 2)
        self.assertAlmostEqual(0.3, loop.time())

        t.cancel()
        self.assertRaises(asyncio.CancelledError, loop.run_until_complete, t)

    def test_log_traceback(self):
        async def coro():
            pass

        task = self.new_task(self.loop, coro())
        with self.assertRaisesRegex(ValueError, 'can only be set to False'):
            task._log_traceback = True
        self.loop.run_until_complete(task)

    def test_wait(self):

        def gen():
            when = yield
            self.assertAlmostEqual(0.1, when)
            when = yield 0
            self.assertAlmostEqual(0.15, when)
            yield 0.15

        loop = self.new_test_loop(gen)

        a = self.new_task(loop, asyncio.sleep(0.1))
        b = self.new_task(loop, asyncio.sleep(0.15))

        async def foo():
            done, pending = await asyncio.wait([b, a])
            self.assertEqual(done, set([a, b]))
            self.assertEqual(pending, set())
            return 42

        res = loop.run_until_complete(self.new_task(loop, foo()))
        self.assertEqual(res, 42)
        self.assertAlmostEqual(0.15, loop.time())

        # Doing it again should take no time and exercise a different path.
        res = loop.run_until_complete(self.new_task(loop, foo()))
        self.assertAlmostEqual(0.15, loop.time())
        self.assertEqual(res, 42)

    def test_wait_duplicate_coroutines(self):

        async def coro(s):
            return s
        c = self.loop.create_task(coro('test'))
        task = self.new_task(
            self.loop,
            asyncio.wait([c, c, self.loop.create_task(coro('spam'))]))

        done, pending = self.loop.run_until_complete(task)

        self.assertFalse(pending)
        self.assertEqual(set(f.result() for f in done), {'test', 'spam'})

    def test_wait_errors(self):
        self.assertRaises(
            ValueError, self.loop.run_until_complete,
            asyncio.wait(set()))

        # -1 is an invalid return_when value
        sleep_coro = asyncio.sleep(10.0)
        wait_coro = asyncio.wait([sleep_coro], return_when=-1)
        self.assertRaises(ValueError,
                          self.loop.run_until_complete, wait_coro)

        sleep_coro.close()

    def test_wait_first_completed(self):

        def gen():
            when = yield
            self.assertAlmostEqual(10.0, when)
            when = yield 0
            self.assertAlmostEqual(0.1, when)
            yield 0.1

        loop = self.new_test_loop(gen)

        a = self.new_task(loop, asyncio.sleep(10.0))
        b = self.new_task(loop, asyncio.sleep(0.1))
        task = self.new_task(
            loop,
            asyncio.wait([b, a], return_when=asyncio.FIRST_COMPLETED))

        done, pending = loop.run_until_complete(task)
        self.assertEqual({b}, done)
        self.assertEqual({a}, pending)
        self.assertFalse(a.done())
        self.assertTrue(b.done())
        self.assertIsNone(b.result())
        self.assertAlmostEqual(0.1, loop.time())

        # move forward to close generator
        loop.advance_time(10)
        loop.run_until_complete(asyncio.wait([a, b]))

    def test_wait_discards_awaited_by_for_pending(self):
        # gh-152569: wait() must remove itself from the await-graph of every
        # future once it returns, including futures that never resolved.
        async def coro():
            immortal = self.loop.create_future()
            done = self.new_task(self.loop, asyncio.sleep(0))
            await asyncio.wait({done, immortal},
                               return_when=asyncio.FIRST_COMPLETED)
            self.assertFalse(immortal._asyncio_awaited_by)
            immortal.cancel()

        self.loop.run_until_complete(self.new_task(self.loop, coro()))

    def test_gather_invalid_arg_does_not_add_awaited_by(self):
        async def coro():
            task = self.new_task(self.loop, asyncio.sleep(0))
            try:
                with self.assertRaises(TypeError):
                    asyncio.gather(task, None)
                self.assertFalse(task._asyncio_awaited_by)
            finally:
                await task

        self.loop.run_until_complete(self.new_task(self.loop, coro()))

    def test_gather_discards_awaited_by_for_pending(self):
        # gh-157213: a child outliving gather() must lose the awaited-by edge
        async def fail():
            raise ValueError

        async def survivor():
            await asyncio.Future()

        async def coro():
            t = self.new_task(self.loop, survivor())
            with self.assertRaises(ValueError):
                await asyncio.gather(t, fail())
            self.assertFalse(t._asyncio_awaited_by)
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t

        self.loop.run_until_complete(self.new_task(self.loop, coro()))

    def test_gather_discards_awaited_by_for_cancelled_sibling(self):
        # gh-157213: same, when gather() is ended by a cancelled child
        async def survivor():
            await asyncio.Future()

        async def coro():
            t = self.new_task(self.loop, survivor())
            victim = self.new_task(self.loop, asyncio.sleep(10))
            victim.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.gather(t, victim)
            self.assertFalse(t._asyncio_awaited_by)
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t

        self.loop.run_until_complete(self.new_task(self.loop, coro()))

    def test_gather_does_not_add_callback_to_outer(self):
        # gh-158239: gather() must not add an internal done callback to
        # the outer future just to maintain the await graph.
        async def child():
            await asyncio.sleep(0)

        async def coro():
            outer = asyncio.gather(child(), child())
            self.assertFalse(outer._callbacks)
            await outer

        self.loop.run_until_complete(self.new_task(self.loop, coro()))

    def test_wait_really_done(self):
        # there is possibility that some tasks in the pending list
        # became done but their callbacks haven't all been called yet

        async def coro1():
            await asyncio.sleep(0)

        async def coro2():
            await asyncio.sleep(0)
            await asyncio.sleep(0)

        a = self.new_task(self.loop, coro1())
        b = self.new_task(self.loop, coro2())
        task = self.new_task(
            self.loop,
            asyncio.wait([b, a], return_when=asyncio.FIRST_COMPLETED))

        done, pending = self.loop.run_until_complete(task)
        self.assertEqual({a, b}, done)
        self.assertTrue(a.done())
        self.assertIsNone(a.result())
        self.assertTrue(b.done())
        self.assertIsNone(b.result())

    def test_wait_first_exception(self):

        def gen():
            when = yield
            self.assertAlmostEqual(10.0, when)
            yield 0

        loop = self.new_test_loop(gen)

        # first_exception, task already has exception
        a = self.new_task(loop, asyncio.sleep(10.0))

        async def exc():
            raise ZeroDivisionError('err')

        b = self.new_task(loop, exc())
        task = self.new_task(
            loop,
            asyncio.wait([b, a], return_when=asyncio.FIRST_EXCEPTION))

        done, pending = loop.run_until_complete(task)
        self.assertEqual({b}, done)
        self.assertEqual({a}, pending)
        self.assertAlmostEqual(0, loop.time())

        # move forward to close generator
        loop.advance_time(10)
        loop.run_until_complete(asyncio.wait([a, b]))

    def test_wait_first_exception_in_wait(self):

        def gen():
            when = yield
            self.assertAlmostEqual(10.0, when)
            when = yield 0
            self.assertAlmostEqual(0.01, when)
            yield 0.01

        loop = self.new_test_loop(gen)

        # first_exception, exception during waiting
        a = self.new_task(loop, asyncio.sleep(10.0))

        async def exc():
            await asyncio.sleep(0.01)
            raise ZeroDivisionError('err')

        b = self.new_task(loop, exc())
        task = asyncio.wait([b, a], return_when=asyncio.FIRST_EXCEPTION)

        done, pending = loop.run_until_complete(task)
        self.assertEqual({b}, done)
        self.assertEqual({a}, pending)
        self.assertAlmostEqual(0.01, loop.time())

        # move forward to close generator
        loop.advance_time(10)
        loop.run_until_complete(asyncio.wait([a, b]))

    def test_wait_with_exception(self):

        def gen():
            when = yield
            self.assertAlmostEqual(0.1, when)
            when = yield 0
            self.assertAlmostEqual(0.15, when)
            yield 0.15

        loop = self.new_test_loop(gen)

        a = self.new_task(loop, asyncio.sleep(0.1))

        async def sleeper():
            await asyncio.sleep(0.15)
            raise ZeroDivisionError('really')

        b = self.new_task(loop, sleeper())

        async def foo():
            done, pending = await asyncio.wait([b, a])
            self.assertEqual(len(done), 2)
            self.assertEqual(pending, set())
            errors = set(f for f in done if f.exception() is not None)
            self.assertEqual(len(errors), 1)

        loop.run_until_complete(self.new_task(loop, foo()))
        self.assertAlmostEqual(0.15, loop.time())

        loop.run_until_complete(self.new_task(loop, foo()))
        self.assertAlmostEqual(0.15, loop.time())

    def test_wait_with_timeout(self):

        def gen():
            when = yield
            self.assertAlmostEqual(0.1, when)
            when = yield 0
            self.assertAlmostEqual(0.15, when)
            when = yield 0
            self.assertAlmostEqual(0.11, when)
            yield 0.11

        loop = self.new_test_loop(gen)

        a = self.new_task(loop, asyncio.sleep(0.1))
        b = self.new_task(loop, asyncio.sleep(0.15))

        async def foo():
            done, pending = await asyncio.wait([b, a], timeout=0.11)
            self.assertEqual(done, set([a]))
            self.assertEqual(pending, set([b]))

        loop.run_until_complete(self.new_task(loop, foo()))
        self.assertAlmostEqual(0.11, loop.time())

        # move forward to close generator
        loop.advance_time(10)
        loop.run_until_complete(asyncio.wait([a, b]))

    def test_wait_concurrent_complete(self):

        def gen():
            when = yield
            self.assertAlmostEqual(0.1, when)
            when = yield 0
            self.assertAlmostEqual(0.15, when)
            when = yield 0
            self.assertAlmostEqual(0.1, when)
            yield 0.1

        loop = self.new_test_loop(gen)

        a = self.new_task(loop, asyncio.sleep(0.1))
        b = self.new_task(loop, asyncio.sleep(0.15))

        done, pending = loop.run_until_complete(
            asyncio.wait([b, a], timeout=0.1))

        self.assertEqual(done, set([a]))
        self.assertEqual(pending, set([b]))
        self.assertAlmostEqual(0.1, loop.time())

        # move forward to close generator
        loop.advance_time(10)
        loop.run_until_complete(asyncio.wait([a, b]))

    def test_wait_with_iterator_of_tasks(self):

        def gen():
            when = yield
            self.assertAlmostEqual(0.1, when)
            when = yield 0
            self.assertAlmostEqual(0.15, when)
            yield 0.15

        loop = self.new_test_loop(gen)

        a = self.new_task(loop, asyncio.sleep(0.1))
        b = self.new_task(loop, asyncio.sleep(0.15))

        async def foo():
            done, pending = await asyncio.wait(iter([b, a]))
            self.assertEqual(done, set([a, b]))
            self.assertEqual(pending, set())
            return 42

        res = loop.run_until_complete(self.new_task(loop, foo()))
        self.assertEqual(res, 42)
        self.assertAlmostEqual(0.15, loop.time())


    def test_wait_generator(self):
        async def func(a):
            return a

        loop = self.new_test_loop()

        async def main():
            tasks = (self.new_task(loop, func(i)) for i in range(10))
            done, pending = await asyncio.wait(tasks, return_when=asyncio.ALL_COMPLETED)
            self.assertEqual(len(done), 10)
            self.assertEqual(len(pending), 0)

        loop.run_until_complete(main())


    def test_as_completed(self):

        def gen():
            yield 0
            yield 0
            yield 0.01
            yield 0

        async def sleeper(dt, x):
            nonlocal time_shifted
            await asyncio.sleep(dt)
            completed.add(x)
            if not time_shifted and 'a' in completed and 'b' in completed:
                time_shifted = True
                loop.advance_time(0.14)
            return x

        async def try_iterator(awaitables):
            values = []
            for f in asyncio.as_completed(awaitables):
                values.append(await f)
            return values

        async def try_async_iterator(awaitables):
            values = []
            async for f in asyncio.as_completed(awaitables):
                values.append(await f)
            return values

        for foo in try_iterator, try_async_iterator:
            with self.subTest(method=foo.__name__):
                loop = self.new_test_loop(gen)
                # disable "slow callback" warning
                loop.slow_callback_duration = 1.0

                completed = set()
                time_shifted = False

                a = sleeper(0.01, 'a')
                b = sleeper(0.01, 'b')
                c = sleeper(0.15, 'c')

                res = loop.run_until_complete(self.new_task(loop, foo([b, c, a])))
                self.assertAlmostEqual(0.15, loop.time())
                self.assertTrue('a' in res[:2])
                self.assertTrue('b' in res[:2])
                self.assertEqual(res[2], 'c')

    def test_as_completed_same_tasks_in_as_out(self):
        # Ensures that asynchronously iterating as_completed's iterator
        # yields awaitables are the same awaitables that were passed in when
        # those awaitables are futures.
        async def try_async_iterator(awaitables):
            awaitables_out = set()
            async for out_aw in asyncio.as_completed(awaitables):
                awaitables_out.add(out_aw)
            return awaitables_out

        async def coro(i):
            return i

        with contextlib.closing(asyncio.new_event_loop()) as loop:
            # Coroutines shouldn't be yielded back as finished coroutines
            # can't be re-used.
            awaitables_in = frozenset(
                (coro(0), coro(1), coro(2), coro(3))
            )
            awaitables_out = loop.run_until_complete(
                try_async_iterator(awaitables_in)
            )
            if awaitables_in - awaitables_out != awaitables_in:
                raise self.failureException('Got original coroutines '
                                            'out of as_completed iterator.')

            # Tasks should be yielded back.
            coro_obj_a = coro('a')
            task_b = loop.create_task(coro('b'))
            coro_obj_c = coro('c')
            task_d = loop.create_task(coro('d'))
            awaitables_in = frozenset(
                (coro_obj_a, task_b, coro_obj_c, task_d)
            )
            awaitables_out = loop.run_until_complete(
                try_async_iterator(awaitables_in)
            )
            if awaitables_in & awaitables_out != {task_b, task_d}:
                raise self.failureException('Only tasks should be yielded '
                                            'from as_completed iterator '
                                            'as-is.')

    def test_as_completed_with_timeout(self):

        def gen():
            yield
            yield 0
            yield 0
            yield 0.1

        async def try_iterator():
            values = []
            for f in asyncio.as_completed([a, b], timeout=0.12):
                if values:
                    loop.advance_time(0.02)
                try:
                    v = await f
                    values.append((1, v))
                except asyncio.TimeoutError as exc:
                    values.append((2, exc))
            return values

        async def try_async_iterator():
            values = []
            try:
                async for f in asyncio.as_completed([a, b], timeout=0.12):
                    v = await f
                    values.append((1, v))
                    loop.advance_time(0.02)
            except asyncio.TimeoutError as exc:
                values.append((2, exc))
            return values

        for foo in try_iterator, try_async_iterator:
            with self.subTest(method=foo.__name__):
                loop = self.new_test_loop(gen)
                a = loop.create_task(asyncio.sleep(0.1, 'a'))
                b = loop.create_task(asyncio.sleep(0.15, 'b'))

                res = loop.run_until_complete(self.new_task(loop, foo()))
                self.assertEqual(len(res), 2, res)
                self.assertEqual(res[0], (1, 'a'))
                self.assertEqual(res[1][0], 2)
                self.assertIsInstance(res[1][1], asyncio.TimeoutError)
                self.assertAlmostEqual(0.12, loop.time())

                # move forward to close generator
                loop.advance_time(10)
                loop.run_until_complete(asyncio.wait([a, b]))

    def test_as_completed_with_unused_timeout(self):

        def gen():
            yield
            yield 0
            yield 0.01

        async def try_iterator():
            for f in asyncio.as_completed([a], timeout=1):
                v = await f
                self.assertEqual(v, 'a')

        async def try_async_iterator():
            async for f in asyncio.as_completed([a], timeout=1):
                v = await f
                self.assertEqual(v, 'a')

        for foo in try_iterator, try_async_iterator:
            with self.subTest(method=foo.__name__):
                a = asyncio.sleep(0.01, 'a')
                loop = self.new_test_loop(gen)
                loop.run_until_complete(self.new_task(loop, foo()))
                loop.close()

    def test_as_completed_resume_iterator(self):
        # Test that as_completed returns an iterator that can be resumed
        # the next time iteration is performed (i.e. if __iter__ is called
        # again)
        async def try_iterator(awaitables):
            iterations = 0
            iterator = asyncio.as_completed(awaitables)
            collected = []
            for f in iterator:
                collected.append(await f)
                iterations += 1
                if iterations == 2:
                    break
            self.assertEqual(len(collected), 2)

            # Resume same iterator:
            for f in iterator:
                collected.append(await f)
            return collected

        async def try_async_iterator(awaitables):
            iterations = 0
            iterator = asyncio.as_completed(awaitables)
            collected = []
            async for f in iterator:
                collected.append(await f)
                iterations += 1
                if iterations == 2:
                    break
            self.assertEqual(len(collected), 2)

            # Resume same iterator:
            async for f in iterator:
                collected.append(await f)
            return collected

        async def coro(i):
            return i

        with contextlib.closing(asyncio.new_event_loop()) as loop:
            for foo in try_iterator, try_async_iterator:
                with self.subTest(method=foo.__name__):
                    results = loop.run_until_complete(
                        foo((coro(0), coro(1), coro(2), coro(3)))
                    )
                    self.assertCountEqual(results, (0, 1, 2, 3))

    def test_as_completed_async_iterator_cancelled_anext(self):
        async def main():
            loop = asyncio.get_running_loop()
            a = loop.create_future()
            b = loop.create_future()
            iterator = asyncio.as_completed([a, b])

            waiter = asyncio.create_task(anext(iterator))
            await asyncio.sleep(0)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter

            a.set_result('a')
            b.set_result('b')
            return [await f async for f in iterator]

        results = self.loop.run_until_complete(main())
        self.assertCountEqual(results, ['a', 'b'])

    def test_as_completed_plain_iterator_cancelled_wait(self):
        async def main():
            loop = asyncio.get_running_loop()
            a = loop.create_future()
            b = loop.create_future()
            iterator = asyncio.as_completed([a, b])

            waiter = asyncio.create_task(next(iterator))
            await asyncio.sleep(0)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter

            a.set_result('a')
            b.set_result('b')
            return [await c for c in iterator]

        results = self.loop.run_until_complete(main())
        self.assertCountEqual(results, ['a', 'b'])

    def test_as_completed_reverse_wait(self):
        # Tests the plain iterator style of as_completed iteration to
        # ensure that the first future awaited resolves to the first
        # completed awaitable from the set we passed in, even if it wasn't
        # the first future generated by as_completed.
        def gen():
            yield 0
            yield 0.05
            yield 0

        loop = self.new_test_loop(gen)

        a = asyncio.sleep(0.05, 'a')
        b = asyncio.sleep(0.10, 'b')
        fs = {a, b}

        async def test():
            futs = list(asyncio.as_completed(fs))
            self.assertEqual(len(futs), 2)

            x = await futs[1]
            self.assertEqual(x, 'a')
            self.assertAlmostEqual(0.05, loop.time())
            loop.advance_time(0.05)
            y = await futs[0]
            self.assertEqual(y, 'b')
            self.assertAlmostEqual(0.10, loop.time())

        loop.run_until_complete(test())

    def test_as_completed_concurrent(self):
        # Ensure that more than one future or coroutine yielded from
        # as_completed can be awaited concurrently.
        def gen():
            when = yield
            self.assertAlmostEqual(0.05, when)
            when = yield 0
            self.assertAlmostEqual(0.05, when)
            yield 0.05

        async def try_iterator(fs):
            return list(asyncio.as_completed(fs))

        async def try_async_iterator(fs):
            return [f async for f in asyncio.as_completed(fs)]

        for runner in try_iterator, try_async_iterator:
            with self.subTest(method=runner.__name__):
                a = asyncio.sleep(0.05, 'a')
                b = asyncio.sleep(0.05, 'b')
                fs = {a, b}

                async def test():
                    futs = await runner(fs)
                    self.assertEqual(len(futs), 2)
                    done, pending = await asyncio.wait(
                        [asyncio.ensure_future(fut) for fut in futs]
                    )
                    self.assertEqual(set(f.result() for f in done), {'a', 'b'})

                loop = self.new_test_loop(gen)
                loop.run_until_complete(test())

    def test_as_completed_duplicate_coroutines(self):

        async def coro(s):
            return s

        async def try_iterator():
            result = []
            c = coro('ham')
            for f in asyncio.as_completed([c, c, coro('spam')]):
                result.append(await f)
            return result

        async def try_async_iterator():
            result = []
            c = coro('ham')
            async for f in asyncio.as_completed([c, c, coro('spam')]):
                result.append(await f)
            return result

        for runner in try_iterator, try_async_iterator:
            with self.subTest(method=runner.__name__):
                fut = self.new_task(self.loop, runner())
                self.loop.run_until_complete(fut)
                result = fut.result()
                self.assertEqual(set(result), {'ham', 'spam'})
                self.assertEqual(len(result), 2)

    def test_as_completed_coroutine_without_loop(self):
        async def coro():
            return 42

        a = coro()
        self.addCleanup(a.close)

        with self.assertRaisesRegex(RuntimeError, 'no current event loop'):
            futs = asyncio.as_completed([a])
            list(futs)

    def test_as_completed_outside_running_loop(self):
        # gh-157856: as_completed() must not require a running event loop
        # when the iterator is created, only when it is driven.
        loop = self.new_test_loop()
        self.addCleanup(asyncio.set_event_loop, None)
        asyncio.set_event_loop(loop)

        async def coro(v):
            await asyncio.sleep(0)
            return v

        tasks = [loop.create_task(coro(v)) for v in (1, 2)]
        futs = asyncio.as_completed(tasks)
        results = [loop.run_until_complete(f) for f in futs]
        self.assertEqual(sorted(results), [1, 2])

    def test_as_completed_coroutine_use_running_loop(self):
        loop = self.new_test_loop()

        async def coro():
            return 42

        async def test():
            futs = list(asyncio.as_completed([coro()]))
            self.assertEqual(len(futs), 1)
            self.assertEqual(await futs[0], 42)

        loop.run_until_complete(test())

    def test_sleep(self):

        def gen():
            when = yield
            self.assertAlmostEqual(0.05, when)
            when = yield 0.05
            self.assertAlmostEqual(0.1, when)
            yield 0.05

        loop = self.new_test_loop(gen)

        async def sleeper(dt, arg):
            await asyncio.sleep(dt/2)
            res = await asyncio.sleep(dt/2, arg)
            return res

        t = self.new_task(loop, sleeper(0.1, 'yeah'))
        loop.run_until_complete(t)
        self.assertTrue(t.done())
        self.assertEqual(t.result(), 'yeah')
        self.assertAlmostEqual(0.1, loop.time())

    def test_sleep_when_delay_is_nan(self):

        def gen():
            yield

        loop = self.new_test_loop(gen)

        async def sleeper():
            await asyncio.sleep(float("nan"))

        t = self.new_task(loop, sleeper())

        with self.assertRaises(ValueError):
            loop.run_until_complete(t)

    def test_sleep_cancel(self):

        def gen():
            when = yield
            self.assertAlmostEqual(10.0, when)
            yield 0

        loop = self.new_test_loop(gen)

        t = self.new_task(loop, asyncio.sleep(10.0, 'yeah'))

        handle = None
        orig_call_later = loop.call_later

        def call_later(delay, callback, *args):
            nonlocal handle
            handle = orig_call_later(delay, callback, *args)
            return handle

        loop.call_later = call_later
        test_utils.run_briefly(loop)

        self.assertFalse(handle._cancelled)

        t.cancel()
        test_utils.run_briefly(loop)
        self.assertTrue(handle._cancelled)

    def test_task_cancel_sleeping_task(self):

        def gen():
            when = yield
            self.assertAlmostEqual(0.1, when)
            when = yield 0
            self.assertAlmostEqual(5000, when)
            yield 0.1

        loop = self.new_test_loop(gen)

        async def sleep(dt):
            await asyncio.sleep(dt)

        async def doit():
            sleeper = self.new_task(loop, sleep(5000))
            loop.call_later(0.1, sleeper.cancel)
            try:
                await sleeper
            except asyncio.CancelledError:
                return 'cancelled'
            else:
                return 'slept in'

        doer = doit()
        self.assertEqual(loop.run_until_complete(doer), 'cancelled')
        self.assertAlmostEqual(0.1, loop.time())

    def test_task_cancel_waiter_future(self):
        fut = self.new_future(self.loop)

        async def coro():
            await fut

        task = self.new_task(self.loop, coro())
        test_utils.run_briefly(self.loop)
        self.assertIs(task._fut_waiter, fut)

        task.cancel()
        test_utils.run_briefly(self.loop)
        self.assertRaises(
            asyncio.CancelledError, self.loop.run_until_complete, task)
        self.assertIsNone(task._fut_waiter)
        self.assertTrue(fut.cancelled())

    def test_task_set_methods(self):
        async def notmuch():
            return 'ko'

        gen = notmuch()
        task = self.new_task(self.loop, gen)

        with self.assertRaisesRegex(RuntimeError, 'not support set_result'):
            task.set_result('ok')

        with self.assertRaisesRegex(RuntimeError, 'not support set_exception'):
            task.set_exception(ValueError())

        self.assertEqual(
            self.loop.run_until_complete(task),
            'ko')

    def test_step_dont_swallow_systemexit_or_keyboardinterrupt(self):
        # see gh-108549: do not swallow SystemExit and KeyboardInterrupt
        # in Task.__step when the current task must be cancelled.
        async def sub_task(exc):
            raise exc

        async def current_task(exc):
            try:
                await asyncio.create_task(sub_task(exc))
            except exc:
                pass
            except BaseException as e:
                self.fail(f'{exc} is expected, instead of {type(e)}')
            return "ok"

        for exc in (SystemExit, KeyboardInterrupt):
            with self.subTest(exc):
                t = self.new_task(self.loop, current_task(exc))
                self.assertRaises(exc, self.loop.run_until_complete, t)
                t.cancel()
                test_utils.run_briefly(self.loop)
                self.assertTrue(not t.cancelled())
                self.assertEqual(t.result(), "ok")

    def test_step_result_future(self):
        # If coroutine returns future, task waits on this future.

        class Fut(asyncio.Future):
            def __init__(self, *args, **kwds):
                self.cb_added = False
                super().__init__(*args, **kwds)

            def add_done_callback(self, *args, **kwargs):
                self.cb_added = True
                super().add_done_callback(*args, **kwargs)

        fut = Fut(loop=self.loop)
        result = None

        async def wait_for_future():
            nonlocal result
            result = await fut

        t = self.new_task(self.loop, wait_for_future())
        test_utils.run_briefly(self.loop)
        self.assertTrue(fut.cb_added)

        res = object()
        fut.set_result(res)
        test_utils.run_briefly(self.loop)
        self.assertIs(res, result)
        self.assertTrue(t.done())
        self.assertIsNone(t.result())

    def test_baseexception_during_cancel(self):

        def gen():
            when = yield
            self.assertAlmostEqual(10.0, when)
            yield 0

        loop = self.new_test_loop(gen)

        async def sleeper():
            await asyncio.sleep(10)

        base_exc = SystemExit()

        async def notmutch():
            try:
                await sleeper()
            except asyncio.CancelledError:
                raise base_exc

        task = self.new_task(loop, notmutch())
        test_utils.run_briefly(loop)

        task.cancel()
        self.assertFalse(task.done())

        self.assertRaises(SystemExit, test_utils.run_briefly, loop)

        self.assertTrue(task.done())
        self.assertFalse(task.cancelled())
        self.assertIs(task.exception(), base_exc)

    def test_coroutine_non_gen_function(self):
        async def func():
            return 'test'

        self.assertTrue(inspect.iscoroutinefunction(func))

        coro = func()
        self.assertTrue(asyncio.iscoroutine(coro))

        res = self.loop.run_until_complete(coro)
        self.assertEqual(res, 'test')

    def test_coroutine_non_gen_function_return_future(self):
        fut = self.new_future(self.loop)

        async def func():
            return fut

        async def coro():
            fut.set_result('test')

        t1 = self.new_task(self.loop, func())
        t2 = self.new_task(self.loop, coro())
        res = self.loop.run_until_complete(t1)
        self.assertEqual(res, fut)
        self.assertIsNone(t2.result())

    def test_current_task(self):
        self.assertIsNone(self.current_task(loop=self.loop))

        async def coro(loop):
            self.assertIs(self.current_task(), task)

            self.assertIs(self.current_task(None), task)
            self.assertIs(self.current_task(), task)

        task = self.new_task(self.loop, coro(self.loop))
        self.loop.run_until_complete(task)
        self.assertIsNone(self.current_task(loop=self.loop))

    def test_current_task_with_interleaving_tasks(self):
        self.assertIsNone(self.current_task(loop=self.loop))

        fut1 = self.new_future(self.loop)
        fut2 = self.new_future(self.loop)

        async def coro1(loop):
            self.assertTrue(self.current_task() is task1)
            await fut1
            self.assertTrue(self.current_task() is task1)
            fut2.set_result(True)

        async def coro2(loop):
            self.assertTrue(self.current_task() is task2)
            fut1.set_result(True)
            await fut2
            self.assertTrue(self.current_task() is task2)

        task1 = self.new_task(self.loop, coro1(self.loop))
        task2 = self.new_task(self.loop, coro2(self.loop))

        self.loop.run_until_complete(asyncio.wait((task1, task2)))
        self.assertIsNone(self.current_task(loop=self.loop))

    # Some thorough tests for cancellation propagation through
    # coroutines, tasks and wait().

    def test_yield_future_passes_cancel(self):
        # Cancelling outer() cancels inner() cancels waiter.
        proof = 0
        waiter = self.new_future(self.loop)

        async def inner():
            nonlocal proof
            try:
                await waiter
            except asyncio.CancelledError:
                proof += 1
                raise
            else:
                self.fail('got past sleep() in inner()')

        async def outer():
            nonlocal proof
            try:
                await inner()
            except asyncio.CancelledError:
                proof += 100  # Expect this path.
            else:
                proof += 10

        f = asyncio.ensure_future(outer(), loop=self.loop)
        test_utils.run_briefly(self.loop)
        f.cancel()
        self.loop.run_until_complete(f)
        self.assertEqual(proof, 101)
        self.assertTrue(waiter.cancelled())

    def test_yield_wait_does_not_shield_cancel(self):
        # Cancelling outer() makes wait() return early, leaves inner()
        # running.
        proof = 0
        waiter = self.new_future(self.loop)

        async def inner():
            nonlocal proof
            await waiter
            proof += 1

        async def outer():
            nonlocal proof
            with self.assertWarns(DeprecationWarning):
                d, p = await asyncio.wait([asyncio.create_task(inner())])
            proof += 100

        f = asyncio.ensure_future(outer(), loop=self.loop)
        test_utils.run_briefly(self.loop)
        f.cancel()
        self.assertRaises(
            asyncio.CancelledError, self.loop.run_until_complete, f)
        waiter.set_result(None)
        test_utils.run_briefly(self.loop)
        self.assertEqual(proof, 1)

    def test_shield_result(self):
        inner = self.new_future(self.loop)
        outer = asyncio.shield(inner)
        inner.set_result(42)
        res = self.loop.run_until_complete(outer)
        self.assertEqual(res, 42)

    def test_shield_exception(self):
        inner = self.new_future(self.loop)
        outer = asyncio.shield(inner)
        test_utils.run_briefly(self.loop)
        exc = RuntimeError('expected')
        inner.set_exception(exc)
        test_utils.run_briefly(self.loop)
        self.assertIs(outer.exception(), exc)

    def test_shield_cancel_inner(self):
        inner = self.new_future(self.loop)
        outer = asyncio.shield(inner)
        test_utils.run_briefly(self.loop)
        inner.cancel()
        test_utils.run_briefly(self.loop)
        self.assertTrue(outer.cancelled())

    def test_shield_cancel_outer(self):
        inner = self.new_future(self.loop)
        outer = asyncio.shield(inner)
        test_utils.run_briefly(self.loop)
        outer.cancel()
        test_utils.run_briefly(self.loop)
        self.assertTrue(outer.cancelled())
        self.assertEqual(0, 0 if outer._callbacks is None else len(outer._callbacks))
        self.assertFalse(inner._asyncio_awaited_by)
        self.assertFalse(inner._callbacks)

    def test_shield_cancel_outer_result(self):
        mock_handler = mock.Mock()
        self.loop.set_exception_handler(mock_handler)
        inner = self.new_future(self.loop)
        outer = asyncio.shield(inner)
        test_utils.run_briefly(self.loop)
        outer.cancel()
        test_utils.run_briefly(self.loop)
        inner.set_result(1)
        test_utils.run_briefly(self.loop)
        mock_handler.assert_not_called()

    def test_shield_cancel_outer_exception(self):
        # gh-156321: an exception in the inner future must not be reported
        # eagerly, as it may still be retrieved later.
        mock_handler = mock.Mock()
        self.loop.set_exception_handler(mock_handler)
        inner = self.new_future(self.loop)
        outer = asyncio.shield(inner)
        test_utils.run_briefly(self.loop)
        outer.cancel()
        test_utils.run_briefly(self.loop)
        inner.set_exception(Exception('foo'))
        test_utils.run_briefly(self.loop)
        mock_handler.assert_not_called()
        self.assertIsInstance(inner.exception(), Exception)

    def test_shield_cancel_outer_exception_never_retrieved(self):
        # gh-156321: an exception nobody retrieves is reported by the inner
        # future itself when it is garbage collected, like any other future.
        mock_handler = mock.Mock()
        self.loop.set_exception_handler(mock_handler)
        inner = self.new_future(self.loop)
        outer = asyncio.shield(inner)
        test_utils.run_briefly(self.loop)
        outer.cancel()
        test_utils.run_briefly(self.loop)
        inner.set_exception(Exception('foo'))
        test_utils.run_briefly(self.loop)
        mock_handler.assert_not_called()
        inner = None
        outer = None
        support.gc_collect()
        mock_handler.assert_called_once()
        context = mock_handler.call_args[0][1]
        self.assertEndsWith(context['message'], 'exception was never retrieved')
        self.assertIsInstance(context['exception'], Exception)

    def test_shield_cancel_outer_in_task(self):
        inner = self.new_future(self.loop)

        async def coro():
            outer = asyncio.shield(inner)
            self.assertNotEqual(0, len(inner._callbacks))
            outer.cancel()
            await asyncio.sleep(0)
            self.assertTrue(outer.cancelled())

        task = self.new_task(self.loop, coro())
        self.loop.run_until_complete(task)
        self.assertFalse(inner._asyncio_awaited_by)
        self.assertFalse(inner._callbacks)

    def test_shield_cancel_outer_twice_exception(self):
        mock_handler = mock.Mock()
        self.loop.set_exception_handler(mock_handler)
        inner = self.new_future(self.loop)
        outer = asyncio.shield(inner)
        test_utils.run_briefly(self.loop)
        outer.cancel()
        test_utils.run_briefly(self.loop)
        outer = asyncio.shield(inner)
        test_utils.run_briefly(self.loop)
        outer.cancel()
        test_utils.run_briefly(self.loop)
        self.assertFalse(inner._callbacks)
        inner.set_exception(Exception('foo'))
        test_utils.run_briefly(self.loop)
        mock_handler.assert_not_called()
        self.assertIsInstance(inner.exception(), Exception)

    def test_shield_shortcut(self):
        fut = self.new_future(self.loop)
        fut.set_result(42)
        res = self.loop.run_until_complete(asyncio.shield(fut))
        self.assertEqual(res, 42)

    def test_shield_effect(self):
        # Cancelling outer() does not affect inner().
        proof = 0
        waiter = self.new_future(self.loop)

        async def inner():
            nonlocal proof
            await waiter
            proof += 1

        async def outer():
            nonlocal proof
            await asyncio.shield(inner())
            proof += 100

        f = asyncio.ensure_future(outer(), loop=self.loop)
        test_utils.run_briefly(self.loop)
        f.cancel()
        with self.assertRaises(asyncio.CancelledError):
            self.loop.run_until_complete(f)
        waiter.set_result(None)
        test_utils.run_briefly(self.loop)
        self.assertEqual(proof, 1)

    def test_shield_gather(self):
        child1 = self.new_future(self.loop)
        child2 = self.new_future(self.loop)
        parent = asyncio.gather(child1, child2)
        outer = asyncio.shield(parent)
        test_utils.run_briefly(self.loop)
        outer.cancel()
        test_utils.run_briefly(self.loop)
        self.assertTrue(outer.cancelled())
        child1.set_result(1)
        child2.set_result(2)
        test_utils.run_briefly(self.loop)
        self.assertEqual(parent.result(), [1, 2])

    def test_gather_shield(self):
        child1 = self.new_future(self.loop)
        child2 = self.new_future(self.loop)
        inner1 = asyncio.shield(child1)
        inner2 = asyncio.shield(child2)
        parent = asyncio.gather(inner1, inner2)
        test_utils.run_briefly(self.loop)
        parent.cancel()
        # This should cancel inner1 and inner2 but bot child1 and child2.
        test_utils.run_briefly(self.loop)
        self.assertIsInstance(parent.exception(), asyncio.CancelledError)
        self.assertTrue(inner1.cancelled())
        self.assertTrue(inner2.cancelled())
        child1.set_result(1)
        child2.set_result(2)
        test_utils.run_briefly(self.loop)

    def test_shield_coroutine_without_loop(self):
        async def coro():
            return 42

        inner = coro()
        self.addCleanup(inner.close)
        with self.assertRaisesRegex(RuntimeError, 'no current event loop'):
            asyncio.shield(inner)

    def test_shield_coroutine_use_running_loop(self):
        async def coro():
            return 42

        async def test():
            return asyncio.shield(coro())
        outer = self.loop.run_until_complete(test())
        self.assertEqual(outer._loop, self.loop)
        res = self.loop.run_until_complete(outer)
        self.assertEqual(res, 42)

    def test_shield_coroutine_use_global_loop(self):
        # Deprecated in 3.10, undeprecated in 3.12
        async def coro():
            return 42

        asyncio.set_event_loop(self.loop)
        self.addCleanup(asyncio.set_event_loop, None)
        outer = asyncio.shield(coro())
        self.assertEqual(outer._loop, self.loop)
        res = self.loop.run_until_complete(outer)
        self.assertEqual(res, 42)

    def test_as_completed_invalid_args(self):
        # as_completed() expects a list of futures, not a future instance
        # TypeError should be raised either on iterator construction or first
        # iteration

        # Plain iterator
        fut = self.new_future(self.loop)
        with self.assertRaises(TypeError):
            iterator = asyncio.as_completed(fut)
            next(iterator)
        coro = coroutine_function()
        with self.assertRaises(TypeError):
            iterator = asyncio.as_completed(coro)
            next(iterator)
        coro.close()

        # Async iterator
        async def try_async_iterator(aw):
            async for f in asyncio.as_completed(aw):
                break

        fut = self.new_future(self.loop)
        with self.assertRaises(TypeError):
            self.loop.run_until_complete(try_async_iterator(fut))
        coro = coroutine_function()
        with self.assertRaises(TypeError):
            self.loop.run_until_complete(try_async_iterator(coro))
        coro.close()

    def test_as_completed_nan_timeout(self):
        fut = self.new_future(self.loop)
        coro = coroutine_function()
        with self.assertRaisesRegex(ValueError, "NaN"):
            asyncio.as_completed([fut, coro], timeout=float("nan"))
        # Nothing was scheduled: no task wraps the coroutine, and the
        # future has no callback to an iterator that was never created.
        self.assertEqual(asyncio.all_tasks(self.loop), set())
        self.assertFalse(fut._callbacks)
        coro.close()

    def test_wait_nan_timeout(self):
        def gen():
            yield
            yield 0  # The test loop records the rejected NaN timer too.

        loop = self.new_test_loop(gen)
        fut = self.new_future(loop)
        with self.assertRaisesRegex(ValueError, "NaN"):
            loop.run_until_complete(
                asyncio.wait([fut], timeout=float("nan")))
        self.assertFalse(fut._callbacks)

    def test_wait_invalid_args(self):
        fut = self.new_future(self.loop)

        # wait() expects a list of futures, not a future instance
        self.assertRaises(TypeError, self.loop.run_until_complete,
            asyncio.wait(fut))
        coro = coroutine_function()
        self.assertRaises(TypeError, self.loop.run_until_complete,
            asyncio.wait(coro))
        coro.close()

        # wait() expects at least a future
        self.assertRaises(ValueError, self.loop.run_until_complete,
            asyncio.wait([]))

    def test_log_destroyed_pending_task(self):

        async def kill_me(loop):
            future = self.new_future(loop)
            await future
            # at this point, the only reference to kill_me() task is
            # the Task._wakeup() method in future._callbacks
            raise Exception("code never reached")

        mock_handler = mock.Mock()
        self.loop.set_debug(True)
        self.loop.set_exception_handler(mock_handler)

        # schedule the task
        coro = kill_me(self.loop)
        task = self.new_task(self.loop, coro)
        task_ref = weakref.ref(task)

        self.assertEqual(self.all_tasks(loop=self.loop), {task})

        # execute the task so it waits for future
        self.loop.run_until_complete(asyncio.sleep(0))
        self.assertEqual(len(self.loop._ready), 0)

        coro = None
        source_traceback = task._source_traceback
        task = None

        # gh-91887: the loop owns a strong reference to every task it has not
        # finished, so dropping the last outside reference neither destroys the
        # task nor lets the GC collect it. That is the fix.
        support.gc_collect()
        mock_handler.assert_not_called()
        self.assertEqual(len(self.all_tasks(loop=self.loop)), 1)
        # closing the loop is the single release point, and it reports the
        # task it still owns immediately, without waiting for a collection
        self.loop.close()

        mock_handler.assert_called_with(self.loop, {
            'message': 'Task was destroyed but it is pending!',
            'task': mock.ANY,
            'source_traceback': source_traceback,
        })
        mock_handler.reset_mock()
        # task got resurrected by the exception handler
        support.gc_collect()

        # gh-91887: all_tasks() is empty on every closed loop, so comparing it
        # with an empty set proves nothing. The task is gone for good, and its
        # own finalizer did not report it a second time: close() claimed the
        # report without disarming _log_destroy_pending.
        self.assertIsNone(task_ref(), 'the released task is still alive')
        mock_handler.assert_not_called()

    def test_task_not_crash_without_finalization(self):
        Task = self.__class__.Task

        class Subclass(Task):
            def __del__(self):
                pass

        async def corofn():
            await asyncio.sleep(0.01)

        coro = corofn()
        task = Subclass(coro, loop = self.loop)
        task._log_destroy_pending = False

        del task

        support.gc_collect()

        coro.close()

    @mock.patch('asyncio.base_events.logger')
    def test_tb_logger_not_called_after_cancel(self, m_log):
        loop = asyncio.new_event_loop()
        self.set_event_loop(loop)

        async def coro():
            raise TypeError

        async def runner():
            task = self.new_task(loop, coro())
            await asyncio.sleep(0.05)
            task.cancel()
            task = None

        loop.run_until_complete(runner())
        self.assertFalse(m_log.error.called)

    def test_task_source_traceback(self):
        self.loop.set_debug(True)

        task = self.new_task(self.loop, coroutine_function())
        lineno = sys._getframe().f_lineno - 1
        self.assertIsInstance(task._source_traceback, list)
        self.assertEqual(task._source_traceback[-2][:3],
                         (__file__,
                          lineno,
                          'test_task_source_traceback'))
        self.loop.run_until_complete(task)

    def test_cancel_gather_1(self):
        """Ensure that a gathering future refuses to be cancelled once all
        children are done"""
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)

        fut = self.new_future(loop)
        async def create():
            # The indirection fut->child_coro is needed since otherwise the
            # gathering task is done at the same time as the child future
            async def child_coro():
                return await fut
            gather_future = asyncio.gather(child_coro())
            return asyncio.ensure_future(gather_future)
        gather_task = loop.run_until_complete(create())

        cancel_result = None
        def cancelling_callback(_):
            nonlocal cancel_result
            cancel_result = gather_task.cancel()
        fut.add_done_callback(cancelling_callback)

        fut.set_result(42) # calls the cancelling_callback after fut is done()

        # At this point the task should complete.
        loop.run_until_complete(gather_task)

        # Python issue #26923: asyncio.gather drops cancellation
        self.assertEqual(cancel_result, False)
        self.assertFalse(gather_task.cancelled())
        self.assertEqual(gather_task.result(), [42])

    def test_cancel_gather_2(self):
        cases = [
            ((), ()),
            ((None,), ()),
            (('my message',), ('my message',)),
            # Non-string values should roundtrip.
            ((5,), (5,)),
        ]
        for cancel_args, expected_args in cases:
            with self.subTest(cancel_args=cancel_args):
                loop = asyncio.new_event_loop()
                self.addCleanup(loop.close)

                async def test():
                    time = 0
                    while True:
                        time += 0.05
                        await asyncio.gather(asyncio.sleep(0.05),
                                             return_exceptions=True)
                        if time > 1:
                            return

                async def main():
                    qwe = self.new_task(loop, test())
                    await asyncio.sleep(0.2)
                    qwe.cancel(*cancel_args)
                    await qwe

                try:
                    loop.run_until_complete(main())
                except asyncio.CancelledError as exc:
                    self.assertEqual(exc.args, expected_args)
                    actual = get_innermost_context(exc)
                    self.assertEqual(
                        actual,
                        (asyncio.CancelledError, expected_args, 0),
                    )
                else:
                    self.fail(
                        'gather() does not propagate CancelledError '
                        'raised by inner task to the gather() caller.'
                    )

    def test_exception_traceback(self):
        # See http://bugs.python.org/issue28843

        async def foo():
            1 / 0

        async def main():
            task = self.new_task(self.loop, foo())
            await asyncio.sleep(0)  # skip one loop iteration
            self.assertIsNotNone(task.exception().__traceback__)

        self.loop.run_until_complete(main())

    @mock.patch('asyncio.base_events.logger')
    def test_error_in_call_soon(self, m_log):
        def call_soon(callback, *args, **kwargs):
            raise ValueError
        self.loop.call_soon = call_soon

        async def coro():
            pass

        self.assertFalse(m_log.error.called)

        with self.assertRaises(ValueError):
            gen = coro()
            try:
                self.new_task(self.loop, gen)
            finally:
                gen.close()
        gc.collect()  # For PyPy or other GCs.

        self.assertTrue(m_log.error.called)
        message = m_log.error.call_args[0][0]
        self.assertIn('Task was destroyed but it is pending', message)

        self.assertEqual(self.all_tasks(self.loop), set())

    def test_create_task_with_noncoroutine(self):
        with self.assertRaisesRegex(TypeError,
                                    "a coroutine was expected, got 123"):
            self.new_task(self.loop, 123)

        # test it for the second time to ensure that caching
        # in asyncio.iscoroutine() doesn't break things.
        with self.assertRaisesRegex(TypeError,
                                    "a coroutine was expected, got 123"):
            self.new_task(self.loop, 123)

    def test_create_task_with_async_function(self):

        async def coro():
            pass

        task = self.new_task(self.loop, coro())
        self.assertIsInstance(task, self.Task)
        self.loop.run_until_complete(task)

        # test it for the second time to ensure that caching
        # in asyncio.iscoroutine() doesn't break things.
        task = self.new_task(self.loop, coro())
        self.assertIsInstance(task, self.Task)
        self.loop.run_until_complete(task)

    def test_create_task_with_asynclike_function(self):
        task = self.new_task(self.loop, CoroLikeObject())
        self.assertIsInstance(task, self.Task)
        self.assertEqual(self.loop.run_until_complete(task), 42)

        # test it for the second time to ensure that caching
        # in asyncio.iscoroutine() doesn't break things.
        task = self.new_task(self.loop, CoroLikeObject())
        self.assertIsInstance(task, self.Task)
        self.assertEqual(self.loop.run_until_complete(task), 42)

    def test_bare_create_task(self):

        async def inner():
            return 1

        async def coro():
            task = asyncio.create_task(inner())
            self.assertIsInstance(task, self.Task)
            ret = await task
            self.assertEqual(1, ret)

        self.loop.run_until_complete(coro())

    def test_bare_create_named_task(self):

        async def coro_noop():
            pass

        async def coro():
            task = asyncio.create_task(coro_noop(), name='No-op')
            self.assertEqual(task.get_name(), 'No-op')
            await task

        self.loop.run_until_complete(coro())

    def test_context_1(self):
        cvar = contextvars.ContextVar('cvar', default='nope')

        async def sub():
            await asyncio.sleep(0.01)
            self.assertEqual(cvar.get(), 'nope')
            cvar.set('something else')

        async def main():
            self.assertEqual(cvar.get(), 'nope')
            subtask = self.new_task(loop, sub())
            cvar.set('yes')
            self.assertEqual(cvar.get(), 'yes')
            await subtask
            self.assertEqual(cvar.get(), 'yes')

        loop = asyncio.new_event_loop()
        try:
            task = self.new_task(loop, main())
            loop.run_until_complete(task)
        finally:
            loop.close()

    def test_context_not_a_context(self):
        # gh-157301
        async def coro():
            pass

        loop = asyncio.new_event_loop()
        c = coro()
        try:
            with self.assertRaises(TypeError):
                self.new_task(loop, c, context='not a context')
        finally:
            c.close()
            loop.close()

    def test_context_not_a_context_leaves_loop_usable(self):
        # gh-157301
        async def coro():
            pass

        async def main():
            c = coro()
            try:
                with self.assertRaises(TypeError):
                    self.new_task(loop, c, context='not a context',
                                  eager_start=True)
            finally:
                c.close()
            await asyncio.sleep(0)

        loop = asyncio.new_event_loop()
        loop.call_later(support.SHORT_TIMEOUT, loop.stop)
        try:
            loop.run_until_complete(self.new_task(loop, main()))
        finally:
            loop.close()

    def test_context_already_entered_leaves_loop_usable(self):
        # gh-157301
        async def coro():
            pass

        async def main():
            ctx = contextvars.copy_context()

            def inside():
                c = coro()
                try:
                    with self.assertRaises(RuntimeError):
                        self.new_task(loop, c, context=ctx, eager_start=True)
                finally:
                    c.close()

            ctx.run(inside)
            await asyncio.sleep(0)

        loop = asyncio.new_event_loop()
        loop.call_later(support.SHORT_TIMEOUT, loop.stop)
        try:
            loop.run_until_complete(self.new_task(loop, main()))
        finally:
            loop.close()

    def test_context_2(self):
        cvar = contextvars.ContextVar('cvar', default='nope')

        async def main():
            def fut_on_done(fut):
                # This change must not pollute the context
                # of the "main()" task.
                cvar.set('something else')

            self.assertEqual(cvar.get(), 'nope')

            for j in range(2):
                fut = self.new_future(loop)
                fut.add_done_callback(fut_on_done)
                cvar.set(f'yes{j}')
                loop.call_soon(fut.set_result, None)
                await fut
                self.assertEqual(cvar.get(), f'yes{j}')

                for i in range(3):
                    # Test that task passed its context to add_done_callback:
                    cvar.set(f'yes{i}-{j}')
                    await asyncio.sleep(0.001)
                    self.assertEqual(cvar.get(), f'yes{i}-{j}')

        loop = asyncio.new_event_loop()
        try:
            task = self.new_task(loop, main())
            loop.run_until_complete(task)
        finally:
            loop.close()

        self.assertEqual(cvar.get(), 'nope')

    def test_context_3(self):
        # Run 100 Tasks in parallel, each modifying cvar.

        cvar = contextvars.ContextVar('cvar', default=-1)

        async def sub(num):
            for i in range(10):
                cvar.set(num + i)
                await asyncio.sleep(random.uniform(0.001, 0.05))
                self.assertEqual(cvar.get(), num + i)

        async def main():
            tasks = []
            for i in range(100):
                task = loop.create_task(sub(random.randint(0, 10)))
                tasks.append(task)

            await asyncio.gather(*tasks)

        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(main())
        finally:
            loop.close()

        self.assertEqual(cvar.get(), -1)

    def test_context_4(self):
        cvar = contextvars.ContextVar('cvar')

        async def coro(val):
            await asyncio.sleep(0)
            cvar.set(val)

        async def main():
            ret = []
            ctx = contextvars.copy_context()
            ret.append(ctx.get(cvar))
            t1 = self.new_task(loop, coro(1), context=ctx)
            await t1
            ret.append(ctx.get(cvar))
            t2 = self.new_task(loop, coro(2), context=ctx)
            await t2
            ret.append(ctx.get(cvar))
            return ret

        loop = asyncio.new_event_loop()
        try:
            task = self.new_task(loop, main())
            ret = loop.run_until_complete(task)
        finally:
            loop.close()

        self.assertEqual([None, 1, 2], ret)

    def test_context_5(self):
        cvar = contextvars.ContextVar('cvar')

        async def coro(val):
            await asyncio.sleep(0)
            cvar.set(val)

        async def main():
            ret = []
            ctx = contextvars.copy_context()
            ret.append(ctx.get(cvar))
            t1 = asyncio.create_task(coro(1), context=ctx)
            await t1
            ret.append(ctx.get(cvar))
            t2 = asyncio.create_task(coro(2), context=ctx)
            await t2
            ret.append(ctx.get(cvar))
            return ret

        loop = asyncio.new_event_loop()
        try:
            task = self.new_task(loop, main())
            ret = loop.run_until_complete(task)
        finally:
            loop.close()

        self.assertEqual([None, 1, 2], ret)

    def test_context_6(self):
        cvar = contextvars.ContextVar('cvar')

        async def coro(val):
            await asyncio.sleep(0)
            cvar.set(val)

        async def main():
            ret = []
            ctx = contextvars.copy_context()
            ret.append(ctx.get(cvar))
            t1 = loop.create_task(coro(1), context=ctx)
            await t1
            ret.append(ctx.get(cvar))
            t2 = loop.create_task(coro(2), context=ctx)
            await t2
            ret.append(ctx.get(cvar))
            return ret

        loop = asyncio.new_event_loop()
        try:
            task = loop.create_task(main())
            ret = loop.run_until_complete(task)
        finally:
            loop.close()

        self.assertEqual([None, 1, 2], ret)

    def test_eager_start_true(self):
        name = None

        async def asyncfn():
            nonlocal name
            name = self.current_task().get_name()

        async def main():
            t = self.new_task(coro=asyncfn(), loop=asyncio.get_running_loop(), eager_start=True, name="example")
            self.assertTrue(t.done())
            self.assertEqual(name, "example")
            await t

    def test_eager_start_true_no_loop(self):
        # gh-154695: eager_start must use the resolved loop, not loop=None.
        async def asyncfn():
            return 42

        async def main():
            t = self.__class__.Task(asyncfn(), eager_start=True)
            self.assertTrue(t.done())
            self.assertEqual(await t, 42)

        asyncio.run(main(), loop_factory=asyncio.EventLoop)

    def test_eager_start_false(self):
        name = None

        async def asyncfn():
            nonlocal name
            name = self.current_task().get_name()

        async def main():
            t = self.new_task(coro=asyncfn(), loop=asyncio.get_running_loop(), eager_start=False, name="example")
            self.assertFalse(t.done())
            self.assertIsNone(name)
            await t
            self.assertEqual(name, "example")

        asyncio.run(main(), loop_factory=asyncio.EventLoop)

    def test_get_coro(self):
        loop = asyncio.new_event_loop()
        coro = coroutine_function()
        try:
            task = self.new_task(loop, coro)
            loop.run_until_complete(task)
            self.assertIs(task.get_coro(), coro)
        finally:
            loop.close()

    def test_get_context(self):
        loop = asyncio.new_event_loop()
        coro = coroutine_function()
        context = contextvars.copy_context()
        try:
            task = self.new_task(loop, coro, context=context)
            loop.run_until_complete(task)
            self.assertIs(task.get_context(), context)
        finally:
            loop.close()

    def test_task_disallow_multiple_initialization(self):
        async def foo():
            pass

        coro = foo()
        self.addCleanup(coro.close)
        task = self.new_task(self.loop, coro)
        task._log_destroy_pending = False

        with self.assertRaises(RuntimeError, msg="is already initialized"):
            task.__init__(coro, loop=self.loop)

def add_subclass_tests(cls):
    BaseTask = cls.Task
    BaseFuture = cls.Future

    if BaseTask is None or BaseFuture is None:
        return cls

    class CommonFuture:
        def __init__(self, *args, **kwargs):
            self.calls = collections.defaultdict(lambda: 0)
            super().__init__(*args, **kwargs)

        def add_done_callback(self, *args, **kwargs):
            self.calls['add_done_callback'] += 1
            return super().add_done_callback(*args, **kwargs)

    class Task(CommonFuture, BaseTask):
        pass

    class Future(CommonFuture, BaseFuture):
        pass

    def test_subclasses_ctask_cfuture(self):
        fut = self.Future(loop=self.loop)

        async def func():
            self.loop.call_soon(lambda: fut.set_result('spam'))
            return await fut

        task = self.Task(func(), loop=self.loop)

        result = self.loop.run_until_complete(task)

        self.assertEqual(result, 'spam')

        self.assertEqual(
            dict(task.calls),
            {'add_done_callback': 1})

        self.assertEqual(
            dict(fut.calls),
            {'add_done_callback': 1})

    # Add patched Task & Future back to the test case
    cls.Task = Task
    cls.Future = Future

    # Add an extra unit-test
    cls.test_subclasses_ctask_cfuture = test_subclasses_ctask_cfuture

    # Disable the "test_task_source_traceback" test
    # (the test is hardcoded for a particular call stack, which
    # is slightly different for Task subclasses)
    cls.test_task_source_traceback = None

    return cls


class SetMethodsTest:

    def test_set_result_causes_invalid_state(self):
        Future = type(self).Future
        self.loop.call_exception_handler = exc_handler = mock.Mock()

        async def foo():
            await asyncio.sleep(0.1)
            return 10

        coro = foo()
        task = self.new_task(self.loop, coro)
        Future.set_result(task, 'spam')

        self.assertEqual(
            self.loop.run_until_complete(task),
            'spam')

        exc_handler.assert_called_once()
        exc = exc_handler.call_args[0][0]['exception']
        with self.assertRaisesRegex(asyncio.InvalidStateError,
                                    r'step\(\): already done'):
            raise exc

        coro.close()

    def test_set_exception_causes_invalid_state(self):
        class MyExc(Exception):
            pass

        Future = type(self).Future
        self.loop.call_exception_handler = exc_handler = mock.Mock()

        async def foo():
            await asyncio.sleep(0.1)
            return 10

        coro = foo()
        task = self.new_task(self.loop, coro)
        Future.set_exception(task, MyExc())

        with self.assertRaises(MyExc):
            self.loop.run_until_complete(task)

        exc_handler.assert_called_once()
        exc = exc_handler.call_args[0][0]['exception']
        with self.assertRaisesRegex(asyncio.InvalidStateError,
                                    r'step\(\): already done'):
            raise exc

        coro.close()


@unittest.skipUnless(hasattr(futures, '_CFuture') and
                     hasattr(tasks, '_CTask'),
                     'requires the C _asyncio module')
class CTask_CFuture_Tests(BaseTaskTests, SetMethodsTest,
                          test_utils.TestCase):

    Task = getattr(tasks, '_CTask', None)
    Future = getattr(futures, '_CFuture', None)
    all_tasks = getattr(tasks, '_c_all_tasks', None)
    current_task = staticmethod(getattr(tasks, '_c_current_task', None))

    @threading_helper.requires_working_threading()
    def test_task_created_during_thread_state_clear(self):
        loop = self.loop
        task = None
        var = contextvars.ContextVar('var')
        # Avoid recreating the thread state's context after it is cleared.
        task_context = contextvars.Context()

        async def noop():
            pass

        class CreatesTaskOnClear:
            def __del__(self):
                nonlocal task
                task = loop.create_task(noop(), context=task_context)

        def create_finalizer():
            # gh-159041: Run the finalizer when PyThreadState_Clear()
            # clears the thread's context.
            var.set(CreatesTaskOnClear())

        # threading.Thread owns its Context, so use _thread to make the
        # Context lifetime match the thread state's lifetime.
        handle = _thread.start_joinable_thread(create_finalizer)
        handle.join(support.SHORT_TIMEOUT)
        self.assertTrue(handle.is_done(), 'thread failed to exit')
        self.assertIsNotNone(task)

        try:
            self.assertEqual(self.all_tasks(loop), {task})
        finally:
            loop.run_until_complete(task)

    def test_del__log_destroy_pending_segfault(self):
        async def coro():
            pass
        task = self.new_task(self.loop, coro())
        self.loop.run_until_complete(task)
        with self.assertRaises(AttributeError):
            del task._log_destroy_pending

    def test_get_context_uninitialized_segfault(self):
        # https://github.com/python/cpython/issues/154871

        class UninitializedTask(self.Task):
            def __init__(self, *args, **kwargs):
                pass

        task = UninitializedTask()
        self.assertIsNone(task.get_context())


@unittest.skipUnless(hasattr(futures, '_CFuture') and
                     hasattr(tasks, '_CTask'),
                     'requires the C _asyncio module')
@add_subclass_tests
class CTask_CFuture_SubclassTests(BaseTaskTests, test_utils.TestCase):

    Task = getattr(tasks, '_CTask', None)
    Future = getattr(futures, '_CFuture', None)
    all_tasks = getattr(tasks, '_c_all_tasks', None)
    current_task = staticmethod(getattr(tasks, '_c_current_task', None))


@unittest.skipUnless(hasattr(tasks, '_CTask'),
                     'requires the C _asyncio module')
@add_subclass_tests
class CTaskSubclass_PyFuture_Tests(BaseTaskTests, test_utils.TestCase):

    Task = getattr(tasks, '_CTask', None)
    Future = futures._PyFuture
    all_tasks = getattr(tasks, '_c_all_tasks', None)
    current_task = staticmethod(getattr(tasks, '_c_current_task', None))


@unittest.skipUnless(hasattr(futures, '_CFuture'),
                     'requires the C _asyncio module')
@add_subclass_tests
class PyTask_CFutureSubclass_Tests(BaseTaskTests, test_utils.TestCase):

    Future = getattr(futures, '_CFuture', None)
    Task = tasks._PyTask
    all_tasks = staticmethod(tasks._py_all_tasks)
    current_task = staticmethod(tasks._py_current_task)


@unittest.skipUnless(hasattr(tasks, '_CTask'),
                     'requires the C _asyncio module')
class CTask_PyFuture_Tests(BaseTaskTests, test_utils.TestCase):

    Task = getattr(tasks, '_CTask', None)
    Future = futures._PyFuture
    all_tasks = getattr(tasks, '_c_all_tasks', None)
    current_task = staticmethod(getattr(tasks, '_c_current_task', None))


@unittest.skipUnless(hasattr(futures, '_CFuture'),
                     'requires the C _asyncio module')
class PyTask_CFuture_Tests(BaseTaskTests, test_utils.TestCase):

    Task = tasks._PyTask
    Future = getattr(futures, '_CFuture', None)
    all_tasks = staticmethod(tasks._py_all_tasks)
    current_task = staticmethod(tasks._py_current_task)


class PyTask_PyFuture_Tests(BaseTaskTests, SetMethodsTest,
                            test_utils.TestCase):

    Task = tasks._PyTask
    Future = futures._PyFuture
    all_tasks = staticmethod(tasks._py_all_tasks)
    current_task = staticmethod(tasks._py_current_task)


@add_subclass_tests
class PyTask_PyFuture_SubclassTests(BaseTaskTests, test_utils.TestCase):
    Task = tasks._PyTask
    Future = futures._PyFuture
    all_tasks = staticmethod(tasks._py_all_tasks)
    current_task = staticmethod(tasks._py_current_task)

@unittest.skipUnless(hasattr(tasks, '_CTask'),
                     'requires the C _asyncio module')
class CTask_Future_Tests(test_utils.TestCase):

    def test_foobar(self):
        class Fut(asyncio.Future):
            @property
            def get_loop(self):
                raise AttributeError

        async def coro():
            await fut
            return 'spam'

        self.loop = asyncio.new_event_loop()
        try:
            fut = Fut(loop=self.loop)
            self.loop.call_later(0.1, fut.set_result, 1)
            task = self.loop.create_task(coro())
            res = self.loop.run_until_complete(task)
        finally:
            self.loop.close()

        self.assertEqual(res, 'spam')


class BaseTaskIntrospectionTests:
    _register_task = None
    _unregister_task = None
    _enter_task = None
    _leave_task = None
    all_tasks = None
    Task = None

    def test_register_task_resurrection(self):
        register_task = self._register_task
        class EvilLoop:
            def get_debug(self):
                return False

            def call_exception_handler(self, context):
                register_task(context["task"])

        async def coro_fn ():
            pass

        coro = coro_fn()
        self.addCleanup(coro.close)
        loop = EvilLoop()
        with self.assertRaises(AttributeError):
            self.Task(coro, loop=loop)



    def test_register_task_on_loop_without_attribute_space(self):
        # gh-91887: the registry is not an attribute on the loop, so a loop
        # that cannot hold one is tracked like any other.
        class SlotsLoop:
            __slots__ = ()

        class TaskLike:
            def __init__(self, loop):
                self._loop = loop

            def done(self):
                return False

        loop = SlotsLoop()
        task = TaskLike(loop)
        try:
            self._register_task(task)
            # Registration is visible, not merely tolerated.
            self.assertEqual(self.all_tasks(loop), {task})
        finally:
            self._unregister_task(task)
        self.assertEqual(self.all_tasks(loop), set())

    def test__register_task_1(self):
        class TaskLike:
            @property
            def _loop(self):
                return loop

            def done(self):
                return False

        task = TaskLike()
        loop = mock.Mock()

        self.assertEqual(self.all_tasks(loop), set())
        self._register_task(task)
        self.assertEqual(self.all_tasks(loop), {task})
        self._unregister_task(task)

    def test__register_task_2(self):
        class TaskLike:
            def get_loop(self):
                return loop

            def done(self):
                return False

        task = TaskLike()
        loop = mock.Mock()

        self.assertEqual(self.all_tasks(loop), set())
        self._register_task(task)
        self.assertEqual(self.all_tasks(loop), {task})
        self._unregister_task(task)

    def test__register_task_3(self):
        class TaskLike:
            def get_loop(self):
                return loop

            def done(self):
                return True

        task = TaskLike()
        loop = mock.Mock()

        self.assertEqual(self.all_tasks(loop), set())
        self._register_task(task)
        self.assertEqual(self.all_tasks(loop), set())
        self._unregister_task(task)

    def test__enter_task(self):
        task = mock.Mock()
        loop = mock.Mock()
        # _enter_task is called by Task.__step while the loop
        # is running, so set the loop as the running loop
        # for a more realistic test.
        asyncio._set_running_loop(loop)
        self.assertIsNone(self.current_task(loop))
        self._enter_task(loop, task)
        self.assertIs(self.current_task(loop), task)
        self._leave_task(loop, task)
        asyncio._set_running_loop(None)

    def test__enter_task_failure(self):
        task1 = mock.Mock()
        task2 = mock.Mock()
        loop = mock.Mock()
        asyncio._set_running_loop(loop)
        self._enter_task(loop, task1)
        with self.assertRaises(RuntimeError):
            self._enter_task(loop, task2)
        self.assertIs(self.current_task(loop), task1)
        self._leave_task(loop, task1)
        asyncio._set_running_loop(None)

    def test__leave_task(self):
        task = mock.Mock()
        loop = mock.Mock()
        asyncio._set_running_loop(loop)
        self._enter_task(loop, task)
        self._leave_task(loop, task)
        self.assertIsNone(self.current_task(loop))
        asyncio._set_running_loop(None)

    def test__leave_task_failure1(self):
        task1 = mock.Mock()
        task2 = mock.Mock()
        loop = mock.Mock()
        # _leave_task is called by Task.__step while the loop
        # is running, so set the loop as the running loop
        # for a more realistic test.
        asyncio._set_running_loop(loop)
        self._enter_task(loop, task1)
        with self.assertRaises(RuntimeError):
            self._leave_task(loop, task2)
        self.assertIs(self.current_task(loop), task1)
        self._leave_task(loop, task1)
        asyncio._set_running_loop(None)

    def test__leave_task_failure2(self):
        task = mock.Mock()
        loop = mock.Mock()
        asyncio._set_running_loop(loop)
        with self.assertRaises(RuntimeError):
            self._leave_task(loop, task)
        self.assertIsNone(self.current_task(loop))
        asyncio._set_running_loop(None)

    def test__unregister_task(self):
        class TaskLike:
            def __init__(self, loop):
                self._loop = loop

            def done(self):
                return False

        loop = mock.Mock()
        task = TaskLike(loop)
        self._register_task(task)
        # Registration has to have happened for the removal below to mean
        # anything: a task that was never registered is also absent afterwards.
        self.assertIn(task, self.all_tasks(loop))
        self._unregister_task(task)
        self.assertNotIn(task, self.all_tasks(loop))

    def test__unregister_task_not_registered(self):
        task = mock.Mock()
        loop = mock.Mock()
        self._unregister_task(task)
        self.assertEqual(self.all_tasks(loop), set())


class OwnerThreadTests(test_utils.TestCase):
    # gh-91887: the profiler reports, per registry, the native id of the thread
    # that registered the loop's tasks. Loops registered on one thread must all
    # report the same id, and a loop registered on another thread must report a
    # different one. The id is the thread's native id, the same value
    # threading.get_native_id() returns (gettid() on Linux), so it is not a
    # pthread_self() value; the tests still only compare the ids with each
    # other, because that is all the profiler's contract promises.

    def _tids(self):
        import _remote_debugging
        infos = _remote_debugging.RemoteUnwinder(
            os.getpid()).get_all_awaited_by()
        return {info[0] for info in infos}

    # The profiler reads the PyRuntime section of this process, so this needs
    # what the _remote_debugging tests themselves need: a platform and the
    # permissions to inspect a process. It is their guard, not a list of ours.
    @support.requires_remote_subprocess_debugging()
    def test_loops_report_the_thread_that_registered_their_tasks(self):
        if tasks._pending_tasks_c is None:
            self.skipTest('needs the accelerator: the profiler walks the C registry')
        try:
            import _remote_debugging  # noqa: F401
        except ImportError:
            self.skipTest('needs _remote_debugging')

        async def coro():
            await asyncio.sleep(10)

        before = self._tids()

        # Two loops on this thread: both registries must report this thread.
        loops = [asyncio.new_event_loop(), asyncio.new_event_loop()]
        try:
            pending = [loop.create_task(coro()) for loop in loops]
            mine = self._tids() - before
            self.assertEqual(len(mine), 1, mine)
        finally:
            for task in pending:
                task.cancel()
                _close_coro(task)
            for loop in loops:
                loop.close()

        # One loop on another thread: its registry must report a different id.
        other = {}

        def run():
            loop = asyncio.new_event_loop()
            try:
                task = loop.create_task(coro())
                other['ids'] = self._tids() - before - mine
                task.cancel()
                _close_coro(task)
            finally:
                loop.close()

        thread = threading.Thread(target=run)
        thread.start()
        thread.join(30)

        self.assertTrue(other.get('ids'), 'no id from the second thread')
        self.assertFalse(other['ids'] & mine,
                         (mine, other['ids']))


@support.requires_fork()
class ForkTests(test_utils.TestCase):
    # gh-91887: a forked child inherits the parent's registries, and with them
    # any registry lock a thread of the parent was holding at fork(). The child
    # has only the forking thread, so asyncio.events resets those locks from its
    # after-in-child hook. These tests use os.fork() directly; the child always
    # ends with os._exit() so no cleanup runs on a half-reset interpreter.

    def _fork_and_report(self, body):
        r, w = os.pipe()
        open_fds = [r, w]

        def close_fds():
            # The parent closes its write end itself below, so this must not
            # close that number a second time: by the end of the test it may
            # belong to something else.
            while open_fds:
                try:
                    os.close(open_fds.pop())
                except OSError:
                    pass

        self.addCleanup(close_fds)
        pid = os.fork()
        if pid == 0:
            # child
            try:
                signal.signal(signal.SIGALRM, signal.SIG_DFL)
                signal.alarm(30)      # never hang the suite on a stuck lock
                os.write(w, body())
            except BaseException as exc:
                os.write(w, b'ERROR:' + ascii(exc).encode())
            finally:
                os._exit(0)
        # The parent's copy of the write end is closed before the read. While
        # it stayed open the pipe never reached EOF, so a child that died
        # without writing left the parent blocked in read() for the rest of the
        # run: a dead child has to surface as a failed assertion, not as a hung
        # suite. With the write end closed, such a child gives b'' here and the
        # caller's assertion is what fails.
        os.close(w)
        open_fds.remove(w)
        try:
            # The deadline is the second guard: a child that never gets to its
            # own alarm still fails this read instead of stopping the suite.
            ready, _, _ = select.select([r], [], [], 60)
            if not ready:
                self.fail('the forked child did not answer within 60 seconds')
            result = os.read(r, 100)
        finally:
            support.wait_process(pid, exitcode=0, timeout=60)
        return result

    @warnings_helper.ignore_fork_in_thread_deprecation_warnings()
    def test_child_that_dies_without_writing_does_not_block_the_parent(self):
        # gh-91887: the helper must end its read when the child is gone,
        # whether or not the child wrote anything. Before the parent closed its
        # own write end, this call blocked forever instead of returning.
        def die_without_writing():
            os._exit(0)

        self.assertEqual(self._fork_and_report(die_without_writing), b'')

    @warnings_helper.ignore_fork_in_thread_deprecation_warnings()
    def test_child_runs_the_lock_reset_hook(self):
        # This covers the wiring, not the effect: it fails if asyncio.events
        # stops calling the hook in the child, and it would still pass if the
        # hook itself did nothing, because nothing here can hold a registry lock
        # in the parent at fork time. The effect needs a thread inside
        # register_task when the fork happens, which no Python code can arrange;
        # TSan and the free-threaded suite are what exercise that.
        seen = []
        orig = asyncio.events._reinit_locks_after_fork
        asyncio.events._reinit_locks_after_fork = lambda: seen.append(1)
        self.addCleanup(setattr, asyncio.events,
                        '_reinit_locks_after_fork', orig)

        result = self._fork_and_report(
            lambda: b'RAN:%d' % len(seen))
        self.assertEqual(result, b'RAN:1')

    @warnings_helper.ignore_fork_in_thread_deprecation_warnings()
    def test_child_can_use_the_inherited_registry(self):
        # The real hook, on a registry the child inherited: the child takes the
        # registry's lock and must not wait on one that no thread in the child
        # can release. This is a smoke test for that path, not a proof of the
        # reset: the parent holds no registry lock when it forks, so a hook that
        # did nothing would pass it too.
        if asyncio.events._reinit_locks_after_fork is None:
            self.skipTest('needs the C accelerator')

        async def coro():
            await asyncio.sleep(10)

        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        task = loop.create_task(coro())

        result = self._fork_and_report(
            lambda: b'OK:%d' % len(asyncio.all_tasks(loop)))
        self.assertEqual(result, b'OK:1')

        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            loop.run_until_complete(task)


class IssueScenarioTests(test_utils.TestCase):
    # gh-91887: the three shapes from the issue. In each one the only reference
    # to a pending task is the one asyncio itself keeps, so on a build where
    # that reference is a weak set the collector tears the task down mid-flight:
    # the coroutine is closed, its finally blocks run at a random point, and the
    # "destroyed but it is pending" report arrives then instead of at close.
    # Each test builds the task inside a function of its own, so no reference of
    # the test's is left holding it while gc runs.

    def _loop_with_handler(self, reported):
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        loop.set_exception_handler(lambda loop, ctx: reported.append(ctx))
        return loop

    def _assert_untouched_by_gc(self, ref, cleanup):
        for _ in range(3):
            gc.collect()
        task = ref()
        self.assertIsNotNone(
            task, 'the pending task was collected while it was still running')
        self.assertEqual(cleanup, [],
                         'the pending task was torn down while it was running')
        self.assertFalse(task.done())
        self.assertIsNotNone(task.get_coro().cr_frame,
                             'the coroutine was closed')

    def test_shielded_task_with_no_outside_reference(self):
        reported = []
        cleanup = []
        loop = self._loop_with_handler(reported)

        async def body():
            try:
                # The shield's inner future has no reference outside this task.
                await asyncio.shield(loop.create_future())
            finally:
                cleanup.append('body')

        def make():
            task = loop.create_task(body())
            loop.run_until_complete(asyncio.sleep(0))
            loop.run_until_complete(asyncio.sleep(0))
            return weakref.ref(task)

        ref = make()
        self._assert_untouched_by_gc(ref, cleanup)
        self.assertEqual(reported, [], 'reported before the loop was closed')
        loop.close()
        self.assertEqual(len(reported), 1, reported)
        self.assertIn('destroyed but it is pending',
                      reported[0].get('message', ''))
        self.assertEqual(cleanup, [])

    def test_gather_sibling_with_no_outside_reference(self):
        reported = []
        cleanup = []
        loop = self._loop_with_handler(reported)

        async def bad():
            await asyncio.sleep(0)
            raise ValueError

        async def slow():
            try:
                await loop.create_future()
            finally:
                cleanup.append('slow')

        async def main():
            # return_exceptions=False: the gather completes with the error and
            # the sibling it started is left with no reference outside the loop.
            try:
                await asyncio.gather(bad(), slow())
            except ValueError:
                pass

        def make():
            loop.run_until_complete(main())
            (sibling,) = asyncio.all_tasks(loop)
            return weakref.ref(sibling)

        ref = make()
        self._assert_untouched_by_gc(ref, cleanup)
        loop.close()
        # gather disables the destroy-pending message for the tasks it starts
        # itself (tasks.py, "the caller can't control it"), so the task is
        # released at close without a report.
        self.assertEqual(reported, [])

    def test_read_with_no_reference_to_the_reader(self):
        reported = []
        cleanup = []
        loop = self._loop_with_handler(reported)

        async def body():
            # The reader is reachable only from this task's own frame.
            reader = asyncio.StreamReader()
            try:
                await reader.read(10)
            finally:
                cleanup.append('body')

        def make():
            task = loop.create_task(body())
            loop.run_until_complete(asyncio.sleep(0))
            loop.run_until_complete(asyncio.sleep(0))
            return weakref.ref(task)

        ref = make()
        self._assert_untouched_by_gc(ref, cleanup)
        self.assertEqual(reported, [], 'reported before the loop was closed')
        loop.close()
        self.assertEqual(len(reported), 1, reported)
        self.assertIn('destroyed but it is pending',
                      reported[0].get('message', ''))
        self.assertEqual(cleanup, [])


class MixedRegistrationTests(test_utils.TestCase):
    # gh-91887: a task registered through the C path and a task registered
    # through the private Python path are both owned by the loop, both appear in
    # asyncio.all_tasks(), and both are reported when the loop is closed.

    def setUp(self):
        super().setUp()
        self.loop = asyncio.new_event_loop()
        self.set_event_loop(self.loop)

    def tearDown(self):
        self.loop.close()
        super().tearDown()

    def test_both_registration_paths_are_visible_and_reported(self):
        if not hasattr(tasks, '_c_register_task'):
            self.skipTest('needs the C accelerator for the mixed case')

        reported = []
        self.loop.set_exception_handler(
            lambda loop, ctx: reported.append(ctx['task']))

        async def coro():
            await asyncio.sleep(10)

        c_task = self.loop.create_task(coro())            # C path
        py_task = tasks._PyTask(coro(), loop=self.loop)   # Python path
        self.assertIsNot(c_task, py_task)

        self.assertEqual(tasks._c_all_tasks(self.loop), {c_task, py_task})
        self.assertEqual(tasks._py_all_tasks(self.loop), {c_task, py_task})
        self.assertEqual(asyncio.all_tasks(self.loop), {c_task, py_task})

        self.loop.close()
        # Length first: a set comparison alone cannot tell one report of each
        # task from two reports of one of them.
        self.assertEqual(len(reported), 2, reported)
        self.assertEqual(set(reported), {c_task, py_task})
        _close_coro(c_task)
        _close_coro(py_task)


class PyIntrospectionTests(test_utils.TestCase, BaseTaskIntrospectionTests):
    _register_task = staticmethod(tasks._py_register_task)
    _unregister_task = staticmethod(tasks._py_unregister_task)
    _enter_task = staticmethod(tasks._py_enter_task)
    _leave_task = staticmethod(tasks._py_leave_task)
    all_tasks = staticmethod(tasks._py_all_tasks)
    current_task = staticmethod(tasks._py_current_task)

    def test_register_task_rejects_object_the_registry_cannot_report(self):
        # gh-91887: the registry keeps a strong reference to what it is given
        # and reports what is still pending when the loop is closed, so it
        # refuses an object that cannot answer done().
        class NotATask:
            def __init__(self, loop):
                self._loop = loop

        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        with self.assertRaises(TypeError):
            self._register_task(NotATask(loop))
        self.assertEqual(self.all_tasks(loop), set())
    Task = tasks._PyTask


@unittest.skipUnless(hasattr(tasks, '_c_register_task'),
                     'requires the C _asyncio module')
class CIntrospectionTests(test_utils.TestCase, BaseTaskIntrospectionTests):
    if hasattr(tasks, '_c_register_task'):
        _register_task = staticmethod(tasks._c_register_task)
        _unregister_task = staticmethod(tasks._c_unregister_task)
        _enter_task = staticmethod(tasks._c_enter_task)
        _leave_task = staticmethod(tasks._c_leave_task)
        all_tasks = staticmethod(tasks._c_all_tasks)
        current_task = staticmethod(tasks._c_current_task)
        Task = tasks._CTask
    else:
        _register_task = _unregister_task = _enter_task = _leave_task = None



class BaseCurrentLoopTests:
    current_task = None

    def setUp(self):
        super().setUp()
        self.loop = asyncio.new_event_loop()
        self.set_event_loop(self.loop)

    def new_task(self, coro):
        raise NotImplementedError

    def test_current_task_no_running_loop(self):
        self.assertIsNone(self.current_task(loop=self.loop))

    def test_current_task_no_running_loop_implicit(self):
        with self.assertRaisesRegex(RuntimeError, 'no running event loop'):
            self.current_task()

    def test_current_task_with_implicit_loop(self):
        async def coro():
            self.assertIs(self.current_task(loop=self.loop), task)

            self.assertIs(self.current_task(None), task)
            self.assertIs(self.current_task(), task)

        task = self.new_task(coro())
        self.loop.run_until_complete(task)
        self.assertIsNone(self.current_task(loop=self.loop))


class PyCurrentLoopTests(BaseCurrentLoopTests, test_utils.TestCase):
    current_task = staticmethod(tasks._py_current_task)

    def new_task(self, coro):
        return tasks._PyTask(coro, loop=self.loop)


@unittest.skipUnless(hasattr(tasks, '_CTask') and
                     hasattr(tasks, '_c_current_task'),
                     'requires the C _asyncio module')
class CCurrentLoopTests(BaseCurrentLoopTests, test_utils.TestCase):
    if hasattr(tasks, '_c_current_task'):
        current_task = staticmethod(tasks._c_current_task)
    else:
        current_task = None

    def new_task(self, coro):
        return getattr(tasks, '_CTask')(coro, loop=self.loop)


class GenericTaskTests(test_utils.TestCase):

    def test_future_subclass(self):
        self.assertIsSubclass(asyncio.Task, asyncio.Future)

    @support.cpython_only
    def test_asyncio_module_compiled(self):
        if sys.modules.get('_asyncio', 1) is None:
            self.skipTest('the accelerator is blocked for this run')
        # Because of circular imports it's easy to make _asyncio
        # module non-importable.  This is a simple test that will
        # fail on systems where C modules were successfully compiled
        # (hence the test for _functools etc), but _asyncio somehow didn't.
        try:
            import _functools  # noqa: F401
            import _json       # noqa: F401
            import _pickle     # noqa: F401
        except ImportError:
            self.skipTest('C modules are not available')
        else:
            try:
                import _asyncio  # noqa: F401
            except ImportError:
                self.fail('_asyncio module is missing')


class GatherTestsBase:

    def setUp(self):
        super().setUp()
        self.one_loop = self.new_test_loop()
        self.other_loop = self.new_test_loop()
        self.set_event_loop(self.one_loop, cleanup=False)

    def _run_loop(self, loop):
        while loop._ready:
            test_utils.run_briefly(loop)

    def _check_success(self, **kwargs):
        a, b, c = [self.one_loop.create_future() for i in range(3)]
        fut = self._gather(*self.wrap_futures(a, b, c), **kwargs)
        cb = test_utils.MockCallback()
        fut.add_done_callback(cb)
        b.set_result(1)
        a.set_result(2)
        self._run_loop(self.one_loop)
        self.assertEqual(cb.called, False)
        self.assertFalse(fut.done())
        c.set_result(3)
        self._run_loop(self.one_loop)
        cb.assert_called_once_with(fut)
        self.assertEqual(fut.result(), [2, 1, 3])

    def test_success(self):
        self._check_success()
        self._check_success(return_exceptions=False)

    def test_result_exception_success(self):
        self._check_success(return_exceptions=True)

    def test_one_exception(self):
        a, b, c, d, e = [self.one_loop.create_future() for i in range(5)]
        fut = self._gather(*self.wrap_futures(a, b, c, d, e))
        cb = test_utils.MockCallback()
        fut.add_done_callback(cb)
        exc = ZeroDivisionError()
        a.set_result(1)
        b.set_exception(exc)
        self._run_loop(self.one_loop)
        self.assertTrue(fut.done())
        cb.assert_called_once_with(fut)
        self.assertIs(fut.exception(), exc)
        # Does nothing
        c.set_result(3)
        d.cancel()
        e.set_exception(RuntimeError())
        e.exception()

    def test_return_exceptions(self):
        a, b, c, d = [self.one_loop.create_future() for i in range(4)]
        fut = self._gather(*self.wrap_futures(a, b, c, d),
                           return_exceptions=True)
        cb = test_utils.MockCallback()
        fut.add_done_callback(cb)
        exc = ZeroDivisionError()
        exc2 = RuntimeError()
        b.set_result(1)
        c.set_exception(exc)
        a.set_result(3)
        self._run_loop(self.one_loop)
        self.assertFalse(fut.done())
        d.set_exception(exc2)
        self._run_loop(self.one_loop)
        self.assertTrue(fut.done())
        cb.assert_called_once_with(fut)
        self.assertEqual(fut.result(), [3, 1, exc, exc2])

    def test_env_var_debug(self):
        code = '\n'.join((
            'import asyncio.coroutines',
            'print(asyncio.coroutines._is_debug_mode())'))

        # Test with -E to not fail if the unit test was run with
        # PYTHONASYNCIODEBUG set to a non-empty string
        sts, stdout, stderr = assert_python_ok('-E', '-c', code)
        self.assertEqual(stdout.rstrip(), b'False')

        sts, stdout, stderr = assert_python_ok('-c', code,
                                               PYTHONASYNCIODEBUG='',
                                               PYTHONDEVMODE='')
        self.assertEqual(stdout.rstrip(), b'False')

        sts, stdout, stderr = assert_python_ok('-c', code,
                                               PYTHONASYNCIODEBUG='1',
                                               PYTHONDEVMODE='')
        self.assertEqual(stdout.rstrip(), b'True')

        sts, stdout, stderr = assert_python_ok('-E', '-c', code,
                                               PYTHONASYNCIODEBUG='1',
                                               PYTHONDEVMODE='')
        self.assertEqual(stdout.rstrip(), b'False')

        # -X dev
        sts, stdout, stderr = assert_python_ok('-E', '-X', 'dev',
                                               '-c', code)
        self.assertEqual(stdout.rstrip(), b'True')


class FutureGatherTests(GatherTestsBase, test_utils.TestCase):

    def wrap_futures(self, *futures):
        return futures

    def _gather(self, *args, **kwargs):
        return asyncio.gather(*args, **kwargs)

    def test_constructor_empty_sequence_without_loop(self):
        with self.assertRaisesRegex(RuntimeError, 'no current event loop'):
            asyncio.gather()

    def test_constructor_empty_sequence_use_running_loop(self):
        async def gather():
            return asyncio.gather()
        fut = self.one_loop.run_until_complete(gather())
        self.assertIsInstance(fut, asyncio.Future)
        self.assertIs(fut._loop, self.one_loop)
        self._run_loop(self.one_loop)
        self.assertTrue(fut.done())
        self.assertEqual(fut.result(), [])

    def test_constructor_empty_sequence_use_global_loop(self):
        # Deprecated in 3.10, undeprecated in 3.12
        asyncio.set_event_loop(self.one_loop)
        self.addCleanup(asyncio.set_event_loop, None)
        fut = asyncio.gather()
        self.assertIsInstance(fut, asyncio.Future)
        self.assertIs(fut._loop, self.one_loop)
        self._run_loop(self.one_loop)
        self.assertTrue(fut.done())
        self.assertEqual(fut.result(), [])

    def test_constructor_heterogenous_futures(self):
        fut1 = self.one_loop.create_future()
        fut2 = self.other_loop.create_future()
        with self.assertRaises(ValueError):
            asyncio.gather(fut1, fut2)

    def test_constructor_homogenous_futures(self):
        children = [self.other_loop.create_future() for i in range(3)]
        fut = asyncio.gather(*children)
        self.assertIs(fut._loop, self.other_loop)
        self._run_loop(self.other_loop)
        self.assertFalse(fut.done())
        fut = asyncio.gather(*children)
        self.assertIs(fut._loop, self.other_loop)
        self._run_loop(self.other_loop)
        self.assertFalse(fut.done())

    def test_one_cancellation(self):
        a, b, c, d, e = [self.one_loop.create_future() for i in range(5)]
        fut = asyncio.gather(a, b, c, d, e)
        cb = test_utils.MockCallback()
        fut.add_done_callback(cb)
        a.set_result(1)
        b.cancel()
        self._run_loop(self.one_loop)
        self.assertTrue(fut.done())
        cb.assert_called_once_with(fut)
        self.assertFalse(fut.cancelled())
        self.assertIsInstance(fut.exception(), asyncio.CancelledError)
        # Does nothing
        c.set_result(3)
        d.cancel()
        e.set_exception(RuntimeError())
        e.exception()

    def test_result_exception_one_cancellation(self):
        a, b, c, d, e, f = [self.one_loop.create_future()
                            for i in range(6)]
        fut = asyncio.gather(a, b, c, d, e, f, return_exceptions=True)
        cb = test_utils.MockCallback()
        fut.add_done_callback(cb)
        a.set_result(1)
        zde = ZeroDivisionError()
        b.set_exception(zde)
        c.cancel()
        self._run_loop(self.one_loop)
        self.assertFalse(fut.done())
        d.set_result(3)
        e.cancel()
        rte = RuntimeError()
        f.set_exception(rte)
        res = self.one_loop.run_until_complete(fut)
        self.assertIsInstance(res[2], asyncio.CancelledError)
        self.assertIsInstance(res[4], asyncio.CancelledError)
        res[2] = res[4] = None
        self.assertEqual(res, [1, zde, None, 3, None, rte])
        cb.assert_called_once_with(fut)


class CoroutineGatherTests(GatherTestsBase, test_utils.TestCase):

    def wrap_futures(self, *futures):
        coros = []
        for fut in futures:
            async def coro(fut=fut):
                return await fut
            coros.append(coro())
        return coros

    def _gather(self, *args, **kwargs):
        async def coro():
            return asyncio.gather(*args, **kwargs)
        return self.one_loop.run_until_complete(coro())

    def test_constructor_without_loop(self):
        async def coro():
            return 'abc'
        gen1 = coro()
        self.addCleanup(gen1.close)
        gen2 = coro()
        self.addCleanup(gen2.close)
        with self.assertRaisesRegex(RuntimeError, 'no current event loop'):
            asyncio.gather(gen1, gen2)

    def test_constructor_use_running_loop(self):
        async def coro():
            return 'abc'
        gen1 = coro()
        gen2 = coro()
        async def gather():
            return asyncio.gather(gen1, gen2)
        fut = self.one_loop.run_until_complete(gather())
        self.assertIs(fut._loop, self.one_loop)
        self.one_loop.run_until_complete(fut)

    def test_constructor_use_global_loop(self):
        # Deprecated in 3.10, undeprecated in 3.12
        async def coro():
            return 'abc'
        asyncio.set_event_loop(self.other_loop)
        self.addCleanup(asyncio.set_event_loop, None)
        gen1 = coro()
        gen2 = coro()
        fut = asyncio.gather(gen1, gen2)
        self.assertIs(fut._loop, self.other_loop)
        self.other_loop.run_until_complete(fut)

    def test_duplicate_coroutines(self):
        async def coro(s):
            return s
        c = coro('abc')
        fut = self._gather(c, c, coro('def'), c)
        self._run_loop(self.one_loop)
        self.assertEqual(fut.result(), ['abc', 'abc', 'def', 'abc'])

    def test_cancellation_broadcast(self):
        # Cancelling outer() cancels all children.
        proof = 0
        waiter = self.one_loop.create_future()

        async def inner():
            nonlocal proof
            await waiter
            proof += 1

        child1 = asyncio.ensure_future(inner(), loop=self.one_loop)
        child2 = asyncio.ensure_future(inner(), loop=self.one_loop)
        gatherer = None

        async def outer():
            nonlocal proof, gatherer
            gatherer = asyncio.gather(child1, child2)
            await gatherer
            proof += 100

        f = asyncio.ensure_future(outer(), loop=self.one_loop)
        test_utils.run_briefly(self.one_loop)
        self.assertTrue(f.cancel())
        with self.assertRaises(asyncio.CancelledError):
            self.one_loop.run_until_complete(f)
        self.assertFalse(gatherer.cancel())
        self.assertTrue(waiter.cancelled())
        self.assertTrue(child1.cancelled())
        self.assertTrue(child2.cancelled())
        test_utils.run_briefly(self.one_loop)
        self.assertEqual(proof, 0)

    def test_exception_marking(self):
        # Test for the first line marked "Mark exception retrieved."

        async def inner(f):
            await f
            raise RuntimeError('should not be ignored')

        a = self.one_loop.create_future()
        b = self.one_loop.create_future()

        async def outer():
            await asyncio.gather(inner(a), inner(b))

        f = asyncio.ensure_future(outer(), loop=self.one_loop)
        test_utils.run_briefly(self.one_loop)
        a.set_result(None)
        test_utils.run_briefly(self.one_loop)
        b.set_result(None)
        test_utils.run_briefly(self.one_loop)
        self.assertIsInstance(f.exception(), RuntimeError)

    def test_issue46672(self):
        with mock.patch(
            'asyncio.base_events.BaseEventLoop.call_exception_handler',
        ):
            async def coro(s):
                return s
            c = coro('abc')

            with self.assertRaises(TypeError):
                self._gather(c, {})
            self._run_loop(self.one_loop)
            # NameError should not happen:
            self.one_loop.call_exception_handler.assert_not_called()


class RunCoroutineThreadsafeTests(test_utils.TestCase):
    """Test case for asyncio.run_coroutine_threadsafe."""

    def setUp(self):
        super().setUp()
        self.loop = asyncio.new_event_loop()
        self.set_event_loop(self.loop) # Will cleanup properly

    async def add(self, a, b, fail=False, cancel=False):
        """Wait 0.05 second and return a + b."""
        await asyncio.sleep(0.05)
        if fail:
            raise RuntimeError("Fail!")
        if cancel:
            asyncio.current_task(self.loop).cancel()
            await asyncio.sleep(0)
        return a + b

    def target(self, fail=False, cancel=False, timeout=None,
               advance_coro=False):
        """Run add coroutine in the event loop."""
        coro = self.add(1, 2, fail=fail, cancel=cancel)
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        if advance_coro:
            # this is for test_run_coroutine_threadsafe_task_factory_exception;
            # otherwise it spills errors and breaks **other** unittests, since
            # 'target' is interacting with threads.

            # With this call, `coro` will be advanced.
            self.loop.call_soon_threadsafe(coro.send, None)
        try:
            return future.result(timeout)
        finally:
            future.done() or future.cancel()

    def test_run_coroutine_threadsafe(self):
        """Test coroutine submission from a thread to an event loop."""
        future = self.loop.run_in_executor(None, self.target)
        result = self.loop.run_until_complete(future)
        self.assertEqual(result, 3)

    def test_run_coroutine_threadsafe_with_exception(self):
        """Test coroutine submission from a thread to an event loop
        when an exception is raised."""
        future = self.loop.run_in_executor(None, self.target, True)
        with self.assertRaises(RuntimeError) as exc_context:
            self.loop.run_until_complete(future)
        self.assertIn("Fail!", exc_context.exception.args)

    def test_run_coroutine_threadsafe_with_timeout(self):
        """Test coroutine submission from a thread to an event loop
        when a timeout is raised."""
        callback = lambda: self.target(timeout=0)
        future = self.loop.run_in_executor(None, callback)
        with self.assertRaises(asyncio.TimeoutError):
            self.loop.run_until_complete(future)
        test_utils.run_briefly(self.loop)
        # Check that there's no pending task (add has been cancelled)
        for task in asyncio.all_tasks(self.loop):
            self.assertTrue(task.done())

    def test_run_coroutine_threadsafe_task_cancelled(self):
        """Test coroutine submission from a thread to an event loop
        when the task is cancelled."""
        callback = lambda: self.target(cancel=True)
        future = self.loop.run_in_executor(None, callback)
        with self.assertRaises(asyncio.CancelledError):
            self.loop.run_until_complete(future)

    def test_run_coroutine_threadsafe_task_factory_exception(self):
        """Test coroutine submission from a thread to an event loop
        when the task factory raise an exception."""

        def task_factory(loop, coro):
            raise NameError

        run = self.loop.run_in_executor(
            None, lambda: self.target(advance_coro=True))

        # Set exception handler
        callback = test_utils.MockCallback()
        self.loop.set_exception_handler(callback)

        # Set corrupted task factory
        self.addCleanup(self.loop.set_task_factory,
                        self.loop.get_task_factory())
        self.loop.set_task_factory(task_factory)

        # Run event loop
        with self.assertRaises(NameError) as exc_context:
            self.loop.run_until_complete(run)

        # Check exceptions
        self.assertEqual(len(callback.call_args_list), 1)
        (loop, context), kwargs = callback.call_args
        self.assertEqual(context['exception'], exc_context.exception)

    def test_run_coroutine_threadsafe_and_cancel(self):
        task = None
        thread_future = None
        # Use a custom task factory to capture the created Task
        def task_factory(loop, coro):
            nonlocal task
            task = asyncio.Task(coro, loop=loop)
            return task

        self.addCleanup(self.loop.set_task_factory,
                        self.loop.get_task_factory())

        async def target():
            nonlocal thread_future
            self.loop.set_task_factory(task_factory)
            thread_future = asyncio.run_coroutine_threadsafe(asyncio.sleep(10), self.loop)
            await asyncio.sleep(0)

            thread_future.cancel()

        self.loop.run_until_complete(target())
        self.assertTrue(task.cancelled())
        self.assertTrue(thread_future.cancelled())


class SleepTests(test_utils.TestCase):
    def setUp(self):
        super().setUp()
        self.loop = asyncio.new_event_loop()
        self.set_event_loop(self.loop)

    def tearDown(self):
        self.loop.close()
        self.loop = None
        super().tearDown()

    def test_sleep_zero(self):
        result = 0

        def inc_result(num):
            nonlocal result
            result += num

        async def coro():
            self.loop.call_soon(inc_result, 1)
            self.assertEqual(result, 0)
            num = await asyncio.sleep(0, result=10)
            self.assertEqual(result, 1) # inc'ed by call_soon
            inc_result(num) # num should be 11

        self.loop.run_until_complete(coro())
        self.assertEqual(result, 11)


class CompatibilityTests(test_utils.TestCase):
    # Tests for checking a bridge between old-styled coroutines
    # and async/await syntax

    def setUp(self):
        super().setUp()
        self.loop = asyncio.new_event_loop()
        self.set_event_loop(self.loop)

    def tearDown(self):
        self.loop.close()
        self.loop = None
        super().tearDown()


class ReportOnceTests(test_utils.TestCase):
    # gh-91887: close() reports the tasks it releases, and disarms the task's
    # own destroy-pending report so the same task is not reported a second time
    # when it is finally collected.

    def test_pending_task_is_reported_once(self):
        reported = []
        loop = asyncio.new_event_loop()
        loop.set_exception_handler(lambda l, ctx: reported.append(ctx['message']))

        async def park():
            await asyncio.sleep(100)

        task = loop.create_task(park())
        loop.run_until_complete(asyncio.sleep(0))
        loop.close()
        self.assertEqual(len(reported), 1, reported)
        self.assertIn('destroyed but it is pending', reported[0])
        # gh-91887: the report is claimed without touching the user's opt-out,
        # so the attribute still says what the user set and a second claim is
        # refused. A close() that disarmed the flag would fail both of these.
        self.assertIs(task._log_destroy_pending, True)
        self.assertFalse(tasks._mark_task_reported(task))

        del task, loop
        support.gc_collect()
        self.assertEqual(len(reported), 1, reported)

    def test_pending_python_task_is_reported_once(self):
        # gh-91887: the Python Task claims the report through the same single
        # place the C Task uses, so close() and __del__ cannot both report it.
        reported = []
        loop = asyncio.new_event_loop()
        loop.set_exception_handler(lambda l, ctx: reported.append(ctx['message']))

        async def park():
            await asyncio.sleep(100)

        task = tasks._PyTask(park(), loop=loop)
        loop.run_until_complete(asyncio.sleep(0))
        loop.close()
        self.assertEqual(len(reported), 1, reported)
        self.assertIn('destroyed but it is pending', reported[0])
        # The Python task keeps the same contract: the claim is separate from
        # the user's opt-out, which close() leaves alone.
        self.assertIs(task._log_destroy_pending, True)
        self.assertFalse(tasks._mark_task_reported(task))

        del task, loop
        support.gc_collect()
        self.assertEqual(len(reported), 1, reported)

    def test_falsy_opt_out_is_honoured_at_close(self):
        # The opt-out is read for truth, which is how the finalizer has always
        # read it, so a value that is falsy without being False still suppresses
        # the message.
        reported = []
        loop = asyncio.new_event_loop()
        loop.set_exception_handler(lambda l, ctx: reported.append(ctx['task']))

        async def park():
            await asyncio.sleep(100)

        quiet = tasks._PyTask(park(), loop=loop)
        quiet._log_destroy_pending = 0
        loud = tasks._PyTask(park(), loop=loop)
        loop.run_until_complete(asyncio.sleep(0))
        loop.close()
        # The loud task is the control: without it this test would pass on a
        # build where close() reports nothing at all.
        self.assertEqual(reported, [loud])
        _close_coro(quiet)
        _close_coro(loud)

    def test_an_exception_from_a_handler_propagates_out_of_close(self):
        # gh-91887: close() contains its own release and report machinery, not
        # the user's exception handler. A handler that raises is not swallowed,
        # and the executor shutdown still happens.
        loop = asyncio.new_event_loop()
        self.addCleanup(asyncio.set_event_loop, None)
        executor = mock.Mock()
        loop._default_executor = executor
        seen = []

        def handler(loop_, context):
            seen.append(context['message'])
            raise SystemExit(7)

        loop.set_exception_handler(handler)

        async def coro():
            await asyncio.sleep(10)

        task = loop.create_task(coro())
        try:
            with self.assertRaises(SystemExit) as cm:
                loop.close()
            self.assertEqual(cm.exception.code, 7)
        finally:
            if not loop.is_closed():
                loop.close()
            task.cancel()
            # The loop never stepped this task, so its coroutine is still open
            # and closing the loop does not close it.
            _close_coro(task)
        self.assertEqual(seen, ['Task was destroyed but it is pending!'])
        executor.shutdown.assert_called_once_with(wait=False)

    def test_an_ordinary_handler_error_does_not_escape_close(self):
        # gh-91887: close() runs inside asyncio.run()'s finally, so an ordinary
        # error from the handler must not replace the program's real exception.
        # It is contained, the remaining tasks are still reported, and the
        # executor is still shut down.
        loop = asyncio.new_event_loop()
        self.addCleanup(asyncio.set_event_loop, None)
        executor = mock.Mock()
        loop._default_executor = executor
        seen = []

        def handler(loop_, context):
            seen.append(context['task'])
            raise RuntimeError('handler boom')

        loop.set_exception_handler(handler)

        async def coro():
            await asyncio.sleep(10)

        first = loop.create_task(coro())
        second = loop.create_task(coro())
        try:
            loop.close()
        finally:
            if not loop.is_closed():
                loop.close()
            for task in (first, second):
                task.cancel()
                _close_coro(task)
        self.assertEqual(seen, [first, second])
        executor.shutdown.assert_called_once_with(wait=False)

    def test_close_does_not_raise_when_the_release_fails(self):
        # A loop whose attribute access raises for the private name cannot
        # release its tasks. close() must not raise, as it did not before the
        # loop owned tasks, and the executor shutdown must still happen. The
        # loop holds a real pending task here, so an empty release and a failed
        # one cannot be confused: a close() that released nothing at all would
        # leave the snapshot below empty too.
        base = asyncio.new_event_loop()
        self.addCleanup(base.close)
        loop_type = type(base)

        async def park():
            await asyncio.sleep(100)

        def refuse(self, name):
            if name == '_asyncio_tasks':
                raise RuntimeError('no registry for you')
            return object.__getattribute__(self, name)

        loop = loop_type()
        self.addCleanup(loop.close)
        executor = mock.Mock()
        loop._default_executor = executor
        reported = []
        loop.set_exception_handler(lambda l, ctx: reported.append(ctx['task']))
        task = loop.create_task(park())

        # The registry is published by the first registration, so the refusal
        # has to start after the task exists. That is the only way to get a
        # real pending task onto a loop whose release then fails.
        loop_type.__getattribute__ = refuse
        try:
            loop.close()
        finally:
            del loop_type.__getattribute__

        # close() ran past the failed release to its end: it reported nothing
        # (it released nothing to report) and shut the executor down anyway.
        executor.shutdown.assert_called_once_with(wait=False)
        self.assertIsNone(loop._default_executor)
        self.assertTrue(loop._executor_shutdown_called)
        self.assertEqual(reported, [])
        # The release never happened, so the loop still owns the task. This is
        # the assertion an empty release cannot satisfy.
        self.assertEqual(list(tasks._pending_tasks_snapshot(loop)), [task])
        self.assertFalse(task.done())

        # Only the lookup failed: with it working again the loop releases the
        # task it was still holding, so nothing was lost.
        self.assertEqual(tasks._release_loop_tasks(loop), [task])
        # The loop is closed, so this task will never run and never be
        # reported; silence the finalizer that runs when it is collected.
        task._log_destroy_pending = False
        _close_coro(task)

        # Control: on a loop that can release, close() does release and report,
        # so the assertions above cannot pass by close() doing nothing at all.
        control_reported = []
        control = asyncio.new_event_loop()
        self.addCleanup(control.close)
        control.set_exception_handler(
            lambda loop_, ctx: control_reported.append(ctx['task']))
        control_task = control.create_task(park())
        control.run_until_complete(asyncio.sleep(0))
        control.close()
        self.assertEqual(control_reported, [control_task])
        _close_coro(control_task)

    def test_both_registration_paths_agree(self):
        # gh-91887: both registries report what is still pending at close(), so
        # both paths accept and refuse the same objects.
        class NoDone:
            def __init__(self, loop):
                self._loop = loop

        class Duck:
            def __init__(self, loop):
                self._loop = loop

            def done(self):
                return False

        if not hasattr(tasks, '_c_register_task'):
            self.skipTest('needs the C accelerator')
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)

        for register in (tasks._py_register_task, tasks._c_register_task):
            with self.assertRaises(TypeError):
                register(NoDone(loop))

        duck = Duck(loop)
        tasks._py_register_task(duck)
        try:
            self.assertIn(duck, asyncio.all_tasks(loop))
        finally:
            tasks._py_unregister_task(duck)
        tasks._c_register_task(duck)
        try:
            self.assertIn(duck, asyncio.all_tasks(loop))
        finally:
            tasks._c_unregister_task(duck)


class CollectedLoopTests(test_utils.TestCase):
    # gh-91887: a pending task holds its loop strongly, so the only way a loop
    # dropped with pending tasks can be collected is if the ownership edge back
    # to the tasks is visible to the collector. That is the claim the registry's
    # traverse exists for, and this is the test that fails without it.

    def test_dropped_loop_with_pending_tasks_is_collected(self):
        reported = []
        loop = asyncio.new_event_loop()
        loop.set_exception_handler(lambda l, ctx: reported.append(ctx['message']))
        ref = weakref.ref(loop)

        async def park():
            await asyncio.sleep(100)

        loop.create_task(park())
        loop.run_until_complete(asyncio.sleep(0))
        # The loop is dropped on purpose: close() is what releases the
        # registry, so this test must not call it. Two things follow from that,
        # and both are handled here rather than left to chance.
        #
        # The loop's destructor warns that it was never closed. Under -W error
        # that warning is raised inside __del__, which aborts the destructor
        # before its own close() and leaves the self-pipe sockets open for
        # their finalizers to complain about, which is how this test turned
        # into unraisable warnings on CI. So the warning is filtered for the
        # collection, the way test_windows_events handles a deliberately
        # unclosed resource, and the destructor gets to finish.
        #
        # The self-pipe is held here for the same reason: while these two
        # sockets are alive their finalizers cannot run, so the destructor's
        # close() is the only thing that closes them.
        self_pipe = (loop._ssock, loop._csock)
        del loop
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', ResourceWarning)
            support.gc_collect()
        for sock in self_pipe:
            sock.close()
        self.assertIsNone(ref(), 'the loop was not collected')
        # And the pending task was reported on the way out, from the loop's
        # own close(), not from a destructor running user code.
        self.assertTrue(reported)
        self.assertIn('destroyed but it is pending', reported[0])


class RegistryGrowthTests(test_utils.TestCase):
    # gh-91887: the registry's array is replaced when it fills up. The
    # replacement must not lose a task, install a half-copied array, or leave
    # an unregister unable to find its task in the array that replaced it.

    def test_growing_the_array_keeps_every_task(self):
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)

        async def coro():
            await asyncio.sleep(10)

        # Well past the first allocation, so the array is replaced several
        # times (8, 16, 32, 64, 128).
        created = [loop.create_task(coro()) for _ in range(100)]
        self.assertEqual(len(asyncio.all_tasks(loop)), 100)

        for task in created:
            task.cancel()
        loop.run_until_complete(asyncio.sleep(0))
        self.assertEqual(asyncio.all_tasks(loop), set())
        for task in created:
            self.assertTrue(task.done())


class FinishedTaskTests(test_utils.TestCase):
    # gh-91887: completion must remove the task from the registry itself.
    # all_tasks() filters done() tasks, so a registry that never dropped a
    # finished task would pass the rest of the suite; this asserts the snapshot
    # directly, for both Task classes and every way a task can finish.

    def _run_to_error(self, loop, task):
        with self.assertRaises(ValueError):
            loop.run_until_complete(task)

    def _run_to_cancel(self, loop, task):
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            loop.run_until_complete(task)

    def test_completed_task_leaves_the_registry(self):
        async def returns():
            return 1

        async def raises():
            raise ValueError

        async def sleeps():
            await asyncio.sleep(10)

        shapes = {
            'return': (returns, lambda loop, task: loop.run_until_complete(task)),
            'raise': (raises, self._run_to_error),
            'cancel': (sleeps, self._run_to_cancel),
        }
        classes = (('Task', asyncio.Task), ('_PyTask', tasks._PyTask))
        for label, cls in classes:
            for name, (make_coro, complete) in shapes.items():
                with self.subTest(task=label, shape=name):
                    loop = asyncio.new_event_loop()
                    self.addCleanup(loop.close)
                    task = cls(make_coro(), loop=loop)
                    ref = weakref.ref(task)
                    self.assertEqual(len(asyncio.all_tasks(loop)), 1)
                    complete(loop, task)
                    self.assertEqual(list(tasks._pending_tasks_snapshot(loop)), [])
                    del task
                    support.gc_collect()
                    self.assertIsNone(
                        ref(), 'the loop still holds a finished task')

    def test_eager_task_that_completes_leaves_the_registry(self):
        async def returns():
            return 1

        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        loop.set_task_factory(asyncio.eager_task_factory)

        async def main():
            task = asyncio.ensure_future(returns())
            ref = weakref.ref(task)
            self.assertTrue(task.done())
            # main() itself is pending here, so the snapshot is not empty; the
            # finished eager task must not be in it.
            self.assertNotIn(task, list(tasks._pending_tasks_snapshot(loop)))
            del task
            support.gc_collect()
            self.assertIsNone(ref(), 'the loop still holds a finished eager task')

        loop.run_until_complete(main())


class FallbackContainerTests(test_utils.TestCase):
    # gh-91887: with the accelerator present, _pending_tasks() and
    # _release_loop_tasks() are the C hooks and they read the loop's own
    # container, so a Python fallback container under the same name would be
    # write-only: nothing would read it, close() would neither release nor
    # report from it, and the loop attribute would pin the task for the loop's
    # lifetime. It must therefore never be created beside the C one.

    class Taskish:
        def __init__(self, loop):
            self._loop = loop

        def done(self):
            return False

    def test_the_fallback_container_is_never_created_beside_the_c_one(self):
        if not hasattr(tasks, '_register_py_task_c'):
            self.skipTest('needs the C accelerator')

        class FakeLoop:
            pass

        class Foreign:
            pass

        # The C side accepts the loop: it creates its own container under the
        # private name, and the fallback must leave that alone.
        loop = FakeLoop()
        self.assertTrue(tasks._register_py_task_c(loop, self.Taskish(loop)))
        self.assertIsNone(tasks._loop_task_registry(loop, create=True))
        self.assertEqual(type(loop._asyncio_tasks).__name__, '_LoopTaskSet')

        # The C side refuses the loop: the fallback must refuse it too rather
        # than create a container no hook would ever read.
        stuck = Foreign()
        stuck._asyncio_tasks = object()
        self.assertFalse(
            tasks._register_py_task_c(stuck, self.Taskish(stuck)))
        self.assertIsNone(tasks._loop_task_registry(stuck, create=True))
        self.assertNotIsInstance(
            stuck._asyncio_tasks, tasks._LoopTaskRegistry)


class NoAcceleratorTests(test_utils.TestCase):
    # gh-91887: the fallback must have the same observable behaviour as the C
    # path, and the only way to know is to run it with the accelerator blocked.
    # It has to be a subprocess: asyncio imports _asyncio once, at import time.

    SCRIPT = """
import gc
import sys
import weakref
sys.modules['_asyncio'] = None
import asyncio
from asyncio import tasks

assert tasks._register_py_task_c is None, 'the accelerator was not blocked'

# The fallback still runs.
async def main():
    task = asyncio.ensure_future(asyncio.sleep(0))
    await task
asyncio.run(main())

# The loop owns the task, all_tasks sees it, and close() releases and reports
# it with the same message the C path uses.
reported = []
loop = asyncio.new_event_loop()
loop.set_exception_handler(lambda l, ctx: reported.append(ctx['message']))

async def park():
    await asyncio.sleep(100)

loop.create_task(park())
loop.run_until_complete(asyncio.sleep(0))
assert len(asyncio.all_tasks(loop)) == 1, asyncio.all_tasks(loop)
loop.close()
assert len(reported) == 1, reported
assert 'destroyed but it is pending' in reported[0], reported
assert asyncio.all_tasks(loop) == set(), asyncio.all_tasks(loop)

# A loop that already uses the private name keeps it, exactly as the C path
# does: the fallback must not overwrite a value the loop stores there.
loop = asyncio.new_event_loop()
mine = object()
loop._asyncio_tasks = mine
loop.create_task(park())
loop.run_until_complete(asyncio.sleep(0))
assert loop._asyncio_tasks is mine, loop._asyncio_tasks
loop.close()
assert loop._asyncio_tasks is mine, loop._asyncio_tasks

# And a released registry stays released: a task created after close() is not
# tracked by it, and the registry's reference count does not grow.
loop = asyncio.new_event_loop()
seed = loop.create_task(park())
loop.run_until_complete(asyncio.sleep(0))
loop.close()
registry = loop.__dict__['_asyncio_tasks']
before = sys.getrefcount(registry)
coro_obj = park()
try:
    loop.create_task(coro_obj)
except RuntimeError:
    pass
else:
    raise AssertionError('a closed loop accepted a task')
finally:
    coro_obj.close()
assert sys.getrefcount(registry) == before, (before, sys.getrefcount(registry))

# A task type the loop cannot own keeps the pre-3.16 behaviour in this build
# too: it goes to the module weak set and is still visible to all_tasks(),
# which is what the C build does with the same object.
class Duck:
    def __init__(self, loop):
        self._loop = loop

    def done(self):
        return False

loop = asyncio.new_event_loop()
duck = Duck(loop)
tasks._py_register_task(duck)
assert duck in asyncio.all_tasks(loop), asyncio.all_tasks(loop)
tasks._py_unregister_task(duck)
assert duck not in asyncio.all_tasks(loop), asyncio.all_tasks(loop)

# And it is not kept alive: the module weak set holds it weakly, so the last
# reference going away collects it while the loop is still open, which is what
# "the loop does not own a task type that is not an asyncio.Task" means.
duck = Duck(loop)
tasks._py_register_task(duck)
assert duck in asyncio.all_tasks(loop), asyncio.all_tasks(loop)
ref = weakref.ref(duck)
del duck
gc.collect()
assert ref() is None, ref()
assert asyncio.all_tasks(loop) == set(), asyncio.all_tasks(loop)
loop.close()

# gh-91887: a registration that arrives after close() must not revive the
# released registry. The task goes nowhere all_tasks() reports, and a second
# release has nothing left to give back. The C path refuses the loop here, and
# the fallback has to answer the same way.
loop = asyncio.new_event_loop()
loop.create_task(park())
loop.run_until_complete(asyncio.sleep(0))
loop.close()
late = Duck(loop)
tasks._py_register_task(late)
# The released container is not revived: the loop's registry stays empty and a
# second release has nothing to give back. The duck is not loop-owned, so it
# goes to the module weak set, where all_tasks() still reports it - the C build
# does the same with a closed loop, which refuses the registry for the same
# reason.
assert tasks._pending_tasks_snapshot(loop) == [], tasks._pending_tasks_snapshot(loop)
assert tasks._loop_task_registry(loop, create=True) is None
assert tasks._release_loop_tasks(loop) == [], tasks._release_loop_tasks(loop)
print('ok')
"""

    def test_fallback_owns_reports_and_releases(self):
        _, out, err = assert_python_ok('-c', self.SCRIPT)
        self.assertIn(b'ok', out)



class EagerRegistrationTests(test_utils.TestCase):
    # gh-91887: the eager set holds weak references, so registering a task that
    # is not an _asyncio.Task does not keep it alive.

    def test_eager_registration_holds_a_foreign_task_strongly(self):
        # gh-91887: a task that is not an _asyncio.Task is held by the module
        # across its first eager step, as it was before, and need not support
        # weak references.
        class NotWeakrefable:
            __slots__ = ()

            def done(self):
                return False

        task = NotWeakrefable()
        # The Python path holds it in a plain set, which does not need the
        # object to support weak references...
        tasks._py_register_eager_task(task)
        try:
            self.assertIn(task, tasks._eager_tasks)
        finally:
            tasks._py_unregister_eager_task(task)
        self.assertNotIn(task, tasks._eager_tasks)
        # ...and the C path accepts the same object, which it could not while
        # its set was a WeakSet.
        tasks._register_eager_task(task)
        tasks._unregister_eager_task(task)



class CloseReportTests(test_utils.TestCase):
    # gh-91887: close() releases through a supported hook and then reports.


    def test_release_hook_returns_the_pending_tasks(self):
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)

        async def coro():
            await asyncio.sleep(10)

        task = loop.create_task(coro())
        released = tasks._release_loop_tasks(loop)
        self.assertEqual(released, [task])
        self.assertEqual(asyncio.all_tasks(loop), set())
        self.assertEqual(tasks._release_loop_tasks(loop), [])
        task.cancel()
        _close_coro(task)

    def test_closed_loop_owns_nothing(self):
        if tasks._register_py_task_c is None:
            self.skipTest('needs the accelerator')
        loop = asyncio.new_event_loop()

        async def coro():
            await asyncio.sleep(10)

        task = loop.create_task(coro())
        loop.close()

        self.assertEqual(tasks._pending_tasks_snapshot(loop), [])
        self.assertEqual(tasks._release_loop_tasks(loop), [])
        # Registering after close() must not build a registry that no close()
        # will ever release.
        self.assertFalse(tasks._register_py_task_c(loop, object()))
        self.assertEqual(tasks._pending_tasks_snapshot(loop), [])
        _close_coro(task)

    def test_opt_out_is_honoured_at_close(self):
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        reported = []
        loop.set_exception_handler(lambda l, ctx: reported.append(ctx['task']))

        async def coro():
            await asyncio.sleep(10)

        quiet = loop.create_task(coro())
        quiet._log_destroy_pending = False
        loud = loop.create_task(coro())
        loop.close()
        self.assertEqual(reported, [loud])
        _close_coro(quiet)
        _close_coro(loud)

    def test_task_on_loop_that_rejects_attributes(self):
        # The registry is written to the loop's instance dictionary directly, so
        # a loop whose __setattr__ raises still gets one. The patch goes on
        # before the first registration, which is the only registration that
        # publishes the registry.
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        real_setattr = type(loop).__setattr__

        async def coro():
            await asyncio.sleep(10)

        def refuse(self, name, value):
            raise AttributeError(name)

        type(loop).__setattr__ = refuse
        try:
            task = loop.create_task(coro())
        finally:
            type(loop).__setattr__ = real_setattr

        self.assertEqual(asyncio.all_tasks(loop), {task})
        self.assertEqual(tasks._release_loop_tasks(loop), [task])
        _close_coro(task)

    def test_loop_that_uses_the_private_name_keeps_it(self):
        # gh-91887: when the loop already uses the private name for something of
        # its own, the registry leaves that value alone and the loop falls back
        # to the module weak set instead of being tracked.
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        mine = object()
        loop._asyncio_tasks = mine
        ran = []

        async def coro():
            ran.append('ran')

        task = loop.create_task(coro())
        self.assertIs(loop._asyncio_tasks, mine)
        self.assertEqual(asyncio.all_tasks(loop), {task})

        loop.run_until_complete(task)
        self.assertEqual(ran, ['ran'])
        self.assertIs(loop._asyncio_tasks, mine)
        self.assertEqual(asyncio.all_tasks(loop), set())


class RegistrationFailureTests(test_utils.TestCase):
    # gh-91887: the C path registers a task before it queues the task's first
    # step, and takes the registration back when either step fails. A loop that
    # refuses one of the two is the only way to reach those unwinds from
    # Python. Each test asserts all three outcomes: create_task raises, the
    # loop is left with nothing to run, and the coroutine was never started.

    def _loop_type(self):
        base = asyncio.new_event_loop()
        self.addCleanup(base.close)
        return type(base)

    def test_create_task_raises_when_the_registry_lookup_fails(self):
        if not hasattr(tasks, '_CTask'):
            self.skipTest('needs the C accelerator: this is the C unwind')
        loop_type = self._loop_type()

        class RefusingLoop(loop_type):
            refusing = True

            def __getattr__(self, name):
                if name == '_asyncio_tasks' and self.refusing:
                    raise RuntimeError('no registry for you')
                return super().__getattribute__(name)

        loop = RefusingLoop()
        self.addCleanup(loop.close)

        async def coro():
            return 1

        c = coro()
        self.addCleanup(c.close)
        with self.assertRaisesRegex(RuntimeError, 'no registry'):
            loop.create_task(c)
        # The step was never queued...
        self.assertEqual(len(loop._ready), 0, loop._ready)
        self.assertEqual(len(loop._scheduled), 0, loop._scheduled)
        # ...and the coroutine was never started, so it never ran.
        self.assertEqual(inspect.getcoroutinestate(c), inspect.CORO_CREATED)

        # The failure left nothing behind: the same loop tracks a task created
        # afterwards, and runs it.
        loop.refusing = False
        task = loop.create_task(coro())
        self.assertEqual(asyncio.all_tasks(loop), {task})
        loop.run_until_complete(task)
        self.assertEqual(asyncio.all_tasks(loop), set())

    def test_python_task_unregisters_when_the_step_cannot_be_queued(self):
        # gh-91887: the Python Task registers before it queues its first step
        # and takes the registration back when queueing fails, the way the C
        # Task does. Queueing first left a task whose registration raised still
        # scheduled to run, with nothing tracking it.
        loop_type = self._loop_type()

        class RefusingLoop(loop_type):
            refusing = True

            def __getattr__(self, name):
                if name == '_asyncio_tasks' and self.refusing:
                    raise RuntimeError('no registry for you')
                return super().__getattribute__(name)

        loop = RefusingLoop()
        self.addCleanup(loop.close)

        async def coro():
            return 1

        c = coro()
        self.addCleanup(c.close)
        # The registration is what fails here. Queueing the step first would
        # leave it scheduled, and the coroutine would then run untracked.
        with self.assertRaisesRegex(RuntimeError, 'no registry'):
            tasks._PyTask(c, loop=loop)
        loop.refusing = False
        # Nothing was left behind: the loop holds no task and has nothing
        # queued, and the coroutine was never started.
        self.assertEqual(list(tasks._pending_tasks_snapshot(loop)), [])
        self.assertEqual(asyncio.all_tasks(loop), set())
        self.assertEqual(len(loop._ready), 0, loop._ready)
        self.assertEqual(inspect.getcoroutinestate(c), inspect.CORO_CREATED)

    def test_create_task_unregisters_when_the_step_cannot_be_queued(self):
        if not hasattr(tasks, '_CTask'):
            self.skipTest('needs the C accelerator: this is the C unwind')
        loop_type = self._loop_type()

        class RefusingCallSoon(loop_type):
            def call_soon(self, callback, *args, context=None):
                raise RuntimeError('no step for you')

        loop = RefusingCallSoon()
        self.addCleanup(loop.close)
        reported = []
        loop.set_exception_handler(
            lambda l, ctx: reported.append(ctx['message']))

        async def coro():
            return 1

        c = coro()
        self.addCleanup(c.close)
        with self.assertRaisesRegex(RuntimeError, 'no step'):
            loop.create_task(c)
        # The registration was taken back, so the loop holds nothing and
        # all_tasks() does not report a task that can never run.
        self.assertEqual(list(tasks._pending_tasks_snapshot(loop)), [])
        self.assertEqual(asyncio.all_tasks(loop), set())
        self.assertEqual(len(loop._ready), 0, loop._ready)
        self.assertEqual(inspect.getcoroutinestate(c), inspect.CORO_CREATED)
        # Nothing owns the task, so it died at once and its own finalizer
        # reported it, which is what a task that never reached the loop has
        # always done.
        support.gc_collect()
        self.assertEqual(len(reported), 1, reported)
        self.assertIn('destroyed but it is pending', reported[0])


if __name__ == '__main__':
    unittest.main()
