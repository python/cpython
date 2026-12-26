import asyncio
import io
import sys
import types
import unittest
from unittest import mock


# To prevent a warning "test altered the execution environment"
def tearDownModule():
    asyncio.set_event_loop(None)


def capture_test_stack(*, fut=None, depth=1):
    future_await_code = asyncio.futures._PyFuture.__await__.__code__

    def walk(s):
        ret = [
            (f"T<{n}>" if '-' not in (n := s.future.get_name()) else 'T<anon>')
                if isinstance(s.future, asyncio.Task) else 'F'
        ]

        ret.append(
            [
                (
                    f"s {entry.frame.f_code.co_name}"
                        if entry.frame.f_generator is None else
                        (
                            f"a {entry.frame.f_generator.cr_code.co_name}"
                            if hasattr(entry.frame.f_generator, 'cr_code') else
                            f"ag {entry.frame.f_generator.ag_code.co_name}"
                            if hasattr(entry.frame.f_generator, 'ag_code') else
                            f"g {entry.frame.f_generator.gi_code.co_name}"
                        )
                ) for entry in s.call_stack
                # Skip the pure Python Future.__await__ generator frame
                if entry.frame.f_code is not future_await_code
            ]
        )

        ret.append(
            sorted([
                walk(ab) for ab in s.awaited_by
            ], key=lambda entry: entry[0])
        )

        return ret

    buf = io.StringIO()
    asyncio.print_call_graph(fut, file=buf, depth=depth)

    stack = asyncio.capture_call_graph(fut, depth=depth)
    return walk(stack), buf.getvalue()


class CallStackTestBase:

    async def test_stack_tgroup(self):

        stack_for_c5 = None

        def c5():
            nonlocal stack_for_c5
            stack_for_c5 = capture_test_stack(depth=2)

        async def c4():
            await asyncio.sleep(0)
            c5()

        async def c3():
            await c4()

        async def c2():
            await c3()

        async def c1(task):
            await task

        async def main():
            async with asyncio.TaskGroup() as tg:
                task = tg.create_task(c2(), name="c2_root")
                tg.create_task(c1(task), name="sub_main_1")
                tg.create_task(c1(task), name="sub_main_2")

        await main()

        self.assertEqual(stack_for_c5[0], [
            # task name
            'T<c2_root>',
            # call stack
            ['s c5', 'a c4', 'a c3', 'a c2'],
            # awaited by
            [
                ['T<anon>',
                     ['a _aexit', 'a __aexit__', 'a main', 'a test_stack_tgroup'], []
                ],
                ['T<sub_main_1>',
                    ['a c1'],
                    [
                        ['T<anon>',
                            ['a _aexit', 'a __aexit__', 'a main', 'a test_stack_tgroup'], []
                        ]
                    ]
                ],
                ['T<sub_main_2>',
                    ['a c1'],
                    [
                        ['T<anon>',
                            ['a _aexit', 'a __aexit__', 'a main', 'a test_stack_tgroup'], []
                        ]
                    ]
                ]
            ]
        ])

        self.assertIn(
            ' async CallStackTestBase.test_stack_tgroup()',
            stack_for_c5[1])


    async def test_stack_async_gen(self):

        stack_for_gen_nested_call = None

        async def gen_nested_call():
            nonlocal stack_for_gen_nested_call
            stack_for_gen_nested_call = capture_test_stack()

        async def gen():
            for num in range(2):
                yield num
                if num == 1:
                    await gen_nested_call()

        async def main():
            async for el in gen():
                pass

        await main()

        self.assertEqual(stack_for_gen_nested_call[0], [
            'T<anon>',
            [
                's capture_test_stack',
                'a gen_nested_call',
                'ag gen',
                'a main',
                'a test_stack_async_gen'
            ],
            []
        ])

        self.assertIn(
            'async generator CallStackTestBase.test_stack_async_gen.<locals>.gen()',
            stack_for_gen_nested_call[1])

    async def test_stack_anext(self):
        # anext() without a default returns the __anext__() coroutine
        # itself, so nothing is inserted between it and main().

        loop = asyncio.get_running_loop()
        blocker = loop.create_future()

        async def inner():
            await blocker

        class AIter:
            def __aiter__(self):
                return self

            async def __anext__(self):
                await inner()
                return 1

        async def main():
            await anext(AIter())

        task = asyncio.create_task(main(), name='anext task')
        await asyncio.sleep(0)
        try:
            stack = capture_test_stack(fut=task)
        finally:
            blocker.set_result(None)
            await task

        self.assertEqual(stack[0], [
            'T<anext task>',
            [
                'a inner',
                'a __anext__',
                'a main',
            ],
            []
        ])

    async def test_stack_anext_default(self):
        # anext() with a default wraps the awaitable in a coroutine, so the
        # call graph of a suspended task sees through it into __anext__().

        loop = asyncio.get_running_loop()
        blocker = loop.create_future()

        async def inner():
            await blocker

        class AIter:
            def __aiter__(self):
                return self

            async def __anext__(self):
                await inner()
                return 1

        async def main():
            await anext(AIter(), None)

        task = asyncio.create_task(main(), name='anext task')
        await asyncio.sleep(0)
        try:
            stack = capture_test_stack(fut=task)
        finally:
            blocker.set_result(None)
            await task

        self.assertEqual(stack[0], [
            'T<anext task>',
            [
                'a inner',
                'a __anext__',
                'a _anext_with_default',
                'a main',
            ],
            []
        ])

    async def test_stack_aiter(self):
        # The one-argument form of aiter() returns the object's own
        # iterator, so it adds no frame of its own to the call graph.

        loop = asyncio.get_running_loop()
        blocker = loop.create_future()

        async def inner():
            await blocker

        class AIter:
            def __aiter__(self):
                return self

            async def __anext__(self):
                await inner()
                return 1

        async def main():
            async for _ in aiter(AIter()):
                break

        task = asyncio.create_task(main(), name='aiter task')
        await asyncio.sleep(0)
        try:
            stack = capture_test_stack(fut=task)
        finally:
            blocker.set_result(None)
            await task

        self.assertEqual(stack[0], [
            'T<aiter task>',
            [
                'a inner',
                'a __anext__',
                'a main',
            ],
            []
        ])

    async def test_stack_aiter_callable(self):
        # aiter(callable, ...) returns an iterator whose __anext__() is a
        # coroutine, so the call graph of a suspended task sees through it
        # into the awaited result of the callable.

        loop = asyncio.get_running_loop()
        blocker = loop.create_future()

        async def inner():
            await blocker

        async def spam():
            await inner()
            return 1

        async def main():
            async for _ in aiter(spam, 1):
                pass

        task = asyncio.create_task(main(), name='aiter task')
        await asyncio.sleep(0)
        try:
            stack = capture_test_stack(fut=task)
        finally:
            blocker.set_result(None)
            await task

        self.assertEqual(stack[0], [
            'T<aiter task>',
            [
                'a inner',
                'a spam',
                'a __anext__',
                'a main',
            ],
            []
        ])

    async def test_stack_await_generator(self):
        # The call graph of a suspended task sees through generators
        # returned by __await__() and the generators they yield from.

        loop = asyncio.get_running_loop()
        blocker = loop.create_future()

        def wait():
            yield from blocker

        class Awaitable:
            def __await__(self):
                return (yield from wait())

        async def main():
            await Awaitable()

        task = asyncio.create_task(main(), name='await task')
        await asyncio.sleep(0)
        try:
            stack = capture_test_stack(fut=task)
        finally:
            blocker.set_result(None)
            await task

        self.assertEqual(stack[0], [
            'T<await task>',
            [
                'g wait',
                'g __await__',
                'a main',
            ],
            []
        ])

    async def test_stack_types_coroutine(self):
        loop = asyncio.get_running_loop()
        blocker = loop.create_future()

        async def inner():
            await blocker

        @types.coroutine
        def legacy():
            yield from inner()

        async def main():
            await legacy()

        task = asyncio.create_task(main(), name='legacy task')
        await asyncio.sleep(0)
        try:
            stack = capture_test_stack(fut=task)
        finally:
            blocker.set_result(None)
            await task

        self.assertEqual(stack[0], [
            'T<legacy task>',
            [
                'a inner',
                'g legacy',
                'a main',
            ],
            []
        ])

    def test_ag_frame_used_for_async_generator(self):
        # Regression test for gh-148736: the ag_await branch of
        # _build_graph_for_future must read ag_frame, not cr_frame.
        from asyncio.graph import _build_graph_for_future

        sentinel_frame = sys._getframe()

        class FakeAsyncGen:
            ag_await = None
            ag_frame = sentinel_frame

        class FakeCoro:
            cr_frame = sentinel_frame
            cr_await = FakeAsyncGen()

        loop = asyncio.new_event_loop()
        try:
            fut = loop.create_future()
            fut.get_coro = lambda: FakeCoro()
            result = _build_graph_for_future(fut, memo={})
        finally:
            loop.close()

        self.assertEqual(len(result.call_stack), 2)

    async def test_stack_wait_for_non_positive_timeout(self):
        # gh-157058: wait_for(fut, 0) must still record the waiter
        cleanup = asyncio.Future()

        async def worker():
            try:
                await asyncio.Future()
            finally:
                await cleanup

        async def probe(t):
            await asyncio.wait_for(t, 0)

        t = asyncio.ensure_future(worker())
        p = asyncio.create_task(probe(t), name='probe')
        for _ in range(5):
            await asyncio.sleep(0)

        stack = capture_test_stack(fut=t)

        cleanup.set_result(None)
        await asyncio.gather(p, t, return_exceptions=True)

        self.assertEqual(stack[0][2], [
            ['T<probe>', ['a _cancel_and_wait', 'a wait_for', 'a probe'], []],
        ])

    async def test_stack_async_gen_asend(self):
        # gh-160837: an async_generator_asend must not truncate the stack
        fut = asyncio.Future()
        stack_for_consumer = None

        async def deep():
            await fut

        async def gen():
            await deep()
            yield 1

        async def consumer():
            async for _ in gen():
                pass

        async def main():
            nonlocal stack_for_consumer

            async with asyncio.TaskGroup() as g:
                t = g.create_task(consumer(), name='consumer')
                for _ in range(5):
                    await asyncio.sleep(0)

                stack_for_consumer = capture_test_stack(fut=t)
                fut.set_result(None)

        await main()

        self.assertEqual(stack_for_consumer[0][:2], [
            'T<consumer>',
            ['a deep', 'ag gen', 'a consumer'],
        ])

    async def test_stack_async_gen_aclose(self):
        # gh-160837: an async_generator_athrow must not truncate the stack
        fut = asyncio.Future()
        stack_for_consumer = None

        async def deep():
            await fut

        async def gen():
            try:
                yield 1
            finally:
                await deep()

        async def consumer():
            agen = gen()
            await anext(agen)
            await agen.aclose()

        async def main():
            nonlocal stack_for_consumer

            async with asyncio.TaskGroup() as g:
                t = g.create_task(consumer(), name='consumer')
                for _ in range(5):
                    await asyncio.sleep(0)

                stack_for_consumer = capture_test_stack(fut=t)
                fut.set_result(None)

        await main()

        self.assertEqual(stack_for_consumer[0][:2], [
            'T<consumer>',
            ['a deep', 'ag gen', 'a consumer'],
        ])

    async def test_stack_gather(self):

        stack_for_deep = None

        async def deep():
            await asyncio.sleep(0)
            nonlocal stack_for_deep
            stack_for_deep = capture_test_stack()

        async def c1():
            await asyncio.sleep(0)
            await deep()

        async def c2():
            await asyncio.sleep(0)

        async def main():
            await asyncio.gather(c1(), c2())

        await main()

        self.assertEqual(stack_for_deep[0], [
            'T<anon>',
            ['s capture_test_stack', 'a deep', 'a c1'],
            [
                ['F', [], [
                    ['T<anon>', ['a main', 'a test_stack_gather'], []],
                ]],
            ]
        ])

    async def test_gather_awaited_by_different_task(self):
        # gh-162061
        async def consume(fut):
            await fut

        release = asyncio.Event()
        child = asyncio.create_task(release.wait())
        gathered = asyncio.gather(child)
        consumer = asyncio.create_task(consume(gathered), eager_start=True)
        graph = asyncio.capture_call_graph(child, limit=0)
        release.set()
        await consumer
        self.assertFalse(asyncio.capture_call_graph(child, limit=0).awaited_by)

        waiter, = graph.awaited_by
        self.assertIs(waiter.future, gathered)
        parent, = waiter.awaited_by
        self.assertIs(parent.future, consumer)
        self.assertFalse(parent.awaited_by)

    async def test_stack_gather_survivor(self):
        # gh-157213: a child that outlives gather() must not be shown as awaited

        async def fail():
            raise ValueError

        async def survivor():
            await asyncio.Future()

        t = asyncio.create_task(survivor(), name='survivor')
        with self.assertRaises(ValueError):
            await asyncio.gather(t, fail())

        self.assertEqual(capture_test_stack(fut=t)[0], [
            'T<survivor>',
            ['a survivor'],
            []
        ])

        t.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await t

    async def test_stack_shield(self):

        stack_for_shield = None

        async def deep():
            await asyncio.sleep(0)
            nonlocal stack_for_shield
            stack_for_shield = capture_test_stack()

        async def c1():
            await asyncio.sleep(0)
            await deep()

        async def main():
            await asyncio.shield(c1())

        await main()

        self.assertEqual(stack_for_shield[0], [
            'T<anon>',
            ['s capture_test_stack', 'a deep', 'a c1'],
            [
                ['F', [], [
                    ['T<anon>', ['a main', 'a test_stack_shield'], []],
                ]],
            ]
        ])

    async def test_shield_awaited_by_different_task(self):
        async def consume(fut):
            await fut

        release = asyncio.Event()
        child = asyncio.create_task(release.wait())
        shielded = asyncio.shield(child)
        consumer = asyncio.create_task(consume(shielded), eager_start=True)
        graph = asyncio.capture_call_graph(child, limit=0)
        release.set()
        await consumer
        self.assertFalse(asyncio.capture_call_graph(child, limit=0).awaited_by)

        waiter, = graph.awaited_by
        self.assertIs(waiter.future, shielded)
        parent, = waiter.awaited_by
        self.assertIs(parent.future, consumer)
        self.assertFalse(parent.awaited_by)

    async def test_shield_indirect_consumers(self):
        async def wait(fut):
            await asyncio.wait([fut])

        async def gather(fut):
            await asyncio.gather(fut)

        async def add_done_callback(fut):
            done = asyncio.get_running_loop().create_future()
            fut.add_done_callback(done.set_result)
            await done

        for consume in (wait, gather, add_done_callback):
            with self.subTest(method=consume.__name__):
                release = asyncio.Event()
                child = asyncio.create_task(release.wait())
                shielded = asyncio.shield(child)
                consumer = asyncio.create_task(
                    consume(shielded), eager_start=True)
                graph = asyncio.capture_call_graph(child, limit=0)
                release.set()
                await consumer

                waiter, = graph.awaited_by
                self.assertIs(waiter.future, shielded)
                while waiter.awaited_by:
                    waiter, = waiter.awaited_by
                expected = shielded if consume is add_done_callback else consumer
                self.assertIs(waiter.future, expected)

    async def test_shield_discards_awaited_by_on_cancel(self):
        async def consume(fut):
            await fut

        release = asyncio.Event()
        child = asyncio.create_task(release.wait())
        shielded = asyncio.shield(child)
        consumer = asyncio.create_task(consume(shielded), eager_start=True)
        consumer.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await consumer

        self.assertFalse(child.done())
        graph = asyncio.capture_call_graph(child, limit=0)
        release.set()
        await child
        self.assertFalse(graph.awaited_by)

    async def test_stack_timeout(self):

        stack_for_inner = None

        async def inner():
            await asyncio.sleep(0)
            nonlocal stack_for_inner
            stack_for_inner = capture_test_stack()

        async def c1():
            async with asyncio.timeout(1):
                await asyncio.sleep(0)
                await inner()

        async def main():
            await asyncio.shield(c1())

        await main()

        self.assertEqual(stack_for_inner[0], [
            'T<anon>',
            ['s capture_test_stack', 'a inner', 'a c1'],
            [
                ['F', [], [
                    ['T<anon>', ['a main', 'a test_stack_timeout'], []],
                ]],
            ]
        ])

    async def test_stack_wait(self):

        stack_for_inner = None

        async def inner():
            await asyncio.sleep(0)
            nonlocal stack_for_inner
            stack_for_inner = capture_test_stack()

        async def c1():
            async with asyncio.timeout(1):
                await asyncio.sleep(0)
                await inner()

        async def c2():
            for i in range(3):
                await asyncio.sleep(0)

        async def main(t1, t2):
            while True:
                _, pending = await asyncio.wait([t1, t2])
                if not pending:
                    break

        t1 = asyncio.create_task(c1())
        t2 = asyncio.create_task(c2())
        try:
            await main(t1, t2)
        finally:
            await t1
            await t2

        self.assertEqual(stack_for_inner[0], [
            'T<anon>',
            ['s capture_test_stack', 'a inner', 'a c1'],
            [
                ['T<anon>',
                    ['a _wait', 'a wait', 'a main', 'a test_stack_wait'],
                    []
                ]
            ]
        ])

    async def test_stack_as_completed(self):
        # gh-156523: as_completed() must record the awaiting task
        stack_for_inner = None

        async def inner():
            await asyncio.sleep(0)
            nonlocal stack_for_inner
            stack_for_inner = capture_test_stack()

        async def main(t):
            for f in asyncio.as_completed([t]):
                await f

        t = asyncio.create_task(inner(), name='inner')
        await main(t)
        self.assertFalse(t._asyncio_awaited_by)

        self.assertEqual(stack_for_inner[0], [
            'T<inner>',
            ['s capture_test_stack', 'a inner'],
            [
                ['F', [], [
                    ['T<anon>',
                     ['a get', 'a _wait_for_one', 'a main',
                      'a test_stack_as_completed'],
                     []],
                ]],
            ]
        ])

    async def test_stack_as_completed_timeout(self):
        # gh-156523: the awaiting task must be dropped when as_completed() times out
        stack_for_inner = None

        async def inner():
            nonlocal stack_for_inner
            stack_for_inner = capture_test_stack()
            await asyncio.sleep(3600)

        async def main(t):
            with self.assertRaises(TimeoutError):
                for f in asyncio.as_completed([t], timeout=0.01):
                    await f

        t = asyncio.create_task(inner(), name='inner')
        await main(t)
        self.assertFalse(t._asyncio_awaited_by)
        t.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await t

        self.assertEqual(stack_for_inner[0], [
            'T<inner>',
            ['s capture_test_stack', 'a inner'],
            [
                ['F', [], [
                    ['T<anon>',
                     ['a get', 'a _wait_for_one', 'a main',
                      'a test_stack_as_completed_timeout'],
                     []],
                ]],
            ]
        ])

    async def test_as_completed_awaited_by_different_task(self):
        for get_next in (anext, next):
            with self.subTest(iterator=get_next.__name__):
                child = asyncio.get_running_loop().create_future()
                iterator = asyncio.as_completed([child])
                consumer = asyncio.create_task(
                    get_next(iterator), eager_start=True)
                graph = asyncio.capture_call_graph(child, limit=0)
                child.set_result(None)
                await consumer

                waiter, = graph.awaited_by
                self.assertEqual([node.future for node in waiter.awaited_by],
                                 [consumer])
                graph = asyncio.capture_call_graph(waiter.future, limit=0)
                self.assertFalse(graph.awaited_by)

    async def test_as_completed_discards_awaited_by_on_cancel(self):
        for get_next in (anext, next):
            with self.subTest(iterator=get_next.__name__):
                loop = asyncio.get_running_loop()
                first, second = loop.create_future(), loop.create_future()
                iterator = asyncio.as_completed([first, second])
                cancelled = asyncio.create_task(
                    get_next(iterator), eager_start=True)
                remaining = asyncio.create_task(
                    get_next(iterator), eager_start=True)

                before = asyncio.capture_call_graph(second, limit=0)
                cancelled.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await cancelled
                after = asyncio.capture_call_graph(second, limit=0)

                first.set_result(None)
                second.set_result(None)
                await remaining
                await get_next(iterator)

                before_waiter, = before.awaited_by
                after_waiter, = after.awaited_by
                self.assertCountEqual(
                    [node.future for node in before_waiter.awaited_by],
                    [cancelled, remaining])
                self.assertEqual(
                    [node.future for node in after_waiter.awaited_by],
                    [remaining])

    async def test_as_completed_discards_awaited_by_on_timeout(self):
        for get_next in (anext, next):
            with self.subTest(iterator=get_next.__name__):
                loop = asyncio.get_running_loop()
                first, second = loop.create_future(), loop.create_future()
                iterator = asyncio.as_completed([first, second], timeout=0)

                graph = asyncio.capture_call_graph(first, limit=0)
                self.assertEqual(len(graph.awaited_by), 1)
                waiter = graph.awaited_by[0].future
                graph = asyncio.capture_call_graph(second, limit=0)
                self.assertEqual([node.future for node in graph.awaited_by],
                                 [waiter])

                with self.assertRaises(TimeoutError):
                    await get_next(iterator)

                for child in (first, second):
                    self.assertFalse(child.done())
                    graph = asyncio.capture_call_graph(child, limit=0)
                    self.assertFalse(graph.awaited_by)
                self.assertFalse(
                    asyncio.capture_call_graph(waiter, limit=0).awaited_by)

    async def test_stack_task(self):

        stack_for_inner = None

        async def inner():
            await asyncio.sleep(0)
            nonlocal stack_for_inner
            stack_for_inner = capture_test_stack()

        async def c1():
            await inner()

        async def c2():
            await asyncio.create_task(c1(), name='there there')

        async def main():
            await c2()

        await main()

        self.assertEqual(stack_for_inner[0], [
            'T<there there>',
            ['s capture_test_stack', 'a inner', 'a c1'],
            [['T<anon>', ['a c2', 'a main', 'a test_stack_task'], []]]
        ])

    async def test_stack_future(self):

        stack_for_fut = None

        async def a2(fut):
            await fut

        async def a1(fut):
            await a2(fut)

        async def b1(fut):
            await fut

        async def main():
            nonlocal stack_for_fut

            fut = asyncio.Future()
            async with asyncio.TaskGroup() as g:
                g.create_task(a1(fut), name="task A")
                g.create_task(b1(fut), name='task B')

                for _ in range(5):
                    # Do a few iterations to ensure that both a1 and b1
                    # await on the future
                    await asyncio.sleep(0)

                stack_for_fut = capture_test_stack(fut=fut)
                left, right = asyncio.capture_call_graph(fut, limit=0).awaited_by
                fut.set_result(None)

            self.assertIs(left.awaited_by[0], right.awaited_by[0])

        await main()

        self.assertEqual(stack_for_fut[0],
            ['F',
            [],
            [
                ['T<task A>',
                    ['a a2', 'a a1'],
                    [['T<anon>', ['a test_stack_future'], []]]
                ],
                ['T<task B>',
                    ['a b1'],
                    [['T<anon>', ['a test_stack_future'], []]]
                ],
            ]]
        )

        self.assertTrue(stack_for_fut[1].startswith('* Future(id='))

    async def test_build_graph_for_future_expands_dag_once(self):
        # gh-156860: repeating a branch only repeats its direct waiters.
        fut = asyncio.Future()
        layer = [fut]
        expected = {}
        for count in (1, 2, 4, 4):
            layer = [
                asyncio.create_task(asyncio.wait(layer), name='worker')
                for _ in range(2)
            ]
            for task in layer:
                expected[task] = count
        await asyncio.sleep(0)
        captured = asyncio.format_call_graph(fut)

        fut.set_result(None)
        await asyncio.gather(*layer)

        for task, count in expected.items():
            self.assertEqual(captured.count(f'id={id(task):#x})'), count)
        total = sum(expected.values())
        self.assertEqual(captured.count('* Task'), total)
        self.assertEqual(captured.count('+ Call stack:'), total)

    async def test_call_graph_diamond(self):
        # gh-156860: both paths to each shared task must show its waiter.
        async def root():
            await asyncio.sleep(0)
            left, right = asyncio.capture_call_graph(limit=0).awaited_by
            self.assertCountEqual(
                map(id, left.awaited_by), map(id, right.awaited_by)
            )
            return asyncio.format_call_graph()

        task = asyncio.create_task(root())
        layer = [task]
        for _ in range(2):
            layer = [asyncio.create_task(asyncio.wait(layer)) for _ in range(2)]
        await asyncio.wait(layer)

        waiter = asyncio.current_task()
        self.assertEqual(task.result().count(f'id={id(waiter):#x})'), 4)

    async def test_call_graph_shared_future(self):
        root, a, b, shared, end = [asyncio.Future() for _ in range(5)]
        for child, waiter in (
            (root, a), (root, b), (a, shared), (b, shared), (shared, end),
        ):
            asyncio.future_add_to_awaited_by(child, waiter)
            self.addCleanup(
                asyncio.future_discard_from_awaited_by, child, waiter
            )

        output = asyncio.format_call_graph(root)
        self.assertEqual(output.count(f'Future(id={id(end):#x})'), 2)

    async def test_capture_call_graph_cycle(self):
        task = asyncio.current_task()
        fut = asyncio.Future()
        edges = ((task, fut), (fut, task))
        for future, waiter in edges:
            asyncio.future_add_to_awaited_by(future, waiter)
            self.addCleanup(asyncio.future_discard_from_awaited_by, future, waiter)

        for root, waiter in edges:
            with self.subTest(root=root):
                graph = asyncio.capture_call_graph(root, limit=0)
                parent, = graph.awaited_by
                self.assertIs(parent.future, waiter)
                back_edge, = parent.awaited_by
                self.assertIs(back_edge.future, root)
                self.assertEqual(back_edge.awaited_by, ())

                output = asyncio.format_call_graph(root, limit=0)
                self.assertEqual(output.count(f'id={id(root):#x})'), 2)

    async def test_call_graph_depth_beyond_task(self):
        # gh-161124
        graph = asyncio.capture_call_graph(depth=2)
        self.assertEqual(graph.call_stack, ())

    async def test_capture_call_graph_positive_limit(self):
        captured = None

        async def c3():
            nonlocal captured
            captured = asyncio.capture_call_graph(limit=2)

        async def c2():
            await c3()

        async def c1():
            await c2()

        await c1()
        self.assertEqual(len(captured.call_stack), 2)

    async def test_capture_call_graph_negative_limit(self):
        captured = None

        async def c3():
            nonlocal captured
            captured = asyncio.capture_call_graph(limit=-2)

        async def c2():
            await c3()

        async def c1():
            await c2()

        await c1()
        self.assertEqual(len(captured.call_stack), 2)

    async def test_capture_call_graph_zero_limit(self):
        captured = None

        async def inner():
            nonlocal captured
            captured = asyncio.capture_call_graph(limit=0)

        await inner()
        self.assertEqual(captured.call_stack, ())

    def test_capture_call_graph_outside_loop(self):
        with self.assertRaises(RuntimeError):
            asyncio.capture_call_graph()

    def test_capture_call_graph_non_future(self):
        with self.assertRaises(TypeError):
            asyncio.capture_call_graph("not a future")

    async def test_print_call_graph_innermost_frame(self):
        # gh-156327: print_call_graph() must not report its own frame
        buf = io.StringIO()
        lineno = sys._getframe().f_lineno + 1
        asyncio.print_call_graph(file=buf)
        first_frame = buf.getvalue().splitlines()[2]
        self.assertIn(f'File {__file__!r}, line {lineno},', first_frame)

    async def test_call_graph_finished_task(self):
        # gh-156408: the call graph must not record a finished coroutine's None frame
        async def boom():
            raise ValueError

        done = asyncio.create_task(asyncio.sleep(0), name='done')
        failed = asyncio.create_task(boom(), name='failed')
        cancelled = asyncio.create_task(asyncio.Event().wait(), name='cancelled')
        cancelled.cancel()
        await asyncio.gather(done, failed, cancelled, return_exceptions=True)

        for task in (done, failed, cancelled):
            with self.subTest(task=task.get_name()):
                buf = io.StringIO()
                asyncio.print_call_graph(task, file=buf)
                self.assertEqual(asyncio.capture_call_graph(task).call_stack, ())
                self.assertIn(f"name={task.get_name()!r}", buf.getvalue())

    async def test_call_graph_anext_tasks(self):
        # gh-162235
        async def gen():
            yield 1
            await asyncio.sleep(0)
            yield 2
            yield 3

        agen = gen()
        done = asyncio.create_task(anext(agen))
        await done

        other = asyncio.create_task(anext(agen))
        await asyncio.sleep(0)
        pending = asyncio.create_task(anext(agen))

        self.assertEqual(asyncio.capture_call_graph(done).call_stack, ())
        self.assertEqual(asyncio.capture_call_graph(pending).call_stack, ())
        stack = asyncio.capture_call_graph(other).call_stack
        self.assertIs(stack[-1].frame, agen.ag_frame)
        self.assertEqual(done.get_stack(), [])
        self.assertEqual(pending.get_stack(), [])
        self.assertEqual(other.get_stack(), [agen.ag_frame])

        await other
        await pending
        await agen.aclose()
        self.assertEqual(asyncio.capture_call_graph(other).call_stack, ())

    async def test_capture_call_graph_no_current_task(self):
        results = []

        def cb():
            results.append(asyncio.capture_call_graph())
            results.append(asyncio.format_call_graph())

        loop = asyncio.get_running_loop()
        loop.call_soon(cb)
        await asyncio.sleep(0)

        self.assertEqual(results, [None, ""])

    async def test_capture_call_graph_current_task_not_future(self):
        sentinel = object()
        with mock.patch('asyncio.tasks.current_task', return_value=sentinel):
            with self.assertRaises(TypeError):
                asyncio.capture_call_graph(sentinel)

    async def test_build_graph_for_future_positive_limit(self):
        fut = asyncio.Future()
        captured = None

        async def deep():
            await fut

        async def mid():
            await deep()

        async def runner():
            await mid()

        async def main():
            nonlocal captured
            async with asyncio.TaskGroup() as g:
                t = g.create_task(runner(), name='runner')
                for _ in range(5):
                    await asyncio.sleep(0)
                captured = asyncio.capture_call_graph(t, limit=2)
                fut.set_result(None)

        await main()
        self.assertEqual(len(captured.call_stack), 2)

    async def test_build_graph_for_future_negative_limit(self):
        fut = asyncio.Future()
        captured = None

        async def deep():
            await fut

        async def mid():
            await deep()

        async def runner():
            await mid()

        async def main():
            nonlocal captured
            async with asyncio.TaskGroup() as g:
                t = g.create_task(runner(), name='runner')
                for _ in range(5):
                    await asyncio.sleep(0)
                captured = asyncio.capture_call_graph(t, limit=-2)
                fut.set_result(None)

        await main()
        self.assertEqual(len(captured.call_stack), 2)

    async def test_format_call_graph_regular_generator(self):
        output = []

        def gen():
            output.append(asyncio.format_call_graph())
            yield

        async def main():
            for _ in gen():
                pass

        await main()
        self.assertRegex(output[0], r'in generator [\w.<>]+\.gen\(\)')

    async def test_capture_call_graph_generator_keeps_caller_frames(self):
        # gh-156988: sync gen should not clear the call chain
        stack = None

        def gen():
            nonlocal stack
            graph = asyncio.capture_call_graph()
            stack = [entry.frame.f_code.co_name for entry in graph.call_stack]
            yield

        def middle():
            for _ in gen():
                pass

        async def main():
            middle()

        await main()
        self.assertEqual(stack[:3], ['gen', 'middle', 'main'])

    def set_eager_task_factory(self):
        loop = asyncio.get_running_loop()
        loop.set_task_factory(asyncio.create_eager_task_factory(asyncio.Task))
        self.addCleanup(loop.set_task_factory, None)

    async def test_stack_eager_task(self):
        self.set_eager_task_factory()

        async def child():
            nonlocal stack
            stack = capture_test_stack()

        stack = None
        await asyncio.gather(child())

        self.assertEqual(stack[0][2], [['T<anon>', ['a test_stack_eager_task'], []]])


@unittest.skipIf(
    not hasattr(asyncio.futures, "_c_future_add_to_awaited_by"),
    "C-accelerated asyncio call graph backend missing",
)
class TestCallStackC(CallStackTestBase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        futures = asyncio.futures
        tasks = asyncio.tasks

        self._Future = asyncio.Future
        asyncio.Future = futures.Future = futures._CFuture

        self._Task = asyncio.Task
        asyncio.Task = tasks.Task = tasks._CTask

        self._future_add_to_awaited_by = asyncio.future_add_to_awaited_by
        futures.future_add_to_awaited_by = futures._c_future_add_to_awaited_by
        asyncio.future_add_to_awaited_by = futures.future_add_to_awaited_by

        self._future_discard_from_awaited_by = asyncio.future_discard_from_awaited_by
        futures.future_discard_from_awaited_by = futures._c_future_discard_from_awaited_by
        asyncio.future_discard_from_awaited_by = futures.future_discard_from_awaited_by

        self._current_task = asyncio.current_task
        asyncio.current_task = asyncio.tasks.current_task = tasks._c_current_task

    def tearDown(self):
        futures = asyncio.futures
        tasks = asyncio.tasks

        futures.future_discard_from_awaited_by = self._future_discard_from_awaited_by
        asyncio.future_discard_from_awaited_by = self._future_discard_from_awaited_by
        del self._future_discard_from_awaited_by

        futures.future_add_to_awaited_by = self._future_add_to_awaited_by
        asyncio.future_add_to_awaited_by = self._future_add_to_awaited_by
        del self._future_add_to_awaited_by

        asyncio.Task = self._Task
        tasks.Task = self._Task
        del self._Task

        asyncio.Future = self._Future
        futures.Future = self._Future
        del self._Future

        asyncio.current_task = asyncio.tasks.current_task = self._current_task


@unittest.skipIf(
    not hasattr(asyncio.futures, "_py_future_add_to_awaited_by"),
    "Pure Python asyncio call graph backend missing",
)
class TestCallStackPy(CallStackTestBase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        futures = asyncio.futures
        tasks = asyncio.tasks

        self._Future = asyncio.Future
        asyncio.Future = futures.Future = futures._PyFuture

        # The real _GatheringFuture subclasses the C Future, which the
        # pure-Python awaited-by helpers ignore.
        class _PyGatheringFuture(futures._PyFuture):
            def __init__(self, children, *, loop):
                super().__init__(loop=loop)
                self._children = children
                self._cancel_requested = False
            cancel = tasks._GatheringFuture.cancel
        self.enterContext(mock.patch.object(tasks, '_GatheringFuture',
                                            _PyGatheringFuture))

        self._Task = asyncio.Task
        asyncio.Task = tasks.Task = tasks._PyTask

        self._future_add_to_awaited_by = asyncio.future_add_to_awaited_by
        futures.future_add_to_awaited_by = futures._py_future_add_to_awaited_by
        asyncio.future_add_to_awaited_by = futures.future_add_to_awaited_by

        self._future_discard_from_awaited_by = asyncio.future_discard_from_awaited_by
        futures.future_discard_from_awaited_by = futures._py_future_discard_from_awaited_by
        asyncio.future_discard_from_awaited_by = futures.future_discard_from_awaited_by

        self._current_task = asyncio.current_task
        asyncio.current_task = asyncio.tasks.current_task = tasks._py_current_task


    def tearDown(self):
        futures = asyncio.futures
        tasks = asyncio.tasks

        futures.future_discard_from_awaited_by = self._future_discard_from_awaited_by
        asyncio.future_discard_from_awaited_by = self._future_discard_from_awaited_by
        del self._future_discard_from_awaited_by

        futures.future_add_to_awaited_by = self._future_add_to_awaited_by
        asyncio.future_add_to_awaited_by = self._future_add_to_awaited_by
        del self._future_add_to_awaited_by

        asyncio.Task = self._Task
        tasks.Task = self._Task
        del self._Task

        asyncio.Future = self._Future
        futures.Future = self._Future
        del self._Future

        asyncio.current_task = asyncio.tasks.current_task = self._current_task
