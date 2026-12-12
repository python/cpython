"""Tests for base_events.py"""

import asyncio
import contextvars
import threading
import unittest
import weakref

from unittest import mock
from asyncio import tasks
from test.test_asyncio import utils as test_utils
from test.support.script_helper import assert_python_ok

MOCK_ANY = mock.ANY


def tearDownModule():
    asyncio.set_event_loop(None)


class EagerTaskFactoryLoopTests:

    Task = None

    def run_coro(self, coro):
        """
        Helper method to run the `coro` coroutine in the test event loop.
        It helps with making sure the event loop is running before starting
        to execute `coro`. This is important for testing the eager step
        functionality, since an eager step is taken only if the event loop
        is already running.
        """

        async def coro_runner():
            self.assertTrue(asyncio.get_event_loop().is_running())
            return await coro

        return self.loop.run_until_complete(coro)

    def setUp(self):
        super().setUp()
        self.loop = asyncio.new_event_loop()
        self.eager_task_factory = asyncio.create_eager_task_factory(self.Task)
        self.loop.set_task_factory(self.eager_task_factory)
        self.set_event_loop(self.loop)

    def test_eager_task_factory_set(self):
        self.assertIsNotNone(self.eager_task_factory)
        self.assertIs(self.loop.get_task_factory(), self.eager_task_factory)

        async def noop(): pass

        async def run():
            t = self.loop.create_task(noop())
            self.assertIsInstance(t, self.Task)
            await t

        self.run_coro(run())

    def test_await_future_during_eager_step(self):

        async def set_result(fut, val):
            fut.set_result(val)

        async def run():
            fut = self.loop.create_future()
            t = self.loop.create_task(set_result(fut, 'my message'))
            # assert the eager step completed the task
            self.assertTrue(t.done())
            return await fut

        self.assertEqual(self.run_coro(run()), 'my message')

    def test_awaited_by_during_eager_step(self):
        async def run():
            parent = asyncio.current_task()

            async def coro():
                self.assertEqual(asyncio.current_task()._asyncio_awaited_by,
                                 frozenset({parent}))

            t = self.loop.create_task(coro())
            self.assertFalse(t._asyncio_awaited_by)
            await t

        self.run_coro(run())

    def test_eager_completion(self):

        async def coro():
            return 'hello'

        async def run():
            t = self.loop.create_task(coro())
            # assert the eager step completed the task
            self.assertTrue(t.done())
            return await t

        self.assertEqual(self.run_coro(run()), 'hello')

    def test_block_after_eager_step(self):

        async def coro():
            await asyncio.sleep(0.1)
            return 'finished after blocking'

        async def run():
            t = self.loop.create_task(coro())
            self.assertFalse(t.done())
            result = await t
            self.assertTrue(t.done())
            return result

        self.assertEqual(self.run_coro(run()), 'finished after blocking')

    def test_cancellation_after_eager_completion(self):

        async def coro():
            return 'finished without blocking'

        async def run():
            t = self.loop.create_task(coro())
            t.cancel()
            result = await t
            # finished task can't be cancelled
            self.assertFalse(t.cancelled())
            return result

        self.assertEqual(self.run_coro(run()), 'finished without blocking')

    def test_cancellation_after_eager_step_blocks(self):

        async def coro():
            await asyncio.sleep(0.1)
            return 'finished after blocking'

        async def run():
            t = self.loop.create_task(coro())
            t.cancel('cancellation message')
            self.assertGreater(t.cancelling(), 0)
            result = await t

        with self.assertRaises(asyncio.CancelledError) as cm:
            self.run_coro(run())

        self.assertEqual('cancellation message', cm.exception.args[0])

    def test_current_task(self):
        captured_current_task = None

        async def coro():
            nonlocal captured_current_task
            captured_current_task = asyncio.current_task()
            # verify the task before and after blocking is identical
            await asyncio.sleep(0.1)
            self.assertIs(asyncio.current_task(), captured_current_task)

        async def run():
            t = self.loop.create_task(coro())
            self.assertIs(captured_current_task, t)
            await t

        self.run_coro(run())
        captured_current_task = None

    def test_all_tasks_with_eager_completion(self):
        captured_all_tasks = None

        async def coro():
            nonlocal captured_all_tasks
            captured_all_tasks = asyncio.all_tasks()

        async def run():
            t = self.loop.create_task(coro())
            self.assertIn(t, captured_all_tasks)
            self.assertNotIn(t, asyncio.all_tasks())

        self.run_coro(run())

    def test_all_tasks_with_blocking(self):
        captured_eager_all_tasks = None

        async def coro(fut1, fut2):
            nonlocal captured_eager_all_tasks
            captured_eager_all_tasks = asyncio.all_tasks()
            await fut1
            fut2.set_result(None)

        async def run():
            fut1 = self.loop.create_future()
            fut2 = self.loop.create_future()
            t = self.loop.create_task(coro(fut1, fut2))
            self.assertIn(t, captured_eager_all_tasks)
            self.assertIn(t, asyncio.all_tasks())
            fut1.set_result(None)
            await fut2
            self.assertNotIn(t, asyncio.all_tasks())

        self.run_coro(run())

    def test_context_vars(self):
        cv = contextvars.ContextVar('cv', default=0)

        coro_first_step_ran = False
        coro_second_step_ran = False

        async def coro():
            nonlocal coro_first_step_ran
            nonlocal coro_second_step_ran
            self.assertEqual(cv.get(), 1)
            cv.set(2)
            self.assertEqual(cv.get(), 2)
            coro_first_step_ran = True
            await asyncio.sleep(0.1)
            self.assertEqual(cv.get(), 2)
            cv.set(3)
            self.assertEqual(cv.get(), 3)
            coro_second_step_ran = True

        async def run():
            cv.set(1)
            t = self.loop.create_task(coro())
            self.assertTrue(coro_first_step_ran)
            self.assertFalse(coro_second_step_ran)
            self.assertEqual(cv.get(), 1)
            await t
            self.assertTrue(coro_second_step_ran)
            self.assertEqual(cv.get(), 1)

        self.run_coro(run())

    def test_staggered_race_with_eager_tasks(self):
        # See https://github.com/python/cpython/issues/124309

        async def fail():
            # Raise without suspending: staggered_race() cancels unfinished
            # coroutines once another one wins, so yielding first could turn
            # this into a CancelledError when the event loop is busy.
            raise ValueError("no good")

        async def blocked():
            fut = asyncio.Future()
            await fut

        async def run():
            winner, index, excs = await asyncio.staggered.staggered_race(
                [
                    lambda: blocked(),
                    lambda: asyncio.sleep(1, result="sleep1"),
                    lambda: fail()
                ],
                delay=0.25
            )
            self.assertEqual(winner, 'sleep1')
            self.assertEqual(index, 1)
            self.assertIsNone(excs[index])
            self.assertIsInstance(excs[0], asyncio.CancelledError)
            self.assertIsInstance(excs[2], ValueError)

        self.run_coro(run())

    def test_staggered_race_with_eager_tasks_no_delay(self):
        # See https://github.com/python/cpython/issues/124309
        async def fail():
            raise ValueError("no good")

        async def run():
            winner, index, excs = await asyncio.staggered.staggered_race(
                [
                    lambda: fail(),
                    lambda: asyncio.sleep(1, result="sleep1"),
                    lambda: asyncio.sleep(0, result="sleep0"),
                ],
                delay=None
            )
            self.assertEqual(winner, 'sleep1')
            self.assertEqual(index, 1)
            self.assertIsNone(excs[index])
            self.assertIsInstance(excs[0], ValueError)
            self.assertEqual(len(excs), 2)

        self.run_coro(run())

    def test_eager_start_false(self):
        name = None

        async def asyncfn():
            nonlocal name
            name = asyncio.current_task().get_name()

        async def main():
            t = asyncio.get_running_loop().create_task(
                asyncfn(), eager_start=False, name="example"
            )
            self.assertFalse(t.done())
            self.assertIsNone(name)
            await t
            self.assertEqual(name, "example")

        self.run_coro(main())


    def test_failed_eager_start_does_not_register_the_task(self):
        # gh-91887: a task whose eager step raised before it could suspend is
        # never stepped again, so the loop must not own it. Otherwise
        # asyncio.run() waits on a task that can never complete.
        async def coro():
            return 1

        async def park():
            await asyncio.sleep(10)

        async def main():
            loop = asyncio.get_running_loop()
            ctx = contextvars.Context()
            counts = []

            def enter():
                # Control first: an eager task that starts and suspends is
                # owned by the loop, so 2 is what "registered" looks like here.
                # Without it, a count of 1 would also be right on an
                # implementation that never registers anything.
                control = self.Task(park(), loop=loop, eager_start=True)
                before = len(asyncio.all_tasks(loop))
                coro_obj = coro()
                try:
                    with self.assertRaises(RuntimeError):
                        self.Task(coro_obj, loop=loop, context=ctx,
                                  eager_start=True)
                finally:
                    # The failed task never took ownership of the coroutine.
                    coro_obj.close()
                after = len(asyncio.all_tasks(loop))
                counts.append((before, after))
                control.cancel()

            ctx.run(enter)
            self.assertEqual(counts, [(2, 2)])

        # Bounded: when the failed task is wrongly registered, asyncio.run()
        # waits on it forever, and this has to fail rather than hang the suite.
        errors = []

        def run():
            try:
                asyncio.run(main())
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(30)
        self.assertFalse(thread.is_alive(), 'asyncio.run() did not finish')
        if errors:
            raise errors[0]

class PyEagerTaskFactoryLoopTests(EagerTaskFactoryLoopTests, test_utils.TestCase):
    Task = tasks._PyTask

    def setUp(self):
        self._all_tasks = asyncio.all_tasks
        self._current_task = asyncio.current_task
        asyncio.current_task = asyncio.tasks.current_task = asyncio.tasks._py_current_task
        asyncio.all_tasks = asyncio.tasks.all_tasks = asyncio.tasks._py_all_tasks

        futures = asyncio.futures

        self._future_add_to_awaited_by = asyncio.future_add_to_awaited_by
        futures.future_add_to_awaited_by = futures._py_future_add_to_awaited_by
        asyncio.future_add_to_awaited_by = futures.future_add_to_awaited_by

        self._future_discard_from_awaited_by = asyncio.future_discard_from_awaited_by
        futures.future_discard_from_awaited_by = futures._py_future_discard_from_awaited_by
        asyncio.future_discard_from_awaited_by = futures.future_discard_from_awaited_by
        return super().setUp()

    def tearDown(self):
        asyncio.current_task = asyncio.tasks.current_task = self._current_task
        asyncio.all_tasks = asyncio.tasks.all_tasks = self._all_tasks

        futures = asyncio.futures

        futures.future_discard_from_awaited_by = self._future_discard_from_awaited_by
        asyncio.future_discard_from_awaited_by = self._future_discard_from_awaited_by

        futures.future_add_to_awaited_by = self._future_add_to_awaited_by
        asyncio.future_add_to_awaited_by = self._future_add_to_awaited_by
        return super().tearDown()



@unittest.skipUnless(hasattr(tasks, '_CTask'),
                     'requires the C _asyncio module')
class CEagerTaskFactoryLoopTests(EagerTaskFactoryLoopTests, test_utils.TestCase):
    Task = getattr(tasks, '_CTask', None)

    def setUp(self):
        self._current_task = asyncio.current_task
        self._all_tasks = asyncio.all_tasks
        asyncio.current_task = asyncio.tasks.current_task = asyncio.tasks._c_current_task
        asyncio.all_tasks = asyncio.tasks.all_tasks = asyncio.tasks._c_all_tasks
        return super().setUp()

    def tearDown(self):
        asyncio.current_task = asyncio.tasks.current_task = self._current_task
        asyncio.all_tasks = asyncio.tasks.all_tasks = self._all_tasks
        return super().tearDown()

    def test_eager_step_with_non_native_parent(self):
        async def child():
            self.assertFalse(asyncio.current_task()._asyncio_awaited_by)

        async def run():
            parent = tasks._c_swap_current_task(self.loop, object())
            try:
                task = self.loop.create_task(child())
            finally:
                tasks._c_swap_current_task(self.loop, parent)
            await task

        self.run_coro(run())

    def test_eager_step_preserves_exception(self):
        # gh-157299: check that the exception is saved and cleared before
        # discarding the awaited-by edge, and restored afterwards.
        # A default task can still pass with the wrong order since its hash
        # is in C. Overriding __hash__ makes cleanup call back into Python.
        # If the exception is still pending, this raises SystemError.
        class ParentTask(self.Task):
            def __hash__(self):
                return super().__hash__()

        child_tasks = []
        exc = SystemExit("eager step")

        async def child():
            task = asyncio.current_task()
            child_tasks.append(task)
            asyncio.future_add_to_awaited_by(task, self.loop.create_future())
            raise exc

        async def parent():
            with self.assertRaises(SystemExit) as cm:
                self.loop.create_task(child())
            task, = child_tasks
            self.assertIs(cm.exception, exc)
            self.assertIs(task.exception(), exc)
            self.assertNotIn(asyncio.current_task(), task._asyncio_awaited_by)

        self.loop.run_until_complete(ParentTask(parent(), loop=self.loop))

    def test_issue105987(self):
        code = """if 1:
        from _asyncio import _swap_current_task, _set_running_loop

        class DummyTask:
            pass

        class DummyLoop:
            pass

        l = DummyLoop()
        _set_running_loop(l)
        _swap_current_task(l, DummyTask())
        t = _swap_current_task(l, None)
        """

        _, out, err = assert_python_ok("-c", code)
        self.assertFalse(err)

    def test_issue122332(self):
       async def coro():
           pass

       async def run():
           task = self.loop.create_task(coro())
           await task
           self.assertIsNone(task.get_coro())

       self.run_coro(run())

    def test_name(self):
        name = None
        async def coro():
            nonlocal name
            name = asyncio.current_task().get_name()

        async def main():
            task = self.loop.create_task(coro(), name="test name")
            self.assertEqual(name, "test name")
            await task

        self.run_coro(coro())

class AsyncTaskCounter:
    def __init__(self, loop, *, task_class, eager):
        self.suspense_count = 0
        self.task_count = 0

        def CountingTask(*args, eager_start=False, **kwargs):
            if not eager_start:
                self.task_count += 1
            kwargs["eager_start"] = eager_start
            return task_class(*args, **kwargs)

        if eager:
            factory = asyncio.create_eager_task_factory(CountingTask)
        else:
            def factory(loop, coro, **kwargs):
                return CountingTask(coro, loop=loop, **kwargs)
        loop.set_task_factory(factory)

    def get(self):
        return self.task_count


async def awaitable_chain(depth):
    if depth == 0:
        return 0
    return 1 + await awaitable_chain(depth - 1)


async def recursive_taskgroups(width, depth):
    if depth == 0:
        return

    async with asyncio.TaskGroup() as tg:
        futures = [
            tg.create_task(recursive_taskgroups(width, depth - 1))
            for _ in range(width)
        ]


async def recursive_gather(width, depth):
    if depth == 0:
        return

    await asyncio.gather(
        *[recursive_gather(width, depth - 1) for _ in range(width)]
    )


class BaseTaskCountingTests:

    Task = None
    eager = None
    expected_task_count = None

    def setUp(self):
        super().setUp()
        self.loop = asyncio.new_event_loop()
        self.counter = AsyncTaskCounter(self.loop, task_class=self.Task, eager=self.eager)
        self.set_event_loop(self.loop)

    def test_awaitables_chain(self):
        observed_depth = self.loop.run_until_complete(awaitable_chain(100))
        self.assertEqual(observed_depth, 100)
        self.assertEqual(self.counter.get(), 0 if self.eager else 1)

    def test_recursive_taskgroups(self):
        num_tasks = self.loop.run_until_complete(recursive_taskgroups(5, 4))
        self.assertEqual(self.counter.get(), self.expected_task_count)

    def test_recursive_gather(self):
        self.loop.run_until_complete(recursive_gather(5, 4))
        self.assertEqual(self.counter.get(), self.expected_task_count)


class BaseNonEagerTaskFactoryTests(BaseTaskCountingTests):
    eager = False
    expected_task_count = 781  # 1 + 5 + 5^2 + 5^3 + 5^4


class BaseEagerTaskFactoryTests(BaseTaskCountingTests):
    eager = True
    expected_task_count = 0


class NonEagerTests(BaseNonEagerTaskFactoryTests, test_utils.TestCase):
    Task = asyncio.tasks._CTask

    def setUp(self):
        self._current_task = asyncio.current_task
        asyncio.current_task = asyncio.tasks.current_task = asyncio.tasks._c_current_task
        return super().setUp()

    def tearDown(self):
        asyncio.current_task = asyncio.tasks.current_task = self._current_task
        return super().tearDown()

class EagerTests(BaseEagerTaskFactoryTests, test_utils.TestCase):
    Task = asyncio.tasks._CTask

    def setUp(self):
        self._current_task = asyncio.current_task
        asyncio.current_task = asyncio.tasks.current_task = asyncio.tasks._c_current_task
        return super().setUp()

    def tearDown(self):
        asyncio.current_task = asyncio.tasks.current_task = self._current_task
        return super().tearDown()


class NonEagerPyTaskTests(BaseNonEagerTaskFactoryTests, test_utils.TestCase):
    Task = tasks._PyTask

    def setUp(self):
        self._current_task = asyncio.current_task
        asyncio.current_task = asyncio.tasks.current_task = asyncio.tasks._py_current_task
        return super().setUp()

    def tearDown(self):
        asyncio.current_task = asyncio.tasks.current_task = self._current_task
        return super().tearDown()


class EagerPyTaskTests(BaseEagerTaskFactoryTests, test_utils.TestCase):
    Task = tasks._PyTask

    def setUp(self):
        self._current_task = asyncio.current_task
        asyncio.current_task = asyncio.tasks.current_task = asyncio.tasks._py_current_task
        return super().setUp()

    def tearDown(self):
        asyncio.current_task = asyncio.tasks.current_task = self._current_task
        return super().tearDown()

@unittest.skipUnless(hasattr(tasks, '_CTask'),
                     'requires the C _asyncio module')
class NonEagerCTaskTests(BaseNonEagerTaskFactoryTests, test_utils.TestCase):
    Task = getattr(tasks, '_CTask', None)

    def setUp(self):
        self._current_task = asyncio.current_task
        asyncio.current_task = asyncio.tasks.current_task = asyncio.tasks._c_current_task
        return super().setUp()

    def tearDown(self):
        asyncio.current_task = asyncio.tasks.current_task = self._current_task
        return super().tearDown()


@unittest.skipUnless(hasattr(tasks, '_CTask'),
                     'requires the C _asyncio module')
class EagerCTaskTests(BaseEagerTaskFactoryTests, test_utils.TestCase):
    Task = getattr(tasks, '_CTask', None)

    def setUp(self):
        self._current_task = asyncio.current_task
        asyncio.current_task = asyncio.tasks.current_task = asyncio.tasks._c_current_task
        return super().setUp()

    def tearDown(self):
        asyncio.current_task = asyncio.tasks.current_task = self._current_task
        return super().tearDown()


class DefaultTaskFactoryEagerStart(test_utils.TestCase):
    def test_eager_start_true_with_default_factory(self):
        name = None

        async def asyncfn():
            nonlocal name
            name = asyncio.current_task().get_name()

        async def main():
            t = asyncio.get_running_loop().create_task(
                asyncfn(), eager_start=True, name="example"
            )
            self.assertTrue(t.done())
            self.assertEqual(name, "example")
            await t

        asyncio.run(main(), loop_factory=asyncio.EventLoop)

@unittest.skipUnless(hasattr(tasks, '_c_register_eager_task'),
                     'requires the C accelerator')
class NonTaskEagerRegistrationTests(test_utils.TestCase):
    """gh-91887: the eager hooks keep a task that is not an _asyncio.Task in the
    module weak set, so they must accept any object."""

    def test_register_and_unregister_non_task_object(self):
        class Dummy:
            pass

        obj = Dummy()
        # Neither call may raise SystemError: the weak set is updated through
        # its own API, not through the set C API.
        tasks._c_register_eager_task(obj)
        tasks._c_unregister_eager_task(obj)
        # Unregistering something that was never registered is a no-op.
        tasks._c_unregister_eager_task(obj)

    def test_non_task_object_is_held_strongly(self):
        class Dummy:
            __slots__ = ('_loop',)

            def __init__(self, loop):
                self._loop = loop

            def done(self):
                return False

        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        obj = Dummy(loop)
        # The object cannot be weak-referenced, so only a strong container can
        # hold it across its first eager step.
        self.assertRaises(TypeError, weakref.ref, obj)
        tasks._c_register_eager_task(obj)
        try:
            self.assertIn(obj, asyncio.all_tasks(loop))
        finally:
            tasks._c_unregister_eager_task(obj)
        self.assertNotIn(obj, asyncio.all_tasks(loop))


if __name__ == '__main__':
    unittest.main()
