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
        self.text = text = self.shell.text
        self.shell.per.bottom.delete('1.0', 'end')
        text.mark_set('iomark', '1.0')  # As after begin().
        text.mark_gravity('iomark', 'left')
        self.shell.undo.reset_undo()
        self.shell.history.history.clear()

    def submit(self, line=''):
        self.text.insert('insert', line, 'stdin')
        self.assertEqual(self.shell.enter_callback(None), 'break')

    def start_command(self, source='1'):
        """Use the real compiler and control when the subprocess replies."""
        shell = self.shell
        self.addCleanup(setattr, shell, 'executing', False)
        self.enterContext(mock.patch.dict('linecache.cache'))
        self.enterContext(mock.patch.object(pyshell, 'use_subprocess', True))
        self.enterContext(mock.patch.object(shell.interp, 'active_seq', None))
        self.enterContext(mock.patch.object(shell.interp, '_afterid', None))
        rpc = self.enterContext(mock.patch.object(shell.interp, 'rpcclt'))
        self.submit(source)
        self.assertTrue(shell.executing)
        return rpc.asyncqueue

    def finish(self, result=True):
        interp = self.shell.interp
        interp.rpcclt.pollresponse.return_value = ('OK', result)
        interp.poll_subprocess()
        self.text.after_cancel(interp._afterid)
        interp._afterid = None

    def draft(self):
        return self.text.get('iomark', 'end-1c')

    def test_empty_prompts(self):
        self.shell.write('header\n', 'stdout')
        self.shell.showprompt()
        with mock.patch.object(self.shell.interp, 'runcode') as run:
            for line in ('', ' \t ', ''):
                self.submit(line)
            run.assert_not_called()
        self.assertEqual(self.shell.shell_sidebar.line_prompts,
                         {2: '>>>', 3: '>>>', 4: '>>>', 5: '>>>'})

    def test_typeahead(self):
        # gh-165394: Pending input stays editable and out of history.
        shell = self.shell
        shell.write('header\n', 'stdout')
        shell.showprompt()
        self.start_command('1+0')
        self.text.insert('insert', '12345', 'stdin')
        shell.write('1\n', 'stdout')
        self.finish()
        self.assertEqual(self.text.get('2.0', 'end-1c'), '1+0\n1\n12345')
        self.assertEqual(shell.shell_sidebar.line_prompts,
                         {2: '>>>', 4: '>>>'})
        self.text.delete('iomark', 'insert')
        self.assertEqual(self.draft(), '')
        shell.history.history_prev(None)
        self.assertEqual(self.draft(), '1+0')

    def test_rapid_enter(self):
        # The first command can finish on either side of the third Return.
        for early in (True, False):
            with self.subTest(early=early):
                start = self.text.index('iomark')
                run = self.start_command()
                self.submit('2')
                if early:
                    self.text.mark_set('insert', 'insert-1c')
                    self.finish()
                self.submit('3')
                self.text.insert('insert', 'draft', 'stdin')
                if not early:
                    self.finish()
                self.assertEqual(self.draft(), '3\ndraft')
                self.finish()
                self.finish()
                self.assertEqual(run.call_count, 3)
                self.assertEqual(self.text.get(start, 'iomark'), '1\n2\n3\n')
                self.assertEqual(self.draft(), 'draft')
                self.shell.undo.undo_event(None)
                self.assertEqual(self.draft(), '')

    def test_typeahead_multiline(self):
        run = self.start_command()
        self.submit('if True:')
        self.finish()
        self.assertEqual(self.draft(), 'if True:\n    ')
        self.shell.undo.undo_event(None)
        self.assertEqual(self.draft(), 'if True:\n')
        self.shell.undo.redo_event(None)
        self.submit('pass')
        run.assert_called_once()
        self.submit()
        self.assertEqual(run.call_count, 2)
        self.finish()

    def test_typeahead_after_output(self):
        # Finish an unterminated output line before the incomplete draft.
        self.start_command()
        self.submit('(')
        self.text.insert('insert', '35', 'stdin')
        self.text.mark_set('insert', 'insert-1c')
        self.shell.write('out', 'stdout')
        self.finish()
        self.assertEqual(self.text.get('1.0', 'iomark'), '1\nout\n')
        self.assertEqual(self.draft(), '(\n35')
        self.assertEqual(self.text.index('insert'), self.text.index('end-2c'))
        self.shell.undo.undo_event(None)
        self.assertEqual(self.draft(), '')

    def test_typeahead_empty_lines(self):
        # Batch actual Returns but leave Ctrl-J and pasted newlines alone.
        self.start_command()
        self.submit()
        self.submit()
        self.shell.linefeed_callback(None)
        self.text.insert('insert', '\n', 'stdin')
        with mock.patch.object(self.shell.interp, 'runsource') as run:
            self.finish()
            run.assert_not_called()
        self.assertEqual(self.text.index('iomark'), '4.0')
        self.assertEqual(self.draft(), '\n\n')

    def test_typeahead_readline(self):
        run = self.start_command()
        for line in ('first', 'second', 'third'):
            self.submit(line)
        self.text.mark_set('insert', 'iomark+1c')
        with mock.patch.object(self.shell.top, 'mainloop') as loop:
            self.assertEqual(self.shell.readline(), 'first\n')
            self.assertTrue(self.text.compare('insert', '>=', 'iomark'))
            self.assertEqual(self.shell.readline(), 'second\n')
            loop.assert_not_called()
        # Neither the second answer nor the output is a continuation.
        self.shell.write('result\n', 'stdout')
        self.assertNotIn('stdin', self.text.tag_names('2.end'))
        self.assertNotIn('stdin', self.text.tag_names('3.end'))
        self.finish(False)  # Subprocess read from stdin.
        run.assert_called_once()
        self.assertEqual(self.draft(), 'third\n')

    def test_squeezed_output(self):
        shell = self.shell
        self.start_command()
        self.text.after(0, self.text.insert, 'insert', 'draft', 'stdin')
        with mock.patch.object(shell.squeezer, 'auto_squeeze_min_lines', 2):
            shell.write('a\nb\nc', 'stdout')
        shell.write('\n', 'stdout')
        self.finish()
        self.assertEqual(self.draft(), 'draft')
        shell.squeezer.expandingbuttons[-1].expand()
        shell.undo.undo_event(None)
        self.assertEqual(self.draft(), '')
        self.assertEqual(self.text.get('1.0', 'iomark'), '1\na\nb\nc\n')

    def test_squeeze_before_queued_input(self):
        shell = self.shell
        self.start_command()
        shell.write('1+', 'stdout')
        self.submit('2')
        self.text.mark_set('insert', 'iomark-1c')
        shell.squeezer.squeeze_current_text()
        shell.squeezer.expandingbuttons[-1].expand()
        self.assertEqual(self.draft(), '2\n')
        self.finish()
        self.assertEqual(self.text.get('1.0', 'iomark'), '1\n1+\n2\n')
        self.finish()

    def test_typeahead_cancel(self):
        shell = self.shell
        for action in ('edit', 'undo', 'interrupt', 'syntax', 'exception'):
            with self.subTest(action=action):
                run = self.start_command()
                if action == 'syntax':
                    self.submit('1 +')
                self.submit('123')
                if action == 'syntax':
                    self.text.mark_set('insert', 'insert-2c')
                if action == 'edit':
                    self.text.insert('iomark', '4', 'stdin')
                elif action == 'undo':
                    shell.undo.undo_event(None)
                    shell.undo.redo_event(None)
                elif action == 'interrupt':
                    with mock.patch.object(shell.interp,
                                           'interrupt_subprocess'):
                        shell.cancel_callback()
                self.finish(None if action == 'exception' else True)
                run.assert_called_once()
                self.assertEqual(self.draft(), '4123\n' if action == 'edit'
                                 else '123\n')
                if action == 'syntax':
                    self.assertEqual(self.text.get('insert', 'end-1c'), '3\n')
                self.assertFalse(self.text.tag_ranges('pending-enter'))
                self.text.delete('iomark', 'end-1c')

    def test_typeahead_run_module(self):
        # Run Module does not queue Shell submissions.
        self.shell.beginexecuting()
        self.text.insert('insert', '123', 'stdin')
        action = self.shell.enter_callback(None)
        self.shell.endexecuting()
        self.assertIsNone(action)
        self.assertEqual(self.draft(), '123')

    def test_typeahead_undo(self):
        self.start_command('pass')
        self.text.insert('insert', 'abc', 'stdin')
        self.shell.undo.undo_event(None)
        self.shell.undo.undo_event(None)
        self.finish()
        self.assertEqual(self.text.get('1.0', 'iomark'), 'pass\n')
        self.assertEqual(self.draft(), '')
        self.shell.undo.redo_event(None)
        self.assertEqual(self.draft(), 'abc')

    def test_output_events(self):
        # Don't reenter the Shell while reporting an error. Background
        # output still needs to service Tk events between writes.
        self.start_command()
        self.submit('1 +')
        callback = mock.Mock()
        self.addCleanup(self.text.after_cancel, self.text.after(0, callback))
        self.finish()
        callback.assert_not_called()
        self.shell.write('output\n', 'stdout')
        callback.assert_called_once_with()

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
