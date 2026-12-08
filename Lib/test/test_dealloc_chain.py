"""Regression tests for deep GC deallocation chains (trashcan)."""

import unittest

from test import support


class DeallocChainTests(unittest.TestCase):
    """Release long chains of linked GC objects without blowing the stack."""

    def test_release_linked_slots_chain(self):
        class Node:
            __slots__ = ("next",)

            def __init__(self):
                self.next = None

        # Enough depth to fail on WASM without trashcan deferral (see pyodide#6626).
        chain_len = 20_000 if support.is_wasm32 else 200_000
        root = Node()
        cur = root
        for _ in range(chain_len):
            cur.next = Node()
            cur = cur.next
        del root
        del cur


if __name__ == "__main__":
    unittest.main()
