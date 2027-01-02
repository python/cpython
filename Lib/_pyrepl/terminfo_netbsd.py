"""Read terminal capabilities through NetBSD's libterminfo.

NetBSD keeps every terminal description in a single cdb(5) database,
/usr/share/misc/terminfo.cdb, rather than in the ncurses directory tree
that terminfo.py reads, so the capabilities are asked of libterminfo.
"""

import ctypes
import ctypes.util

# ti_getstr() returns (char *)-1 for a name it does not know.
_INVALID = ctypes.c_void_p(-1).value

_lib = None


def _load() -> ctypes.CDLL:
    global _lib
    if _lib is None:
        # PyDLL keeps the GIL: libterminfo builds the database path in a
        # static buffer.  Try the base system's name first, since
        # find_library() runs ldconfig or the compiler.
        try:
            lib = ctypes.PyDLL("libterminfo.so")
        except OSError:
            path = ctypes.util.find_library("terminfo")
            if path is None:
                raise
            lib = ctypes.PyDLL(path)
        lib.ti_setupterm.argtypes = (
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
        )
        lib.ti_setupterm.restype = ctypes.c_int
        lib.ti_getstr.argtypes = (ctypes.c_void_p, ctypes.c_char_p)
        lib.ti_getstr.restype = ctypes.c_void_p
        lib.del_curterm.argtypes = (ctypes.c_void_p,)
        lib.del_curterm.restype = ctypes.c_int
        _lib = lib
    return _lib


def read_terminfo(
    terminal_name: str, names: tuple[str, ...]
) -> dict[str, bytes]:
    """Return the string capabilities in `names` that the terminal has.

    Raise FileNotFoundError if libterminfo does not know the terminal.
    """
    lib = _load()
    term = ctypes.c_void_p()
    error = ctypes.c_int()
    # ti_setupterm() works on a TERMINAL of its own and leaves cur_term
    # alone.  With no file descriptor it does not look at a tty.
    if lib.ti_setupterm(
        ctypes.byref(term), terminal_name.encode("ascii"), -1,
        ctypes.byref(error),
    ) != 0:
        # For a generic or hard copy terminal it fails but leaves the
        # TERMINAL allocated.
        if term:
            lib.del_curterm(term)
        raise FileNotFoundError(
            f"terminal {terminal_name!r} not found by libterminfo"
        )
    try:
        capabilities = {}
        for name in names:
            value = lib.ti_getstr(term, name.encode("ascii"))
            if value and value != _INVALID:
                capabilities[name] = ctypes.string_at(value)
        return capabilities
    finally:
        lib.del_curterm(term)
