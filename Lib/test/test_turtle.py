import os
import pickle
import re
import tempfile
import time
import unittest
import unittest.mock
from test import support
from test.support import import_helper
from test.support import os_helper
from test.support.script_helper import assert_python_ok


turtle = import_helper.import_module('turtle')
tkinter = import_helper.import_module('tkinter')
Vec2D = turtle.Vec2D

test_config = """\
width = 0.75
height = 0.8
canvwidth = 500
canvheight = 200
leftright = 100
topbottom = 100
mode = world
colormode = 255
delay = 100
undobuffersize = 10000
shape = circle
pencolor  = red
fillcolor  = blue
resizemode  = auto
visible  = None
language = english
exampleturtle = turtle
examplescreen = screen
title = Python Turtle Graphics
using_IDLE = ''
"""

test_config_two = """\
# Comments!
# Testing comments!
pencolor  = red
fillcolor  = blue
visible  = False
language = english
# Some more
# comments
using_IDLE = False
"""

invalid_test_config = """
pencolor = red
fillcolor: blue
visible = False
"""


def patch_screen():
    """Patch turtle._Screen for testing without a display.

    We must patch the _Screen class itself instead of the _Screen
    instance because instantiating it requires a display.
    """
    # Create a mock screen that delegates color validation to the real TurtleScreen methods
    mock_screen = unittest.mock.MagicMock()
    mock_screen.__class__ = turtle._Screen
    mock_screen.mode.return_value = "standard"
    mock_screen._colormode = 1.0

    def mock_iscolorstring(color):
        valid_colors = {'red', 'green', 'blue', 'black', 'white', 'yellow',
                        'orange', 'purple', 'pink', 'brown', 'gray', 'grey',
                        'cyan', 'magenta'}

        return color in valid_colors or (isinstance(color, str) and color.startswith('#'))

    mock_screen._iscolorstring = mock_iscolorstring
    mock_screen._colorstr = turtle._Screen._colorstr.__get__(mock_screen)

    return unittest.mock.patch(
        "turtle._Screen.__new__",
        return_value=mock_screen
    )


class TurtleConfigTest(unittest.TestCase):

    def get_cfg_file(self, cfg_str):
        self.addCleanup(os_helper.unlink, os_helper.TESTFN)
        with open(os_helper.TESTFN, 'w') as f:
            f.write(cfg_str)
        return os_helper.TESTFN

    def test_config_dict(self):

        cfg_name = self.get_cfg_file(test_config)
        parsed_cfg = turtle.config_dict(cfg_name)

        expected = {
            'width' : 0.75,
            'height' : 0.8,
            'canvwidth' : 500,
            'canvheight': 200,
            'leftright': 100,
            'topbottom': 100,
            'mode': 'world',
            'colormode': 255,
            'delay': 100,
            'undobuffersize': 10000,
            'shape': 'circle',
            'pencolor' : 'red',
            'fillcolor' : 'blue',
            'resizemode' : 'auto',
            'visible' : None,
            'language': 'english',
            'exampleturtle': 'turtle',
            'examplescreen': 'screen',
            'title': 'Python Turtle Graphics',
            'using_IDLE': '',
        }

        self.assertEqual(parsed_cfg, expected)

    def test_partial_config_dict_with_comments(self):

        cfg_name = self.get_cfg_file(test_config_two)
        parsed_cfg = turtle.config_dict(cfg_name)

        expected = {
            'pencolor': 'red',
            'fillcolor': 'blue',
            'visible': False,
            'language': 'english',
            'using_IDLE': False,
        }

        self.assertEqual(parsed_cfg, expected)

    def test_config_dict_invalid(self):

        cfg_name = self.get_cfg_file(invalid_test_config)

        with support.captured_stdout() as stdout:
            parsed_cfg = turtle.config_dict(cfg_name)

        err_msg = stdout.getvalue()

        self.assertIn('Bad line in config-file ', err_msg)
        self.assertIn('fillcolor: blue', err_msg)

        self.assertEqual(parsed_cfg, {
            'pencolor': 'red',
            'visible': False,
        })


class VectorComparisonMixin:

    def assertVectorsAlmostEqual(self, vec1, vec2):
        if len(vec1) != len(vec2):
            self.fail("Tuples are not of equal size")
        for idx, (i, j) in enumerate(zip(vec1, vec2)):
            self.assertAlmostEqual(
                i, j, msg='values at index {} do not match'.format(idx))


class Multiplier:

    def __mul__(self, other):
        return f'M*{other}'

    def __rmul__(self, other):
        return f'{other}*M'


class TestVec2D(VectorComparisonMixin, unittest.TestCase):

    def test_constructor(self):
        vec = Vec2D(0.5, 2)
        self.assertEqual(vec[0], 0.5)
        self.assertEqual(vec[1], 2)
        self.assertIsInstance(vec, Vec2D)

        self.assertRaises(TypeError, Vec2D)
        self.assertRaises(TypeError, Vec2D, 0)
        self.assertRaises(TypeError, Vec2D, (0, 1))
        self.assertRaises(TypeError, Vec2D, vec)
        self.assertRaises(TypeError, Vec2D, 0, 1, 2)

    def test_repr(self):
        vec = Vec2D(0.567, 1.234)
        self.assertEqual(repr(vec), '(0.57,1.23)')

    def test_equality(self):
        vec1 = Vec2D(0, 1)
        vec2 = Vec2D(0.0, 1)
        vec3 = Vec2D(42, 1)
        self.assertEqual(vec1, vec2)
        self.assertEqual(vec1, tuple(vec1))
        self.assertEqual(tuple(vec1), vec1)
        self.assertNotEqual(vec1, vec3)
        self.assertNotEqual(vec2, vec3)

    def test_pickling(self):
        vec = Vec2D(0.5, 2)
        for proto in range(pickle.HIGHEST_PROTOCOL + 1):
            with self.subTest(proto=proto):
                pickled = pickle.dumps(vec, protocol=proto)
                unpickled = pickle.loads(pickled)
                self.assertEqual(unpickled, vec)
                self.assertIsInstance(unpickled, Vec2D)

    def _assert_arithmetic_cases(self, test_cases, lambda_operator):
        for test_case in test_cases:
            with self.subTest(case=test_case):

                ((first, second), expected) = test_case

                op1 = Vec2D(*first)
                op2 = Vec2D(*second)

                result = lambda_operator(op1, op2)

                expected = Vec2D(*expected)

                self.assertVectorsAlmostEqual(result, expected)

    def test_vector_addition(self):

        test_cases = [
            (((0, 0), (1, 1)), (1.0, 1.0)),
            (((-1, 0), (2, 2)), (1, 2)),
            (((1.5, 0), (1, 1)), (2.5, 1)),
        ]

        self._assert_arithmetic_cases(test_cases, lambda x, y: x + y)

    def test_vector_subtraction(self):

        test_cases = [
            (((0, 0), (1, 1)), (-1, -1)),
            (((10.625, 0.125), (10, 0)), (0.625, 0.125)),
        ]

        self._assert_arithmetic_cases(test_cases, lambda x, y: x - y)

    def test_vector_multiply(self):

        vec1 = Vec2D(10, 10)
        vec2 = Vec2D(0.5, 3)
        answer = vec1 * vec2
        expected = 35
        self.assertAlmostEqual(answer, expected)

        vec = Vec2D(0.5, 3)
        expected = Vec2D(5, 30)
        self.assertVectorsAlmostEqual(vec * 10, expected)
        self.assertVectorsAlmostEqual(10 * vec, expected)
        self.assertVectorsAlmostEqual(vec * 10.0, expected)
        self.assertVectorsAlmostEqual(10.0 * vec, expected)

        M = Multiplier()
        self.assertEqual(vec * M, Vec2D(f"{vec[0]}*M", f"{vec[1]}*M"))
        self.assertEqual(M * vec, f'M*{vec}')

    def test_vector_negative(self):
        vec = Vec2D(10, -10)
        expected = (-10, 10)
        self.assertVectorsAlmostEqual(-vec, expected)

    def test_distance(self):
        self.assertAlmostEqual(abs(Vec2D(6, 8)), 10)
        self.assertEqual(abs(Vec2D(0, 0)), 0)
        self.assertAlmostEqual(abs(Vec2D(2.5, 6)), 6.5)

    def test_rotate(self):

        cases = [
            (((0, 0), 0), (0, 0)),
            (((0, 1), 90), (-1, 0)),
            (((0, 1), -90), (1, 0)),
            (((1, 0), 180), (-1, 0)),
            (((1, 0), 360), (1, 0)),
        ]

        for case in cases:
            with self.subTest(case=case):
                (vec, rot), expected = case
                vec = Vec2D(*vec)
                got = vec.rotate(rot)
                self.assertVectorsAlmostEqual(got, expected)


class TestTNavigator(VectorComparisonMixin, unittest.TestCase):

    def setUp(self):
        self.nav = turtle.TNavigator()

    def test_goto(self):
        self.nav.goto(100, -100)
        self.assertAlmostEqual(self.nav.xcor(), 100)
        self.assertAlmostEqual(self.nav.ycor(), -100)

    def test_teleport(self):
        self.nav.teleport(20, -30, fill_gap=True)
        self.assertAlmostEqual(self.nav.xcor(), 20)
        self.assertAlmostEqual(self.nav.ycor(), -30)
        self.nav.teleport(-20, 30, fill_gap=False)
        self.assertAlmostEqual(self.nav.xcor(), -20)
        self.assertAlmostEqual(self.nav.ycor(), 30)

    def test_pos(self):
        self.assertEqual(self.nav.pos(), self.nav._position)
        self.nav.goto(100, -100)
        self.assertEqual(self.nav.pos(), self.nav._position)

    def test_left(self):
        self.assertEqual(self.nav._orient, (1.0, 0))
        self.nav.left(90)
        self.assertVectorsAlmostEqual(self.nav._orient, (0.0, 1.0))

    def test_right(self):
        self.assertEqual(self.nav._orient, (1.0, 0))
        self.nav.right(90)
        self.assertVectorsAlmostEqual(self.nav._orient, (0, -1.0))

    def test_reset(self):
        self.nav.goto(100, -100)
        self.assertAlmostEqual(self.nav.xcor(), 100)
        self.assertAlmostEqual(self.nav.ycor(), -100)
        self.nav.reset()
        self.assertAlmostEqual(self.nav.xcor(), 0)
        self.assertAlmostEqual(self.nav.ycor(), 0)

    def test_forward(self):
        self.nav.forward(150)
        expected = Vec2D(150, 0)
        self.assertVectorsAlmostEqual(self.nav.position(), expected)

        self.nav.reset()
        self.nav.left(90)
        self.nav.forward(150)
        expected = Vec2D(0, 150)
        self.assertVectorsAlmostEqual(self.nav.position(), expected)

        self.assertRaises(TypeError, self.nav.forward, 'skldjfldsk')

    def test_backwards(self):
        self.nav.back(200)
        expected = Vec2D(-200, 0)
        self.assertVectorsAlmostEqual(self.nav.position(), expected)

        self.nav.reset()
        self.nav.right(90)
        self.nav.back(200)
        expected = Vec2D(0, 200)
        self.assertVectorsAlmostEqual(self.nav.position(), expected)

    def test_distance(self):
        self.nav.forward(100)
        expected = 100
        self.assertAlmostEqual(self.nav.distance(Vec2D(0,0)), expected)

    def test_radians_and_degrees(self):
        self.nav.left(90)
        self.assertAlmostEqual(self.nav.heading(), 90)
        self.nav.radians()
        self.assertAlmostEqual(self.nav.heading(), 1.57079633)
        self.nav.degrees()
        self.assertAlmostEqual(self.nav.heading(), 90)

    def test_towards(self):

        coordinates = [
            # coordinates, expected
            ((100, 0), 0.0),
            ((100, 100), 45.0),
            ((0, 100), 90.0),
            ((-100, 100), 135.0),
            ((-100, 0), 180.0),
            ((-100, -100), 225.0),
            ((0, -100), 270.0),
            ((100, -100), 315.0),
        ]

        for (x, y), expected in coordinates:
            self.assertEqual(self.nav.towards(x, y), expected)
            self.assertEqual(self.nav.towards((x, y)), expected)
            self.assertEqual(self.nav.towards(Vec2D(x, y)), expected)

    def test_heading(self):

        self.nav.left(90)
        self.assertAlmostEqual(self.nav.heading(), 90)
        self.nav.left(45)
        self.assertAlmostEqual(self.nav.heading(), 135)
        self.nav.right(1.6)
        self.assertAlmostEqual(self.nav.heading(), 133.4)
        self.assertRaises(TypeError, self.nav.right, 'sdkfjdsf')
        self.nav.reset()

        rotations = [10, 20, 170, 300]
        result = sum(rotations) % 360
        for num in rotations:
            self.nav.left(num)
        self.assertEqual(self.nav.heading(), result)
        self.nav.reset()

        result = (360-sum(rotations)) % 360
        for num in rotations:
            self.nav.right(num)
        self.assertEqual(self.nav.heading(), result)
        self.nav.reset()

        rotations = [10, 20, -170, 300, -210, 34.3, -50.2, -10, -29.98, 500]
        sum_so_far = 0
        for num in rotations:
            if num < 0:
                self.nav.right(abs(num))
            else:
                self.nav.left(num)
            sum_so_far += num
            self.assertAlmostEqual(self.nav.heading(), sum_so_far % 360)

    def test_setheading(self):
        self.nav.setheading(102.32)
        self.assertAlmostEqual(self.nav.heading(), 102.32)
        self.nav.setheading(-123.23)
        self.assertAlmostEqual(self.nav.heading(), (-123.23) % 360)
        self.nav.setheading(-1000.34)
        self.assertAlmostEqual(self.nav.heading(), (-1000.34) % 360)
        self.nav.setheading(300000)
        self.assertAlmostEqual(self.nav.heading(), 300000%360)

    def test_positions(self):
        self.nav.forward(100)
        self.nav.left(90)
        self.nav.forward(-200)
        self.assertVectorsAlmostEqual(self.nav.pos(), (100.0, -200.0))

    def test_setx_and_sety(self):
        self.nav.setx(-1023.2334)
        self.nav.sety(193323.234)
        self.assertVectorsAlmostEqual(self.nav.pos(), (-1023.2334, 193323.234))

    def test_home(self):
        self.nav.left(30)
        self.nav.forward(-100000)
        self.nav.home()
        self.assertVectorsAlmostEqual(self.nav.pos(), (0,0))
        self.assertAlmostEqual(self.nav.heading(), 0)

    def test_distance_method(self):
        self.assertAlmostEqual(self.nav.distance(30, 40), 50)
        vec = Vec2D(0.22, .001)
        self.assertAlmostEqual(self.nav.distance(vec), 0.22000227271553355)
        another_turtle = turtle.TNavigator()
        another_turtle.left(90)
        another_turtle.forward(10000)
        self.assertAlmostEqual(self.nav.distance(another_turtle), 10000)


class TestTPen(unittest.TestCase):

    def test_pendown_and_penup(self):

        tpen = turtle.TPen()

        self.assertTrue(tpen.isdown())
        tpen.penup()
        self.assertFalse(tpen.isdown())
        tpen.pendown()
        self.assertTrue(tpen.isdown())

    def test_showturtle_hideturtle_and_isvisible(self):

        tpen = turtle.TPen()

        self.assertTrue(tpen.isvisible())
        tpen.hideturtle()
        self.assertFalse(tpen.isvisible())
        tpen.showturtle()
        self.assertTrue(tpen.isvisible())

    def test_teleport(self):

        tpen = turtle.TPen()

        for fill_gap_value in [True, False]:
            tpen.penup()
            tpen.teleport(100, 100, fill_gap=fill_gap_value)
            self.assertFalse(tpen.isdown())
            tpen.pendown()
            tpen.teleport(-100, -100, fill_gap=fill_gap_value)
            self.assertTrue(tpen.isdown())


class TestTurtleScreen(unittest.TestCase):
    def test_save_raises_if_wrong_extension(self) -> None:
        screen = unittest.mock.Mock()

        msg = "Unknown file extension: '.png', must be one of {'.ps', '.eps'}"
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            self.assertRaisesRegex(ValueError, re.escape(msg))
        ):
            turtle.TurtleScreen.save(screen, os.path.join(tmpdir, "file.png"))

    def test_save_raises_if_parent_not_found(self) -> None:
        screen = unittest.mock.Mock()

        with tempfile.TemporaryDirectory() as tmpdir:
            parent = os.path.join(tmpdir, "unknown_parent")
            msg = f"The directory '{parent}' does not exist. Cannot save to it"

            with self.assertRaisesRegex(FileNotFoundError, re.escape(msg)):
                turtle.TurtleScreen.save(screen, os.path.join(parent, "a.ps"))

    def test_save_raises_if_file_found(self) -> None:
        screen = unittest.mock.Mock()

        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = os.path.join(tmpdir, "some_file.ps")
            with open(file_path, "w") as f:
                f.write("some text")

            msg = (
                f"The file '{file_path}' already exists. To overwrite it use"
                " the 'overwrite=True' argument of the save function."
            )
            with self.assertRaisesRegex(FileExistsError, re.escape(msg)):
                turtle.TurtleScreen.save(screen, file_path)

    def test_save_overwrites_if_specified(self) -> None:
        screen = unittest.mock.Mock()
        screen.cv.postscript.return_value = "postscript"

        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = os.path.join(tmpdir, "some_file.ps")
            with open(file_path, "w") as f:
                f.write("some text")

            turtle.TurtleScreen.save(screen, file_path, overwrite=True)
            with open(file_path) as f:
                self.assertEqual(f.read(), "postscript")

    def test_save(self) -> None:
        screen = unittest.mock.Mock()
        screen.cv.postscript.return_value = "postscript"

        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = os.path.join(tmpdir, "some_file.ps")

            turtle.TurtleScreen.save(screen, file_path)
            with open(file_path) as f:
                self.assertEqual(f.read(), "postscript")

    def test_no_animation_sets_tracer_0(self):
        s = turtle.TurtleScreen(cv=unittest.mock.MagicMock())

        with s.no_animation():
            self.assertEqual(s.tracer(), 0)

    def test_no_animation_resets_tracer_to_old_value(self):
        s = turtle.TurtleScreen(cv=unittest.mock.MagicMock())

        for tracer in [0, 1, 5]:
            s.tracer(tracer)
            with s.no_animation():
                pass
            self.assertEqual(s.tracer(), tracer)

    def test_no_animation_calls_update_at_exit(self):
        s = turtle.TurtleScreen(cv=unittest.mock.MagicMock())
        s.update = unittest.mock.MagicMock()

        with s.no_animation():
            s.update.assert_not_called()
        s.update.assert_called_once()

    def test_update_is_not_reentrant(self):
        # ondrag(goto) reenters _update() while cv.update() processes events;
        # without a guard this recurses without bound (gh-50966).
        s = turtle.TurtleScreen(cv=unittest.mock.MagicMock())
        depth = max_depth = 0

        def reenter():
            nonlocal depth, max_depth
            depth += 1
            max_depth = max(max_depth, depth)
            if depth < 50:
                s._update()  # as an event handler would
            depth -= 1

        s.cv.update.reset_mock()  # ignore calls made during construction
        s.cv.update.side_effect = reenter
        s._update()
        # cv.update() runs once; reentrant calls only flush idle tasks.
        self.assertEqual(s.cv.update.call_count, 1)
        self.assertEqual(max_depth, 1)
        self.assertTrue(s.cv.update_idletasks.called)


class TestTurtle(unittest.TestCase):
    def setUp(self):
        with patch_screen():
            self.turtle = turtle.Turtle()

        # Reset the Screen singleton to avoid reference leaks
        self.addCleanup(setattr, turtle.Turtle, '_screen', None)

    def test_shapetransform_partial(self):
        pen = self.turtle
        pen.shapetransform(t12=2)
        self.assertEqual(pen.shapetransform(), (1, 2, 0, 1))
        with self.assertRaises(turtle.TurtleGraphicsError):
            pen.shapetransform(t21=0.5)
        self.assertEqual(pen.shapetransform(), (1, 2, 0, 1))

    def test_begin_end_fill(self):
        self.assertFalse(self.turtle.filling())
        self.turtle.begin_fill()
        self.assertTrue(self.turtle.filling())
        self.turtle.end_fill()
        self.assertFalse(self.turtle.filling())

    def test_fill(self):
        # The context manager behaves like begin_fill and end_fill.
        self.assertFalse(self.turtle.filling())
        with self.turtle.fill():
            self.assertTrue(self.turtle.filling())
        self.assertFalse(self.turtle.filling())

    def test_fill_resets_after_exception(self):
        # The context manager cleans up correctly after exceptions.
        try:
            with self.turtle.fill():
                self.assertTrue(self.turtle.filling())
                raise ValueError
        except ValueError:
            self.assertFalse(self.turtle.filling())

    def test_fill_context_when_filling(self):
        # The context manager works even when the turtle is already filling.
        self.turtle.begin_fill()
        self.assertTrue(self.turtle.filling())
        with self.turtle.fill():
            self.assertTrue(self.turtle.filling())
        self.assertFalse(self.turtle.filling())

    def test_begin_end_poly(self):
        self.assertFalse(self.turtle._creatingPoly)
        self.turtle.begin_poly()
        self.assertTrue(self.turtle._creatingPoly)
        self.turtle.end_poly()
        self.assertFalse(self.turtle._creatingPoly)

    def test_poly(self):
        # The context manager behaves like begin_poly and end_poly.
        self.assertFalse(self.turtle._creatingPoly)
        with self.turtle.poly():
            self.assertTrue(self.turtle._creatingPoly)
        self.assertFalse(self.turtle._creatingPoly)

    def test_poly_resets_after_exception(self):
        # The context manager cleans up correctly after exceptions.
        try:
            with self.turtle.poly():
                self.assertTrue(self.turtle._creatingPoly)
                raise ValueError
        except ValueError:
            self.assertFalse(self.turtle._creatingPoly)

    def test_poly_context_when_creating_poly(self):
        # The context manager works when the turtle is already creating poly.
        self.turtle.begin_poly()
        self.assertTrue(self.turtle._creatingPoly)
        with self.turtle.poly():
            self.assertTrue(self.turtle._creatingPoly)
        self.assertFalse(self.turtle._creatingPoly)

    def test_dot_signature(self):
        self.turtle.dot()
        self.turtle.dot(10)
        self.turtle.dot(size=10)
        self.turtle.dot((0, 0, 0))
        self.turtle.dot(size=(0, 0, 0))
        self.turtle.dot("blue")
        self.turtle.dot("")
        self.turtle.dot(size="blue")
        self.turtle.dot(20, "blue")
        self.turtle.dot(20, "blue")
        self.turtle.dot(20, (0, 0, 0))
        self.turtle.dot(20, 0, 0, 0)
        with self.assertRaises(TypeError):
            self.turtle.dot(color="blue")
        self.assertRaises(turtle.TurtleGraphicsError, self.turtle.dot, "_not_a_color_")
        self.assertRaises(turtle.TurtleGraphicsError, self.turtle.dot, 0, (0, 0, 0, 0))
        self.assertRaises(turtle.TurtleGraphicsError, self.turtle.dot, 0, 0, 0, 0, 0)
        self.assertRaises(turtle.TurtleGraphicsError, self.turtle.dot, 0, (-1, 0, 0))
        self.assertRaises(turtle.TurtleGraphicsError, self.turtle.dot, 0, -1, 0, 0)
        self.assertRaises(turtle.TurtleGraphicsError, self.turtle.dot, 0, (0, 257, 0))
        self.assertRaises(turtle.TurtleGraphicsError, self.turtle.dot, 0, 0, 257, 0)

    def test_circle_undo(self):
        self.turtle.circle(50, 90)
        self.turtle.undo()
        self.assertEqual(self.turtle.pos(), (0, 0))
        self.assertEqual(self.turtle.undobufferentries(), 0)

    def test_undo_sequence_resets_after_exception(self):
        with unittest.mock.patch.object(self.turtle, "_write",
                                        side_effect=ValueError):
            self.assertRaises(ValueError, self.turtle.write, "spam")
        self.assertFalse(self.turtle.undobuffer.cumulate)

    def test_nested_undo_sequence(self):
        with self.turtle._undo_sequence():
            self.turtle.teleport(10, 20)
            self.turtle.forward(10)
        self.assertEqual(self.turtle.undobufferentries(), 1)
        self.turtle.undo()
        self.assertEqual(self.turtle.pos(), (0, 0))

    def enable_animation(self):
        self.turtle.screen._tracing = 1
        self.turtle.screen.xscale = self.turtle.screen.yscale = 1

    def test_undo_ignored_while_moving(self):
        self.enable_animation()
        entries = []

        def update():
            if self.turtle._undo_blocked:
                entries.append(self.turtle.undobufferentries())
                self.turtle.undo()

        def check_ignored(func, *args):
            entries.clear()
            func(*args)
            self.assertEqual(set(entries), {0})

        with unittest.mock.patch.object(self.turtle, "_update", update):
            check_ignored(self.turtle.forward, 100)
            check_ignored(self.turtle.left, 90)
            self.assertEqual(self.turtle.pos(), (100, 0))
            self.assertEqual(self.turtle.heading(), 90)
            self.assertEqual(self.turtle.undobufferentries(), 2)
            check_ignored(self.turtle.undo)
            self.assertEqual(self.turtle.pos(), (100, 0))
            self.assertEqual(self.turtle.heading(), 0)
            check_ignored(self.turtle.undo)
            self.assertEqual(self.turtle.pos(), (0, 0))
        self.assertFalse(self.turtle._undo_blocked)

    def test_undo_ignored_during_undo_sequence(self):
        self.turtle.forward(10)
        entries = []

        def update():
            if self.turtle.undobuffer.cumulate and not self.turtle._undo_blocked:
                entries.append(self.turtle.undobufferentries())
                self.turtle.undo()

        with unittest.mock.patch.object(self.turtle, "_update", update):
            self.turtle.circle(50, 90)
        self.assertEqual(set(entries), {0})
        self.assertEqual(self.turtle.undobufferentries(), 2)
        with unittest.mock.patch.object(self.turtle, "_update",
                                        side_effect=self.turtle.undo):
            self.turtle.undo()
        self.assertEqual(self.turtle.pos(), (10, 0))
        self.assertEqual(self.turtle.undobufferentries(), 1)

    def test_undo_blocked_resets_after_exception(self):
        self.enable_animation()
        with unittest.mock.patch.object(self.turtle, "_update",
                                        side_effect=ValueError):
            self.assertRaises(ValueError, self.turtle.forward, 100)
        self.assertFalse(self.turtle._undo_blocked)

    def test_clone_while_undo_blocked(self):
        with self.turtle._undo_sequence(), self.turtle._block_undo():
            clone = self.turtle.clone()
            self.assertTrue(self.turtle._undo_blocked)
        self.assertFalse(clone._undo_blocked)
        self.assertFalse(clone.undobuffer.cumulate)

    def test_stamp_without_undobuffer(self):
        shape = turtle.Shape("polygon", ((0, 0), (5, 9), (-5, 9)))
        self.turtle.screen._shapes = {self.turtle.shape(): shape}
        self.turtle.setundobuffer(None)
        stamp = self.turtle.stamp()
        self.turtle.clearstamp(stamp)
        self.assertEqual(self.turtle.stampItems, [])

class TestModuleLevel(unittest.TestCase):
    def test_all_signatures(self):
        import inspect

        known_signatures = {
            'teleport':
                '(x=None, y=None, *, fill_gap: bool = False) -> None',
            'undo': '()',
            'goto': '(x, y=None)',
            'bgcolor': '(*args)',
            'pen': '(pen=None, **pendict)',
        }

        for name in known_signatures:
            with self.subTest(name=name):
                obj = getattr(turtle, name)
                sig = inspect.signature(obj)
                self.assertEqual(str(sig), known_signatures[name])


class TestFunctionDocstrings(unittest.TestCase):

    def test_turtle_docrevise(self):
        doc = (
            "Undo the last action of the turtle.\n"
            "\n"
            "Example (for a Turtle instance named turtle):\n"
            "    >>> turtle.fd(50); turtle.lt(80)\n"
            "    >>> for i in range(2):\n"
            "    ...     turtle.undo()\n"
            "    ...\n"
            "    >>> turtle.getturtle()\n"
            "    <turtle.Turtle object at 0x...>\n"
            "\n"
            "This does not move any other turtle.\n"
        )
        expected = (
            "Undo the last action of the turtle.\n"
            "\n"
            "Example:\n"
            "    >>> fd(50); lt(80)\n"
            "    >>> for i in range(2):\n"
            "    ...     undo()\n"
            "    ...\n"
            "    >>> getturtle()\n"
            "    <turtle.Turtle object at 0x...>\n"
            "\n"
            "This does not move any other turtle.\n"
        )
        self.assertEqual(turtle._turtle_docrevise(doc), expected)
        self.assertIsNone(turtle._turtle_docrevise(None))

    def test_screen_docrevise(self):
        doc = (
            "Reset all turtles on the screen.\n"
            "\n"
            "This method is only available under the name\n"
            "resetscreen. See also clearscreen.\n"
            "\n"
            "Example (for a TurtleScreen instance named screen):\n"
            "    >>> screen.resetscreen()\n"
        )
        expected = (
            "Reset all turtles on the screen.\n"
            "\n"
            "This method is only available under the name\n"
            "resetscreen. See also clearscreen.\n"
            "\n"
            "Example:\n"
            "    >>> resetscreen()\n"
        )
        self.assertEqual(turtle._screen_docrevise(doc), expected)
        self.assertIsNone(turtle._screen_docrevise(None))

    @support.requires_docstrings
    def test_summary_lines(self):
        # The summary line of a function is that of its method.
        for cls, names in [(turtle.Turtle, turtle._tg_turtle_functions),
                           (turtle._Screen, turtle._tg_screen_functions)]:
            for name in names:
                with self.subTest(name=name):
                    method_doc = getattr(cls, name).__doc__
                    func_doc = getattr(turtle, name).__doc__
                    self.assertEqual(func_doc.partition('\n')[0],
                                     method_doc.partition('\n')[0])


class TurtleDocstringTranslationTest(unittest.TestCase):

    def _make_translation(self, dirname, filename, docstring):
        with open(os.path.join(dirname, filename), 'w') as f:
            f.write('docsdict = {"Turtle.forward": %r}\n' % docstring)

    def _get_forward_docstring(self, dirname, lang):
        rc, out, err = assert_python_ok(
            '-c', 'import turtle; print(turtle.forward.__doc__)',
            PYTHONPATH=dirname, PYTHON_TURTLE_LANG=lang)
        return out.decode()

    def test_translation(self):
        with os_helper.temp_dir() as dirname:
            self._make_translation(dirname, 'turtle_docstringdict_ga.py',
                                  'chun tosaigh')

            out = self._get_forward_docstring(dirname, 'ga')
            self.assertIn('chun tosaigh', out)

    def test_unknown_language(self):
        with os_helper.temp_dir() as dirname:
            out = self._get_forward_docstring(dirname, 'ga')

            self.assertIn('Cannot find docsdict for ga', out)
            self.assertIn('Move the turtle forward', out)


class TurtleGUITestCase(VectorComparisonMixin, unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        support.requires('gui')
        from test.test_tkinter import support as tk_support
        cls.tk_support = tk_support
        cls.gif = support.findfile('python.gif', subdir='tkinterdata')
        cls.root = tkinter.Tk()
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.update_idletasks()
        cls.root.destroy()
        del cls.root

    def setUp(self):
        self.canvas = turtle.ScrolledCanvas(self.root)
        self.canvas.pack(expand=1, fill="both")
        self.screen = turtle.TurtleScreen(self.canvas)
        self.screen.delay(0)

    def tearDown(self):
        if self.screen in turtle.RawTurtle.screens:
            turtle.RawTurtle.screens.remove(self.screen)
        self.root.unbind('<Configure>')
        for w in self.root.winfo_children():
            w.destroy()
        self.root.withdraw()

    def new_turtle(self, **kwargs):
        t = turtle.RawTurtle(self.screen, **kwargs)
        t.speed(0)
        return t

    def map_window(self):
        self.root.deiconify()
        if not self.tk_support.wait_until_mapped(self.canvas._canvas):
            self.skipTest('window was not mapped by the window manager')

    def window_coords(self, x, y):
        cv = self.canvas._canvas
        return round(x - cv.canvasx(0)), round(-y - cv.canvasy(0))

    def click(self, x, y):
        x, y = self.window_coords(x, y)
        self.tk_support.simulate_mouse_click(self.canvas._canvas, x, y)
        self.canvas.update()

    def drag(self, x1, y1, x2, y2):
        cv = self.canvas._canvas
        x1, y1 = self.window_coords(x1, y1)
        x2, y2 = self.window_coords(x2, y2)
        cv.event_generate('<Enter>', x=0, y=0)
        cv.event_generate('<Motion>', x=x1, y=y1)
        cv.event_generate('<ButtonPress-1>', x=x1, y=y1)
        cv.event_generate('<Button1-Motion>', x=x2, y=y2)
        cv.event_generate('<Button1-ButtonRelease-1>', x=x2, y=y2)
        self.canvas.update()


class TestScrolledCanvasGUI(TurtleGUITestCase):

    def test_reset(self):
        self.canvas.reset(canvwidth=2000, canvheight=1000, bg='red')
        self.assertEqual(self.canvas.canvwidth, 2000)
        self.assertEqual(self.canvas.canvheight, 1000)
        self.assertEqual(self.canvas.cget('scrollregion'),
                         '-1000 -500 1000 500')
        self.assertEqual(self.canvas.cget('bg'), 'red')

    def test_adjustScrolls_large_canvas(self):
        self.map_window()
        self.canvas.reset(canvwidth=20, canvheight=20)
        self.canvas.reset(canvwidth=2000, canvheight=2000)
        self.assertTrue(self.canvas.hscroll.grid_info())
        self.assertTrue(self.canvas.vscroll.grid_info())

    def test_adjustScrolls_small_canvas(self):
        self.map_window()
        self.canvas.reset(canvwidth=20, canvheight=20)
        self.assertFalse(self.canvas.hscroll.grid_info())
        self.assertFalse(self.canvas.vscroll.grid_info())
        self.assertEqual(self.canvas.xview(), (0.0, 1.0))
        self.assertEqual(self.canvas.yview(), (0.0, 1.0))


class TestTurtleScreenGUI(TurtleGUITestCase):

    def test_bgcolor(self):
        self.screen.bgcolor('orange')
        self.assertEqual(self.screen.bgcolor(), 'orange')
        self.assertEqual(self.canvas.cget('bg'), 'orange')
        self.screen.bgcolor(0.5, 0, 0.5)
        self.assertVectorsAlmostEqual(self.screen.bgcolor(),
                                      (128/255, 0.0, 128/255))
        self.screen.bgcolor('#FFFFFF')
        self.assertVectorsAlmostEqual(self.screen.bgcolor(), (1.0, 1.0, 1.0))

    def test_bgpic(self):
        self.assertEqual(self.screen.bgpic(), 'nopic')
        self.screen.bgpic(self.gif)
        self.assertEqual(self.screen.bgpic(), self.gif)
        self.assertEqual(self.canvas.itemcget(self.screen._bgpic, 'image'),
                         str(self.screen._bgpics[self.gif]))
        self.assertRaises(tkinter.TclError, self.screen.bgpic,
                          'this is garbage')
        self.screen.bgpic('nopic')
        self.assertEqual(self.screen.bgpic(), 'nopic')
        self.assertEqual(self.canvas.itemcget(self.screen._bgpic, 'image'),
                         '')

    def test_mode(self):
        t = self.new_turtle()
        self.screen.mode('logo')
        self.assertEqual(self.screen.mode(), 'logo')
        expected = [0.0, 0.0, -5.0, 9.0, 0.0, 7.0, 5.0, 9.0]
        self.assertVectorsAlmostEqual(self.canvas.coords(t.turtle._item),
                                      expected)
        t.forward(10)
        self.assertVectorsAlmostEqual(t.position(), (0, 10))
        self.screen.mode('standard')
        self.assertEqual(self.screen.mode(), 'standard')
        expected = [0.0, 0.0, -9.0, -5.0, -7.0, 0.0, -9.0, 5.0]
        self.assertVectorsAlmostEqual(self.canvas.coords(t.turtle._item),
                                      expected)
        t.forward(10)
        self.assertVectorsAlmostEqual(t.position(), (10, 0))
        self.screen.mode('world')
        self.assertEqual(self.screen.mode(), 'world')
        self.assertRaises(turtle.TurtleGraphicsError, self.screen.mode,
                          'garbage')

    def test_register_shape(self):
        self.screen.register_shape('tri', ((0, 0), (10, 10), (-10, 10)))
        self.assertIn('tri', self.screen.getshapes())
        t = self.new_turtle(shape='tri')
        self.assertEqual(self.canvas.type(t.turtle._item), 'polygon')
        self.screen.register_shape(self.gif)
        t.shape(self.gif)
        self.assertEqual(self.canvas.type(t.turtle._item), 'image')

    def test_clear(self):
        self.screen.bgcolor('orange')
        t = self.new_turtle()
        t.clone()
        self.screen.delay(100)
        self.assertEqual(len(self.screen.turtles()), 2)
        self.screen.clear()
        self.assertEqual(self.screen.bgcolor(), 'white')
        self.assertEqual(self.screen.turtles(), [])
        self.assertEqual(self.screen.delay(), turtle._CFG['delay'])
        self.assertEqual(self.canvas.find_all(), (self.screen._bgpic,))

    def test_tracer(self):
        t = self.new_turtle()
        self.screen.tracer(0)
        t.forward(100)
        self.assertEqual(self.canvas.coords(t.currentLineItem), [0.0] * 4)
        self.screen.update()
        self.assertEqual(self.canvas.coords(t.currentLineItem),
                         [0.0, 0.0, 100.0, 0.0])

    def test_setworldcoordinates(self):
        t = self.new_turtle()
        width = self.screen.window_width() - 20
        height = self.screen.window_height() - 20
        self.screen.setworldcoordinates(0, 0, 50, 50)
        self.assertEqual(self.screen.mode(), 'world')
        self.assertEqual(self.screen.screensize(), (width, height))
        t.goto(25, 25)
        self.assertVectorsAlmostEqual(self.canvas.coords(t.currentLineItem),
                                      [0.0, 0.0, width / 2, -height / 2])
        t.penup()
        width = self.screen.window_width() - 20
        height = self.screen.window_height() - 20
        self.screen.setworldcoordinates(0, 0, 100, 100)
        self.assertVectorsAlmostEqual(self.canvas.coords(t.items[0]),
                                      [0.0, 0.0, width / 4, -height / 4])
        region = self.canvas.cget('scrollregion').split()
        self.assertVectorsAlmostEqual([float(value) for value in region],
                                      [0, -height, width, 0])
        self.screen.mode('standard')
        region = self.canvas.cget('scrollregion').split()
        self.assertEqual([float(value) for value in region],
                         [-width // 2, -height // 2, width // 2, height // 2])

    def test_screensize(self):
        self.screen.screensize(canvwidth=300, canvheight=200, bg='orange')
        self.assertEqual(self.screen.screensize(), (300, 200))
        self.assertEqual(self.screen.bgcolor(), 'orange')

    def test_window_size(self):
        self.map_window()
        self.assertEqual(self.screen.window_width(),
                         self.root.winfo_width())
        self.assertEqual(self.screen.window_height(),
                         self.root.winfo_height())

    def test_onclick(self):
        clicks = []
        self.map_window()
        self.screen.onclick(lambda x, y: clicks.append((x, y)))
        self.click(30, 40)
        self.assertEqual(clicks, [(30, 40)])
        self.screen.onclick(None)
        self.click(30, 40)
        self.assertEqual(clicks, [(30, 40)])

    def test_bad_color(self):
        t = self.new_turtle()
        self.assertRaises(turtle.TurtleGraphicsError, self.screen.bgcolor,
                          'no such color')
        self.assertRaises(turtle.TurtleGraphicsError, t.color,
                          'no such color')
        self.assertRaises(turtle.TurtleGraphicsError, t.color, '#000ffff')
        t.color('#00ffff')
        self.assertEqual(self.canvas.itemcget(t.turtle._item, 'fill'),
                         '#00ffff')

    def test_onkey(self):
        keys = []
        cv = self.canvas._canvas
        self.map_window()
        self.screen.listen()
        self.screen.onkey(lambda: keys.append('Up'), 'Up')
        self.assertTrue(cv.bind('<KeyRelease-Up>'))
        cv.event_generate('<KeyRelease-Up>')
        self.assertEqual(keys, ['Up'])
        cv.event_generate('<KeyRelease-Down>')
        self.assertEqual(keys, ['Up'])
        self.screen.onkey(None, 'Up')
        self.assertFalse(cv.bind('<KeyRelease-Up>'))
        cv.event_generate('<KeyRelease-Up>')
        self.assertEqual(keys, ['Up'])

    def test_onkeypress(self):
        keys = []
        cv = self.canvas._canvas
        self.map_window()
        self.screen.listen()
        self.screen.onkeypress(lambda: keys.append('Up'), 'Up')
        self.assertTrue(cv.bind('<KeyPress-Up>'))
        cv.event_generate('<KeyPress-Up>')
        self.assertEqual(keys, ['Up'])
        self.screen.onkeypress(lambda: keys.append('any'))
        self.assertTrue(cv.bind('<KeyPress>'))
        cv.event_generate('<KeyPress-Down>')
        self.assertEqual(keys, ['Up', 'any'])
        self.screen.onkeypress(None, 'Up')
        self.assertFalse(cv.bind('<KeyPress-Up>'))
        cv.event_generate('<KeyPress-Up>')
        self.assertEqual(keys, ['Up', 'any', 'any'])
        self.screen.onkeypress(None)
        self.assertFalse(cv.bind('<KeyPress>'))
        cv.event_generate('<KeyPress-Up>')
        self.assertEqual(keys, ['Up', 'any', 'any'])

    def test_ontimer(self):
        events = []
        self.screen.ontimer(lambda: events.append('idle'))
        self.screen.ontimer(lambda: events.append('timer'), 1)
        deadline = time.monotonic() + support.SHORT_TIMEOUT
        while len(events) < 2 and time.monotonic() < deadline:
            self.canvas.update()
            time.sleep(0.01)
        self.assertEqual(sorted(events), ['idle', 'timer'])


class TestRawTurtleGUI(TurtleGUITestCase):

    def test_clear(self):
        t = self.new_turtle()
        t.forward(100)
        stamp = t.stamp()
        self.assertEqual(t.stampItems, [stamp])
        t.clear()
        self.assertEqual(t.stampItems, [])
        self.assertNotIn(stamp, self.canvas.find_all())

        t.color('red', 'yellow')
        t.begin_fill()
        for i in range(3):
            t.forward(50)
            t.left(120)
        t.end_fill()
        items = t.items[:]
        t.clear()
        self.assertEqual(len(t.items), 1)
        self.assertFalse(set(items) & set(self.canvas.find_all()))

    def test_stamp(self):
        t = self.new_turtle()
        t.forward(100)
        t.left(45.3)
        t.forward(240.3)
        coords = self.canvas.coords(t.turtle._item)
        stamp = t.stamp()
        self.assertEqual(t.stampItems, [stamp])
        self.assertVectorsAlmostEqual(self.canvas.coords(stamp), coords)
        t.forward(300)
        self.assertVectorsAlmostEqual(self.canvas.coords(stamp), coords)

    def test_clearstamp(self):
        t = self.new_turtle()
        for i in range(9):
            t.circle(30, 40)
            t.stamp()
        stamps = t.stampItems[:]
        while stamps:
            self.assertEqual(t.stampItems, stamps)
            stamp = stamps.pop()
            t.clearstamp(stamp)
            self.assertNotIn(stamp, self.canvas.find_all())
        self.assertEqual(t.stampItems, [])

    def test_clearstamps(self):
        t = self.new_turtle()
        for i in range(9):
            t.circle(30, 40)
            t.stamp()
        stamps = t.stampItems[:]
        self.assertEqual(len(stamps), 9)
        t.clearstamps(2)
        self.assertEqual(t.stampItems, stamps[2:])
        t.clearstamps(-2)
        self.assertEqual(t.stampItems, stamps[2:-2])
        t.clearstamps()
        self.assertEqual(t.stampItems, [])
        self.assertFalse(set(stamps) & set(self.canvas.find_all()))

    def test_fill(self):
        t = self.new_turtle()
        t.color('blue')
        t.begin_fill()
        for i in range(3):
            t.forward(30)
            t.left(90)
        expected = [(0, 0), (30, 0), (30, 30), (0, 30)]
        self.assertEqual(len(t._fillpath), len(expected))
        for point, expected_point in zip(t._fillpath, expected):
            self.assertVectorsAlmostEqual(point, expected_point)
        item = t._fillitem
        t.end_fill()
        self.assertVectorsAlmostEqual(self.canvas.coords(item),
                                      [0, 0, 30, 0, 30, -30, 0, -30])
        self.assertEqual(self.canvas.itemcget(item, 'fill'), 'blue')

    def test_clone(self):
        t = self.new_turtle(shape='circle')
        t.color('light blue', 'purple')
        t.forward(30)
        clone = t.clone()
        self.assertEqual(self.screen.turtles(), [t, clone])
        self.assertEqual(clone.shape(), t.shape())
        self.assertEqual(clone.color(), t.color())
        self.assertEqual(clone.position(), t.position())
        self.assertNotEqual(clone.turtle._item, t.turtle._item)
        self.assertVectorsAlmostEqual(self.canvas.coords(clone.turtle._item),
                                      self.canvas.coords(t.turtle._item))
        clone.forward(30)
        self.assertVectorsAlmostEqual(t.position(), (30, 0))
        self.assertVectorsAlmostEqual(clone.position(), (60, 0))

    def test_circle(self):
        t = self.new_turtle()
        unit_circle = [0.0, 0.0, 0.5, -0.13397459621556132,
                       0.8660254037844386, -0.5, 1.0, -1,
                       0.8660254037844388, -1.5, 0.5, -1.8660254037844386,
                       0, -2.0, -0.5, -1.8660254037844388,
                       -0.8660254037844387, -1.5, -1, -1,
                       -0.8660254037844395, -0.5, -0.5, -0.13397459621556135,
                       0, 0]
        t.circle(1)
        self.assertVectorsAlmostEqual(self.canvas.coords(t.items[0]),
                                      unit_circle)
        t.clear()
        for upper_bound in range(8, 27, 6):
            t.circle(1, 90)
            self.assertVectorsAlmostEqual(self.canvas.coords(t.items[0]),
                                          unit_circle[:upper_bound])
        t.clear()
        t.circle(15, steps=3)
        expected = [0, 0, 12.990381056766632, -22.5,
                    -12.990381056766632, -22.5, 0, 0]
        self.assertVectorsAlmostEqual(self.canvas.coords(t.items[0]),
                                      expected)
        t.clear()
        t.circle(-15, steps=3)
        expected = [0, 0, 12.990381056766605, 22.5,
                    -12.990381056766562, 22.5, 0, 0]
        self.assertVectorsAlmostEqual(self.canvas.coords(t.items[0]),
                                      expected)
        t.clear()
        t.circle(15, steps=6)
        self.assertEqual(len(self.canvas.coords(t.items[0])), 6 * 2 + 2)

    def test_dot(self):
        t = self.new_turtle()
        t.penup()
        t.goto(30, 40)
        t.dot()
        dot = t.items[-2]
        self.assertEqual(self.canvas.coords(dot), [30.0, -40.0, 30.0, -40.0])
        self.assertEqual(float(self.canvas.itemcget(dot, 'width')), 5)
        self.assertEqual(self.canvas.itemcget(dot, 'fill'), 'black')
        t.dot(10, 'blue')
        dot = t.items[-2]
        self.assertEqual(self.canvas.coords(dot), [30.0, -40.0, 30.0, -40.0])
        self.assertEqual(float(self.canvas.itemcget(dot, 'width')), 10)
        self.assertEqual(self.canvas.itemcget(dot, 'fill'), 'blue')
        self.assertFalse(t.isdown())

    def test_write(self):
        t = self.new_turtle()
        t.penup()
        t.goto(30, 40)
        t.color('red')
        t.write('spam', align='center')
        item = t.items[-1]
        self.assertEqual(self.canvas.type(item), 'text')
        self.assertEqual(self.canvas.itemcget(item, 'text'), 'spam')
        self.assertEqual(self.canvas.itemcget(item, 'fill'), 'red')
        self.assertEqual(self.canvas.itemcget(item, 'anchor'), 's')
        self.assertEqual(self.canvas.coords(item), [29.0, -40.0])
        self.assertEqual(t.position(), (30, 40))
        t.write(42, align='right')
        item = t.items[-1]
        self.assertEqual(self.canvas.itemcget(item, 'text'), '42')
        self.assertEqual(self.canvas.itemcget(item, 'anchor'), 'se')

    def test_write_move(self):
        t = self.new_turtle()
        t.write('spam', move=True)
        item = t.items[-1]
        self.assertEqual(self.canvas.type(item), 'text')
        self.assertGreater(t.xcor(), 0)
        self.assertEqual(t.position(), (self.canvas.bbox(item)[2] - 1, 0))
        self.assertEqual(self.canvas.coords(t.currentLineItem),
                         [0.0, 0.0, t.xcor(), 0.0])

    def test_write_undo(self):
        t = self.new_turtle()
        t.write('spam', move=True)
        item = t.items[-1]
        t.undo()
        self.assertEqual(t.position(), (0, 0))
        self.assertNotIn(item, t.items)
        self.assertNotIn(item, self.canvas.find_all())

    def test_undo(self):
        t = self.new_turtle()
        t.forward(100)
        self.assertEqual(self.canvas.coords(t.currentLineItem),
                         [0.0, 0.0, 100.0, 0.0])
        t.undo()
        self.assertEqual(t.position(), (0, 0))
        self.assertEqual(self.canvas.coords(t.currentLineItem), [0.0] * 4)

    def test_pen(self):
        t = self.new_turtle()
        t.pencolor('red')
        t.pensize(5)
        t.forward(50)
        line = t.currentLineItem
        self.assertEqual(self.canvas.coords(line), [0.0, 0.0, 50.0, 0.0])
        self.assertEqual(self.canvas.itemcget(line, 'fill'), 'red')
        self.assertEqual(float(self.canvas.itemcget(line, 'width')), 5)
        t.penup()
        t.forward(50)
        self.assertEqual(self.canvas.coords(line), [0.0, 0.0, 50.0, 0.0])
        self.assertEqual(self.canvas.coords(t.currentLineItem), [0.0] * 4)
        t.pendown()
        t.pencolor('blue')
        t.forward(50)
        self.assertEqual(self.canvas.coords(t.currentLineItem),
                         [100.0, 0.0, 150.0, 0.0])
        self.assertEqual(self.canvas.itemcget(t.currentLineItem, 'fill'),
                         'blue')
        self.assertEqual(self.canvas.itemcget(line, 'fill'), 'red')

    def test_hideturtle(self):
        t = self.new_turtle()
        item = t.turtle._item
        coords = [0.0, 0.0, -9.0, -5.0, -7.0, 0.0, -9.0, 5.0]
        self.assertVectorsAlmostEqual(self.canvas.coords(item), coords)
        self.assertEqual(self.canvas.itemcget(item, 'fill'), 'black')
        t.hideturtle()
        self.assertEqual(self.canvas.coords(item), [0.0] * 6)
        self.assertEqual(self.canvas.itemcget(item, 'fill'), '')
        t.showturtle()
        self.assertVectorsAlmostEqual(self.canvas.coords(item), coords)
        self.assertEqual(self.canvas.itemcget(item, 'fill'), 'black')

    def test_image_shape(self):
        self.screen.register_shape(self.gif)
        image = str(self.screen._shapes[self.gif]._data)
        t = self.new_turtle(shape=self.gif)
        t.penup()
        t.goto(30, 40)
        item = t.turtle._item
        self.assertEqual(self.canvas.type(item), 'image')
        self.assertEqual(self.canvas.coords(item), [30.0, -40.0])
        self.assertEqual(self.canvas.itemcget(item, 'image'), image)
        stamp = t.stamp()
        t.goto(0, 0)
        self.assertEqual(self.canvas.coords(stamp), [30.0, -40.0])
        self.assertEqual(self.canvas.itemcget(stamp, 'image'), image)
        t.hideturtle()
        self.assertNotEqual(self.canvas.itemcget(item, 'image'), image)

    def test_compound_shape(self):
        shape = turtle.Shape('compound')
        shape.addcomponent(((0, 0), (10, 0), (10, 10)), 'red', 'blue')
        shape.addcomponent(((0, 0), (-10, 0), (-10, -10)), 'green')
        self.screen.register_shape('spam', shape)
        t = self.new_turtle(shape='spam')
        first, second = t.turtle._item
        self.assertEqual(self.canvas.itemcget(first, 'fill'), 'red')
        self.assertEqual(self.canvas.itemcget(first, 'outline'), 'blue')
        self.assertEqual(self.canvas.itemcget(second, 'fill'), 'green')
        self.assertEqual(self.canvas.itemcget(second, 'outline'), 'green')
        stamp = t.stamp()
        self.assertEqual(len(stamp), 2)
        t.forward(50)
        self.assertVectorsAlmostEqual(self.canvas.coords(first),
                                      [50, 0, 50, 10, 60, 10])
        self.assertVectorsAlmostEqual(self.canvas.coords(stamp[0]),
                                      [0, 0, 0, 10, 10, 10])
        t.clearstamp(stamp)
        self.assertFalse(set(stamp) & set(self.canvas.find_all()))

    def test_onclick(self):
        clicks = []
        t = self.new_turtle(shape='square')
        t.shapesize(3)
        self.map_window()
        t.onclick(lambda x, y: clicks.append((x, y)))
        self.click(10, 20)
        self.assertEqual(clicks, [(10, 20)])
        self.click(100, 100)
        self.assertEqual(clicks, [(10, 20)])
        t.onclick(None)
        self.click(10, 20)
        self.assertEqual(clicks, [(10, 20)])

    def test_onrelease(self):
        releases = []
        t = self.new_turtle(shape='square')
        t.shapesize(3)
        item = t.turtle._item
        self.map_window()
        t.onrelease(lambda x, y: releases.append((x, y)))
        self.assertTrue(self.canvas.tag_bind(item, '<Button1-ButtonRelease>'))
        self.drag(10, 20, 30, 40)
        self.assertEqual(releases, [(30, 40)])
        self.drag(100, 100, 110, 110)
        self.assertEqual(releases, [(30, 40)])
        t.onrelease(None)
        self.assertFalse(self.canvas.tag_bind(item, '<Button1-ButtonRelease>'))
        self.drag(10, 20, 30, 40)
        self.assertEqual(releases, [(30, 40)])

    def test_ondrag(self):
        drags = []
        t = self.new_turtle(shape='square')
        t.shapesize(3)
        item = t.turtle._item
        self.map_window()
        t.ondrag(lambda x, y: drags.append((x, y)))
        self.assertTrue(self.canvas.tag_bind(item, '<Button1-Motion>'))
        self.drag(10, 20, 30, 40)
        self.assertEqual(drags, [(30, 40)])
        self.drag(100, 100, 110, 110)
        self.assertEqual(drags, [(30, 40)])
        t.ondrag(None)
        self.assertFalse(self.canvas.tag_bind(item, '<Button1-Motion>'))
        self.drag(10, 20, 30, 40)
        self.assertEqual(drags, [(30, 40)])


if __name__ == '__main__':
    unittest.main()
