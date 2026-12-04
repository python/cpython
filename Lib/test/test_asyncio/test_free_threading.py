import asyncio
import threading
import unittest
from threading import Thread
from unittest import TestCase
import weakref
from test import support
from test.support import threading_helper

threading_helper.requires_working_threading(module=True)


class MyException(Exception):
    pass


def tearDownModule():
    asyncio.set_event_loop(None)


class TestFreeThreading:
    def test_all_tasks_race(self) -> None:
        async def main():
            loop = asyncio.get_running_loop()
            future = loop.create_future()

            async def coro():
                await future

            tasks = set()

            async with asyncio.TaskGroup() as tg:
                for _ in range(100):
                    tasks.add(tg.create_task(coro()))

                all_tasks = asyncio.all_tasks(loop)
                self.assertEqual(len(all_tasks), 101)

                for task in all_tasks:
                    self.assertEqual(task.get_loop(), loop)
                    self.assertFalse(task.done())

                current = asyncio.current_task()
                self.assertEqual(current.get_loop(), loop)
                self.assertSetEqual(all_tasks, tasks | {current})
                future.set_result(None)

        def runner():
            with asyncio.Runner() as runner:
                loop = runner.get_loop()
                loop.set_task_factory(self.factory)
                runner.run(main())

        threads = []

        for _ in range(10):
            thread = Thread(target=runner)
            threads.append(thread)

        with threading_helper.start_threads(threads):
            pass

    def test_all_tasks_different_thread(self) -> None:
        loop = None
        started = threading.Event()
        done = threading.Event() # used for main task not finishing early
        async def coro():
            await asyncio.Future()

        lock = threading.Lock()
        tasks = set()

        async def main():
            nonlocal tasks, loop
            loop = asyncio.get_running_loop()
            started.set()
            for i in range(1000):
                with lock:
                    asyncio.create_task(coro())
                    tasks = asyncio.all_tasks(loop)
            done.wait()

        runner = threading.Thread(target=lambda: asyncio.run(main()))

        def check():
            started.wait()
            with lock:
                self.assertSetEqual(tasks & asyncio.all_tasks(loop), tasks)

        threads = [threading.Thread(target=check) for _ in range(10)]
        runner.start()

        with threading_helper.start_threads(threads):
            pass

        done.set()
        runner.join()

    def test_task_different_thread_finalized(self) -> None:
        task = None
        async def func():
            nonlocal task
            task = asyncio.current_task()
        def runner():
            with asyncio.Runner() as runner:
                loop = runner.get_loop()
                loop.set_task_factory(self.factory)
                runner.run(func())
        thread = Thread(target=runner)
        thread.start()
        thread.join()
        wr = weakref.ref(task)
        del thread
        del task
        # task finalization in different thread shouldn't crash
        support.gc_collect()
        self.assertIsNone(wr())

    def test_unregister_lingering_tasks_of_exited_thread(self) -> None:
        # gh-159449: a new thread can get the same OS thread id as
        # an exited thread whose tasks linger on the interpreter's list.
        class InertLoop:
            def get_debug(self):
                return False

            def is_running(self):
                return False

            def call_soon(self, *args, **kwargs):
                pass

        loop = InertLoop()
        done = threading.Event()

        async def coro():
            pass

        def worker(handoff):
            while handoff:
                for task in handoff.pop():
                    # complete the task right away, unlike Task.cancel()
                    asyncio.Future.cancel(task)
            tasks = []
            for _ in range(32):
                c = coro()
                task = self.factory(loop, c)
                c.close()
                task._log_destroy_pending = False
                tasks.append(task)
            handoff.append(tasks)

        def spawner():
            handoff = []
            for _ in range(100):
                thread = Thread(target=worker, args=(handoff,))
                thread.start()
                thread.join()

        def inspector():
            while not done.is_set():
                asyncio.all_tasks(loop)

        inspectors = [Thread(target=inspector) for _ in range(2)]
        with threading_helper.start_threads(inspectors):
            try:
                spawners = [Thread(target=spawner) for _ in range(4)]
                with threading_helper.start_threads(spawners):
                    pass
            finally:
                done.set()

    def test_run_coroutine_threadsafe(self) -> None:
        results = []

        def in_thread(loop: asyncio.AbstractEventLoop):
            coro = asyncio.sleep(0.1, result=42)
            fut = asyncio.run_coroutine_threadsafe(coro, loop)
            result = fut.result()
            self.assertEqual(result, 42)
            results.append(result)

        async def main():
            loop = asyncio.get_running_loop()
            async with asyncio.TaskGroup() as tg:
                for _ in range(10):
                    tg.create_task(asyncio.to_thread(in_thread, loop))
            self.assertEqual(results, [42] * 10)

        with asyncio.Runner() as r:
            loop = r.get_loop()
            loop.set_task_factory(self.factory)
            r.run(main())

    def test_run_coroutine_threadsafe_exception(self) -> None:
        async def coro():
            await asyncio.sleep(0)
            raise MyException("test")

        def in_thread(loop: asyncio.AbstractEventLoop):
            fut = asyncio.run_coroutine_threadsafe(coro(), loop)
            return fut.result()

        async def main():
            loop = asyncio.get_running_loop()
            tasks = []
            for _ in range(10):
                task = loop.create_task(asyncio.to_thread(in_thread, loop))
                tasks.append(task)
            results = await asyncio.gather(*tasks, return_exceptions=True)

            self.assertEqual(len(results), 10)
            for result in results:
                self.assertIsInstance(result, MyException)
                self.assertEqual(str(result), "test")

        with asyncio.Runner() as r:
            loop = r.get_loop()
            loop.set_task_factory(self.factory)
            r.run(main())

    def test_all_tasks_from_other_thread_includes_eager_tasks(self):
        # gh-152020: all_tasks() called from another thread used to drop
        # eager-started tasks on free-threaded builds.
        loop = asyncio.new_event_loop()

        async def wait_forever():
            await asyncio.Event().wait()

        def eager_factory(loop, coro, **kwargs):
            return self.factory(loop, coro, eager_start=True, **kwargs)

        async def setup():
            loop.set_task_factory(eager_factory)
            eager = loop.create_task(wait_forever(), name="EAGER")
            loop.set_task_factory(None)
            normal = loop.create_task(wait_forever(), name="NORMAL")
            return eager, normal

        async def teardown():
            tasks = [t for t in asyncio.all_tasks()
                     if t is not asyncio.current_task()]
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

        thread = threading.Thread(target=loop.run_forever)
        thread.start()
        try:
            held = asyncio.run_coroutine_threadsafe(setup(), loop).result()
            names = {t.get_name() for t in asyncio.all_tasks(loop)}
            self.assertIn("NORMAL", names)
            self.assertIn("EAGER", names)
            del held
        finally:
            asyncio.run_coroutine_threadsafe(teardown(), loop).result()
            loop.call_soon_threadsafe(loop.stop)
            thread.join()
            loop.close()


class TestPyFreeThreading(TestFreeThreading, TestCase):

    def setUp(self):
        self._old_current_task = asyncio.current_task
        asyncio.current_task = asyncio.tasks.current_task = asyncio.tasks._py_current_task
        self._old_all_tasks = asyncio.all_tasks
        asyncio.all_tasks = asyncio.tasks.all_tasks = asyncio.tasks._py_all_tasks
        self._old_Task = asyncio.Task
        asyncio.Task = asyncio.tasks.Task = asyncio.tasks._PyTask
        self._old_Future = asyncio.Future
        asyncio.Future = asyncio.futures.Future = asyncio.futures._PyFuture
        return super().setUp()

    def tearDown(self):
        asyncio.current_task = asyncio.tasks.current_task = self._old_current_task
        asyncio.all_tasks = asyncio.tasks.all_tasks = self._old_all_tasks
        asyncio.Task = asyncio.tasks.Task = self._old_Task
        asyncio.Future = asyncio.tasks.Future = self._old_Future
        return super().tearDown()

    def factory(self, loop, coro, **kwargs):
        return asyncio.tasks._PyTask(coro, loop=loop, **kwargs)


@unittest.skipUnless(hasattr(asyncio.tasks, "_c_all_tasks"), "requires _asyncio")
class TestCFreeThreading(TestFreeThreading, TestCase):

    def setUp(self):
        self._old_current_task = asyncio.current_task
        asyncio.current_task = asyncio.tasks.current_task = asyncio.tasks._c_current_task
        self._old_all_tasks = asyncio.all_tasks
        asyncio.all_tasks = asyncio.tasks.all_tasks = asyncio.tasks._c_all_tasks
        self._old_Task = asyncio.Task
        asyncio.Task = asyncio.tasks.Task = asyncio.tasks._CTask
        self._old_Future = asyncio.Future
        asyncio.Future = asyncio.futures.Future = asyncio.futures._CFuture
        return super().setUp()

    def tearDown(self):
        asyncio.current_task = asyncio.tasks.current_task = self._old_current_task
        asyncio.all_tasks = asyncio.tasks.all_tasks = self._old_all_tasks
        asyncio.Task = asyncio.tasks.Task = self._old_Task
        asyncio.Future = asyncio.futures.Future = self._old_Future
        return super().tearDown()

    @unittest.skipUnless(support.Py_GIL_DISABLED, "requires free-threaded task registration")
    def test_dealloc_reregistered_completed_task(self):
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        handoff = []

        async def complete_and_register():
            task = self.factory(loop, asyncio.sleep(0))
            await task
            # Completion unlinks the task, but it can be registered again.
            asyncio.tasks._c_register_task(task)
            handoff.append(task)

        thread = Thread(target=loop.run_until_complete, args=(complete_and_register(),))
        thread.start()
        thread.join()
        ref = weakref.ref(handoff.pop())
        support.gc_collect()
        self.assertIsNone(ref())
        # Traversing the exited owner's list must be safe after deallocation.
        self.assertEqual(asyncio.all_tasks(loop), set())

    @unittest.skipUnless(support.Py_GIL_DISABLED, "requires free-threaded task registration")
    def test_concurrent_registration_of_same_task(self):
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        task = self.factory(loop, asyncio.sleep(0))
        asyncio.tasks._c_unregister_task(task)

        # Competing threads must claim the task's single list node only once.
        threading_helper.run_concurrently(asyncio.tasks._c_register_task, 4, args=(task,))
        self.assertEqual(asyncio.all_tasks(loop), {task})
        loop.run_until_complete(task)
        self.assertEqual(asyncio.all_tasks(loop), set())

    def factory(self, loop, coro, **kwargs):
        return asyncio.tasks._CTask(coro, loop=loop, **kwargs)


class TestEagerPyFreeThreading(TestPyFreeThreading):
    def factory(self, loop, coro, eager_start=True, **kwargs):
        return asyncio.tasks._PyTask(coro, loop=loop, **kwargs, eager_start=eager_start)


@unittest.skipUnless(hasattr(asyncio.tasks, "_c_all_tasks"), "requires _asyncio")
class TestEagerCFreeThreading(TestCFreeThreading, TestCase):
    def factory(self, loop, coro, eager_start=True, **kwargs):
        return asyncio.tasks._CTask(coro, loop=loop, **kwargs, eager_start=eager_start)
