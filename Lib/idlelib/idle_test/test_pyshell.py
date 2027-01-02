"Test pyshell, coverage 12%."
# Plus coverage of test_warning.  Was 20% with test_openshell.

from idlelib import pyshell
import os
import sys
import unittest
from unittest import mock
from test.support import os_helper, requires
from test.support.script_helper import assert_python_ok
from tkinter import Tk


class FunctionTest(unittest.TestCase):
    # Test stand-alone module level non-gui functions.

    def test_restart_line_wide(self):
        eq = self.assertEqual
        for file, mul, extra in (('', 22, ''), ('finame', 21, '=')):
            width = 60
            bar = mul * '='
            with self.subTest(file=file, bar=bar):
                file = file or 'Shell'
                line = pyshell.restart_line(width, file)
                eq(len(line), width)
                eq(line, f"{bar+extra} RESTART: {file} {bar}")

    def test_restart_line_narrow(self):
        expect, taglen = "= RESTART: Shell", 16
        for width in (taglen-1, taglen, taglen+1):
            with self.subTest(width=width):
                self.assertEqual(pyshell.restart_line(width, ''), expect)
        self.assertEqual(pyshell.restart_line(taglen+2, ''), expect+' =')

    def test_fix_user_path(self):
        # gh-134300: the idlelib directory is removed, other entries kept.
        eq = self.assertEqual
        idlelib_dir = os.path.dirname(os.path.abspath(pyshell.__file__))
        eq(pyshell.fix_user_path(['', '/a', idlelib_dir, '/b']), ['', '/a', '/b'])
        eq(pyshell.fix_user_path(['/a', '/b']), ['/a', '/b'])
        eq(pyshell.fix_user_path([idlelib_dir]), [])

    def test_shadowed_stdlib(self):
        # gh-70331: user files in the current directory must not shadow
        # the stdlib modules imported by IDLE.
        with os_helper.temp_dir() as cwd:
            for name in ('os', 'random', 'tkinter'):
                os_helper.create_empty_file(os.path.join(cwd, f'{name}.py'))
            for module in 'idlelib', 'idlelib.idle', 'idlelib.pyshell':
                with self.subTest(module=module):
                    assert_python_ok('-m', module, '-h',
                                     __isolated=False, __cwd=cwd)

    def test_build_subprocess_arglist(self):
        interp = mock.Mock(port=1234)
        args = pyshell.ModifiedInterpreter.build_subprocess_arglist(interp)
        # gh-70331: -P keeps the current directory out of sys.path.
        self.assertEqual(args[:2], [sys.executable, '-P'])
        self.assertEqual(args[-1], '1234')


class PyShellFileListTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        requires('gui')
        cls.root = Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        #cls.root.update_idletasks()
##        for id in cls.root.after_info():
##            cls.root.after_cancel(id)  # Need for EditorWindow.
        cls.root.destroy()
        del cls.root

    def test_init(self):
        psfl = pyshell.PyShellFileList(self.root)
        self.assertEqual(psfl.EditorWindow, pyshell.PyShellEditorWindow)
        self.assertIsNone(psfl.pyshell)

# The following sometimes causes 'invalid command name "109734456recolorize"'.
# Uncommenting after_cancel above prevents this, but results in
# TclError: bad window path name ".!listedtoplevel.!frame.text"
# which is normally prevented by after_cancel.
##    def test_openshell(self):
##        pyshell.use_subprocess = False
##        ps = pyshell.PyShellFileList(self.root).open_shell()
##        self.assertIsInstance(ps, pyshell.PyShell)


class PyShellTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        requires('gui')
        cls.root = Tk()
        cls.root.withdraw()
        cls.shell = pyshell.PyShell(pyshell.PyShellFileList(cls.root))

    @classmethod
    def tearDownClass(cls):
        cls.shell.close()
        del cls.shell
        cls.root.destroy()
        del cls.root

    def setUp(self):
        text = self.shell.text
        self.shell.per.bottom.delete('1.0', 'end')
        text.mark_set('iomark', '1.0')  # As after begin().
        text.mark_gravity('iomark', 'left')
        self.shell.undo.reset_undo()
        self.shell.history.history.clear()

    def test_empty_prompts(self):
        # gh-165394: Empty input should not wait for the subprocess.
        shell = self.shell
        text = shell.text
        shell.write('header\n', 'stdout')
        shell.showprompt()
        with mock.patch.object(shell.interp, 'runcode') as runcode:
            for _ in range(3):
                shell.enter_callback(None)
            runcode.assert_not_called()
        self.assertEqual(text.index('iomark'), '5.0')
        self.assertEqual(shell.shell_sidebar.line_prompts,
                         {2: '>>>', 3: '>>>', 4: '>>>', 5: '>>>'})

    def test_whitespace_prompt(self):
        shell = self.shell
        text = shell.text
        shell.write('header\n', 'stdout')
        shell.showprompt()
        text.insert('insert', ' \t ', 'stdin')
        shell.enter_callback(None)
        self.assertEqual(text.index('iomark'), '3.0')
        self.assertEqual(shell.shell_sidebar.line_prompts,
                         {2: '>>>', 3: '>>>'})

    def test_blank_line_ends_statement(self):
        # A blank line after a compound statement still submits the code.
        shell = self.shell
        shell.text.insert('insert', 'if True:\n    pass', 'stdin')
        with (
            mock.patch.dict('linecache.cache'),
            mock.patch.object(shell.interp, 'runcode') as runcode,
        ):
            shell.enter_callback(None)
            runcode.assert_not_called()
            self.assertEqual(shell.shell_sidebar.line_prompts[3], '...')
            shell.enter_callback(None)
            runcode.assert_called_once()

    def test_typeahead(self):
        # gh-165394: Type 2 before the subprocess finishes evaluating 1.
        shell = self.shell
        text = shell.text
        shell.write('header\n', 'stdout')
        shell.showprompt()
        with (
            mock.patch.dict('linecache.cache'),
            mock.patch.object(pyshell, 'use_subprocess', True),
            mock.patch.object(shell.interp, 'rpcclt') as rpc,
            mock.patch.object(shell.interp, '_afterid', None),
        ):
            text.insert('insert', '1', 'stdin')
            shell.enter_callback(None)
            text.insert('insert', '2', 'stdin')
            shell.write('1\n', 'stdout')
            rpc.pollresponse.return_value = ('OK', None)
            shell.interp.poll_subprocess()
            text.after_cancel(shell.interp._afterid)
        self.assertEqual(text.get('2.0', 'end-1c'), '1\n1\n2')
        self.assertEqual(text.get('iomark', 'insert'), '2')
        self.assertEqual(shell.shell_sidebar.line_prompts,
                         {2: '>>>', 4: '>>>'})
        text.delete('insert-1c')
        self.assertEqual(text.get('2.0', 'end-1c'), '1\n1\n')

    def test_typeahead_history(self):
        # A command with no output must not put unsubmitted text in history.
        shell = self.shell
        text = shell.text
        text.insert('insert', 'pass\n', 'stdin')
        shell.beginexecuting()
        text.insert('insert', '12345', 'stdin')
        shell.endexecuting()
        self.assertEqual(text.get('iomark', 'insert'), '12345')
        text.delete('iomark', 'end-1c')
        shell.history.history_prev(None)
        self.assertEqual(text.get('iomark', 'end-1c'), 'pass')

    def start_command(self):
        """Simulate a busy subprocess with the real Shell compiler."""
        shell = self.shell
        self.addCleanup(setattr, shell, 'executing', False)
        self.enterContext(mock.patch.dict('linecache.cache'))
        self.enterContext(mock.patch.object(shell.interp, 'rpcclt'))
        run = self.enterContext(mock.patch.object(shell.interp, 'runcode'))
        run.side_effect = lambda code: shell.beginexecuting()
        self.submit('1')
        self.assertTrue(shell.executing)
        return run

    def submit(self, source):
        self.shell.text.insert('insert', source, 'stdin')
        self.assertEqual(self.shell.enter_callback(None), 'break')

    def test_rapid_enter(self):
        # gh-165394: The first command can finish on either side of the
        # third Return.  Neither timing should combine two statements.
        shell = self.shell
        for finish_first in (True, False):
            with self.subTest(finish_first=finish_first):
                start = shell.text.index('iomark')
                run = self.start_command()
                self.submit('1')
                if finish_first:
                    shell.endexecuting()
                self.submit('1')
                self.assertEqual(run.call_count, 2 if finish_first else 1)
                if not finish_first:
                    shell.endexecuting()
                self.assertEqual(run.call_count, 2)
                shell.endexecuting()
                self.assertEqual(run.call_count, 3)
                shell.endexecuting()
                self.assertEqual(shell.text.get(start, 'end-1c'), '1\n' * 3)
                self.assertEqual(shell.text.get('iomark', 'end-1c'), '')

    def test_typeahead_with_output(self):
        shell = self.shell
        text = shell.text
        run = self.start_command()
        self.submit('23')
        self.submit('45')
        text.insert('insert', '67', 'stdin')
        shell.write('first', 'stdout')
        shell.endexecuting()
        self.assertEqual(text.get('iomark', 'end-1c'), '45\n67')
        shell.write('23\n', 'stdout')
        shell.endexecuting()
        shell.write('45\n', 'stdout')
        shell.endexecuting()
        self.assertEqual(run.call_count, 3)
        self.assertEqual(text.get('1.0', 'iomark'),
                         '1\nfirst\n23\n23\n45\n45\n')
        self.assertEqual(text.get('iomark', 'insert'), '67')

    def test_typeahead_multiline(self):
        shell = self.shell
        run = self.start_command()
        self.submit('if True:')
        self.submit('    pass')
        self.submit('')
        self.submit('(')
        shell.endexecuting()
        self.assertEqual(run.call_count, 2)
        shell.endexecuting()
        self.assertFalse(shell.executing)
        self.assertEqual(shell.text.get('iomark', 'end-1c'), '(\n')
        self.submit('2)')
        self.assertEqual(run.call_count, 3)
        shell.endexecuting()

    def test_typeahead_edit(self):
        # A paste, Ctrl-J, or editing a previously submitted line must
        # not cause new code to run without an explicit Return.
        shell = self.shell
        text = shell.text
        run = self.start_command()
        self.submit('123')
        text.delete('iomark', 'iomark+1c')
        text.insert('iomark', '4', 'stdin')
        text.insert('insert', '5\n6\n', 'stdin')
        shell.linefeed_callback(None)
        shell.endexecuting()
        run.assert_called_once()
        self.assertEqual(text.get('iomark', 'end-1c'), '423\n5\n6\n\n')

    def test_typeahead_undo_return(self):
        # Undo and redo may restore text, but must not schedule execution.
        shell = self.shell
        run = self.start_command()
        self.submit('123')
        shell.undo.undo_event(None)
        shell.undo.redo_event(None)
        shell.endexecuting()
        run.assert_called_once()
        self.assertEqual(shell.text.get('iomark', 'end-1c'), '123\n')

    def test_typeahead_blank_before_draft(self):
        shell = self.shell
        text = shell.text
        run = self.start_command()
        self.submit('')
        text.insert('insert', '13', 'stdin')
        text.mark_set('insert', 'insert-1c')
        shell.endexecuting()
        run.assert_called_once()
        text.insert('insert', '2', 'stdin')
        self.assertEqual(text.get('iomark', 'end-1c'), '123')

    def test_typeahead_paste_before_return(self):
        # Pasting before an earlier Return also cancels later submissions.
        shell = self.shell
        run = self.start_command()
        self.submit('23')
        self.submit('45')
        shell.text.insert('iomark', '1', 'stdin')
        shell.endexecuting()
        run.assert_called_once()
        self.assertEqual(shell.text.get('iomark', 'end-1c'), '123\n45\n')

    def test_typeahead_run_module(self):
        # Input typed while running a file is not a Shell submission.
        shell = self.shell
        shell.beginexecuting()
        shell.text.insert('insert', '123', 'stdin')
        action = shell.enter_callback(None)
        shell.endexecuting()
        self.assertIsNone(action)
        self.assertEqual(shell.text.get('iomark', 'end-1c'), '123')

    def test_typeahead_readline(self):
        shell = self.shell
        run = self.start_command()
        self.submit('first')
        self.submit('second')
        shell.text.insert('insert', 'draft', 'stdin')
        with mock.patch.object(shell.top, 'mainloop') as loop:
            self.assertEqual(shell.readline(), 'first\n')
            self.assertEqual(shell.readline(), 'second\n')
            loop.assert_not_called()
        shell.endexecuting()
        run.assert_called_once()
        self.assertEqual(shell.text.get('iomark', 'end-1c'), 'draft')

    def test_typeahead_interrupt(self):
        shell = self.shell
        run = self.start_command()
        self.submit('123')
        with mock.patch.object(shell.interp, 'interrupt_subprocess'):
            shell.cancel_callback()
        shell.endexecuting()
        run.assert_called_once()
        self.assertEqual(shell.text.get('iomark', 'end-1c'), '123\n')

    def test_typeahead_syntax_error(self):
        shell = self.shell
        run = self.start_command()
        self.submit('1 +')
        self.submit('123')
        shell.endexecuting()
        run.assert_called_once()
        self.assertIn('SyntaxError', shell.text.get('1.0', 'iomark'))
        self.assertEqual(shell.text.get('iomark', 'end-1c'), '123\n')

    def test_empty_lines_during_execution(self):
        shell = self.shell
        text = shell.text
        text.insert('insert', 'pass\n')
        shell.beginexecuting()
        # Tk inserts newlines for Return while the shell is busy.
        text.insert('insert', '\n\n', 'stdin')
        shell.endexecuting()
        self.assertEqual(text.index('iomark'), '4.0')
        self.assertEqual(shell.shell_sidebar.line_prompts,
                         {2: '>>>', 3: '>>>', 4: '>>>'})

    def test_typeahead_undo(self):
        # Undo may edit the draft but not the command already running.
        shell = self.shell
        text = shell.text
        text.insert('insert', 'pass\n', 'stdin')
        shell.beginexecuting()
        text.insert('insert', 'abc', 'stdin')
        shell.undo.undo_event(None)
        shell.undo.undo_event(None)
        shell.endexecuting()
        self.assertEqual(text.get('1.0', 'iomark'), 'pass\n')
        self.assertEqual(text.get('iomark', 'end-1c'), '')
        shell.undo.redo_event(None)
        self.assertEqual(text.get('iomark', 'end-1c'), 'abc')

    def test_typeahead_after_output(self):
        # Unterminated output needs a newline before the pending input.
        shell = self.shell
        text = shell.text
        shell.beginexecuting()
        shell.write('out', 'stdout')
        text.insert('insert', 'abc', 'stdin')
        text.mark_set('insert', 'iomark+1c')
        # A queued keystroke must wait until the prompt is in place.
        queued = mock.Mock()
        self.addCleanup(text.after_cancel, text.after(0, queued))
        shell.endexecuting()
        queued.assert_not_called()
        self.assertNotIn('abc', shell.history.history)
        self.assertEqual(text.get('1.0', 'iomark'), 'out\n')
        self.assertEqual(text.get('iomark', 'end-1c'), 'abc')
        text.insert('insert', 'X', 'stdin')
        self.assertEqual(text.get('iomark', 'end-1c'), 'aXbc')

    def test_output_at_prompt(self):
        # gh-75512: output from a thread while a prompt is shown goes
        # before the prompt, which stays with the input in progress.
        shell = self.shell
        text = shell.text
        shell.write('x\n', 'stdout')
        shell.resetoutput()
        text.tag_add('console', 'iomark-1c')  # As showprompt() does.
        text.insert('end-1c', 'a = (')
        shell.write('hel', 'stdout')
        shell.write('lo\n', 'stdout')
        self.assertEqual(text.get('iomark-6c', 'end-1c'), 'hello\na = (')
        self.assertIn('console', text.tag_names('iomark-1c'))
        self.assertNotIn('console', text.tag_names('iomark-7c'))
        self.assertEqual(shell.shell_sidebar.line_prompts, {3: '>>>'})

    def test_write_not_undoable(self):
        # gh-67804: neither the output nor the input before it can be undone.
        shell = self.shell
        text = shell.text
        text.insert('iomark', 'stmt')
        shell.resetoutput()
        self.assertEqual(shell.write('out\n', 'stdout'), 4)
        shell.undo.undo_event(None)
        self.assertEqual(text.get('1.0', 'end-1c'), 'stmt\nout\n')
        text.insert('end-1c', 'abc')
        shell.undo.undo_event(None)
        self.assertEqual(text.get('1.0', 'end-1c'), 'stmt\nout\n')


class InputStatementlTest(unittest.TestCase):
    # Test handling of response to input statements in user code.

    @classmethod
    def setUpClass(cls):
        requires('gui')
        cls.root = Tk()
        cls.root.withdraw()
        cls.shell = pyshell.PyShell(pyshell.PyShellFileList(cls.root))
        # As after begin().
        cls.shell.text.mark_set('iomark', 'insert')
        cls.shell.text.mark_gravity('iomark', 'left')

    @classmethod
    def tearDownClass(cls):
        cls.shell.close()
        del cls.shell
        cls.root.destroy()
        del cls.root

    def test_input_not_colorized(self):
        # gh-64007: input for input() is not colorized, unlike code.
        shell = self.shell
        text = shell.text
        color = shell.color
        shell.resetoutput()
        color.reading = True
        text.insert('end-1c', 'for x in y')
        color.recolorize_main()
        self.assertEqual(text.tag_ranges('KEYWORD'), ())
        color.reading = False
        color.notify_range('iomark', 'end')
        color.recolorize_main()
        self.assertEqual(len(text.tag_ranges('KEYWORD')), 4)


class PyShellRemoveLastNewlineAndSurroundingWhitespaceTest(unittest.TestCase):
    regexp = pyshell.PyShell._last_newline_re

    def all_removed(self, text):
        self.assertEqual('', self.regexp.sub('', text))

    def none_removed(self, text):
        self.assertEqual(text, self.regexp.sub('', text))

    def check_result(self, text, expected):
        self.assertEqual(expected, self.regexp.sub('', text))

    def test_empty(self):
        self.all_removed('')

    def test_newline(self):
        self.all_removed('\n')

    def test_whitespace_no_newline(self):
        self.all_removed(' ')
        self.all_removed('  ')
        self.all_removed('   ')
        self.all_removed(' ' * 20)
        self.all_removed('\t')
        self.all_removed('\t\t')
        self.all_removed('\t\t\t')
        self.all_removed('\t' * 20)
        self.all_removed('\t ')
        self.all_removed(' \t')
        self.all_removed(' \t \t ')
        self.all_removed('\t \t \t')

    def test_newline_with_whitespace(self):
        self.all_removed(' \n')
        self.all_removed('\t\n')
        self.all_removed(' \t\n')
        self.all_removed('\t \n')
        self.all_removed('\n ')
        self.all_removed('\n\t')
        self.all_removed('\n \t')
        self.all_removed('\n\t ')
        self.all_removed(' \n ')
        self.all_removed('\t\n ')
        self.all_removed(' \n\t')
        self.all_removed('\t\n\t')
        self.all_removed('\t \t \t\n')
        self.all_removed(' \t \t \n')
        self.all_removed('\n\t \t \t')
        self.all_removed('\n \t \t ')

    def test_multiple_newlines(self):
        self.check_result('\n\n', '\n')
        self.check_result('\n' * 5, '\n' * 4)
        self.check_result('\n' * 5 + '\t', '\n' * 4)
        self.check_result('\n' * 20, '\n' * 19)
        self.check_result('\n' * 20 + ' ', '\n' * 19)
        self.check_result(' \n \n ', ' \n')
        self.check_result(' \n\n ', ' \n')
        self.check_result(' \n\n', ' \n')
        self.check_result('\t\n\n', '\t\n')
        self.check_result('\n\n ', '\n')
        self.check_result('\n\n\t', '\n')
        self.check_result(' \n \n ', ' \n')
        self.check_result('\t\n\t\n\t', '\t\n')

    def test_non_whitespace(self):
        self.none_removed('a')
        self.check_result('a\n', 'a')
        self.check_result('a\n ', 'a')
        self.check_result('a \n ', 'a')
        self.check_result('a \n\t', 'a')
        self.none_removed('-')
        self.check_result('-\n', '-')
        self.none_removed('.')
        self.check_result('.\n', '.')

    def test_unsupported_whitespace(self):
        self.none_removed('\v')
        self.none_removed('\n\v')
        self.check_result('\v\n', '\v')
        self.none_removed(' \n\v')
        self.check_result('\v\n ', '\v')


if __name__ == '__main__':
    unittest.main(verbosity=2)
