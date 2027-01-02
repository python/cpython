import contextlib
import importlib
import io
import itertools
import os
import pathlib
import pkgutil
import re
import rlcompleter
import select
import subprocess
import sys
import tempfile
import textwrap
from functools import partial
from pkgutil import ModuleInfo
from unittest import TestCase, skipUnless, SkipTest
from unittest.mock import Mock, patch
import warnings
from test.support import (
    captured_stdout,
    captured_stderr,
    force_not_colorized,
    make_clean_env,
    Py_DEBUG,
    subTests,
)
from test.support import has_subprocess_support, SHORT_TIMEOUT, STDLIB_DIR
from test.support.import_helper import import_module
from test.support.os_helper import EnvironmentVarGuard, unlink

from .support import (
    FakeConsole,
    ScreenEqualMixin,
    handle_all_events,
    handle_events_narrow_console,
    more_lines,
    multiline_input,
    code_to_events,
)
from _colorize import ANSIColors, get_theme
from _pyrepl import terminfo
from _pyrepl.console import Event, InteractiveColoredConsole
from _pyrepl.completing_reader import stripcolor
from _pyrepl._module_completer import (
    ImportParser,
    ModuleCompleter,
    HARDCODED_SUBMODULES,
)
from _pyrepl.fancycompleter import Completer as FancyCompleter, colorize_matches
import _pyrepl.readline as pyrepl_readline
from _pyrepl.readline import (
    ReadlineAlikeReader,
    ReadlineConfig,
    _ReadlineWrapper,
)
from _pyrepl.readline import multiline_input as readline_multiline_input

try:
    import pty
except ImportError:
    pty = None
try:
    import readline as readline_module
except ImportError:
    readline_module = None
try:
    import tkinter
except ImportError:
    tkinter = None


class ReplTestCase(TestCase):
    def setUp(self):
        if not has_subprocess_support:
            raise SkipTest("test module requires subprocess")

    def run_repl(
        self,
        repl_input: str | list[str],
        env: dict | None = None,
        *,
        cmdline_args: list[str] | None = None,
        cwd: str | None = None,
        skip: bool = False,
        timeout: float = SHORT_TIMEOUT,
        exit_on_output: str | None = None,
    ) -> tuple[str, int]:
        temp_dir = None
        if cwd is None:
            temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
            cwd = temp_dir.name
        try:
            return self._run_repl(
                repl_input,
                env=env,
                cmdline_args=cmdline_args,
                cwd=cwd,
                skip=skip,
                timeout=timeout,
                exit_on_output=exit_on_output,
            )
        finally:
            if temp_dir is not None:
                temp_dir.cleanup()

    def _run_repl(
        self,
        repl_input: str | list[str],
        *,
        env: dict | None,
        cmdline_args: list[str] | None,
        cwd: str,
        skip: bool,
        timeout: float,
        exit_on_output: str | None,
    ) -> tuple[str, int]:
        assert pty
        master_fd, slave_fd = pty.openpty()
        cmd = [sys.executable, "-i", "-u"]
        if env is None:
            cmd.append("-I")
            # -I ignores PYTHON_HISTORY: redirect the default history file
            # (~/.python_history) out of the user's home directory.
            env = dict(os.environ, HOME=cwd, USERPROFILE=cwd)
        elif "PYTHON_HISTORY" not in env:
            env["PYTHON_HISTORY"] = os.path.join(cwd, ".regrtest_history")
        if cmdline_args is not None:
            cmd.extend(cmdline_args)

        try:
            import termios
        except ModuleNotFoundError:
            pass
        else:
            term_attr = termios.tcgetattr(slave_fd)
            term_attr[6][termios.VREPRINT] = 0  # pass through CTRL-R
            term_attr[6][termios.VINTR] = 0  # pass through CTRL-C
            termios.tcsetattr(slave_fd, termios.TCSANOW, term_attr)

        process = subprocess.Popen(
            cmd,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=cwd,
            text=True,
            close_fds=True,
            env=env if env else os.environ,
        )
        os.close(slave_fd)
        if isinstance(repl_input, list):
            repl_input = "\n".join(repl_input) + "\n"
        os.write(master_fd, repl_input.encode("utf-8"))

        output = []
        while select.select([master_fd], [], [], timeout)[0]:
            try:
                data = os.read(master_fd, 1024).decode("utf-8")
                if not data:
                    break
            except OSError:
                break
            output.append(data)
            if exit_on_output is not None:
                output = ["".join(output)]
                if exit_on_output in output[0]:
                    process.kill()
                    break
        else:
            os.close(master_fd)
            process.kill()
            process.wait(timeout=timeout)
            self.fail(f"Timeout while waiting for output, got: {''.join(output)}")

        os.close(master_fd)
        try:
            exit_code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            exit_code = process.wait()
        output = "".join(output)
        if skip and "can't use pyrepl" in output:
            self.skipTest("pyrepl not available")
        return output, exit_code


class TestCursorPosition(TestCase):
    def prepare_reader(self, events):
        console = FakeConsole(events)
        config = ReadlineConfig(readline_completer=None)
        reader = ReadlineAlikeReader(console=console, config=config)
        return reader

    def test_up_arrow_simple(self):
        # fmt: off
        code = (
            "def f():\n"
            "  ...\n"
        )
        # fmt: on
        events = itertools.chain(
            code_to_events(code),
            [
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
            ],
        )

        reader, console = handle_all_events(events)
        self.assertEqual(reader.cxy, (0, 1))
        console.move_cursor.assert_called_once_with(0, 1)

    def test_down_arrow_end_of_input(self):
        # fmt: off
        code = (
            "def f():\n"
            "  ...\n"
        )
        # fmt: on
        events = itertools.chain(
            code_to_events(code),
            [
                Event(evt="key", data="down", raw=bytearray(b"\x1bOB")),
            ],
        )

        reader, console = handle_all_events(events)
        self.assertEqual(reader.cxy, (0, 2))
        console.move_cursor.assert_called_once_with(0, 2)

    def test_left_arrow_simple(self):
        events = itertools.chain(
            code_to_events("11+11"),
            [
                Event(evt="key", data="left", raw=bytearray(b"\x1bOD")),
            ],
        )

        reader, console = handle_all_events(events)
        self.assertEqual(reader.cxy, (4, 0))
        console.move_cursor.assert_called_once_with(4, 0)

    def test_right_arrow_end_of_line(self):
        events = itertools.chain(
            code_to_events("11+11"),
            [
                Event(evt="key", data="right", raw=bytearray(b"\x1bOC")),
            ],
        )

        reader, console = handle_all_events(events)
        self.assertEqual(reader.cxy, (5, 0))
        console.move_cursor.assert_called_once_with(5, 0)

    def test_cursor_position_simple_character(self):
        events = itertools.chain(code_to_events("k"))

        reader, _ = handle_all_events(events)
        self.assertEqual(reader.pos, 1)

        # 1 for simple character
        self.assertEqual(reader.cxy, (1, 0))

    def test_cursor_position_double_width_character(self):
        events = itertools.chain(code_to_events("樂"))

        reader, _ = handle_all_events(events)
        self.assertEqual(reader.pos, 1)

        # 2 for wide character
        self.assertEqual(reader.cxy, (2, 0))

    def test_cursor_position_double_width_character_move_left(self):
        events = itertools.chain(
            code_to_events("樂"),
            [
                Event(evt="key", data="left", raw=bytearray(b"\x1bOD")),
            ],
        )

        reader, _ = handle_all_events(events)
        self.assertEqual(reader.pos, 0)
        self.assertEqual(reader.cxy, (0, 0))

    def test_cursor_position_double_width_character_move_left_right(self):
        events = itertools.chain(
            code_to_events("樂"),
            [
                Event(evt="key", data="left", raw=bytearray(b"\x1bOD")),
                Event(evt="key", data="right", raw=bytearray(b"\x1bOC")),
            ],
        )

        reader, _ = handle_all_events(events)
        self.assertEqual(reader.pos, 1)

        # 2 for wide character
        self.assertEqual(reader.cxy, (2, 0))

    def test_cursor_position_double_width_characters_move_up(self):
        for_loop = "for _ in _:"

        # fmt: off
        code = (
           f"{for_loop}\n"
            "  ' 可口可乐; 可口可樂'"
        )
        # fmt: on

        events = itertools.chain(
            code_to_events(code),
            [
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
            ],
        )

        reader, _ = handle_all_events(events)

        # cursor at end of first line
        self.assertEqual(reader.pos, len(for_loop))
        self.assertEqual(reader.cxy, (len(for_loop), 0))

    def test_cursor_position_double_width_characters_move_up_down(self):
        for_loop = "for _ in _:"

        # fmt: off
        code = (
           f"{for_loop}\n"
            "  ' 可口可乐; 可口可樂'"
        )
        # fmt: on

        events = itertools.chain(
            code_to_events(code),
            [
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="left", raw=bytearray(b"\x1bOD")),
                Event(evt="key", data="down", raw=bytearray(b"\x1bOB")),
            ],
        )

        reader, _ = handle_all_events(events)

        # cursor here (showing 2nd line only):
        # <  ' 可口可乐; 可口可樂'>
        #              ^
        self.assertEqual(reader.pos, 19)
        self.assertEqual(reader.cxy, (10, 1))

    def test_cursor_position_multiple_double_width_characters_move_left(self):
        events = itertools.chain(
            code_to_events("' 可口可乐; 可口可樂'"),
            [
                Event(evt="key", data="left", raw=bytearray(b"\x1bOD")),
                Event(evt="key", data="left", raw=bytearray(b"\x1bOD")),
                Event(evt="key", data="left", raw=bytearray(b"\x1bOD")),
            ],
        )

        reader, _ = handle_all_events(events)
        self.assertEqual(reader.pos, 10)

        # 1 for quote, 1 for space, 2 per wide character,
        # 1 for semicolon, 1 for space, 2 per wide character
        self.assertEqual(reader.cxy, (16, 0))

    def test_cursor_position_move_up_to_eol(self):
        first_line = "for _ in _:"
        second_line = "  hello"

        # fmt: off
        code = (
            f"{first_line}\n"
            f"{second_line}\n"
             "  h\n"
             "  hel"
        )
        # fmt: on

        events = itertools.chain(
            code_to_events(code),
            [
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
            ],
        )

        reader, _ = handle_all_events(events)

        # Cursor should be at end of line 1, even though line 2 is shorter
        # for _ in _:
        #   hello
        #   h
        #   hel
        self.assertEqual(
            reader.pos, len(first_line) + len(second_line) + 1
        )  # +1 for newline
        self.assertEqual(reader.cxy, (len(second_line), 1))

    def test_cursor_position_move_down_to_eol(self):
        last_line = "  hel"

        # fmt: off
        code = (
            "for _ in _:\n"
            "  hello\n"
            "  h\n"
           f"{last_line}"
        )
        # fmt: on

        events = itertools.chain(
            code_to_events(code),
            [
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="down", raw=bytearray(b"\x1bOB")),
                Event(evt="key", data="down", raw=bytearray(b"\x1bOB")),
            ],
        )

        reader, _ = handle_all_events(events)

        # Cursor should be at end of line 3, even though line 2 is shorter
        # for _ in _:
        #   hello
        #   h
        #   hel
        self.assertEqual(reader.pos, len(code))
        self.assertEqual(reader.cxy, (len(last_line), 3))

    def test_cursor_position_multiple_mixed_lines_move_up(self):
        # fmt: off
        code = (
            "def foo():\n"
            "  x = '可口可乐; 可口可樂'\n"
            "  y = 'abckdfjskldfjslkdjf'"
        )
        # fmt: on

        events = itertools.chain(
            code_to_events(code),
            13 * [Event(evt="key", data="left", raw=bytearray(b"\x1bOD"))],
            [Event(evt="key", data="up", raw=bytearray(b"\x1bOA"))],
        )

        reader, _ = handle_all_events(events)

        # By moving left, we're before the s:
        # y = 'abckdfjskldfjslkdjf'
        #             ^
        # And we should move before the semi-colon despite the different offset
        # x = '可口可乐; 可口可樂'
        #            ^
        self.assertEqual(reader.pos, 22)
        self.assertEqual(reader.cxy, (15, 1))

    def test_cursor_position_after_wrap_and_move_up(self):
        # fmt: off
        code = (
            "def foo():\n"
            "  hello"
        )
        # fmt: on

        events = itertools.chain(
            code_to_events(code),
            [
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
            ],
        )
        reader, _ = handle_events_narrow_console(events)

        # The code looks like this:
        # def foo()\
        # :
        #   hello
        # After moving up we should be after the colon in line 2
        self.assertEqual(reader.pos, 10)
        self.assertEqual(reader.cxy, (1, 1))


class TestPyReplAutoindent(TestCase):
    def prepare_reader(self, events):
        console = FakeConsole(events)
        config = ReadlineConfig(readline_completer=None)
        reader = ReadlineAlikeReader(console=console, config=config)
        return reader

    def test_auto_indent_default(self):
        # fmt: off
        input_code = (
            "def f():\n"
                "pass\n\n"
        )

        output_code = (
            "def f():\n"
            "    pass\n"
            "    "
        )
        # fmt: on

        events = code_to_events(input_code)
        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, output_code)

    def test_auto_indent_continuation(self):
        # auto indenting according to previous user indentation
        # fmt: off
        events = itertools.chain(
            code_to_events("def f():\n"),
            # add backspace to delete default auto-indent
            [
                Event(evt="key", data="backspace", raw=bytearray(b"\x7f")),
            ],
            code_to_events(
                "  pass\n"
                  "pass\n\n"
            ),
        )

        output_code = (
            "def f():\n"
            "  pass\n"
            "  pass\n"
            "  "
        )
        # fmt: on

        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, output_code)

    def test_auto_indent_prev_block(self):
        # auto indenting according to indentation in different block
        # fmt: off
        events = itertools.chain(
            code_to_events("def f():\n"),
            # add backspace to delete default auto-indent
            [
                Event(evt="key", data="backspace", raw=bytearray(b"\x7f")),
            ],
            code_to_events(
                "  pass\n"
                "pass\n\n"
            ),
            code_to_events(
                "def g():\n"
                  "pass\n\n"
            ),
        )

        output_code = (
            "def g():\n"
            "  pass\n"
            "  "
        )
        # fmt: on

        reader = self.prepare_reader(events)
        output1 = multiline_input(reader)
        output2 = multiline_input(reader)
        self.assertEqual(output2, output_code)

    def test_auto_indent_multiline(self):
        # fmt: off
        events = itertools.chain(
            code_to_events(
                "def f():\n"
                    "pass"
            ),
            [
                # go to the end of the first line
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="\x05", raw=bytearray(b"\x1bO5")),
                # new line should be autoindented
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
            ],
            code_to_events(
                "pass"
            ),
            [
                # go to end of last line
                Event(evt="key", data="down", raw=bytearray(b"\x1bOB")),
                Event(evt="key", data="\x05", raw=bytearray(b"\x1bO5")),
                # double newline to terminate the block
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
            ],
        )

        output_code = (
            "def f():\n"
            "    pass\n"
            "    pass\n"
            "    "
        )
        # fmt: on

        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, output_code)

    def test_auto_indent_with_comment(self):
        # fmt: off
        events = code_to_events(
            "def f():  # foo\n"
                "pass\n\n"
        )

        output_code = (
            "def f():  # foo\n"
            "    pass\n"
            "    "
        )
        # fmt: on

        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, output_code)

    def test_auto_indent_with_multicomment(self):
        # fmt: off
        events = code_to_events(
            "def f():  ## foo\n"
                "pass\n\n"
        )

        output_code = (
            "def f():  ## foo\n"
            "    pass\n"
            "    "
        )
        # fmt: on

        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, output_code)

    def test_auto_indent_ignore_comments(self):
        # fmt: off
        events = code_to_events(
            "pass  #:\n"
        )

        output_code = (
            "pass  #:"
        )
        # fmt: on

        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, output_code)


class TestPyReplOutput(ScreenEqualMixin, TestCase):
    def prepare_reader(self, events):
        console = FakeConsole(events)
        config = ReadlineConfig(readline_completer=None)
        reader = ReadlineAlikeReader(console=console, config=config)
        reader.can_colorize = False
        return reader

    def test_stdin_is_tty(self):
        # Used during test log analysis to figure out if a TTY was available.
        try:
            if os.isatty(sys.stdin.fileno()):
                return
        except OSError as ose:
            self.skipTest(f"stdin tty check failed: {ose}")
        else:
            self.skipTest("stdin is not a tty")

    def test_stdout_is_tty(self):
        # Used during test log analysis to figure out if a TTY was available.
        try:
            if os.isatty(sys.stdout.fileno()):
                return
        except OSError as ose:
            self.skipTest(f"stdout tty check failed: {ose}")
        else:
            self.skipTest("stdout is not a tty")

    def test_basic(self):
        reader = self.prepare_reader(code_to_events("1+1\n"))

        output = multiline_input(reader)
        self.assertEqual(output, "1+1")
        self.assert_screen_equal(reader, "1+1", clean=True)

    def test_get_line_buffer_returns_str(self):
        reader = self.prepare_reader(code_to_events("\n"))
        wrapper = _ReadlineWrapper(f_in=None, f_out=None, reader=reader)
        self.assertIs(type(wrapper.get_line_buffer()), str)

    def test_input_does_not_add_history(self):
        for history in ([], ["previous input"]):
            with self.subTest(history=history):
                reader = self.prepare_reader(
                    code_to_events("first input\nsecond input\n1+1\n")
                )
                reader.history[:] = history
                wrapper = _ReadlineWrapper(f_in=None, f_out=None, reader=reader)

                self.assertEqual(wrapper.input(), "first input")
                self.assertEqual(reader.history, history)
                self.assertEqual(wrapper.input(), "second input")
                self.assertEqual(reader.history, history)
                self.assertEqual(multiline_input(reader), "1+1")
                self.assertEqual(reader.history, [*history, "1+1"])

    def test_input_can_read_history(self):
        events = [
            Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
            Event(evt="key", data="\n", raw=bytearray(b"\n")),
        ]
        reader = self.prepare_reader(events)
        reader.history.append("previous input")
        wrapper = _ReadlineWrapper(f_in=None, f_out=None, reader=reader)

        self.assertEqual(wrapper.input(), "previous input")
        self.assertEqual(reader.history, ["previous input"])

    def test_input_does_not_modify_history(self):
        events = itertools.chain(
            [Event(evt="key", data="up", raw=bytearray(b"\x1bOA"))],
            code_to_events(" edited"),
            [Event(evt="key", data="down", raw=bytearray(b"\x1bOB"))],
            code_to_events("new input\n"),
        )
        reader = self.prepare_reader(events)
        reader.history.append("previous input")
        wrapper = _ReadlineWrapper(f_in=None, f_out=None, reader=reader)

        self.assertEqual(wrapper.input(), "new input")
        self.assertEqual(reader.history, ["previous input"])

    def test_input_is_not_syntax_highlighted(self):
        reader = self.prepare_reader(code_to_events("def f(): pass\n"))
        reader.can_colorize = True
        reader.gen_colors = Mock(return_value=())
        wrapper = _ReadlineWrapper(f_in=None, f_out=None, reader=reader)

        self.assertEqual(wrapper.input(), "def f(): pass")
        reader.gen_colors.assert_not_called()
        self.assertTrue(reader.can_colorize)

    def test_input_error_does_not_modify_history(self):
        for text, exception in (
            ("partial input\x03", KeyboardInterrupt),
            ("\x04", EOFError),
        ):
            with self.subTest(exception=exception):
                reader = self.prepare_reader(code_to_events(text + "1+1\n"))
                reader.history.append("previous input")
                wrapper = _ReadlineWrapper(f_in=None, f_out=None, reader=reader)

                with self.assertRaises(exception):
                    wrapper.input()
                self.assertEqual(reader.history, ["previous input"])
                self.assertEqual(multiline_input(reader), "1+1")
                self.assertEqual(reader.history, ["previous input", "1+1"])

    def test_multiline_edit(self):
        events = itertools.chain(
            code_to_events("def f():\n...\n\n"),
            [
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="left", raw=bytearray(b"\x1bOD")),
                Event(evt="key", data="left", raw=bytearray(b"\x1bOD")),
                Event(evt="key", data="left", raw=bytearray(b"\x1bOD")),
                Event(evt="key", data="backspace", raw=bytearray(b"\x08")),
                Event(evt="key", data="g", raw=bytearray(b"g")),
                Event(evt="key", data="down", raw=bytearray(b"\x1bOB")),
                Event(evt="key", data="backspace", raw=bytearray(b"\x08")),
                Event(evt="key", data="delete", raw=bytearray(b"\x7F")),
                Event(evt="key", data="right", raw=bytearray(b"g")),
                Event(evt="key", data="backspace", raw=bytearray(b"\x08")),
                Event(evt="key", data="p", raw=bytearray(b"p")),
                Event(evt="key", data="a", raw=bytearray(b"a")),
                Event(evt="key", data="s", raw=bytearray(b"s")),
                Event(evt="key", data="s", raw=bytearray(b"s")),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
            ],
        )
        reader = self.prepare_reader(events)

        output = multiline_input(reader)
        expected = "def f():\n    ...\n    "
        self.assertEqual(output, expected)
        self.assert_screen_equal(reader, expected, clean=True)
        output = multiline_input(reader)
        expected = "def g():\n    pass\n    "
        self.assertEqual(output, expected)
        self.assert_screen_equal(reader, expected, clean=True)

    def test_history_navigation_with_up_arrow(self):
        events = itertools.chain(
            code_to_events("1+1\n2+2\n"),
            [
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
            ],
        )

        reader = self.prepare_reader(events)

        output = multiline_input(reader)
        self.assertEqual(output, "1+1")
        self.assert_screen_equal(reader, "1+1", clean=True)
        output = multiline_input(reader)
        self.assertEqual(output, "2+2")
        self.assert_screen_equal(reader, "2+2", clean=True)
        output = multiline_input(reader)
        self.assertEqual(output, "2+2")
        self.assert_screen_equal(reader, "2+2", clean=True)
        output = multiline_input(reader)
        self.assertEqual(output, "1+1")
        self.assert_screen_equal(reader, "1+1", clean=True)

    def test_history_with_multiline_entries(self):
        code = "def foo():\nx = 1\ny = 2\nz = 3\n\ndef bar():\nreturn 42\n\n"
        events = list(itertools.chain(
            code_to_events(code),
            [
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
            ]
        ))

        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        output = multiline_input(reader)
        output = multiline_input(reader)
        expected = "def foo():\n    x = 1\n    y = 2\n    z = 3\n    "
        self.assert_screen_equal(reader, expected, clean=True)
        self.assertEqual(output, expected)

    def test_up_arrow_stays_within_recalled_multiline_entry(self):
        code = (
            "def fo():\n"
            "...\n"
            "...\n"
            "a = 1\n"
            "b = 2\n"
            "x = 1\n"
            "\n"
            "def fo():\n"
            "...\n"
            "...\n"
            "a = 1\n"
            "b = 2\n"
            "x = 1\n"
            "z = 2\n"
            "\n"
        )
        events = list(itertools.chain(
            code_to_events(code),
            [
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
            ]
        ))

        reader = self.prepare_reader(events)
        multiline_input(reader)
        multiline_input(reader)

        expected = (
            "def fo():\n"
            "    ...\n"
            "    ...\n"
            "    a = 1\n"
            "    b = 2\n"
            "    x = 1\n"
            "    z = 2"
        )
        reader.more_lines = partial(more_lines, namespace=None)
        reader.ps1 = reader.ps2 = ">>> "
        reader.ps3 = reader.ps4 = "... "
        try:
            reader.prepare()
            reader.refresh()

            reader.handle1()
            self.assertEqual(reader.historyi, 1)
            self.assertEqual(reader.get_unicode(), expected)
            first_cxy = reader.cxy

            reader.handle1()
            self.assertEqual(reader.historyi, 1)
            self.assertEqual(reader.get_unicode(), expected)
            self.assertLess(reader.cxy[1], first_cxy[1])
        finally:
            reader.restore()


    def test_history_navigation_with_down_arrow(self):
        events = itertools.chain(
            code_to_events("1+1\n2+2\n"),
            [
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
                Event(evt="key", data="down", raw=bytearray(b"\x1bOB")),
                Event(evt="key", data="down", raw=bytearray(b"\x1bOB")),
            ],
        )

        reader = self.prepare_reader(events)

        output = multiline_input(reader)
        self.assertEqual(output, "1+1")
        self.assert_screen_equal(reader, "1+1", clean=True)

    def test_history_search(self):
        events = itertools.chain(
            code_to_events("1+1\n2+2\n3+3\n"),
            [
                Event(evt="key", data="\x12", raw=bytearray(b"\x12")),
                Event(evt="key", data="1", raw=bytearray(b"1")),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
            ],
        )

        reader = self.prepare_reader(events)

        output = multiline_input(reader)
        self.assertEqual(output, "1+1")
        self.assert_screen_equal(reader, "1+1", clean=True)
        output = multiline_input(reader)
        self.assertEqual(output, "2+2")
        self.assert_screen_equal(reader, "2+2", clean=True)
        output = multiline_input(reader)
        self.assertEqual(output, "3+3")
        self.assert_screen_equal(reader, "3+3", clean=True)
        output = multiline_input(reader)
        self.assertEqual(output, "1+1")
        self.assert_screen_equal(reader, "1+1", clean=True)

    def test_history_file_embedded_nuls_are_sanitized(self):
        reader = self.prepare_reader([])
        wrapper = _ReadlineWrapper(reader=reader, f_in=0, f_out=1)
        with tempfile.NamedTemporaryFile("wb", delete=False) as history_file:
            history_file.write(b"good\n")
            history_file.write(b"ba\0d\n")
            history_file.write(b"line1\r\nline2\0\n")
            filename = history_file.name

        try:
            wrapper.read_history_file(filename)
        finally:
            unlink(filename)

        self.assertEqual(reader.history, ["good", "bad", "line1\nline2"])

    def test_control_character(self):
        events = code_to_events("c\x1d\n")
        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, "c\x1d")
        self.assert_screen_equal(reader, "c^]", clean=True)

    def test_history_search_backward(self):
        # Test <page up> history search backward with "imp" input
        events = itertools.chain(
            code_to_events("import os\n"),
            code_to_events("imp"),
            [
                Event(evt='key', data='page up', raw=bytearray(b'\x1b[5~')),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
            ],
        )

        # fill the history
        reader = self.prepare_reader(events)
        multiline_input(reader)

        # search for "imp" in history
        output = multiline_input(reader)
        self.assertEqual(output, "import os")
        self.assert_screen_equal(reader, "import os", clean=True)

    def test_history_search_backward_empty(self):
        # Test <page up> history search backward with an empty input
        events = itertools.chain(
            code_to_events("import os\n"),
            [
                Event(evt='key', data='page up', raw=bytearray(b'\x1b[5~')),
                Event(evt="key", data="\n", raw=bytearray(b"\n")),
            ],
        )

        # fill the history
        reader = self.prepare_reader(events)
        multiline_input(reader)

        # search backward in history
        output = multiline_input(reader)
        self.assertEqual(output, "import os")
        self.assert_screen_equal(reader, "import os", clean=True)


class TestPyReplCompleter(TestCase):
    def prepare_reader(self, events, namespace):
        console = FakeConsole(events)
        config = ReadlineConfig()
        config.readline_completer = rlcompleter.Completer(namespace).complete
        reader = ReadlineAlikeReader(console=console, config=config)
        return reader

    @patch("rlcompleter._readline_available", False)
    def test_simple_completion(self):
        events = code_to_events("os.getpid\t\n")

        namespace = {"os": os}
        reader = self.prepare_reader(events, namespace)

        output = multiline_input(reader, namespace)
        self.assertEqual(output, "os.getpid()")

    def test_completion_with_many_options(self):
        # Test with something that initially displays many options
        # and then complete from one of them. The first time tab is
        # pressed, the options are displayed (which corresponds to
        # when the repl shows [ not unique ]) and the second completes
        # from one of them.
        events = code_to_events("os.\t\tO_AP\t\n")

        namespace = {"os": os}
        reader = self.prepare_reader(events, namespace)

        output = multiline_input(reader, namespace)
        self.assertEqual(output, "os.O_APPEND")

    def test_empty_namespace_completion(self):
        events = code_to_events("os.geten\t\n")
        namespace = {}
        reader = self.prepare_reader(events, namespace)

        output = multiline_input(reader, namespace)
        self.assertEqual(output, "os.geten")

    def test_global_namespace_completion(self):
        events = code_to_events("py\t\n")
        namespace = {"python": None}
        reader = self.prepare_reader(events, namespace)
        output = multiline_input(reader, namespace)
        self.assertEqual(output, "python")

    def test_up_down_arrow_with_completion_menu(self):
        """Up arrow in the middle of unfinished tab completion when the menu is displayed
        should work and trigger going back in history. Down arrow should subsequently
        get us back to the incomplete command."""
        code = "import os\nos.\t\t"
        namespace = {"os": os}

        events = itertools.chain(
            code_to_events(code),
            [
                Event(evt="key", data="down", raw=bytearray(b"\x1bOB")),
                Event(evt="key", data="up", raw=bytearray(b"\x1bOA")),
                Event(evt="key", data="down", raw=bytearray(b"\x1bOB")),
            ],
            code_to_events("\n"),
        )
        reader = self.prepare_reader(events, namespace=namespace)
        output = multiline_input(reader, namespace)
        # This is the first line, nothing to see here
        self.assertEqual(output, "import os")
        # This is the second line. We pressed up and down arrows
        # so we should end up where we were when we initiated tab completion.
        output = multiline_input(reader, namespace)
        self.assertEqual(output, "os.")

    @patch("_pyrepl.readline._ReadlineWrapper.get_reader")
    @patch("sys.stderr", new_callable=io.StringIO)
    def test_completion_with_warnings(self, mock_stderr, mock_get_reader):
        class Dummy:
            @property
            def test_func(self):
                import warnings

                warnings.warn("warnings\n")
                return None

        dummy = Dummy()
        events = code_to_events("dummy.test_func.\t\n\n")
        namespace = {"dummy": dummy}
        reader = self.prepare_reader(events, namespace)
        mock_get_reader.return_value = reader
        output = readline_multiline_input(more_lines, ">>>", "...")
        self.assertEqual(output, "dummy.test_func.__")
        self.assertEqual(mock_stderr.getvalue(), "")


class TestPyReplFancyCompleter(TestCase):
    def prepare_reader(self, events, namespace, *, use_colors):
        console = FakeConsole(events)
        config = ReadlineConfig()
        config.readline_completer = FancyCompleter(
            namespace, use_colors=use_colors
        ).complete
        reader = ReadlineAlikeReader(console=console, config=config)
        return reader

    def test_simple_completion_preserves_callable_postfix(self):
        events = code_to_events("os.getpid\t\n")

        namespace = {"os": os}
        reader = self.prepare_reader(events, namespace, use_colors=False)

        output = multiline_input(reader, namespace)
        self.assertEqual(output, "os.getpid()")

    def test_attribute_menu_tracks_typed_stem(self):
        class Obj:
            apple = 1
            apricot = 2
            banana = 3

        namespace = {"obj": Obj}
        reader = self.prepare_reader(
            code_to_events("obj.\t\ta"),
            namespace,
            use_colors=True,
        )

        with self.assertRaises(StopIteration):
            while True:
                reader.handle1()

        self.assertEqual("".join(reader.buffer), "obj.a")
        self.assertTrue(reader.cmpltn_menu_visible)
        menu = "\n".join(reader.cmpltn_menu)
        self.assertIn("apple", menu)
        self.assertIn("apricot", menu)
        self.assertNotIn("banana", menu)
        self.assertNotIn("mro", menu)

    def test_get_completions_sorts_colored_matches_by_visible_text(self):
        console = FakeConsole(iter(()))
        config = ReadlineConfig()
        config.readline_completer = FancyCompleter(
            {
                "foo_str": "value",
                "foo_int": 1,
                "foo_none": None,
            },
            use_colors=True,
        ).complete
        reader = ReadlineAlikeReader(console=console, config=config)

        matches, action = reader.get_completions("foo_")

        self.assertIsNone(action)
        self.assertEqual(
            [stripcolor(match) for match in matches],
            ["foo_int", "foo_none", "foo_str"],
        )


class TestPyReplReadlineSetup(TestCase):
    def test_setup_ignores_basic_completer_env_when_env_is_disabled(self):
        class FakeFancyCompleter:
            def __init__(self, namespace):
                self.namespace = namespace
                self.use_colors = Mock()
                self.theme = Mock()

            def complete(self, text, state):
                return None

        class FakeBasicCompleter(FakeFancyCompleter):
            pass

        wrapper = Mock()
        wrapper.config = ReadlineConfig()
        stdin = Mock()
        stdout = Mock()
        stdin.fileno.return_value = 0
        stdout.fileno.return_value = 1

        with (
            patch.object(pyrepl_readline, "_wrapper", wrapper),
            patch.object(pyrepl_readline, "raw_input", None),
            patch.object(pyrepl_readline, "FancyCompleter", FakeFancyCompleter),
            patch.object(pyrepl_readline, "RLCompleter", FakeBasicCompleter),
            patch.object(pyrepl_readline.sys, "stdin", stdin),
            patch.object(pyrepl_readline.sys, "stdout", stdout),
            patch.object(pyrepl_readline.sys, "flags", Mock(ignore_environment=True)),
            patch.object(pyrepl_readline.os, "isatty", return_value=True),
            patch.object(pyrepl_readline.os, "getenv") as mock_getenv,
            patch("builtins.input", lambda prompt="": prompt),
        ):
            mock_getenv.return_value = "1"
            pyrepl_readline._setup({})

        self.assertIsInstance(
            wrapper.config.readline_completer.__self__,
            FakeFancyCompleter,
        )
        mock_getenv.assert_not_called()


class TestPyReplModuleCompleter(TestCase):
    def setUp(self):
        # Make iter_modules() search only the standard library.
        # This makes the test more reliable in case there are
        # other user packages/scripts on PYTHONPATH which can
        # interfere with the completions.
        lib_path = os.path.dirname(importlib.__path__[0])
        self._saved_sys_path = sys.path
        sys.path = [lib_path]

    def tearDown(self):
        sys.path = self._saved_sys_path

    def prepare_reader(self, events, namespace):
        console = FakeConsole(events)
        config = ReadlineConfig()
        config.module_completer = ModuleCompleter(namespace)
        config.readline_completer = rlcompleter.Completer(namespace).complete
        reader = ReadlineAlikeReader(console=console, config=config)
        return reader

    @patch.dict(sys.modules,
                {"importlib.resources": object()})  # don't propose to import it
    def test_completions(self):
        cases = (
            ("import path\t\n", "import pathlib"),
            ("import importlib.\t\tres\t\n", "import importlib.resources"),
            ("import importlib.resources.\t\ta\t\n", "import importlib.resources.abc"),
            ("import foo, impo\t\n", "import foo, importlib"),
            ("import foo as bar, impo\t\n", "import foo as bar, importlib"),
            ("from impo\t\n", "from importlib"),
            ("from impo\t\t\n", "from importlib import "),
            ("from impo\t\t\t\n", "from importlib import "),
            ("from impo \t\n", "from impo import "),
            ("from importlib\t\n", "from importlib import "),
            ("from importlib.res\t\n", "from importlib.resources"),
            ("from importlib.\t\tres\t\n", "from importlib.resources"),
            ("from importlib.res\t\t\n", "from importlib.resources import "),
            ("from importlib.res \t\n", "from importlib.res import "),
            ("from importlib.resources\t\n", "from importlib.resources import "),
            ("from importlib.resources.ab\t\n", "from importlib.resources.abc"),
            ("from importlib import mac\t\n", "from importlib import machinery"),
            ("from importlib import res\t\n", "from importlib import resources"),
            ("from importlib.res\t import a\t\n", "from importlib.resources import abc"),
            ("from importlib.res\t\ta\t\n", "from importlib.resources import abc"),
            ("from __phello__ import s\t\n", "from __phello__ import spam"),  # frozen module
            ("import importlib .res\t\n", "import importlib .resources"),
            ("import importlib. res\t\n", "import importlib. resources"),
            ("import importlib . res\t\n", "import importlib . resources"),
            ("import importlib  .metadata.\t\n", "import importlib  .metadata.diagnose"),
            ("import importlib .metadata   .\t\n", "import importlib .metadata   .diagnose"),
            ("from importlib .resources .a\t\n", "from importlib .resources .abc"),
        )
        for code, expected in cases:
            with self.subTest(code=code):
                events = code_to_events(code)
                reader = self.prepare_reader(events, namespace={})
                output = reader.readline()
                self.assertEqual(output, expected)

    @patch("pkgutil.iter_modules", lambda: [ModuleInfo(None, "public", True),
                                            ModuleInfo(None, "_private", True)])
    @patch("sys.builtin_module_names", ())
    def test_private_completions(self):
        cases = (
            # Return public methods by default
            ("import \t\n", "import public"),
            ("from \t\n", "from public"),
            # Return private methods if explicitly specified
            ("import _\t\n", "import _private"),
            ("from _\t\n", "from _private"),
        )
        for code, expected in cases:
            with self.subTest(code=code):
                events = code_to_events(code)
                reader = self.prepare_reader(events, namespace={})
                output = reader.readline()
                self.assertEqual(output, expected)

    @patch(
        "_pyrepl._module_completer.ModuleCompleter.iter_submodules",
        lambda *_: [
            ModuleInfo(None, "public", True),
            ModuleInfo(None, "_private", True),
        ],
    )
    def test_sub_module_private_completions(self):
        cases = (
            # Return public methods by default
            ("from foo import \t\n", "from foo import public"),
            # Return private methods if explicitly specified
            ("from foo import _p\t\n", "from foo import _private"),
        )
        for code, expected in cases:
            with self.subTest(code=code):
                events = code_to_events(code)
                reader = self.prepare_reader(events, namespace={})
                output = reader.readline()
                self.assertEqual(output, expected)

    def test_builtin_completion_top_level(self):
        cases = (
            ("import bui\t\n", "import builtins"),
            ("from bui\t\n", "from builtins"),
        )
        for code, expected in cases:
            with self.subTest(code=code):
                events = code_to_events(code)
                reader = self.prepare_reader(events, namespace={})
                output = reader.readline()
                self.assertEqual(output, expected)

    def test_relative_completions(self):
        cases = (
            (None, "from .readl\t\n", "from .readl"),
            (None, "from . import readl\t\n", "from . import readl"),
            ("_pyrepl", "from .readl\t\n", "from .readline"),
            ("_pyrepl", "from . import readl\t\n", "from . import readline"),
            ("_pyrepl", "from .readline import mul\t\n", "from .readline import multiline_input"),
            ("_pyrepl", "from .. import toodeep\t\n", "from .. import toodeep"),
            ("concurrent", "from .futures.i\t\n", "from .futures.interpreter"),
        )
        for package, code, expected in cases:
            with self.subTest(code=code):
                events = code_to_events(code)
                reader = self.prepare_reader(events, namespace={"__package__": package})
                output = reader.readline()
                self.assertEqual(output, expected)

    @patch("pkgutil.iter_modules", lambda: [ModuleInfo(None, "valid_name", True),
                                            ModuleInfo(None, "invalid-name", True)])
    def test_invalid_identifiers(self):
        # Make sure modules which are not valid identifiers
        # are not suggested as those cannot be imported via 'import'.
        cases = (
            ("import valid\t\n", "import valid_name"),
            # 'invalid-name' contains a dash and should not be completed
            ("import invalid\t\n", "import invalid"),
        )
        for code, expected in cases:
            with self.subTest(code=code):
                events = code_to_events(code)
                reader = self.prepare_reader(events, namespace={})
                output = reader.readline()
                self.assertEqual(output, expected)

    def test_no_fallback_on_regular_completion(self):
        cases = (
            ("import pri\t\n", "import pri"),
            ("from pri\t\n", "from pri"),
            ("from typong import Na\t\n", "from typong import Na"),
        )
        for code, expected in cases:
            with self.subTest(code=code):
                events = code_to_events(code)
                reader = self.prepare_reader(events, namespace={})
                output = reader.readline()
                self.assertEqual(output, expected)

    def test_global_cache(self):
        with (tempfile.TemporaryDirectory() as _dir1,
              patch.object(sys, "path", [_dir1, *sys.path])):
            dir1 = pathlib.Path(_dir1)
            (dir1 / "mod_aa.py").touch()
            (dir1 / "mod_bb.py").touch()
            events = code_to_events("import mod_a\t\nimport mod_b\t\n")
            reader = self.prepare_reader(events, namespace={})
            output_1, output_2 = reader.readline(), reader.readline()
            self.assertEqual(output_1, "import mod_aa")
            self.assertEqual(output_2, "import mod_bb")

    def test_hardcoded_stdlib_submodules(self):
        cases = (
            ("import collections.\t\n", "import collections.abc"),
            ("import os.\t\n", "import os.path"),
            ("import math.\t\n", "import math.integer"),
            ("import xml.parsers.expat.\t\te\t\n\n", "import xml.parsers.expat.errors"),
            ("from xml.parsers.expat import \t\tm\t\n\n", "from xml.parsers.expat import model"),
        )
        for code, expected in cases:
            with self.subTest(code=code):
                events = code_to_events(code)
                reader = self.prepare_reader(events, namespace={})
                output = reader.readline()
                self.assertEqual(output, expected)

    def test_hardcoded_stdlib_submodules_not_proposed_if_local_import(self):
        with (tempfile.TemporaryDirectory() as _dir,
              patch.object(sys, "modules", {})):  # hide imported module
            dir = pathlib.Path(_dir)
            (dir / "collections").mkdir()
            (dir / "collections" / "__init__.py").touch()
            (dir / "collections" / "foo.py").touch()
            with patch.object(sys, "path", [_dir, *sys.path]):
                events = code_to_events("import collections.\t\n")
                reader = self.prepare_reader(events, namespace={})
                output = reader.readline()
                self.assertEqual(output, "import collections.foo")

    def test_already_imported_stdlib_module_no_other_suggestions(self):
        with (tempfile.TemporaryDirectory() as _dir,
              patch.object(sys, "path", [_dir, *sys.path])):
            dir = pathlib.Path(_dir)
            (dir / "collections").mkdir()
            (dir / "collections" / "__init__.py").touch()
            (dir / "collections" / "foo.py").touch()

            # collections found in dir, but was already imported
            # from stdlib at startup -> suggest stdlib submodules only
            events = code_to_events("import collections.\t\n")
            reader = self.prepare_reader(events, namespace={})
            output = reader.readline()
            self.assertEqual(output, "import collections.abc")

    def test_already_imported_custom_module_no_suggestions(self):
        with (tempfile.TemporaryDirectory() as _dir1,
              tempfile.TemporaryDirectory() as _dir2,
              patch.object(sys, "path", [_dir2, _dir1, *sys.path])):
            dir1 = pathlib.Path(_dir1)
            (dir1 / "mymodule").mkdir()
            (dir1 / "mymodule" / "__init__.py").touch()
            (dir1 / "mymodule" / "foo.py").touch()
            importlib.import_module("mymodule")

            dir2 = pathlib.Path(_dir2)
            (dir2 / "mymodule").mkdir()
            (dir2 / "mymodule" / "__init__.py").touch()
            (dir2 / "mymodule" / "bar.py").touch()
            # Purge FileFinder cache after adding files
            pkgutil.get_importer(_dir2).invalidate_caches()
            # mymodule found in dir2 before dir1, but it was already imported
            # from dir1 -> do not suggest dir2 submodules
            events = code_to_events("import mymodule.\t\n")
            reader = self.prepare_reader(events, namespace={})
            output = reader.readline()
            self.assertEqual(output, "import mymodule.")

            del sys.modules["mymodule"]
            # mymodule not imported anymore -> suggest dir2 submodules
            events = code_to_events("import mymodule.\t\n")
            reader = self.prepare_reader(events, namespace={})
            output = reader.readline()
            self.assertEqual(output, "import mymodule.bar")

    def test_already_imported_custom_file_no_suggestions(self):
        # Same as before, but mymodule from dir1 has no submodules
        # -> propose nothing
        with (tempfile.TemporaryDirectory() as _dir1,
              tempfile.TemporaryDirectory() as _dir2,
              patch.object(sys, "path", [_dir2, _dir1, *sys.path])):
            dir1 = pathlib.Path(_dir1)
            (dir1 / "mymodule").mkdir()
            (dir1 / "mymodule.py").touch()
            importlib.import_module("mymodule")

            dir2 = pathlib.Path(_dir2)
            (dir2 / "mymodule").mkdir()
            (dir2 / "mymodule" / "__init__.py").touch()
            (dir2 / "mymodule" / "bar.py").touch()
            events = code_to_events("import mymodule.\t\n")
            reader = self.prepare_reader(events, namespace={})
            output = reader.readline()
            self.assertEqual(output, "import mymodule.")
            del sys.modules["mymodule"]

    def test_already_imported_module_without_origin_or_spec(self):
        with (tempfile.TemporaryDirectory() as _dir1,
              patch.object(sys, "path", [_dir1, *sys.path])):
            dir1 = pathlib.Path(_dir1)
            for mod in ("no_origin", "not_has_location", "no_spec"):
                (dir1 / mod).mkdir()
                (dir1 / mod / "__init__.py").touch()
                (dir1 / mod / "foo.py").touch()
                pkgutil.get_importer(_dir1).invalidate_caches()
                module = importlib.import_module(mod)
                assert module.__spec__
                if mod == "no_origin":
                    module.__spec__.origin = None
                elif mod == "not_has_location":
                    module.__spec__.has_location = False
                else:
                    module.__spec__ = None
                events = code_to_events(f"import {mod}.\t\n")
                reader = self.prepare_reader(events, namespace={})
                output = reader.readline()
                self.assertEqual(output, f"import {mod}.")
                del sys.modules[mod]

    @patch.dict(sys.modules)
    def test_attribute_completion(self):
        with tempfile.TemporaryDirectory() as _dir:
            dir = pathlib.Path(_dir)
            (dir / "foo.py").write_text("bar = 42")
            (dir / "bar.py").write_text("baz = 42")
            (dir / "pack").mkdir()
            (dir / "pack" / "__init__.py").write_text("attr = 42")
            (dir / "pack" / "foo.py").touch()
            (dir / "pack" / "bar.py").touch()
            (dir / "pack" / "baz.py").touch()
            sys.modules.pop("graphlib", None)  # test modules may have been imported by previous tests
            sys.modules.pop("antigravity", None)
            sys.modules.pop("unittest.__main__", None)
            with patch.object(sys, "path", [_dir, *sys.path]):
                pkgutil.get_importer(_dir).invalidate_caches()
                importlib.import_module("bar")
                cases = (
                    # needs 2 tabs to import (show prompt, then import)
                    ("from foo import \t\n", "from foo import ", set()),
                    ("from foo import \t\t\n", "from foo import bar", {"foo"}),
                    ("from foo import ba\t\n", "from foo import ba", set()),
                    ("from foo import ba\t\t\n", "from foo import bar", {"foo"}),
                    # reset if a character is inserted between tabs
                    ("from foo import \tb\ta\t\n", "from foo import ba", set()),
                    # packages: needs 3 tabs ([ not unique ], prompt, import)
                    ("from pack import \t\t\n", "from pack import ", set()),
                    ("from pack import \t\t\t\n", "from pack import ", {"pack"}),
                    ("from pack import \t\t\ta\t\n", "from pack import attr", {"pack"}),
                    # one match: needs 2 tabs (insert + show prompt, import)
                    ("from pack import f\t\n", "from pack import foo", set()),
                    ("from pack import f\t\t\n", "from pack import foo", {"pack"}),
                    # common prefix: needs 3 tabs (insert + [ not unique ], prompt, import)
                    ("from pack import b\t\n", "from pack import ba", set()),
                    ("from pack import b\t\t\n", "from pack import ba", set()),
                    ("from pack import b\t\t\t\n", "from pack import ba", {"pack"}),
                    # module already imported
                    ("from bar import b\t\n", "from bar import baz", set()),
                    # stdlib modules are automatically imported
                    ("from graphlib import T\t\n", "from graphlib import TopologicalSorter", {"graphlib"}),
                    # except those with known side-effects
                    ("from antigravity import g\t\n", "from antigravity import g", set()),
                    ("from unittest.__main__ import \t\n", "from unittest.__main__ import ", set()),
                )
                for code, expected, expected_imports in cases:
                    with self.subTest(code=code), patch.dict(sys.modules):
                        _imported = set(sys.modules.keys())
                        events = code_to_events(code)
                        reader = self.prepare_reader(events, namespace={})
                        output = reader.readline()
                        self.assertEqual(output, expected)
                        # The reader imports its own helpers lazily.
                        new_imports = {name for name in
                                       sys.modules.keys() - _imported
                                       if not name.startswith('_pyrepl.')}
                        self.assertEqual(new_imports, expected_imports)

    @patch.dict(sys.modules)
    def test_attribute_completion_error_on_import(self):
        with tempfile.TemporaryDirectory() as _dir:
            dir = pathlib.Path(_dir)
            (dir / "foo.py").write_text("bar = 42")
            (dir / "boom.py").write_text("1 <> 2")
            with patch.object(sys, "path", [_dir, *sys.path]):
                cases = (
                    ("from boom import \t\t\n", "from boom import "),
                    ("from foo import \t\t\n", "from foo import bar"), # still working
                )
                for code, expected in cases:
                    with self.subTest(code=code):
                        events = code_to_events(code)
                        reader = self.prepare_reader(events, namespace={})
                        output = reader.readline()
                        self.assertEqual(output, expected)
                self.assertNotIn("boom", sys.modules)

    @patch.dict(sys.modules)
    def test_attribute_completion_error_on_attributes_access(self):
        with tempfile.TemporaryDirectory() as _dir:
            dir = pathlib.Path(_dir)
            (dir / "boom").mkdir()
            (dir / "boom"/"__init__.py").write_text("def __dir__(): raise ValueError()")
            (dir / "boom"/"submodule.py").touch()
            with patch.object(sys, "path", [_dir, *sys.path]):
                events = code_to_events("from boom import \t\t\n")  # trigger import
                reader = self.prepare_reader(events, namespace={})
                output = reader.readline()
                self.assertIn("boom", sys.modules)
                # ignore attributes, just propose submodule
                self.assertEqual(output, "from boom import submodule")

    @patch.dict(sys.modules)
    def test_attribute_completion_private_and_invalid_names(self):
        with tempfile.TemporaryDirectory() as _dir:
            dir = pathlib.Path(_dir)
            (dir / "foo.py").write_text("_secret = 'bar'")
            with patch.object(sys, "path", [_dir, *sys.path]):
                mod = importlib.import_module("foo")
                mod.__dict__["invalid-identifier"] = "baz"
                cases = (
                    ("from foo import \t\n", "from foo import "),
                    ("from foo import _s\t\n", "from foo import _secret"),
                    ("from foo import inv\t\n", "from foo import inv"),
                )
                for code, expected in cases:
                    with self.subTest(code=code):
                        events = code_to_events(code)
                        reader = self.prepare_reader(events, namespace={})
                        output = reader.readline()
                        self.assertEqual(output, expected)


    def test_get_path_and_prefix(self):
        cases = (
            ('', ('', '')),
            ('.', ('.', '')),
            ('..', ('..', '')),
            ('.foo', ('.', 'foo')),
            ('..foo', ('..', 'foo')),
            ('..foo.', ('..foo', '')),
            ('..foo.bar', ('..foo', 'bar')),
            ('.foo.bar.', ('.foo.bar', '')),
            ('..foo.bar.', ('..foo.bar', '')),
            ('foo', ('', 'foo')),
            ('foo.', ('foo', '')),
            ('foo.bar', ('foo', 'bar')),
            ('foo.bar.', ('foo.bar', '')),
            ('foo.bar.baz', ('foo.bar', 'baz')),
        )
        completer = ModuleCompleter()
        for name, expected in cases:
            with self.subTest(name=name):
                self.assertEqual(completer.get_path_and_prefix(name), expected)

    def test_parse(self):
        cases = (
            ('import ', (None, '', True)),
            ('import foo', (None, 'foo', False)),
            ('import foo,', (None, '', False)),
            ('import foo, ', (None, '', True)),
            ('import foo, bar', (None, 'bar', False)),
            ('import foo, bar, baz', (None, 'baz', False)),
            ('import foo as bar,', (None, '', False)),
            ('import foo as bar, ', (None, '', True)),
            ('import foo as bar, baz', (None, 'baz', False)),
            ('import a.', (None, 'a.', False)),
            ('import a.b', (None, 'a.b', False)),
            ('import a.b.', (None, 'a.b.', False)),
            ('import a.b.c', (None, 'a.b.c', False)),
            ('import a.b.c, foo', (None, 'foo', False)),
            ('import a.b.c, foo.bar', (None, 'foo.bar', False)),
            ('import a.b.c, foo.bar,', (None, '', False)),
            ('import a.b.c, foo.bar, ', (None, '', True)),
            ('from foo', ('foo', None, False)),
            ('from foo ', ('foo', None, True)),
            ('from a.', ('a.', None, False)),
            ('from a .', ('a.', None, False)),
            ('from a   .', ('a.', None, False)),
            ('from a .', ('a.', None, False)),
            ('from a.b', ('a.b', None, False)),
            ('from a.b.', ('a.b.', None, False)),
            ('from a.b ', ('a.b', None, True)),
            ('from a. b.', ('a.b.', None, False)),
            ('from a  .  b  .', ('a.b.', None, False)),
            ('from a.b.c', ('a.b.c', None, False)),
            ('from foo import ', ('foo', '', True)),
            ('from foo import a', ('foo', 'a', False)),
            ('from ', ('', None, True)),
            ('from . import a', ('.', 'a', False)),
            ('from .foo import a', ('.foo', 'a', False)),
            ('from ..foo import a', ('..foo', 'a', False)),
            ('from foo import (', ('foo', '', False)),
            ('from foo import ( ', ('foo', '', True)),
            ('from foo import (a', ('foo', 'a', False)),
            ('from foo import (a,', ('foo', '', False)),
            ('from foo import (a, ', ('foo', '', True)),
            ('from foo import (a, c', ('foo', 'c', False)),
            ('from foo import (a as b, c', ('foo', 'c', False)),
        )
        for code, parsed in cases:
            parser = ImportParser(code)
            actual = parser.parse()
            with self.subTest(code=code):
                self.assertEqual(actual, parsed)
            # The parser should not get tripped up by any
            # other preceding statements
            _code = f'import xyz\n{code}'
            parser = ImportParser(_code)
            actual = parser.parse()
            with self.subTest(code=_code):
                self.assertEqual(actual, parsed)
            _code = f'import xyz;{code}'
            parser = ImportParser(_code)
            actual = parser.parse()
            with self.subTest(code=_code):
                self.assertEqual(actual, parsed)

    def test_parse_error(self):
        cases = (
            '',
            'import foo ',
            'import foo. ',
            'import foo.bar ',
            'from foo. ',
            'from foo import bar ',
            'from foo import (bar ',
            'from foo import bar, baz ',
            'import foo as',
            'import a. as',
            'import a.b as',
            'import a.b. as',
            'import a.b.c as',
            'import (foo',
            'import (',
            'import .foo',
            'import ..foo',
            'import .foo.bar',
            'import foo; x = 1',
            'import foo; 1,',
            'import a.; x = 1',
            'import a.b; x = 1',
            'import a.b.; x = 1',
            'import a.b.c; x = 1',
            'from foo import a as',
            'from foo import a. as',
            'from foo import a.b as',
            'from foo import a.b. as',
            'from foo import a.b.c as',
            'from foo impo',
            'import import',
            'import from',
            'import as',
            'from import',
            'from from',
            'from as',
            'from foo import import',
            'from foo import from',
            'from foo import as',
            'from \\x',  # _tokenize SyntaxError -> tokenize TokenError
            'if 1:\n pass\n\tpass',  # _tokenize TabError -> tokenize TabError
        )
        for code in cases:
            with self.subTest(code=code):
                parser = ImportParser(code)
                actual = parser.parse()
                self.assertEqual(actual, None)

    @patch.dict(sys.modules)
    def test_suggestions_and_messages(self) -> None:
        # more unitary tests checking the exact suggestions provided
        # (sorting, de-duplication, import action...)
        _prompt = ("[ module not imported, press again to import it "
                   "and propose attributes ]")
        _error = "[ error during import: division by zero ]"
        with tempfile.TemporaryDirectory() as _dir:
            dir = pathlib.Path(_dir)
            (dir / "foo.py").write_text("bar = 42")
            (dir / "boom.py").write_text("1/0")
            (dir / "pack").mkdir()
            (dir / "pack" / "__init__.py").write_text("foo = 1; bar = 2;")
            (dir / "pack" / "bar.py").touch()
            sys.modules.pop("graphlib", None)  # test modules may have been imported by previous tests
            sys.modules.pop("string.templatelib", None)
            with patch.object(sys, "path", [_dir, *sys.path]):
                pkgutil.get_importer(_dir).invalidate_caches()
                # NOTE: Cases are intentionally sequential and share completer
                # state. Earlier cases may import modules that later cases
                # depend on. Do NOT reorder without understanding dependencies.
                cases = (
                    # no match != not an import
                    ("import nope", ([], None), set()),
                    ("improt nope", None, set()),
                    # names sorting
                    ("import col", (["collections", "colorsys"], None), set()),
                    # module auto-import
                    ("import fo", (["foo"], None), set()),
                    ("from foo import ", ([], (_prompt, None)), {"foo"}),
                    ("from foo import ", (["bar"], None), set()), # now imported
                    ("from foo import ba", (["bar"], None), set()),
                    # error during import
                    ("from boom import ", ([], (_prompt, _error)), set()),
                    ("from boom import ", ([], None), set()), # do not retry
                    # packages
                    ("from collections import a", (["abc"], None), set()),
                    ("from pack import ", (["bar"], (_prompt, None)), {"pack"}),
                    ("from pack import ", (["bar", "foo"], None), set()),
                    ("from pack.bar import ", ([], (_prompt, None)), {"pack.bar"}),
                    ("from pack.bar import ", ([], None), set()),
                    # stdlib = auto-imported
                    ("from graphlib import T", (["TopologicalSorter"], None), {"graphlib"}),
                    ("from string.templatelib import c", (["convert"], None), {"string.templatelib"}),
                )
                completer = ModuleCompleter()
                for i, (code, expected, expected_imports) in enumerate(cases):
                    with self.subTest(code=code, i=i):
                        _imported = set(sys.modules.keys())
                        result = completer.get_completions(code)
                        self.assertEqual(result is None, expected is None)
                        if result:
                            compl, _values, act = result
                            self.assertEqual(compl, expected[0])
                            self.assertEqual(act is None, expected[1] is None)
                            if act:
                                msg, func = act
                                self.assertEqual(msg, expected[1][0])
                                act_result = func()
                                self.assertEqual(act_result, expected[1][1])

                        new_imports = sys.modules.keys() - _imported
                        self.assertSetEqual(new_imports, expected_imports)

    def test_colorize_import_completions(self) -> None:
        theme = get_theme()
        type_color = theme.fancycompleter.type
        module_color = theme.fancycompleter.module
        R = ANSIColors.RESET

        colorize = lambda names, values: colorize_matches(names, values, theme)
        config = ReadlineConfig(colorize_completions=colorize)
        reader = ReadlineAlikeReader(
            console=FakeConsole(events=[]),
            config=config,
        )

        # "from collections import de" -> defaultdict (type) and deque (type)
        reader.buffer = list("from collections import de")
        reader.pos = len(reader.buffer)
        names, action = reader.get_module_completions()
        self.assertEqual(names, [
            f"{type_color}defaultdict{R}",
            f"{type_color}deque{R}",
        ])
        self.assertIsNone(action)

        # "from importlib.m" has submodule completions colored as modules
        reader.buffer = list("from importlib.m")
        reader.pos = len(reader.buffer)
        names, action = reader.get_module_completions()
        self.assertEqual(names, [
            f"{module_color}importlib.machinery{R}",
            f"{module_color}importlib.metadata{R}",
        ])
        self.assertIsNone(action)

        # Make sure attributes take precedence over submodules when both exist
        # Here we're using `unittest.main` which happens to be both a module and an attribute
        reader.buffer = list("from unittest import m")
        reader.pos = len(reader.buffer)
        names, action = reader.get_module_completions()
        self.assertEqual(names, [
            f"{type_color}main{R}",  # Ensure that `main` is colored as an attribute (class in this case)
            f"{module_color}mock{R}",
        ])
        self.assertIsNone(action)


# Audit hook used to check for stdlib modules import side-effects
# Defined globally to avoid adding one hook per test run (refleak)
_audit_events: set[str] | None = None


def _hook(name: str, _args: tuple):
    if _audit_events is not None:  # No-op when not activated
        _audit_events.add(name)
sys.addaudithook(_hook)


@contextlib.contextmanager
def _capture_audit_events():
    global _audit_events
    _audit_events = set()
    try:
        yield _audit_events
    finally:
        _audit_events = None


class TestModuleCompleterAutomaticImports(TestCase):
    def test_no_side_effects(self):
        from test.test___all__ import AllTest  # TODO: extract to a helper?

        completer = ModuleCompleter()
        for _, modname in AllTest().walk_modules(completer._stdlib_path, ""):
            with self.subTest(modname=modname):
                with (captured_stdout() as out,
                      captured_stderr() as err,
                      _capture_audit_events() as audit_events,
                      (patch("tkinter._tkinter.create") if tkinter
                       else contextlib.nullcontext()) as tk_mock,
                      warnings.catch_warnings(action="ignore")):
                    completer._maybe_import_module(modname)
                # Test no module is imported that
                # 1. prints any text
                self.assertEqual(out.getvalue(), "")
                self.assertEqual(err.getvalue(), "")
                # 2. spawn any subprocess (eg. webbrowser.open)
                self.assertNotIn("subprocess.Popen", audit_events)
                # 3. launch a Tk window
                if tk_mock is not None:
                    tk_mock.assert_not_called()


class TestHardcodedSubmodules(TestCase):
    @patch.dict(sys.modules)
    def test_hardcoded_stdlib_submodules_are_importable(self):
        for parent_path, submodules in HARDCODED_SUBMODULES.items():
            for module_name in submodules:
                path = f"{parent_path}.{module_name}"
                with self.subTest(path=path):
                    # We can't use importlib.util.find_spec here,
                    # since some hardcoded submodules parents are
                    # not proper packages
                    importlib.import_module(path)


class TestPasteEvent(TestCase):
    def prepare_reader(self, events):
        console = FakeConsole(events)
        config = ReadlineConfig(readline_completer=None)
        reader = ReadlineAlikeReader(console=console, config=config)
        return reader

    def test_paste(self):
        # fmt: off
        code = (
            "def a():\n"
            "  for x in range(10):\n"
            "    if x%2:\n"
            "      print(x)\n"
            "    else:\n"
            "      pass\n"
        )
        # fmt: on

        events = itertools.chain(
            [
                Event(evt="key", data="f3", raw=bytearray(b"\x1bOR")),
            ],
            code_to_events(code),
            [
                Event(evt="key", data="f3", raw=bytearray(b"\x1bOR")),
            ],
            code_to_events("\n"),
        )
        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, code)

    def test_paste_mid_newlines(self):
        # fmt: off
        code = (
            "def f():\n"
            "  x = y\n"
            "  \n"
            "  y = z\n"
        )
        # fmt: on

        events = itertools.chain(
            [
                Event(evt="key", data="f3", raw=bytearray(b"\x1bOR")),
            ],
            code_to_events(code),
            [
                Event(evt="key", data="f3", raw=bytearray(b"\x1bOR")),
            ],
            code_to_events("\n"),
        )
        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, code)

    def test_paste_mid_newlines_not_in_paste_mode(self):
        # fmt: off
        code = (
            "def f():\n"
                "x = y\n"
                "\n"
                "y = z\n\n"
        )

        expected = (
            "def f():\n"
            "    x = y\n"
            "    "
        )
        # fmt: on

        events = code_to_events(code)
        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, expected)

    def test_paste_not_in_paste_mode(self):
        # fmt: off
        input_code = (
            "def a():\n"
                "for x in range(10):\n"
                    "if x%2:\n"
                        "print(x)\n"
                    "else:\n"
                        "pass\n\n"
        )

        output_code = (
            "def a():\n"
            "    for x in range(10):\n"
            "        if x%2:\n"
            "            print(x)\n"
            "            else:"
        )
        # fmt: on

        events = code_to_events(input_code)
        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, output_code)

    def test_bracketed_paste(self):
        """Test that bracketed paste using \x1b[200~ and \x1b[201~ works."""
        # fmt: off
        input_code = (
            "def a():\n"
            "  for x in range(10):\n"
            "\n"
            "    if x%2:\n"
            "      print(x)\n"
            "\n"
            "    else:\n"
            "      pass\n"
        )

        output_code = (
            "def a():\n"
            "  for x in range(10):\n"
            "\n"
            "    if x%2:\n"
            "      print(x)\n"
            "\n"
            "    else:\n"
            "      pass\n"
        )
        # fmt: on

        paste_start = "\x1b[200~"
        paste_end = "\x1b[201~"

        events = itertools.chain(
            code_to_events(paste_start),
            code_to_events(input_code),
            code_to_events(paste_end),
            code_to_events("\n"),
        )
        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, output_code)

    def test_bracketed_paste_single_line(self):
        input_code = "oneline"

        paste_start = "\x1b[200~"
        paste_end = "\x1b[201~"

        events = itertools.chain(
            code_to_events(paste_start),
            code_to_events(input_code),
            code_to_events(paste_end),
            code_to_events("\n"),
        )
        reader = self.prepare_reader(events)
        output = multiline_input(reader)
        self.assertEqual(output, input_code)

    def handle_session_events(self, events, **kwargs):
        return handle_all_events(
            events,
            prepare_console=FakeConsole,
            prepare_reader=partial(
                ReadlineAlikeReader,
                config=ReadlineConfig(readline_completer=None),
                more_lines=more_lines,
                paste_repl_sessions=True,
                **kwargs,
            ),
        )

    @subTests(
        ("source", "expected"),
        [
            (">>> 1 + 1", "1 + 1"),
            ("... 1 + 1", "1 + 1"),
            ("... after = True\n... value = 42\n", "after = True\nvalue = 42\n"),
            (
                '... values = [1, 2, \\\n3, 4]\n',
                'values = [1, 2, 3, 4]\n',
            ),
            ('... value = 1\nKeyboardInterrupt\n', ''),
            (
                """\
                >>> 1 + 1
                2
                >>> """,
                "1 + 1\n",
            ),
            (
                """\
                >>> def double(value):
                ...     return value * 2
                ...
                >>> result = double(3)
                >>> print(result)
                6
                """,
                """\
                def double(value):
                    return value * 2

                result = double(3)
                print(result)
                """,
            ),
            (
                """\
                >>> 1 / 0
                Traceback (most recent call last):
                  File "<stdin>", line 1, in <module>
                ZeroDivisionError: division by zero
                >>> print('hello')
                hello
                """,
                """\
                1 / 0
                print('hello')
                """,
            ),
            (
                """\
                >>> if True:
                ...     print('hello')
                ...
                hello
                >>>""",
                """\
                if True:
                    print('hello')

                """,
            ),
            (
                '''\
                >>> text = """hello
                ... >>> world
                ... ...
                ... """
                ''',
                '''\
                text = """hello
                >>> world
                ...
                """
                ''',
            ),
            (">>> print('caf\u00e9')\n", "print('caf\u00e9')\n"),
            (
                '>>> text = "\v\f\x85\u2028\u2029"\n',
                'text = "\v\f\x85\u2028\u2029"\n',
            ),
            (
                '>>> text = "abc\\\ndef\\\nghi"\n>>> text\nabcdefghi\n',
                'text = "abcdefghi"\ntext\n',
            ),
            (
                '>>> values = [1, 2, \\\n3, 4]\n>>> values.append(5)\n',
                'values = [1, 2, 3, 4]\nvalues.append(5)\n',
            ),
            (
                '>>> if True:\n...     text = "abc\\\ndef"\n...\n',
                'if True:\n    text = "abcdef"\n\n',
            ),
            (
                '>>> value = 1 + \\\n... 2\n',
                'value = 1 + \\\n2\n',
            ),
            (
                '>>> x = 1\n>>> x = 2\nKeyboardInterrupt\n>>> x\n1\n',
                'x = 1\nx\n',
            ),
            (
                '>>> x = 1\n>>> if True:\n...     x = 2\n'
                '...\nKeyboardInterrupt\n>>> x\n1\n',
                'x = 1\nx\n',
            ),
            (
                '>>> raise KeyboardInterrupt\n'
                'Traceback (most recent call last):\n'
                '  File "<stdin>", line 1, in <module>\n'
                'KeyboardInterrupt\n>>> x = 1\n',
                'raise KeyboardInterrupt\nx = 1\n',
            ),
            (">>>", ""),
            ("...", ""),
        ],
    )
    @subTests("paste_mode", (False, True))
    @subTests("newline", ("\n", "\r\n", "\r"))
    def test_bracketed_paste_repl_session(self, source, expected, paste_mode, newline):
        source = textwrap.dedent(source).replace("\n", newline)
        expected = textwrap.dedent(expected).replace("\n", newline)
        events = code_to_events("\x1b[200~" + source + "\x1b[201~")
        if paste_mode:
            events = itertools.chain([Event("key", "f3")], events)
        reader, console = self.handle_session_events(events)
        self.assertEqual(reader.get_unicode(), expected if paste_mode else source)
        self.assertEqual(reader.pos, len(reader.buffer))
        self.assertFalse(reader.finished)
        if not paste_mode:
            self.assertEndsWith(
                stripcolor(reader.screen[-1]),
                "press F3 (paste mode) to strip >>> and ... prompts",
            )
            console.events = iter([Event("key", "f3")])
            reader.pos = len(reader.buffer) // 2
            reader.handle1()
            self.assertEqual(reader.get_unicode(), expected)
            self.assertEqual(reader.pos, len(reader.buffer))
            self.assertTrue(reader.paste_mode)
            self.assertFalse(reader.finished)
            self.assertFalse(reader.rendered_screen.overlays)

    def test_repl_session_hint_follows_buffer(self):
        events = code_to_events("\x1b[200~>>> 1 + 1\x1b[201~")
        reader, console = self.handle_session_events(events)
        hint = "press F3 (paste mode) to strip >>> and ... prompts"
        console.events = itertools.chain(
            code_to_events("\x022\x01"),
            [Event("resize", "")],
        )
        with patch.object(console, "beep") as beep:
            for _ in range(4):
                reader.handle1()
                self.assertEndsWith(stripcolor(reader.screen[-1]), hint)
            beep.assert_not_called()

            # A command error takes precedence, then the hint returns.
            reader.do_cmd(("yank", []))
            self.assertIn("nothing to yank", stripcolor(reader.screen[-1]))
            console.events = code_to_events("\x01")
            reader.handle1()
            self.assertEndsWith(stripcolor(reader.screen[-1]), hint)
            beep.assert_called_once()

        # Removing the prompt dismisses the hint; restoring it brings it back.
        console.events = code_to_events("\x04>")
        reader.handle1()
        self.assertFalse(reader.can_strip_repl_prompts)
        self.assertFalse(reader.rendered_screen.overlays)
        reader.handle1()
        self.assertTrue(reader.can_strip_repl_prompts)
        self.assertEndsWith(stripcolor(reader.screen[-1]), hint)

        console.events = iter([Event("key", "f3")])
        reader.handle1()
        self.assertEqual(reader.get_unicode(), "1 + 21")
        self.assertFalse(reader.can_strip_repl_prompts)
        self.assertFalse(reader.rendered_screen.overlays)
        self.assertFalse(reader.finished)

    @subTests("initial", ("value = ", 'text = """\n'))
    @subTests("next_keys", ("x", "\x02", "\x1b[200~ordinary\x1b[201~"))
    def test_repl_session_hint_for_paste(self, initial, next_keys):
        source = ">>> 1 + 1"
        paste = "\x1b[200~" + source + "\x1b[201~"
        reader = self.prepare_reader(code_to_events(paste * 2 + next_keys))
        reader.more_lines = more_lines
        reader.paste_repl_sessions = True
        reader.insert(initial)

        for count in (1, 2):
            reader.handle1()
            self.assertEqual(reader.get_unicode(), initial + source * count)
            self.assertFalse(reader.can_strip_repl_prompts)
            self.assertEndsWith(
                stripcolor(reader.screen[-1]),
                "press F3 (paste mode) to strip >>> and ... prompts",
            )

        reader.handle1()
        self.assertFalse(reader.rendered_screen.overlays)

    @subTests(
        "source",
        (
            "print('hello')\n",
            "...value\n",
            ".... value\n",
            ">>>> value\n",
            ">>>value\n",
            textwrap.dedent('''\
                text = """
                >>> example
                ... example
                """
                '''),
        ),
    )
    def test_bracketed_paste_preserves_non_session(self, source):
        events = itertools.chain(
            code_to_events("\x1b[200~" + source + "\x1b[201~"),
            [Event("key", "f3")] * 2,
        )
        reader, _ = self.handle_session_events(events, paste_mode=True)
        self.assertEqual(reader.get_unicode(), source)
        self.assertFalse(reader.rendered_screen.overlays)

    @subTests(
        ("initial", "pos"),
        (
            (initial, pos)
            for initial in (" ", "value = ", 'text = """\n')
            for pos in sorted({0, len(initial) // 2, len(initial)})
        ),
    )
    @subTests("paste_mode", (False, True))
    def test_bracketed_paste_session_in_nonempty_buffer(
        self, initial, pos, paste_mode
    ):
        source = textwrap.dedent("""\
            >>> print('hello')
            hello
            """)

        events = code_to_events("\x1b[200~" + source + "\x1b[201~")
        reader, _ = self.handle_session_events(
            events, buffer=list(initial), pos=pos, paste_mode=paste_mode,
        )
        pasted = "print('hello')\n" if paste_mode else source
        self.assertEqual(
            reader.get_unicode(), initial[:pos] + pasted + initial[pos:]
        )
        self.assertEqual(reader.pos, pos + len(pasted))
        self.assertFalse(reader.finished)
        if paste_mode:
            self.assertFalse(reader.rendered_screen.overlays)
        else:
            self.assertEndsWith(
                stripcolor(reader.screen[-1]),
                "press F3 (paste mode) to strip >>> and ... prompts",
            )

    def test_bracketed_paste_preserves_prompts_in_input(self):
        source = ">>> not a REPL session"
        events = itertools.chain(
            [Event("key", "f3")],
            code_to_events("\x1b[200~" + source + "\x1b[201~"),
            [Event("key", "f3")],
            code_to_events("\n"),
        )
        reader = self.prepare_reader(events)
        self.assertEqual(reader.readline(), source)

    def _paste_session(self, source, edit="", *, paste_first=True):
        toggle = [Event("key", "f3")]
        events = itertools.chain(
            () if paste_first else toggle,
            code_to_events("\x1b[200~" + source + "\x1b[201~"),
            toggle if paste_first else (),
            toggle,
            code_to_events(edit + "\n"),
        )
        reader = self.prepare_reader(events)
        wrapper = _ReadlineWrapper(f_in=0, f_out=1, reader=reader)
        result = wrapper.multiline_input(
            more_lines, ">>> ", "... ", paste_repl_sessions=True,
        )
        self.assertFalse(reader.paste_repl_sessions)
        self.assertFalse(reader.paste_mode)
        return result

    @subTests("paste_first", (False, True))
    def test_bracketed_paste_repl_session_edit_and_run(self, paste_first):
        source = self._paste_session(
            ">>> 1 + 1", edit="\b2", paste_first=paste_first,
        )
        self.assertEqual(source, "1 + 2")
        console = InteractiveColoredConsole()
        with captured_stdout() as output:
            self.assertFalse(console.push(source, _symbol="single"))
        self.assertEqual(output.getvalue(), "3\n")

    @subTests(
        ("session", "expected"),
        (
            ('>>> value = "abc\\\ndef"\n', "abcdef"),
            ('>>> value = [1, 2, \\\n3, 4]\n', [1, 2, 3, 4]),
            ('>>> value = 1 + \\\n... 2\n', 3),
            ('>>> value = 1\n>>> value = 2\nKeyboardInterrupt\n', 1),
            (
                '>>> value = 1\n>>> if True:\n...     value = 2\n'
                '... \nKeyboardInterrupt\n',
                1,
            ),
        ),
    )
    def test_bracketed_paste_repl_session_execution(self, session, expected):
        source = self._paste_session(session)
        namespace = {}
        console = InteractiveColoredConsole(namespace)
        with captured_stderr() as errors:
            self.assertFalse(console.push(source, _symbol="single"))
        self.assertEqual(errors.getvalue(), "")
        self.assertEqual(namespace["value"], expected)

    def test_bracketed_paste_repl_session_stops_at_exception(self):
        source = self._paste_session(
            ">>> before = True\n>>> 1 / 0\n"
            "Traceback (most recent call last):\n"
            "ZeroDivisionError: division by zero\n"
            ">>> after = True\n>>> print('hello')\nhello\n"
        )
        namespace = {}
        console = InteractiveColoredConsole(namespace)
        with captured_stdout() as output, captured_stderr() as errors:
            self.assertFalse(console.push(source, _symbol="single"))
        self.assertTrue(namespace["before"])
        self.assertNotIn("after", namespace)
        self.assertEqual(output.getvalue(), "")
        self.assertIn("ZeroDivisionError", errors.getvalue())

    @subTests("pasted", (False, True))
    @subTests("colorize", (False, True))
    @subTests(("failing", "exception"), (
        ("1 / 0", "ZeroDivisionError"),
        ("return", "SyntaxError"),
    ))
    def test_retry_unexecuted_statements(self, pasted, colorize, failing, exception):
        from _pyrepl import simple_interact

        source = f"before = True\n{failing}\nafter = True\n"
        toggle = [Event("key", "f3")]
        if pasted:
            first_input = code_to_events("\x1b[200~" + source + "\x1b[201~")
        else:
            first_input = itertools.chain(toggle, code_to_events(source), toggle)
        events = itertools.chain(
            first_input,
            code_to_events("\n\x1b[200~... after = True\n\x1b[201~"),
            toggle, toggle,
            code_to_events("\n\x04"),
        )
        reader = self.prepare_reader(events)
        reader.can_colorize = colorize
        wrapper = _ReadlineWrapper(f_in=0, f_out=1, reader=reader)
        console = InteractiveColoredConsole()
        screens = []
        with (
            patch.object(pyrepl_readline, "_setup"),
            patch.object(simple_interact, "_get_reader", return_value=reader),
            patch.object(simple_interact, "multiline_input", wrapper.multiline_input),
            patch.object(simple_interact, "append_history_file"),
            patch.object(reader.console, "refresh", side_effect=screens.append),
            captured_stderr() as errors,
        ):
            simple_interact.run_multiline_interactive_console(console)
        self.assertTrue(console.locals["before"])
        self.assertTrue(console.locals["after"])
        self.assertIn(exception, errors.getvalue())
        notice = "code after exception did not run"
        failure_screens = [
            screen
            for screen in screens
            if any(stripcolor(line).endswith(notice) for line in screen.screen_lines)
        ]
        self.assertTrue(failure_screens)
        for screen in failure_screens:
            lines = screen.overlays[-1].lines
            self.assertEqual(len(lines), 1)
            self.assertEndsWith(stripcolor(lines[0].text), notice)
        self.assertFalse(reader.rendered_screen.overlays)

    @subTests("paste_mode", (None, "before", "after"))
    @subTests("source", (">>> q = 1", ">>> run = 1", ">>> c"))
    def test_bracketed_paste_preserves_session_in_pdb(self, paste_mode, source):
        import pdb

        toggle = [Event("key", "f3")]
        events = itertools.chain(
            toggle if paste_mode == "before" else (),
            code_to_events("\x1b[200~" + source + "\x1b[201~"),
            toggle if paste_mode == "after" else (),
            toggle if paste_mode else (),
            code_to_events("\n"),
        )
        reader = self.prepare_reader(events)
        wrapper = _ReadlineWrapper(f_in=0, f_out=1, reader=reader)
        debugger = pdb.Pdb(stdin=io.StringIO(), stdout=io.StringIO(), readrc=False)
        with (
            patch("os.isatty", return_value=True),
            patch.object(pyrepl_readline, "_ReadlineWrapper", return_value=wrapper),
        ):
            pdb_input = pdb.PdbPyReplInput(
                debugger, Mock(), Mock(), debugger.prompt,
            )
        self.assertEqual(pdb_input.readline(), source + "\n")
        self.assertFalse(reader.rendered_screen.overlays)


@skipUnless(pty, "requires pty")
class TestDumbTerminal(ReplTestCase):
    def test_dumb_terminal_exits_cleanly(self):
        env = os.environ.copy()
        env.pop('PYTHON_BASIC_REPL', None)
        # Ignore PYTHONSTARTUP to not pollute the output
        # with an unrelated traceback. See GH-137568.
        env.pop('PYTHONSTARTUP', None)
        env.update({"TERM": "dumb"})
        output, exit_code = self.run_repl("exit()\n", env=env)
        self.assertEqual(exit_code, 0)
        self.assertIn("warning: can't use pyrepl", output)
        self.assertNotIn("Exception", output)
        self.assertNotIn("Traceback", output)


def supports_pyrepl():
    # pyrepl falls back to the basic REPL if the terminal lacks any of the
    # capabilities which UnixConsole requires.  This covers an unset or
    # "dumb" TERM as well, they are resolved to the "dumb" capabilities.
    try:
        info = terminfo.TermInfo(None)
    except Exception:
        return False
    return all(info.get(cap) is not None
               for cap in ("bel", "clear", "cup", "el"))


@skipUnless(pty, "requires pty")
@skipUnless(supports_pyrepl(), "can't use pyrepl in this terminal")
class TestMain(ReplTestCase):
    def setUp(self):
        # Cleanup from PYTHON* variables to isolate from local
        # user settings, see #121359.  Such variables should be
        # added later in test methods to patched os.environ.
        super().setUp()
        patcher = patch('os.environ', new=make_clean_env())
        self.addCleanup(patcher.stop)
        patcher.start()

    @force_not_colorized
    def test_exposed_globals_in_repl(self):
        pre = "['__builtins__'"
        post = "'__loader__', '__name__', '__package__', '__spec__']"
        output, exit_code = self.run_repl(["sorted(dir())", "exit()"], skip=True)
        self.assertEqual(exit_code, 0)

        # if `__main__` is not a file (impossible with pyrepl)
        case1 = f"{pre}, '__doc__', {post}" in output

        # if `__main__` is an uncached .py file (no .pyc)
        case2 = f"{pre}, '__doc__', '__file__', {post}" in output

        # if `__main__` is a cached .pyc file and the .py source exists
        case3 = f"{pre}, '__doc__', '__file__', {post}" in output

        # if `__main__` is a cached .pyc file but there's no .py source file
        case4 = f"{pre}, '__doc__', {post}" in output

        self.assertTrue(case1 or case2 or case3 or case4, output)

    def _assertMatchOK(
            self, var: str, expected: str | re.Pattern, actual: str
    ) -> None:
        if isinstance(expected, re.Pattern):
            self.assertTrue(
                expected.match(actual),
                f"{var}={actual} does not match {expected.pattern}",
            )
        else:
            self.assertEqual(
                actual,
                expected,
                f"expected {var}={expected}, got {var}={actual}",
            )

    @force_not_colorized
    def _run_repl_globals_test(self, expectations, *, as_file=False, as_module=False, pythonstartup=False):
        clean_env = make_clean_env()
        clean_env["NO_COLOR"] = "1"  # force_not_colorized doesn't touch subprocesses

        with tempfile.TemporaryDirectory() as td:
            blue = pathlib.Path(td) / "blue"
            blue.mkdir()
            mod = blue / "calx.py"
            mod.write_text("FOO = 42", encoding="utf-8")
            startup = blue / "startup.py"
            startup.write_text("BAR = 64", encoding="utf-8")
            commands = [
                "print(f'^{" + var + "=}')" for var in expectations
            ] + ["exit()"]
            if pythonstartup:
                clean_env["PYTHONSTARTUP"] = str(startup)
            if as_file and as_module:
                self.fail("as_file and as_module are mutually exclusive")
            elif as_file:
                output, exit_code = self.run_repl(
                    commands,
                    cmdline_args=[str(mod)],
                    env=clean_env,
                    skip=True,
                )
            elif as_module:
                output, exit_code = self.run_repl(
                    commands,
                    cmdline_args=["-m", "blue.calx"],
                    env=clean_env,
                    cwd=td,
                    skip=True,
                )
            else:
                output, exit_code = self.run_repl(
                    commands,
                    cmdline_args=[],
                    env=clean_env,
                    cwd=td,
                    skip=True,
                )

        self.assertEqual(exit_code, 0)
        for var, expected in expectations.items():
            with self.subTest(var=var, expected=expected):
                if m := re.search(rf"\^{var}=(.+?)[\r\n]", output):
                    self._assertMatchOK(var, expected, actual=m.group(1))
                else:
                    self.fail(f"{var}= not found in output: {output!r}\n\n{output}")

        self.assertNotIn("Exception", output)
        self.assertNotIn("Traceback", output)

    def test_globals_initialized_as_default(self):
        expectations = {
            "__name__": "'__main__'",
            "__package__": "None",
            # "__file__" is missing in -i, like in the basic REPL
        }
        self._run_repl_globals_test(expectations)

    def test_globals_initialized_from_pythonstartup(self):
        expectations = {
            "BAR": "64",
            "__name__": "'__main__'",
            "__package__": "None",
            # "__file__" is missing in -i, like in the basic REPL
        }
        self._run_repl_globals_test(expectations, pythonstartup=True)

    def test_inspect_keeps_globals_from_inspected_file(self):
        expectations = {
            "FOO": "42",
            "__name__": "'__main__'",
            "__package__": "None",
            # "__file__" is missing in -i, like in the basic REPL
        }
        self._run_repl_globals_test(expectations, as_file=True)

    def test_inspect_keeps_globals_from_inspected_file_with_pythonstartup(self):
        expectations = {
            "FOO": "42",
            "BAR": "64",
            "__name__": "'__main__'",
            "__package__": "None",
            # "__file__" is missing in -i, like in the basic REPL
        }
        self._run_repl_globals_test(expectations, as_file=True, pythonstartup=True)

    def test_inspect_keeps_globals_from_inspected_module(self):
        expectations = {
            "FOO": "42",
            "__name__": "'__main__'",
            "__package__": "'blue'",
            "__file__": re.compile(r"^'.*calx.py'$"),
        }
        self._run_repl_globals_test(expectations, as_module=True)

    def test_inspect_keeps_globals_from_inspected_module_with_pythonstartup(self):
        expectations = {
            "FOO": "42",
            "BAR": "64",
            "__name__": "'__main__'",
            "__package__": "'blue'",
            "__file__": re.compile(r"^'.*calx.py'$"),
        }
        self._run_repl_globals_test(expectations, as_module=True, pythonstartup=True)

    @force_not_colorized
    def test_python_basic_repl(self):
        env = os.environ.copy()
        pyrepl_commands = "clear\nexit()\n"
        env.pop("PYTHON_BASIC_REPL", None)
        output, exit_code = self.run_repl(pyrepl_commands, env=env, skip=True)
        self.assertEqual(exit_code, 0)
        self.assertNotIn("Exception", output)
        self.assertNotIn("NameError", output)
        self.assertNotIn("Traceback", output)

        basic_commands = "help\nexit()\n"
        env["PYTHON_BASIC_REPL"] = "1"
        output, exit_code = self.run_repl(basic_commands, env=env)
        self.assertEqual(exit_code, 0)
        self.assertIn("Type help() for interactive help", output)
        self.assertNotIn("Exception", output)
        self.assertNotIn("Traceback", output)

        # The site module must not load _pyrepl if PYTHON_BASIC_REPL is set
        commands = ("import sys\n"
                    "print('_pyrepl' in sys.modules)\n"
                    "exit()\n")
        env["PYTHON_BASIC_REPL"] = "1"
        output, exit_code = self.run_repl(commands, env=env)
        self.assertEqual(exit_code, 0)
        self.assertIn("False", output)
        self.assertNotIn("True", output)
        self.assertNotIn("Exception", output)
        self.assertNotIn("Traceback", output)

    @force_not_colorized
    def test_no_pyrepl_source_in_exc(self):
        # Avoid using _pyrepl/__main__.py in traceback reports
        # See https://github.com/python/cpython/issues/129098.
        pyrepl_main_file = os.path.join(STDLIB_DIR, "_pyrepl", "__main__.py")
        self.assertTrue(os.path.exists(pyrepl_main_file), pyrepl_main_file)
        with open(pyrepl_main_file) as fp:
            excluded_lines = fp.readlines()
        excluded_lines = list(filter(None, map(str.strip, excluded_lines)))

        for filename in ['?', 'unknown-filename', '<foo>', '<...>']:
            self._test_no_pyrepl_source_in_exc(filename, excluded_lines)

    def _test_no_pyrepl_source_in_exc(self, filename, excluded_lines):
        with EnvironmentVarGuard() as env, self.subTest(filename=filename):
            env.unset("PYTHON_BASIC_REPL")
            commands = (f"eval(compile('spam', {filename!r}, 'eval'))\n"
                        f"exit()\n")
            output, _ = self.run_repl(commands, env=env)
            self.assertIn("Traceback (most recent call last)", output)
            self.assertIn("NameError: name 'spam' is not defined", output)
            for line in excluded_lines:
                with self.subTest(line=line):
                    self.assertNotIn(line, output)

    @force_not_colorized
    def test_bad_sys_excepthook_doesnt_crash_pyrepl(self):
        env = os.environ.copy()
        commands = ("import sys\n"
                    "sys.excepthook = 1\n"
                    "1/0\n"
                    "exit()\n")

        def check(output, exitcode):
            self.assertIn("Error in sys.excepthook:", output)
            self.assertEqual(output.count("'int' object is not callable"), 1)
            self.assertIn("Original exception was:", output)
            self.assertIn("division by zero", output)
            self.assertEqual(exitcode, 0)
        env.pop("PYTHON_BASIC_REPL", None)
        output, exit_code = self.run_repl(commands, env=env, skip=True)
        check(output, exit_code)

        env["PYTHON_BASIC_REPL"] = "1"
        output, exit_code = self.run_repl(commands, env=env)
        check(output, exit_code)

    def test_not_wiping_history_file(self):
        # skip, if readline module is not available
        import_module('readline')

        hfile = tempfile.NamedTemporaryFile(delete=False)
        self.addCleanup(unlink, hfile.name)
        env = os.environ.copy()
        env["PYTHON_HISTORY"] = hfile.name
        commands = "123\nspam\nexit()\n"

        env.pop("PYTHON_BASIC_REPL", None)
        output, exit_code = self.run_repl(commands, env=env)
        self.assertEqual(exit_code, 0)
        self.assertIn("123", output)
        self.assertIn("spam", output)
        self.assertNotEqual(pathlib.Path(hfile.name).stat().st_size, 0)

        hfile.file.truncate()
        hfile.close()

        env["PYTHON_BASIC_REPL"] = "1"
        output, exit_code = self.run_repl(commands, env=env)
        self.assertEqual(exit_code, 0)
        self.assertIn("123", output)
        self.assertIn("spam", output)
        self.assertNotEqual(pathlib.Path(hfile.name).stat().st_size, 0)

    @force_not_colorized
    def test_correct_filename_in_syntaxerrors(self):
        env = os.environ.copy()
        commands = "a b c\nexit()\n"
        output, exit_code = self.run_repl(commands, env=env, skip=True)
        self.assertIn("SyntaxError: invalid syntax", output)
        self.assertIn("<python-input-0>", output)
        commands = " b\nexit()\n"
        output, exit_code = self.run_repl(commands, env=env)
        self.assertIn("IndentationError: unexpected indent", output)
        self.assertIn("<python-input-0>", output)

    @force_not_colorized
    def test_proper_tracebacklimit(self):
        env = os.environ.copy()
        for set_tracebacklimit in [True, False]:
            commands = ("import sys\n" +
                        ("sys.tracebacklimit = 1\n" if set_tracebacklimit else "") +
                        "def x1(): 1/0\n\n"
                        "def x2(): x1()\n\n"
                        "def x3(): x2()\n\n"
                        "x3()\n"
                        "exit()\n")

            for basic_repl in [True, False]:
                if basic_repl:
                    env["PYTHON_BASIC_REPL"] = "1"
                else:
                    env.pop("PYTHON_BASIC_REPL", None)
                with self.subTest(set_tracebacklimit=set_tracebacklimit,
                                  basic_repl=basic_repl):
                    output, exit_code = self.run_repl(commands, env=env, skip=True)
                    self.assertIn("in x1", output)
                    if set_tracebacklimit:
                        self.assertNotIn("in x2", output)
                        self.assertNotIn("in x3", output)
                        self.assertNotIn("in <module>", output)
                    else:
                        self.assertIn("in x2", output)
                        self.assertIn("in x3", output)
                        self.assertIn("in <module>", output)

    def test_null_byte(self):
        output, exit_code = self.run_repl("\x00\nexit()\n")
        self.assertEqual(exit_code, 0)
        self.assertNotIn("TypeError", output)

    @force_not_colorized
    def test_non_string_suggestion_candidates(self):
        commands = ("import runpy\n"
                    "runpy._run_module_code('blech', {0: '', 'bluch': ''}, '')\n"
                    "exit()\n")

        output, exit_code = self.run_repl(commands)
        self.assertEqual(exit_code, 0)
        self.assertNotIn("all elements in 'candidates' must be strings", output)
        self.assertIn("bluch", output)

    def test_readline_history_file(self):
        # skip, if readline module is not available
        readline = import_module('readline')
        if readline.backend != "editline":
            self.skipTest("GNU readline is not affected by this issue")

        with tempfile.NamedTemporaryFile() as hfile:
            env = os.environ.copy()
            env["PYTHON_HISTORY"] = hfile.name

            env["PYTHON_BASIC_REPL"] = "1"
            output, exit_code = self.run_repl("spam \nexit()\n", env=env)
            self.assertEqual(exit_code, 0)
            self.assertIn("spam ", output)
            self.assertNotEqual(pathlib.Path(hfile.name).stat().st_size, 0)
            self.assertIn("spam\\040", pathlib.Path(hfile.name).read_text())

            env.pop("PYTHON_BASIC_REPL", None)
            output, exit_code = self.run_repl("exit\n", env=env)
            self.assertEqual(exit_code, 0)
            self.assertNotIn("\\040", pathlib.Path(hfile.name).read_text())

    def test_history_survive_crash(self):
        env = os.environ.copy()

        with tempfile.NamedTemporaryFile() as hfile:
            env["PYTHON_HISTORY"] = hfile.name

            commands = "1\n2\n3\nexit()\n"
            output, exit_code = self.run_repl(commands, env=env, skip=True)
            self.assertEqual(exit_code, 0)

            # Run until "0xcafe" is printed (as "51966") and then kill the
            # process to simulate a crash. Note that the output also includes
            # the echoed input commands.
            commands = "spam\nimport time\n0xcafe\ntime.sleep(1000)\nquit\n"
            output, exit_code = self.run_repl(commands, env=env,
                                              exit_on_output="51966")
            self.assertNotEqual(exit_code, 0)

            history = pathlib.Path(hfile.name).read_text()
            self.assertIn("2", history)
            self.assertIn("exit()", history)
            self.assertIn("spam", history)
            self.assertIn("import time", history)
            # History is written after each command's output is printed to the
            # console, so depending on how quickly the process is killed,
            # the last command may or may not be written to the history file.
            self.assertNotIn("sleep", history)
            self.assertNotIn("quit", history)

    def test_keyboard_interrupt_after_isearch(self):
        output, exit_code = self.run_repl("\x12\x03exit\n")
        self.assertEqual(exit_code, 0)

    def test_prompt_after_help(self):
        output, exit_code = self.run_repl(["help", "q", "exit"])

        # Regex pattern to remove ANSI escape sequences
        ansi_escape = re.compile(r"(\x1B(=|>|(\[)[0-?]*[ -\/]*[@-~]))")
        cleaned_output = ansi_escape.sub("", output)
        self.assertEqual(exit_code, 0)

        # Ensure that we don't see multiple prompts after exiting `help`
        # Extra stuff (newline and `exit` rewrites) are necessary
        # because of how run_repl works.
        self.assertNotIn(">>> \n>>> >>>", cleaned_output)

    @skipUnless(Py_DEBUG, '-X showrefcount requires a Python debug build')
    def test_showrefcount(self):
        env = os.environ.copy()
        env.pop("PYTHON_BASIC_REPL", "")
        output, _ = self.run_repl("1\n1+2\nexit()\n", cmdline_args=['-Xshowrefcount'], env=env)
        matches = re.findall(r'\[-?\d+ refs, \d+ blocks\]', output)
        self.assertEqual(len(matches), 3)

        env["PYTHON_BASIC_REPL"] = "1"
        output, _ = self.run_repl("1\n1+2\nexit()\n", cmdline_args=['-Xshowrefcount'], env=env)
        matches = re.findall(r'\[-?\d+ refs, \d+ blocks\]', output)
        self.assertEqual(len(matches), 3)

    def test_detect_pip_usage_in_repl(self):
        for pip_cmd in ("pip", "pip3", "python -m pip", "python3 -m pip"):
            with self.subTest(pip_cmd=pip_cmd):
                output, exit_code = self.run_repl([f"{pip_cmd} install sampleproject", "exit"])
                self.assertIn("SyntaxError", output)
                hint = (
                    "The Python package manager (pip) can only be used"
                    " outside of the Python REPL"
                )
                self.assertIn(hint, output)

    @force_not_colorized
    def test_no_newline(self):
        env = os.environ.copy()
        env.pop("PYTHON_BASIC_REPL", "")
        env["PYTHON_BASIC_REPL"] = "1"
        # Ensure user's .inputrc doesn't interfere with basic REPL output
        env["INPUTRC"] = "/dev/null"

        commands = "print('Something pretty long', end='')\nexit()\n"
        expected_output_sequence = "Something pretty long>>> exit()"

        # gh-143394: The basic REPL needs the readline module to turn off
        # ECHO terminal attribute.
        if readline_module is not None:
            basic_output, basic_exit_code = self.run_repl(commands, env=env)
            self.assertEqual(basic_exit_code, 0)
            self.assertIn(expected_output_sequence, basic_output)

        output, exit_code = self.run_repl(commands)
        self.assertEqual(exit_code, 0)

        # Build patterns for escape sequences that don't affect cursor position
        # or visual output. Use terminfo to get platform-specific sequences,
        # falling back to hard-coded patterns for capabilities not in terminfo.
        from _pyrepl.terminfo import TermInfo
        ti = TermInfo(os.environ.get("TERM", ""))

        safe_patterns = []

        # smkx/rmkx - application cursor keys and keypad mode
        smkx = ti.get("smkx")
        rmkx = ti.get("rmkx")
        if smkx:
            safe_patterns.append(re.escape(smkx.decode("ascii")))
        if rmkx:
            safe_patterns.append(re.escape(rmkx.decode("ascii")))
        if not smkx and not rmkx:
            safe_patterns.append(r'\x1b\[\?1[hl]')  # application cursor keys
            safe_patterns.append(r'\x1b[=>]')  # application keypad mode

        # ich1 - insert character (only safe form that inserts exactly 1 char)
        ich1 = ti.get("ich1")
        if ich1:
            safe_patterns.append(re.escape(ich1.decode("ascii")) + r'(?=[ -~])')
        else:
            safe_patterns.append(r'\x1b\[(?:1)?@(?=[ -~])')

        # civis/cnorm - cursor visibility (may include cursor blinking control)
        civis = ti.get("civis")
        cnorm = ti.get("cnorm")
        if civis:
            safe_patterns.append(re.escape(civis.decode("ascii")))
        if cnorm:
            safe_patterns.append(re.escape(cnorm.decode("ascii")))
        if not civis and not cnorm:
            safe_patterns.append(r'\x1b\[\?25[hl]')  # cursor visibility
            safe_patterns.append(r'\x1b\[\?12[hl]')  # cursor blinking

        # rmam / smam - automatic margins
        rmam = ti.get("rmam")
        smam = ti.get("smam")
        if rmam:
            safe_patterns.append(re.escape(rmam.decode("ascii")))
        if smam:
            safe_patterns.append(re.escape(smam.decode("ascii")))
        if not rmam and not smam:
            safe_patterns.append(r'\x1b\[\?7l') # turn off automatic margins
            safe_patterns.append(r'\x1b\[\?7h') # turn on automatic margins

        # Modern extensions not in standard terminfo - always use patterns
        safe_patterns.append(r'\x1b\[\?2004[hl]')  # bracketed paste mode
        safe_patterns.append(r'\x1b\[\?12[hl]')  # cursor blinking (may be separate)
        safe_patterns.append(r'\x1b\[\?[01]c')  # device attributes

        safe_escapes = re.compile('|'.join(safe_patterns))
        cleaned_output = safe_escapes.sub('', output)
        self.assertIn(expected_output_sequence, cleaned_output)


@skipUnless(sys.platform == "darwin", "macOS only")
class TestMainAppleTerminal(TestMain):
    """Test the REPL with Apple Terminal's TERM_PROGRAM set."""

    def run_repl(self, repl_input, env=None, **kwargs):
        if env is None:
            env = os.environ.copy()
        env["TERM_PROGRAM"] = "Apple_Terminal"
        return super().run_repl(repl_input, env=env, **kwargs)


class TestPyReplCtrlD(TestCase):
    """Test Ctrl+D behavior in _pyrepl to match old pre-3.13 REPL behavior.

    Ctrl+D should:
    - Exit on empty buffer (raises EOFError)
    - Delete character when cursor is in middle of line
    - Perform no operation when cursor is at end of line without newline
    - Exit multiline mode when cursor is at end with trailing newline
    - Run code up to that point when pressed on blank line with preceding lines
    """
    def prepare_reader(self, events):
        console = FakeConsole(events)
        config = ReadlineConfig(readline_completer=None)
        reader = ReadlineAlikeReader(console=console, config=config)
        return reader

    def test_ctrl_d_empty_line(self):
        """Test that pressing Ctrl+D on empty line exits the program"""
        events = [
            Event(evt="key", data="\x04", raw=bytearray(b"\x04")),  # Ctrl+D
        ]
        reader = self.prepare_reader(events)
        with self.assertRaises(EOFError):
            multiline_input(reader)

    def test_ctrl_d_multiline_with_new_line(self):
        """Test that pressing Ctrl+D in multiline mode with trailing newline exits multiline mode"""
        events = itertools.chain(
            code_to_events("def f():\n    pass\n"),  # Enter multiline mode with trailing newline
            [
                Event(evt="key", data="\x04", raw=bytearray(b"\x04")),  # Ctrl+D
            ],
        )
        reader, _ = handle_all_events(events)
        self.assertTrue(reader.finished)
        self.assertEqual("def f():\n    pass\n", "".join(reader.buffer))

    def test_ctrl_d_multiline_middle_of_line(self):
        """Test that pressing Ctrl+D in multiline mode with cursor in middle deletes character"""
        events = itertools.chain(
            code_to_events("def f():\n    hello world"),  # Enter multiline mode
            [
                Event(evt="key", data="left", raw=bytearray(b"\x1bOD"))
            ] * 5,  # move cursor to 'w' in "world"
            [
                Event(evt="key", data="\x04", raw=bytearray(b"\x04"))
            ], # Ctrl+D should delete 'w'
        )
        reader, _ = handle_all_events(events)
        self.assertFalse(reader.finished)
        self.assertEqual("def f():\n    hello orld", "".join(reader.buffer))

    def test_ctrl_d_multiline_end_of_line_no_newline(self):
        """Test that pressing Ctrl+D at end of line without newline performs no operation"""
        events = itertools.chain(
            code_to_events("def f():\n    hello"),  # Enter multiline mode, no trailing newline
            [
                Event(evt="key", data="\x04", raw=bytearray(b"\x04"))
            ],  # Ctrl+D should be no-op
        )
        reader, _ = handle_all_events(events)
        self.assertFalse(reader.finished)
        self.assertEqual("def f():\n    hello", "".join(reader.buffer))

    def test_ctrl_d_single_line_middle_of_line(self):
        """Test that pressing Ctrl+D in single line mode deletes current character"""
        events = itertools.chain(
            code_to_events("hello"),
            [Event(evt="key", data="left", raw=bytearray(b"\x1bOD"))],  # move left
            [Event(evt="key", data="\x04", raw=bytearray(b"\x04"))],    # Ctrl+D
        )
        reader, _ = handle_all_events(events)
        self.assertEqual("hell", "".join(reader.buffer))

    def test_ctrl_d_single_line_end_no_newline(self):
        """Test that pressing Ctrl+D at end of single line without newline does nothing"""
        events = itertools.chain(
            code_to_events("hello"),  # cursor at end of line
            [Event(evt="key", data="\x04", raw=bytearray(b"\x04"))],  # Ctrl+D
        )
        reader, _ = handle_all_events(events)
        self.assertEqual("hello", "".join(reader.buffer))


@skipUnless(sys.platform == "win32", "windows console only")
class TestWindowsConsoleEolWrap(TestCase):
    def _make_mock_console(self, width=80):
        from _pyrepl import windows_console as wc
        from _pyrepl.render import RenderedScreen

        console = object.__new__(wc.WindowsConsole)

        console.width = width
        console.posxy = (0, 0)
        console._rendered_screen = RenderedScreen.from_screen_lines([""], (0, 0))

        console._hide_cursor = Mock()
        console._show_cursor = Mock()
        console._erase_to_end = Mock()
        console._move_relative = Mock()
        console.move_cursor = Mock()
        console._WindowsConsole__write = Mock()

        return console, wc

    def _apply_changed_line(self, console, wc, y, old_line, new_line, px=0):
        from _pyrepl.render import RenderLine

        old_render = RenderLine.from_rendered_text(old_line)
        new_render = RenderLine.from_rendered_text(new_line)
        update = wc.WindowsConsole._WindowsConsole__plan_changed_line(
            console, y, old_render, new_render, px
        )
        if update is not None:
            wc.WindowsConsole._WindowsConsole__apply_line_update(
                console, update
            )

    def test_short_line_sets_posxy_normally(self):
        width = 10
        y = 3
        console, wc = self._make_mock_console(width=width)
        self._apply_changed_line(console, wc, y, "", "a" * 3)
        self.assertEqual(console.posxy, (3, y))

    def test_exact_width_line_does_not_wrap(self):
        width = 10
        y = 3
        console, wc = self._make_mock_console(width=width)
        self._apply_changed_line(console, wc, y, "", "a" * width)
        self.assertEqual(console.posxy, (width - 1, y))
