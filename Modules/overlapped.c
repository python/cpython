/*
 * Support for overlapped IO
 *
 * Some code borrowed from Modules/_winapi.c of CPython
 */

/* XXX check overflow and DWORD <-> Py_ssize_t conversions
   Check itemsize */

#ifndef Py_BUILD_CORE_BUILTIN
#  define Py_BUILD_CORE_MODULE 1
#endif

#include "Python.h"
#include "pycore_tuple.h"           // _PyTuple_FromPairSteal

#ifdef MS_WINDOWS
#  define WINDOWS_LEAN_AND_MEAN
#  include "internal/pycore_fileutils_windows.h"
#endif

#include <winsock2.h>
#include <ws2tcpip.h>
#include <mswsock.h>

#if defined(MS_WIN32) && !defined(MS_WIN64)
#  define F_POINTER "k"
#  define T_POINTER Py_T_ULONG
#else
#  define F_POINTER "K"
#  define T_POINTER Py_T_ULONGLONG
#endif

#define F_HANDLE F_POINTER
#define F_ULONG_PTR F_POINTER
#define F_DWORD "k"
#define F_BOOL "i"
#define F_UINT "I"

#define T_HANDLE T_POINTER

#ifndef HasOverlappedIoCompleted
#define HasOverlappedIoCompleted(lpOverlapped) (lpOverlapped)->Internal != STATUS_PENDING
#endif

/* Documented in
   https://learn.microsoft.com/windows/win32/winsock/winsock-ioctls
   but missing from older SDK and MinGW headers. */
#ifndef SIO_BASE_HANDLE
#define SIO_BASE_HANDLE _WSAIOR(IOC_WS2, 34)
#endif
#ifndef SIO_BSP_HANDLE_POLL
#define SIO_BSP_HANDLE_POLL _WSAIOR(IOC_WS2, 29)
#endif

/*
 * Socket readiness polling through the Winsock kernel driver (AFD).
 *
 * IOCTL_AFD_POLL is undocumented, but it is the interface behind WSAPoll()
 * and select() on Windows, and libuv, wepoll, mio and Trio rely on it.
 * Issued as an overlapped request on a handle to \Device\Afd, it completes
 * (and posts to the associated completion port) once any of the requested
 * events is pending on the socket.
 *
 * None of these definitions are in the Windows SDK.  They are the ones used
 * by libuv and wepoll:
 * - IOCTL_AFD_POLL, _AFD_CONTROL_CODE(AFD_POLL, METHOD_BUFFERED):
 *   https://github.com/libuv/libuv/blob/fee070d65da1b62af81f3bba0010efe4b5a8587f/src/win/winsock.h#L159-L175
 *   https://github.com/piscisaureus/wepoll/blob/0598a791bf9cbbf480793d778930fc635b044980/wepoll.c#L320
 * - AFD_POLL_* events:
 *   https://github.com/libuv/libuv/blob/fee070d65da1b62af81f3bba0010efe4b5a8587f/src/win/winsock.h#L116-L133
 *   https://github.com/piscisaureus/wepoll/blob/0598a791bf9cbbf480793d778930fc635b044980/wepoll.c#L273-L280
 * - AFD_POLL_HANDLE_INFO and AFD_POLL_INFO:
 *   https://github.com/libuv/libuv/blob/fee070d65da1b62af81f3bba0010efe4b5a8587f/include/uv/win.h#L206-L217
 *   https://github.com/piscisaureus/wepoll/blob/0598a791bf9cbbf480793d778930fc635b044980/wepoll.c#L282-L293
 */
#define IOCTL_AFD_POLL 0x00012024

#define AFD_POLL_RECEIVE           0x0001
#define AFD_POLL_SEND              0x0004
#define AFD_POLL_DISCONNECT        0x0008
#define AFD_POLL_ABORT             0x0010
#define AFD_POLL_LOCAL_CLOSE       0x0020
#define AFD_POLL_ACCEPT            0x0080
#define AFD_POLL_CONNECT_FAIL      0x0100

typedef struct {
    HANDLE Handle;
    ULONG Events;
    LONG Status;  /* NTSTATUS */
} AFD_POLL_HANDLE_INFO;

typedef struct {
    LARGE_INTEGER Timeout;
    ULONG NumberOfHandles;
    ULONG Exclusive;
    AFD_POLL_HANDLE_INFO Handles[1];
} AFD_POLL_INFO;

/*[python input]
class pointer_converter(CConverter):
    format_unit = '"F_POINTER"'

    def parse_arg(self, argname, displayname, *, limited_capi):
        return self.format_code("""
            {paramname} = PyLong_AsVoidPtr({argname});
            if (!{paramname} && PyErr_Occurred()) {{{{
                goto exit;
            }}}}
            """,
            argname=argname)

class OVERLAPPED_converter(pointer_converter):
    type = 'OVERLAPPED *'

class ULONG_PTR_converter(pointer_converter):
    type = 'ULONG_PTR'

    def parse_arg(self, argname, displayname, *, limited_capi):
        return self.format_code("""
            {paramname} = (uintptr_t)PyLong_AsVoidPtr({argname});
            if (!{paramname} && PyErr_Occurred()) {{{{
                goto exit;
            }}}}
            """,
            argname=argname)

[python start generated code]*/
/*[python end generated code: output=da39a3ee5e6b4b0d input=e3b1c126cba99725]*/

/*[clinic input]
module _overlapped
class _overlapped.Overlapped "OverlappedObject *" "&OverlappedType"
[clinic start generated code]*/
/*[clinic end generated code: output=da39a3ee5e6b4b0d input=92e5a799db35b96c]*/


enum {TYPE_NONE, TYPE_NOT_STARTED, TYPE_READ, TYPE_READINTO, TYPE_WRITE,
      TYPE_ACCEPT, TYPE_CONNECT, TYPE_DISCONNECT, TYPE_CONNECT_NAMED_PIPE,
      TYPE_WAIT_NAMED_PIPE_AND_CONNECT, TYPE_TRANSMIT_FILE, TYPE_READ_FROM,
      TYPE_WRITE_TO, TYPE_READ_FROM_INTO, TYPE_AFD_POLL};

typedef struct {
    PyObject_HEAD
    OVERLAPPED overlapped;
    /* For convenience, we store the file handle too */
    HANDLE handle;
    /* Error returned by last method call */
    DWORD error;
    /* Type of operation */
    DWORD type;
    union {
        /* Buffer allocated by us: TYPE_READ and TYPE_ACCEPT */
        PyObject *allocated_buffer;
        /* Buffer passed by the user: TYPE_WRITE, TYPE_WRITE_TO, and TYPE_READINTO */
        Py_buffer user_buffer;

        /* Data used for reading from a connectionless socket:
           TYPE_READ_FROM */
        struct {
            // A (buffer, (host, port)) tuple
            PyObject *result;
            // The actual read buffer
            PyObject *allocated_buffer;
            struct sockaddr_in6 address;
            int address_length;
        } read_from;

        /* Data used for reading from a connectionless socket:
           TYPE_READ_FROM_INTO */
        struct {
            // A (number of bytes read, (host, port)) tuple
            PyObject* result;
            /* Buffer passed by the user */
            Py_buffer user_buffer;
            struct sockaddr_in6 address;
            int address_length;
        } read_from_into;

        /* Input and output buffer of IOCTL_AFD_POLL: TYPE_AFD_POLL */
        AFD_POLL_INFO afd_poll;
    };
} OverlappedObject;

#define OverlappedObject_CAST(op)   ((OverlappedObject *)(op))


static inline void
steal_buffer(Py_buffer * dst, Py_buffer * src)
{
    memcpy(dst, src, sizeof(Py_buffer));
    memset(src, 0, sizeof(Py_buffer));
}

/*
 * Map Windows error codes to subclasses of OSError
 */

static PyObject *
SetFromWindowsErr(DWORD err)
{
    PyObject *exception_type;

    if (err == 0)
        err = GetLastError();
    switch (err) {
        case ERROR_CONNECTION_REFUSED:
            exception_type = PyExc_ConnectionRefusedError;
            break;
        case ERROR_CONNECTION_ABORTED:
            exception_type = PyExc_ConnectionAbortedError;
            break;
        default:
            exception_type = PyExc_OSError;
    }
    return PyErr_SetExcFromWindowsErr(exception_type, err);
}

/*
 * Some functions should be loaded at runtime
 */

static LPFN_ACCEPTEX Py_AcceptEx = NULL;
static LPFN_CONNECTEX Py_ConnectEx = NULL;
static LPFN_DISCONNECTEX Py_DisconnectEx = NULL;
static LPFN_TRANSMITFILE Py_TransmitFile = NULL;

#define GET_WSA_POINTER(s, x)                                           \
    (SOCKET_ERROR != WSAIoctl(s, SIO_GET_EXTENSION_FUNCTION_POINTER,    \
                              &Guid##x, sizeof(Guid##x), &Py_##x,       \
                              sizeof(Py_##x), &dwBytes, NULL, NULL))

static int
initialize_function_pointers(void)
{
    GUID GuidAcceptEx = WSAID_ACCEPTEX;
    GUID GuidConnectEx = WSAID_CONNECTEX;
    GUID GuidDisconnectEx = WSAID_DISCONNECTEX;
    GUID GuidTransmitFile = WSAID_TRANSMITFILE;
    SOCKET s;
    DWORD dwBytes;

    if (Py_AcceptEx != NULL &&
        Py_ConnectEx != NULL &&
        Py_DisconnectEx != NULL &&
        Py_TransmitFile != NULL)
    {
        // All function pointers are initialized already
        // by previous module import
        return 0;
    }

    s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) {
        SetFromWindowsErr(WSAGetLastError());
        return -1;
    }

    if (!GET_WSA_POINTER(s, AcceptEx) ||
        !GET_WSA_POINTER(s, ConnectEx) ||
        !GET_WSA_POINTER(s, DisconnectEx) ||
        !GET_WSA_POINTER(s, TransmitFile))
    {
        closesocket(s);
        SetFromWindowsErr(WSAGetLastError());
        return -1;
    }

    closesocket(s);
    return 0;
}

/*
 * Completion port stuff
 */

/*[clinic input]
_overlapped.CreateIoCompletionPort

    handle as FileHandle: HANDLE
    port as ExistingCompletionPort: HANDLE
    key as CompletionKey: ULONG_PTR
    concurrency as NumberOfConcurrentThreads: DWORD
    /

Create a completion port or register a handle with a port.
[clinic start generated code]*/

static PyObject *
_overlapped_CreateIoCompletionPort_impl(PyObject *module, HANDLE FileHandle,
                                        HANDLE ExistingCompletionPort,
                                        ULONG_PTR CompletionKey,
                                        DWORD NumberOfConcurrentThreads)
/*[clinic end generated code: output=24ede2b0f05e5433 input=847bae4d0efe1976]*/
{
    HANDLE ret;

    Py_BEGIN_ALLOW_THREADS
    ret = CreateIoCompletionPort(FileHandle, ExistingCompletionPort,
                                 CompletionKey, NumberOfConcurrentThreads);
    Py_END_ALLOW_THREADS

    if (ret == NULL)
        return SetFromWindowsErr(0);
    return Py_BuildValue(F_HANDLE, ret);
}

/*[clinic input]
_overlapped.GetQueuedCompletionStatus

    port as CompletionPort: HANDLE
    msecs as Milliseconds: DWORD
    /

Get a message from completion port.

Wait for up to msecs milliseconds.
[clinic start generated code]*/

static PyObject *
_overlapped_GetQueuedCompletionStatus_impl(PyObject *module,
                                           HANDLE CompletionPort,
                                           DWORD Milliseconds)
/*[clinic end generated code: output=68314171628dddb7 input=94a042d14c4f6410]*/
{
    DWORD NumberOfBytes = 0;
    ULONG_PTR CompletionKey = 0;
    OVERLAPPED *Overlapped = NULL;
    DWORD err;
    BOOL ret;

    Py_BEGIN_ALLOW_THREADS
    ret = GetQueuedCompletionStatus(CompletionPort, &NumberOfBytes,
                                    &CompletionKey, &Overlapped, Milliseconds);
    Py_END_ALLOW_THREADS

    err = ret ? ERROR_SUCCESS : GetLastError();
    if (Overlapped == NULL) {
        if (err == WAIT_TIMEOUT)
            Py_RETURN_NONE;
        else
            return SetFromWindowsErr(err);
    }
    return Py_BuildValue(F_DWORD F_DWORD F_ULONG_PTR F_POINTER,
                         err, NumberOfBytes, CompletionKey, Overlapped);
}

#define GQCS_EX_MAX_ENTRIES 256

/* Batched form of GetQueuedCompletionStatus(): one syscall per call instead
 * of one per completion, which benefits every IOCP operation, not just
 * add_reader()/add_writer()'s AFD polls.  Returns a (possibly empty) list
 * of (transferred, key, address) triples; unlike the single-status
 * function, there is no reliable per-entry error code to report (Windows
 * does not provide one through this API), so callers that need one
 * (Overlapped.getresult(), AFDPoller.take_completion()) determine it
 * themselves from the handle they already have, rather than being told it
 * here. */
static PyObject *
overlapped_GetQueuedCompletionStatusEx(PyObject *module, PyObject *args)
{
    HANDLE CompletionPort;
    DWORD Milliseconds;
    if (!PyArg_ParseTuple(args, F_HANDLE F_DWORD,
                          &CompletionPort, &Milliseconds)) {
        return NULL;
    }

    OVERLAPPED_ENTRY entries[GQCS_EX_MAX_ENTRIES];
    ULONG count = 0;
    BOOL ret;
    Py_BEGIN_ALLOW_THREADS
    ret = GetQueuedCompletionStatusEx(CompletionPort, entries,
                                      GQCS_EX_MAX_ENTRIES, &count,
                                      Milliseconds, FALSE);
    Py_END_ALLOW_THREADS

    if (!ret) {
        DWORD err = GetLastError();
        if (err == WAIT_TIMEOUT) {
            return PyList_New(0);
        }
        return SetFromWindowsErr(err);
    }

    PyObject *result = PyList_New(count);
    if (result == NULL) {
        return NULL;
    }
    for (ULONG i = 0; i < count; i++) {
        PyObject *item = Py_BuildValue(F_DWORD F_ULONG_PTR F_POINTER,
                                       entries[i].dwNumberOfBytesTransferred,
                                       entries[i].lpCompletionKey,
                                       entries[i].lpOverlapped);
        if (item == NULL) {
            Py_DECREF(result);
            return NULL;
        }
        PyList_SET_ITEM(result, i, item);
    }
    return result;
}

/*[clinic input]
_overlapped.PostQueuedCompletionStatus

    port as CompletionPort: HANDLE
    bytes as NumberOfBytes: DWORD
    key as CompletionKey: ULONG_PTR
    address as Overlapped: OVERLAPPED
    /

Post a message to completion port.
[clinic start generated code]*/

static PyObject *
_overlapped_PostQueuedCompletionStatus_impl(PyObject *module,
                                            HANDLE CompletionPort,
                                            DWORD NumberOfBytes,
                                            ULONG_PTR CompletionKey,
                                            OVERLAPPED *Overlapped)
/*[clinic end generated code: output=93e73f2933a43e9e input=e936202d87937aca]*/
{
    BOOL ret;

    Py_BEGIN_ALLOW_THREADS
    ret = PostQueuedCompletionStatus(CompletionPort, NumberOfBytes,
                                     CompletionKey, Overlapped);
    Py_END_ALLOW_THREADS

    if (!ret)
        return SetFromWindowsErr(0);
    Py_RETURN_NONE;
}

/*
 * Wait for a handle
 */

struct PostCallbackData {
    HANDLE CompletionPort;
    LPOVERLAPPED Overlapped;
};

static VOID CALLBACK
PostToQueueCallback(PVOID lpParameter, BOOLEAN TimerOrWaitFired)
{
    struct PostCallbackData *p = (struct PostCallbackData*) lpParameter;

    PostQueuedCompletionStatus(p->CompletionPort, TimerOrWaitFired,
                               0, p->Overlapped);
    /* ignore possible error! */
    PyMem_RawFree(p);
}

/*[clinic input]
_overlapped.RegisterWaitWithQueue

    Object: HANDLE
    CompletionPort: HANDLE
    Overlapped: OVERLAPPED
    Timeout as Milliseconds: DWORD
    /

Register wait for Object; when complete CompletionPort is notified.
[clinic start generated code]*/

static PyObject *
_overlapped_RegisterWaitWithQueue_impl(PyObject *module, HANDLE Object,
                                       HANDLE CompletionPort,
                                       OVERLAPPED *Overlapped,
                                       DWORD Milliseconds)
/*[clinic end generated code: output=c2ace732e447fe45 input=2dd4efee44abe8ee]*/
{
#ifndef MS_WINDOWS_DESKTOP
    return NULL;
#else
    HANDLE NewWaitObject;
    struct PostCallbackData data = {CompletionPort, Overlapped}, *pdata;

    /* Use PyMem_RawMalloc() rather than PyMem_Malloc(), since
       PostToQueueCallback() will call PyMem_Free() from a new C thread
       which doesn't hold the GIL. */
    pdata = PyMem_RawMalloc(sizeof(struct PostCallbackData));
    if (pdata == NULL)
        return SetFromWindowsErr(0);

    *pdata = data;

    if (!RegisterWaitForSingleObject(
            &NewWaitObject, Object, PostToQueueCallback, pdata, Milliseconds,
            WT_EXECUTEINWAITTHREAD | WT_EXECUTEONLYONCE))
    {
        SetFromWindowsErr(0);
        PyMem_RawFree(pdata);
        return NULL;
    }

    return Py_BuildValue(F_HANDLE, NewWaitObject);
#endif
}

/*[clinic input]
_overlapped.UnregisterWait

    WaitHandle: HANDLE
    /

Unregister wait handle.
[clinic start generated code]*/

static PyObject *
_overlapped_UnregisterWait_impl(PyObject *module, HANDLE WaitHandle)
/*[clinic end generated code: output=ec90cd955a9a617d input=a56709544cb2df0f]*/
{
#ifndef MS_WINDOWS_DESKTOP
    Py_RETURN_NONE;
#else
    BOOL ret;

    Py_BEGIN_ALLOW_THREADS
    ret = UnregisterWait(WaitHandle);
    Py_END_ALLOW_THREADS

    if (!ret)
        return SetFromWindowsErr(0);
    Py_RETURN_NONE;
#endif
}

/*[clinic input]
_overlapped.UnregisterWaitEx

    WaitHandle: HANDLE
    Event: HANDLE
    /

Unregister wait handle.
[clinic start generated code]*/

static PyObject *
_overlapped_UnregisterWaitEx_impl(PyObject *module, HANDLE WaitHandle,
                                  HANDLE Event)
/*[clinic end generated code: output=2e3d84c1d5f65b92 input=953cddc1de50fab9]*/
{
#ifndef MS_WINDOWS_DESKTOP
    Py_RETURN_NONE;
#else
    BOOL ret;

    Py_BEGIN_ALLOW_THREADS
    ret = UnregisterWaitEx(WaitHandle, Event);
    Py_END_ALLOW_THREADS

    if (!ret)
        return SetFromWindowsErr(0);
    Py_RETURN_NONE;
#endif
}

/*
 * Event functions -- currently only used by tests
 */

/*[clinic input]
_overlapped.CreateEvent

    EventAttributes: object
    ManualReset: BOOL
    InitialState: BOOL
    Name: Py_UNICODE(accept={str, NoneType})
    /

Create an event.

EventAttributes must be None.
[clinic start generated code]*/

static PyObject *
_overlapped_CreateEvent_impl(PyObject *module, PyObject *EventAttributes,
                             BOOL ManualReset, BOOL InitialState,
                             const wchar_t *Name)
/*[clinic end generated code: output=b17ddc5fd506972d input=dbc36ae14375ba24]*/
{
    HANDLE Event;

    if (EventAttributes != Py_None) {
        PyErr_SetString(PyExc_ValueError, "EventAttributes must be None");
        return NULL;
    }

    Py_BEGIN_ALLOW_THREADS
    Event = CreateEventW(NULL, ManualReset, InitialState, Name);
    Py_END_ALLOW_THREADS

    if (Event == NULL)
        return SetFromWindowsErr(0);
    return Py_BuildValue(F_HANDLE, Event);
}

/*[clinic input]
_overlapped.SetEvent

    Handle: HANDLE
    /

Set event.
[clinic start generated code]*/

static PyObject *
_overlapped_SetEvent_impl(PyObject *module, HANDLE Handle)
/*[clinic end generated code: output=5b8d974216b0e569 input=d8b0d26eb7391e80]*/
{
    BOOL ret;

    Py_BEGIN_ALLOW_THREADS
    ret = SetEvent(Handle);
    Py_END_ALLOW_THREADS

    if (!ret)
        return SetFromWindowsErr(0);
    Py_RETURN_NONE;
}

/*[clinic input]
_overlapped.ResetEvent

    Handle: HANDLE
    /

Reset event.
[clinic start generated code]*/

static PyObject *
_overlapped_ResetEvent_impl(PyObject *module, HANDLE Handle)
/*[clinic end generated code: output=066537a8405cddb2 input=d4e089c9ba84ff2f]*/
{
    BOOL ret;

    Py_BEGIN_ALLOW_THREADS
    ret = ResetEvent(Handle);
    Py_END_ALLOW_THREADS

    if (!ret)
        return SetFromWindowsErr(0);
    Py_RETURN_NONE;
}

/*
 * Bind socket handle to local port without doing slow getaddrinfo()
 */

/*[clinic input]
_overlapped.BindLocal

    handle as Socket: HANDLE
    family as Family: int
    /

Bind a socket handle to an arbitrary local port.

family should be AF_INET or AF_INET6.
[clinic start generated code]*/

static PyObject *
_overlapped_BindLocal_impl(PyObject *module, HANDLE Socket, int Family)
/*[clinic end generated code: output=edb93862697aed9c input=a0e7b5c2f541170c]*/
{
    BOOL ret;

    if (Family == AF_INET) {
        struct sockaddr_in addr;
        memset(&addr, 0, sizeof(addr));
        addr.sin_family = AF_INET;
        addr.sin_port = 0;
        addr.sin_addr.S_un.S_addr = INADDR_ANY;
        ret = bind((SOCKET)Socket, (SOCKADDR*)&addr, sizeof(addr))
                != SOCKET_ERROR;
    } else if (Family == AF_INET6) {
        struct sockaddr_in6 addr;
        memset(&addr, 0, sizeof(addr));
        addr.sin6_family = AF_INET6;
        addr.sin6_port = 0;
        addr.sin6_addr = in6addr_any;
        ret = bind((SOCKET)Socket, (SOCKADDR*)&addr, sizeof(addr))
                != SOCKET_ERROR;
    } else {
        PyErr_SetString(PyExc_ValueError, "Only AF_INET and AF_INET6 families are supported");
        return NULL;
    }

    if (!ret)
        return SetFromWindowsErr(WSAGetLastError());
    Py_RETURN_NONE;
}

/*
 * Windows equivalent of os.strerror() -- compare _ctypes/callproc.c
 */

/*[clinic input]
_overlapped.FormatMessage

    error_code as code: DWORD
    /

Return error message for an error code.
[clinic start generated code]*/

static PyObject *
_overlapped_FormatMessage_impl(PyObject *module, DWORD code)
/*[clinic end generated code: output=02c964ff22407c6b input=644bb5b80326179e]*/
{
    DWORD n;
    WCHAR *lpMsgBuf;
    PyObject *res;

    n = FormatMessageW(FORMAT_MESSAGE_ALLOCATE_BUFFER |
                       FORMAT_MESSAGE_FROM_SYSTEM |
                       FORMAT_MESSAGE_IGNORE_INSERTS,
                       NULL,
                       code,
                       MAKELANGID(LANG_NEUTRAL, SUBLANG_DEFAULT),
                       (LPWSTR) &lpMsgBuf,
                       0,
                       NULL);
    if (n) {
        while (iswspace(lpMsgBuf[n-1]))
            --n;
        res = PyUnicode_FromWideChar(lpMsgBuf, n);
    } else {
        res = PyUnicode_FromFormat("unknown error code %u", code);
    }
    LocalFree(lpMsgBuf);
    return res;
}


/*
 * Mark operation as completed - used when reading produces ERROR_BROKEN_PIPE
 */

static inline void
mark_as_completed(OVERLAPPED *ov)
{
    ov->Internal = 0;
    if (ov->hEvent != NULL)
        SetEvent(ov->hEvent);
}

/*
 * A Python object wrapping an OVERLAPPED structure and other useful data
 * for overlapped I/O
 */

/*[clinic input]
@classmethod
_overlapped.Overlapped.__new__

    event: HANDLE(c_default='INVALID_HANDLE_VALUE') = _overlapped.INVALID_HANDLE_VALUE

OVERLAPPED structure wrapper.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_impl(PyTypeObject *type, HANDLE event)
/*[clinic end generated code: output=6da60504a18eb421 input=26b8a7429e629e95]*/
{
    OverlappedObject *self;

    if (event == INVALID_HANDLE_VALUE) {
        event = CreateEvent(NULL, TRUE, FALSE, NULL);
        if (event == NULL)
            return SetFromWindowsErr(0);
    }

    self = PyObject_New(OverlappedObject, type);
    if (self == NULL) {
        if (event != NULL)
            CloseHandle(event);
        return NULL;
    }

    self->handle = NULL;
    self->error = 0;
    self->type = TYPE_NONE;
    self->allocated_buffer = NULL;
    memset(&self->overlapped, 0, sizeof(OVERLAPPED));
    memset(&self->user_buffer, 0, sizeof(Py_buffer));
    if (event)
        self->overlapped.hEvent = event;
    return (PyObject *)self;
}


/* Note (bpo-32710): OverlappedType.tp_clear is not defined to not release
 * buffers while overlapped are still running, to prevent a crash.
 *
 * Note (gh-111178): Since OverlappedType.tp_clear is not used, we do not
 * need to prevent an undefined behaviour by changing the type of 'self'.
 * To avoid suppressing unused return values, we however make this function
 * return nothing instead of 0, as we never use it.
 */
static void
Overlapped_clear(OverlappedObject *self)
{
    switch (self->type) {
        case TYPE_READ:
        case TYPE_ACCEPT: {
            Py_CLEAR(self->allocated_buffer);
            break;
        }
        case TYPE_READ_FROM: {
            // An initial call to WSARecvFrom will only allocate the buffer.
            // The result tuple of (message, address) is only
            // allocated _after_ a message has been received.
            if(self->read_from.result) {
                // We've received a message, free the result tuple.
                Py_CLEAR(self->read_from.result);
            }
            if(self->read_from.allocated_buffer) {
                Py_CLEAR(self->read_from.allocated_buffer);
            }
            break;
        }
        case TYPE_READ_FROM_INTO: {
            if (self->read_from_into.result) {
                // We've received a message, free the result tuple.
                Py_CLEAR(self->read_from_into.result);
            }
            if (self->read_from_into.user_buffer.obj) {
                PyBuffer_Release(&self->read_from_into.user_buffer);
            }
            break;
        }
        case TYPE_WRITE:
        case TYPE_WRITE_TO:
        case TYPE_READINTO: {
            if (self->user_buffer.obj) {
                PyBuffer_Release(&self->user_buffer);
            }
            break;
        }
    }
    self->type = TYPE_NOT_STARTED;
}

static void
Overlapped_dealloc(PyObject *op)
{
    DWORD bytes;
    DWORD olderr = GetLastError();
    BOOL wait = FALSE;
    BOOL ret;
    OverlappedObject *self = OverlappedObject_CAST(op);

    if (!HasOverlappedIoCompleted(&self->overlapped) &&
        self->type != TYPE_NOT_STARTED)
    {
        // NOTE: We should not get here, if we do then something is wrong in
        // the IocpProactor or ProactorEventLoop. Since everything uses IOCP if
        // the overlapped IO hasn't completed yet then we should not be
        // deallocating!
        //
        // The problem is likely that this OverlappedObject was removed from
        // the IocpProactor._cache before it was complete. The _cache holds a
        // reference while IO is pending so that it does not get deallocated
        // while the kernel has retained the OVERLAPPED structure.
        //
        // CancelIoEx (likely called from self.cancel()) may have successfully
        // completed, but the OVERLAPPED is still in use until either
        // HasOverlappedIoCompleted() is true or GetQueuedCompletionStatus has
        // returned this OVERLAPPED object.
        //
        // NOTE: Waiting when IOCP is in use can hang indefinitely, but this
        // CancelIoEx is superfluous in that self.cancel() was already called,
        // so I've only ever seen this return FALSE with GLE=ERROR_NOT_FOUND
        Py_BEGIN_ALLOW_THREADS
        if (CancelIoEx(self->handle, &self->overlapped))
            wait = TRUE;

        ret = GetOverlappedResult(self->handle, &self->overlapped,
                                  &bytes, wait);
        Py_END_ALLOW_THREADS

        switch (ret ? ERROR_SUCCESS : GetLastError()) {
            case ERROR_SUCCESS:
            case ERROR_NOT_FOUND:
            case ERROR_OPERATION_ABORTED:
                break;
            default:
                PyErr_Format(
                    PyExc_RuntimeError,
                    "%R still has pending operation at "
                    "deallocation, the process may crash", self);
                PyErr_FormatUnraisable("Exception ignored while deallocating "
                                       "overlapped operation %R", self);
        }
    }

    if (self->overlapped.hEvent != NULL) {
        CloseHandle(self->overlapped.hEvent);
    }

    Overlapped_clear(self);
    SetLastError(olderr);

    PyTypeObject *tp = Py_TYPE(self);
    PyObject_Free(self);
    Py_DECREF(tp);
}


/* Convert IPv4 sockaddr to a Python str. */

static PyObject *
make_ipv4_addr(const struct sockaddr_in *addr)
{
        char buf[INET_ADDRSTRLEN];
        if (inet_ntop(AF_INET, &addr->sin_addr, buf, sizeof(buf)) == NULL) {
                PyErr_SetFromErrno(PyExc_OSError);
                return NULL;
        }
        return PyUnicode_FromString(buf);
}

/* Convert IPv6 sockaddr to a Python str. */

static PyObject *
make_ipv6_addr(const struct sockaddr_in6 *addr)
{
        char buf[INET6_ADDRSTRLEN];
        if (inet_ntop(AF_INET6, &addr->sin6_addr, buf, sizeof(buf)) == NULL) {
                PyErr_SetFromErrno(PyExc_OSError);
                return NULL;
        }
        return PyUnicode_FromString(buf);
}

static PyObject*
unparse_address(LPSOCKADDR Address, DWORD Length)
{
        /* The function is adopted from mocketmodule.c makesockaddr()*/

    switch(Address->sa_family) {
        case AF_INET: {
            const struct sockaddr_in *a = (const struct sockaddr_in *)Address;
            PyObject *addrobj = make_ipv4_addr(a);
            PyObject *ret = NULL;
            if (addrobj) {
                ret = Py_BuildValue("Oi", addrobj, ntohs(a->sin_port));
                Py_DECREF(addrobj);
            }
            return ret;
        }
        case AF_INET6: {
            const struct sockaddr_in6 *a = (const struct sockaddr_in6 *)Address;
            PyObject *addrobj = make_ipv6_addr(a);
            PyObject *ret = NULL;
            if (addrobj) {
                ret = Py_BuildValue("OiII",
                                    addrobj,
                                    ntohs(a->sin6_port),
                                    ntohl(a->sin6_flowinfo),
                                    a->sin6_scope_id);
                Py_DECREF(addrobj);
            }
            return ret;
        }
        default: {
            PyErr_SetString(PyExc_ValueError, "recvfrom returned unsupported address family");
            return NULL;
        }
    }
}

/*[clinic input]
_overlapped.Overlapped.cancel

Cancel overlapped operation.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_cancel_impl(OverlappedObject *self)
/*[clinic end generated code: output=54ad7aeece89901c input=80eb67c7b57dbcf1]*/
{
    BOOL ret = TRUE;

    if (self->type == TYPE_NOT_STARTED
        || self->type == TYPE_WAIT_NAMED_PIPE_AND_CONNECT)
        Py_RETURN_NONE;

    if (!HasOverlappedIoCompleted(&self->overlapped)) {
        Py_BEGIN_ALLOW_THREADS
        ret = CancelIoEx(self->handle, &self->overlapped);
        Py_END_ALLOW_THREADS
    }

    /* CancelIoEx returns ERROR_NOT_FOUND if the I/O completed in-between */
    if (!ret && GetLastError() != ERROR_NOT_FOUND)
        return SetFromWindowsErr(0);
    Py_RETURN_NONE;
}

/*[clinic input]
_overlapped.Overlapped.getresult

    wait: BOOL(c_default='FALSE') = False
    /

Retrieve result of operation.

If wait is true then it blocks until the operation is finished.  If
wait is false and the operation is still pending then an error is
raised.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_getresult_impl(OverlappedObject *self, BOOL wait)
/*[clinic end generated code: output=8c9bd04d08994f6c input=852fbd817cbd2b3d]*/
{
    DWORD transferred = 0;
    BOOL ret;
    DWORD err;
    PyObject *addr;
    PyObject *transferred_obj;

    if (self->type == TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation not yet attempted");
        return NULL;
    }

    if (self->type == TYPE_NOT_STARTED) {
        PyErr_SetString(PyExc_ValueError, "operation failed to start");
        return NULL;
    }

    Py_BEGIN_ALLOW_THREADS
    ret = GetOverlappedResult(self->handle, &self->overlapped, &transferred,
                              wait);
    Py_END_ALLOW_THREADS

    self->error = err = ret ? ERROR_SUCCESS : GetLastError();
    switch (err) {
        case ERROR_SUCCESS:
        case ERROR_MORE_DATA:
            break;
        case ERROR_BROKEN_PIPE:
            if (self->type == TYPE_READ || self->type == TYPE_READINTO) {
                break;
            }
            else if (self->type == TYPE_READ_FROM &&
                     (self->read_from.result != NULL ||
                      self->read_from.allocated_buffer != NULL))
            {
                break;
            }
            else if (self->type == TYPE_READ_FROM_INTO &&
                     self->read_from_into.result != NULL)
            {
                break;
            }
            _Py_FALLTHROUGH;
        default:
            return SetFromWindowsErr(err);
    }

    switch (self->type) {
        case TYPE_READ:
            assert(PyBytes_CheckExact(self->allocated_buffer));
            if (transferred != PyBytes_GET_SIZE(self->allocated_buffer) &&
                _PyBytes_Resize(&self->allocated_buffer, transferred))
                return NULL;

            return Py_NewRef(self->allocated_buffer);
        case TYPE_READ_FROM:
            assert(PyBytes_CheckExact(self->read_from.allocated_buffer));

            if (transferred != PyBytes_GET_SIZE(
                    self->read_from.allocated_buffer) &&
                _PyBytes_Resize(&self->read_from.allocated_buffer, transferred))
            {
                return NULL;
            }

            // unparse the address
            addr = unparse_address((SOCKADDR*)&self->read_from.address,
                                   self->read_from.address_length);

            if (addr == NULL) {
                return NULL;
            }

            // The result is a two item tuple: (message, address)
            self->read_from.result = _PyTuple_FromPairSteal(
                Py_NewRef(self->read_from.allocated_buffer), addr);
            if (self->read_from.result == NULL) {
                return NULL;
            }

            return Py_NewRef(self->read_from.result);
        case TYPE_READ_FROM_INTO:
            // unparse the address
            addr = unparse_address((SOCKADDR*)&self->read_from_into.address,
                self->read_from_into.address_length);

            if (addr == NULL) {
                return NULL;
            }

            transferred_obj = PyLong_FromUnsignedLong((unsigned long)transferred);
            if (transferred_obj == NULL) {
                Py_DECREF(addr);
                return NULL;
            }

            // The result is a two item tuple: (number of bytes read, address)
            self->read_from_into.result = _PyTuple_FromPairSteal(
                transferred_obj, addr);
            if (self->read_from_into.result == NULL) {
                return NULL;
            }

            return Py_NewRef(self->read_from_into.result);
        case TYPE_AFD_POLL:
            if (self->afd_poll.NumberOfHandles < 1) {
                return PyLong_FromLong(0);
            }
            return PyLong_FromUnsignedLong(self->afd_poll.Handles[0].Events);
        default:
            return PyLong_FromUnsignedLong((unsigned long) transferred);
    }
}

static PyObject *
do_ReadFile(OverlappedObject *self, HANDLE handle,
            char *bufstart, DWORD buflen)
{
    DWORD nread;
    int ret;
    DWORD err;

    Py_BEGIN_ALLOW_THREADS
    ret = ReadFile(handle, bufstart, buflen, &nread,
                   &self->overlapped);
    Py_END_ALLOW_THREADS

    self->error = err = ret ? ERROR_SUCCESS : GetLastError();
    switch (err) {
        case ERROR_BROKEN_PIPE:
            mark_as_completed(&self->overlapped);
            return SetFromWindowsErr(err);
        case ERROR_SUCCESS:
        case ERROR_MORE_DATA:
        case ERROR_IO_PENDING:
            Py_RETURN_NONE;
        default:
            Overlapped_clear(self);
            return SetFromWindowsErr(err);
    }
}

/*[clinic input]
_overlapped.Overlapped.ReadFile

    handle: HANDLE
    size: DWORD
    /

Start overlapped read.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_ReadFile_impl(OverlappedObject *self, HANDLE handle,
                                     DWORD size)
/*[clinic end generated code: output=4c8557e16941e4ae input=98c495baa0342425]*/
{
    PyObject *buf;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

#if SIZEOF_SIZE_T <= SIZEOF_LONG
    size = Py_MIN(size, (DWORD)PY_SSIZE_T_MAX);
#endif
    buf = PyBytes_FromStringAndSize(NULL, Py_MAX(size, 1));
    if (buf == NULL)
        return NULL;

    self->type = TYPE_READ;
    self->handle = handle;
    self->allocated_buffer = buf;

    return do_ReadFile(self, handle, PyBytes_AS_STRING(buf), size);
}

/*[clinic input]
_overlapped.Overlapped.ReadFileInto

    handle: HANDLE
    buf as bufobj: Py_buffer
    /

Start overlapped receive.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_ReadFileInto_impl(OverlappedObject *self,
                                         HANDLE handle, Py_buffer *bufobj)
/*[clinic end generated code: output=8754744506023071 input=4f037ba09939e32d]*/
{
    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

#if SIZEOF_SIZE_T > SIZEOF_LONG
    if (bufobj->len > (Py_ssize_t)ULONG_MAX) {
        PyErr_SetString(PyExc_ValueError, "buffer too large");
        return NULL;
    }
#endif
    steal_buffer(&self->user_buffer, bufobj);

    self->type = TYPE_READINTO;
    self->handle = handle;

    return do_ReadFile(self, handle, self->user_buffer.buf,
                       (DWORD)self->user_buffer.len);
}

static PyObject *
do_WSARecv(OverlappedObject *self, HANDLE handle,
           char *bufstart, DWORD buflen, DWORD flags)
{
    DWORD nread;
    WSABUF wsabuf;
    int ret;
    DWORD err;

    wsabuf.buf = bufstart;
    wsabuf.len = buflen;

    Py_BEGIN_ALLOW_THREADS
    ret = WSARecv((SOCKET)handle, &wsabuf, 1, &nread, &flags,
                  &self->overlapped, NULL);
    Py_END_ALLOW_THREADS

    self->error = err = (ret < 0 ? WSAGetLastError() : ERROR_SUCCESS);
    switch (err) {
        case ERROR_BROKEN_PIPE:
            mark_as_completed(&self->overlapped);
            return SetFromWindowsErr(err);
        case ERROR_SUCCESS:
        case ERROR_MORE_DATA:
        case ERROR_IO_PENDING:
            Py_RETURN_NONE;
        default:
            Overlapped_clear(self);
            return SetFromWindowsErr(err);
    }
}


/*[clinic input]
_overlapped.Overlapped.WSARecv

    handle: HANDLE
    size: DWORD
    flags: DWORD = 0
    /

Start overlapped receive.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_WSARecv_impl(OverlappedObject *self, HANDLE handle,
                                    DWORD size, DWORD flags)
/*[clinic end generated code: output=3a5e9c61ff040906 input=8c04e506cc3d741a]*/
{
    PyObject *buf;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

#if SIZEOF_SIZE_T <= SIZEOF_LONG
    size = Py_MIN(size, (DWORD)PY_SSIZE_T_MAX);
#endif
    buf = PyBytes_FromStringAndSize(NULL, Py_MAX(size, 1));
    if (buf == NULL)
        return NULL;

    self->type = TYPE_READ;
    self->handle = handle;
    self->allocated_buffer = buf;

    return do_WSARecv(self, handle, PyBytes_AS_STRING(buf), size, flags);
}

/*[clinic input]
_overlapped.Overlapped.WSARecvInto

    handle: HANDLE
    buf as bufobj: Py_buffer
    flags: DWORD
    /

Start overlapped receive.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_WSARecvInto_impl(OverlappedObject *self,
                                        HANDLE handle, Py_buffer *bufobj,
                                        DWORD flags)
/*[clinic end generated code: output=59ae7688786cf86b input=73e7fa00db633edd]*/
{
    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

#if SIZEOF_SIZE_T > SIZEOF_LONG
    if (bufobj->len > (Py_ssize_t)ULONG_MAX) {
        PyErr_SetString(PyExc_ValueError, "buffer too large");
        return NULL;
    }
#endif
    steal_buffer(&self->user_buffer, bufobj);

    self->type = TYPE_READINTO;
    self->handle = handle;

    return do_WSARecv(self, handle, self->user_buffer.buf,
                      (DWORD)self->user_buffer.len, flags);
}

/*[clinic input]
_overlapped.Overlapped.WriteFile

    handle: HANDLE
    buf as bufobj: Py_buffer
    /

Start overlapped write.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_WriteFile_impl(OverlappedObject *self, HANDLE handle,
                                      Py_buffer *bufobj)
/*[clinic end generated code: output=fa5d5880a1bf04b1 input=ac54424c362abfc1]*/
{
    DWORD written;
    BOOL ret;
    DWORD err;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

#if SIZEOF_SIZE_T > SIZEOF_LONG
    if (bufobj->len > (Py_ssize_t)ULONG_MAX) {
        PyErr_SetString(PyExc_ValueError, "buffer too large");
        return NULL;
    }
#endif
    steal_buffer(&self->user_buffer, bufobj);

    self->type = TYPE_WRITE;
    self->handle = handle;

    Py_BEGIN_ALLOW_THREADS
    ret = WriteFile(handle, self->user_buffer.buf,
                    (DWORD)self->user_buffer.len,
                    &written, &self->overlapped);
    Py_END_ALLOW_THREADS

    self->error = err = ret ? ERROR_SUCCESS : GetLastError();
    switch (err) {
        case ERROR_SUCCESS:
        case ERROR_IO_PENDING:
            Py_RETURN_NONE;
        default:
            Overlapped_clear(self);
            return SetFromWindowsErr(err);
    }
}

/*[clinic input]
_overlapped.Overlapped.WSASend

    handle: HANDLE
    buf as bufobj: Py_buffer
    flags: DWORD
    /

Start overlapped send.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_WSASend_impl(OverlappedObject *self, HANDLE handle,
                                    Py_buffer *bufobj, DWORD flags)
/*[clinic end generated code: output=3baaa6e1f7fe229e input=c4167420ba2f93d8]*/
{
    DWORD written;
    WSABUF wsabuf;
    int ret;
    DWORD err;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

#if SIZEOF_SIZE_T > SIZEOF_LONG
    if (bufobj->len > (Py_ssize_t)ULONG_MAX) {
        PyErr_SetString(PyExc_ValueError, "buffer too large");
        return NULL;
    }
#endif
    steal_buffer(&self->user_buffer, bufobj);

    self->type = TYPE_WRITE;
    self->handle = handle;
    wsabuf.len = (DWORD)self->user_buffer.len;
    wsabuf.buf = self->user_buffer.buf;

    Py_BEGIN_ALLOW_THREADS
    ret = WSASend((SOCKET)handle, &wsabuf, 1, &written, flags,
                  &self->overlapped, NULL);
    Py_END_ALLOW_THREADS

    self->error = err = (ret < 0 ? WSAGetLastError() : ERROR_SUCCESS);
    switch (err) {
        case ERROR_SUCCESS:
        case ERROR_IO_PENDING:
            Py_RETURN_NONE;
        default:
            Overlapped_clear(self);
            return SetFromWindowsErr(err);
    }
}

/*[clinic input]
_overlapped.Overlapped.AcceptEx

    listen_handle as ListenSocket: HANDLE
    accept_handle as AcceptSocket: HANDLE
    /

Start overlapped wait for client to connect.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_AcceptEx_impl(OverlappedObject *self,
                                     HANDLE ListenSocket,
                                     HANDLE AcceptSocket)
/*[clinic end generated code: output=9a7381d4232af889 input=b83473224fc3a1c5]*/
{
    DWORD BytesReceived;
    DWORD size;
    PyObject *buf;
    BOOL ret;
    DWORD err;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

    size = sizeof(struct sockaddr_in6) + 16;
    buf = PyBytes_FromStringAndSize(NULL, size*2);
    if (!buf)
        return NULL;

    self->type = TYPE_ACCEPT;
    self->handle = ListenSocket;
    self->allocated_buffer = buf;

    Py_BEGIN_ALLOW_THREADS
    ret = Py_AcceptEx((SOCKET)ListenSocket, (SOCKET)AcceptSocket,
                      PyBytes_AS_STRING(buf), 0, size, size, &BytesReceived,
                      &self->overlapped);
    Py_END_ALLOW_THREADS

    self->error = err = ret ? ERROR_SUCCESS : WSAGetLastError();
    switch (err) {
        case ERROR_SUCCESS:
        case ERROR_IO_PENDING:
            Py_RETURN_NONE;
        default:
            Overlapped_clear(self);
            return SetFromWindowsErr(err);
    }
}


static int
parse_address(PyObject *obj, SOCKADDR *Address, int Length)
{
    PyObject *Host_obj;
    wchar_t *Host;
    unsigned short Port;
    unsigned long FlowInfo;
    unsigned long ScopeId;

    memset(Address, 0, Length);

    switch (PyTuple_GET_SIZE(obj)) {
    case 2: {
        if (!PyArg_ParseTuple(obj, "UH", &Host_obj, &Port)) {
            return -1;
        }
        Host = PyUnicode_AsWideCharString(Host_obj, NULL);
        if (Host == NULL) {
            return -1;
        }
        Address->sa_family = AF_INET;
        if (WSAStringToAddressW(Host, AF_INET, NULL, Address, &Length) < 0) {
            SetFromWindowsErr(WSAGetLastError());
            Length = -1;
        }
        else {
            ((SOCKADDR_IN*)Address)->sin_port = htons(Port);
        }
        PyMem_Free(Host);
        return Length;
    }
    case 4: {
        if (!PyArg_ParseTuple(obj,
                "UHkk;ConnectEx(): illegal address_as_bytes argument",
                &Host_obj, &Port, &FlowInfo, &ScopeId))
        {
            return -1;
        }
        Host = PyUnicode_AsWideCharString(Host_obj, NULL);
        if (Host == NULL) {
            return -1;
        }
        Address->sa_family = AF_INET6;
        if (WSAStringToAddressW(Host, AF_INET6, NULL, Address, &Length) < 0) {
            SetFromWindowsErr(WSAGetLastError());
            Length = -1;
        }
        else {
            ((SOCKADDR_IN6*)Address)->sin6_port = htons(Port);
            ((SOCKADDR_IN6*)Address)->sin6_flowinfo = FlowInfo;
            ((SOCKADDR_IN6*)Address)->sin6_scope_id = ScopeId;
        }
        PyMem_Free(Host);
        return Length;
    }
    default:
        PyErr_SetString(PyExc_ValueError, "illegal address_as_bytes argument");
        return -1;
    }
}

/*[clinic input]
_overlapped.Overlapped.ConnectEx

    client_handle as ConnectSocket: HANDLE
    address_as_bytes as AddressObj: object(subclass_of='&PyTuple_Type')
    /

Start overlapped connect.

client_handle should be unbound.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_ConnectEx_impl(OverlappedObject *self,
                                      HANDLE ConnectSocket,
                                      PyObject *AddressObj)
/*[clinic end generated code: output=5aebbbdb4f022833 input=d6bbd2d84b156fc1]*/
{
    char AddressBuf[sizeof(struct sockaddr_in6)];
    SOCKADDR *Address = (SOCKADDR*)AddressBuf;
    int Length;
    BOOL ret;
    DWORD err;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

    Length = sizeof(AddressBuf);
    Length = parse_address(AddressObj, Address, Length);
    if (Length < 0)
        return NULL;

    self->type = TYPE_CONNECT;
    self->handle = ConnectSocket;

    Py_BEGIN_ALLOW_THREADS
    ret = Py_ConnectEx((SOCKET)ConnectSocket, Address, Length,
                       NULL, 0, NULL, &self->overlapped);
    Py_END_ALLOW_THREADS

    self->error = err = ret ? ERROR_SUCCESS : WSAGetLastError();
    switch (err) {
        case ERROR_SUCCESS:
        case ERROR_IO_PENDING:
            Py_RETURN_NONE;
        default:
            Overlapped_clear(self);
            return SetFromWindowsErr(err);
    }
}

/*[clinic input]
_overlapped.Overlapped.DisconnectEx

    handle as Socket: HANDLE
    flags: DWORD
    /

[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_DisconnectEx_impl(OverlappedObject *self,
                                         HANDLE Socket, DWORD flags)
/*[clinic end generated code: output=8d64ddb8c93c2126 input=680845cdcdf820eb]*/
{
    BOOL ret;
    DWORD err;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

    self->type = TYPE_DISCONNECT;
    self->handle = Socket;

    Py_BEGIN_ALLOW_THREADS
    ret = Py_DisconnectEx((SOCKET)Socket, &self->overlapped, flags, 0);
    Py_END_ALLOW_THREADS

    self->error = err = ret ? ERROR_SUCCESS : WSAGetLastError();
    switch (err) {
        case ERROR_SUCCESS:
        case ERROR_IO_PENDING:
            Py_RETURN_NONE;
        default:
            Overlapped_clear(self);
            return SetFromWindowsErr(err);
    }
}

/*[clinic input]
_overlapped.Overlapped.TransmitFile

    socket as Socket: HANDLE
    file as File: HANDLE
    offset: DWORD
    offset_high: DWORD
    count_to_write: DWORD
    count_per_send: DWORD
    flags: DWORD
    /

Transmit file data over a connected socket.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_TransmitFile_impl(OverlappedObject *self,
                                         HANDLE Socket, HANDLE File,
                                         DWORD offset, DWORD offset_high,
                                         DWORD count_to_write,
                                         DWORD count_per_send, DWORD flags)
/*[clinic end generated code: output=03f3ca5512e678fd input=7e6f97b391f60e8c]*/
{
    BOOL ret;
    DWORD err;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

    self->type = TYPE_TRANSMIT_FILE;
    self->handle = Socket;
    self->overlapped.Offset = offset;
    self->overlapped.OffsetHigh = offset_high;

    Py_BEGIN_ALLOW_THREADS
    ret = Py_TransmitFile((SOCKET)Socket, File, count_to_write,
                          count_per_send, &self->overlapped, NULL, flags);
    Py_END_ALLOW_THREADS

    self->error = err = ret ? ERROR_SUCCESS : WSAGetLastError();
    switch (err) {
        case ERROR_SUCCESS:
        case ERROR_IO_PENDING:
            Py_RETURN_NONE;
        default:
            Overlapped_clear(self);
            return SetFromWindowsErr(err);
    }
}

/*[clinic input]
_overlapped.Overlapped.ConnectNamedPipe

    handle as Pipe: HANDLE
    /

Start overlapped wait for a client to connect.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_ConnectNamedPipe_impl(OverlappedObject *self,
                                             HANDLE Pipe)
/*[clinic end generated code: output=3e69adfe55818abe input=8b0d4cef8a72f7bc]*/
{
    BOOL ret;
    DWORD err;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

    self->type = TYPE_CONNECT_NAMED_PIPE;
    self->handle = Pipe;

    Py_BEGIN_ALLOW_THREADS
    ret = ConnectNamedPipe(Pipe, &self->overlapped);
    Py_END_ALLOW_THREADS

    self->error = err = ret ? ERROR_SUCCESS : GetLastError();
    switch (err) {
        case ERROR_PIPE_CONNECTED:
            mark_as_completed(&self->overlapped);
            Py_RETURN_TRUE;
        case ERROR_SUCCESS:
        case ERROR_IO_PENDING:
            Py_RETURN_FALSE;
        default:
            Overlapped_clear(self);
            return SetFromWindowsErr(err);
    }
}

/*[clinic input]
_overlapped.Overlapped.ConnectPipe

    addr as Address: Py_UNICODE
    /

Connect to the pipe for asynchronous I/O (overlapped).
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_ConnectPipe_impl(OverlappedObject *self,
                                        const wchar_t *Address)
/*[clinic end generated code: output=67cbd8e4d3a57855 input=167c06a274efcefc]*/
{
    HANDLE PipeHandle;

    Py_BEGIN_ALLOW_THREADS
    PipeHandle = _Py_WinCreateFile(Address,
                             GENERIC_READ | GENERIC_WRITE,
                             0, NULL, OPEN_EXISTING,
                             FILE_FLAG_OVERLAPPED, NULL);
    Py_END_ALLOW_THREADS

    if (PipeHandle == INVALID_HANDLE_VALUE)
        return SetFromWindowsErr(0);
    return Py_BuildValue(F_HANDLE, PipeHandle);
}

/*[clinic input]
_overlapped.Overlapped.AFDPoll

    afd_handle as AFDHandle: HANDLE
    socket as Socket: HANDLE
    events as Events: DWORD
    /

Start an overlapped poll for readiness events on a socket.

afd_handle must be a handle returned by CreateAFDHandle(), and
socket the base service provider handle returned by
GetBaseSocket().  events is a combination of the AFD_POLL_*
constants.  getresult() returns the subset of events that are
pending.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_AFDPoll_impl(OverlappedObject *self, HANDLE AFDHandle,
                                    HANDLE Socket, DWORD Events)
/*[clinic end generated code: output=5878958f4f612835 input=245b1f24d2a6aa43]*/
{
    BOOL ret;
    DWORD err;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

    self->type = TYPE_AFD_POLL;
    self->handle = AFDHandle;
    memset(&self->afd_poll, 0, sizeof(self->afd_poll));
    self->afd_poll.Timeout.QuadPart = INT64_MAX;
    self->afd_poll.NumberOfHandles = 1;
    self->afd_poll.Exclusive = FALSE;
    self->afd_poll.Handles[0].Handle = Socket;
    self->afd_poll.Handles[0].Events = Events;

    Py_BEGIN_ALLOW_THREADS
    ret = DeviceIoControl(AFDHandle, IOCTL_AFD_POLL,
                          &self->afd_poll, sizeof(self->afd_poll),
                          &self->afd_poll, sizeof(self->afd_poll),
                          NULL, &self->overlapped);
    Py_END_ALLOW_THREADS

    self->error = err = ret ? ERROR_SUCCESS : GetLastError();
    switch (err) {
        case ERROR_SUCCESS:
        case ERROR_IO_PENDING:
            Py_RETURN_NONE;
        default:
            Overlapped_clear(self);
            return SetFromWindowsErr(err);
    }
}

/*[clinic input]
_overlapped.CreateAFDHandle

Open a handle to the AFD driver for use with Overlapped.AFDPoll().

The handle is opened for overlapped I/O and should be associated with
a completion port.
[clinic start generated code]*/

static PyObject *
_overlapped_CreateAFDHandle_impl(PyObject *module)
/*[clinic end generated code: output=638ab45609862ce2 input=fb0674b6e55d3295]*/
{
    HANDLE handle;

    /* \\.\GLOBALROOT maps a Win32 path onto the root of the NT object
       namespace.  The last path component is arbitrary. */
    Py_BEGIN_ALLOW_THREADS
    handle = CreateFileW(L"\\\\.\\GLOBALROOT\\Device\\Afd\\CPython",
                         SYNCHRONIZE,
                         FILE_SHARE_READ | FILE_SHARE_WRITE,
                         NULL, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, NULL);
    Py_END_ALLOW_THREADS

    if (handle == INVALID_HANDLE_VALUE) {
        return SetFromWindowsErr(0);
    }
    return Py_BuildValue(F_HANDLE, handle);
}

/*[clinic input]
_overlapped.GetBaseSocket

    handle as Socket: HANDLE
    /

Return the base service provider handle of a socket.

Layered service providers (LSPs) may wrap the socket handle used by
applications; AFD only understands the handle of the base provider.
[clinic start generated code]*/

static PyObject *
_overlapped_GetBaseSocket_impl(PyObject *module, HANDLE Socket)
/*[clinic end generated code: output=7c657985437de625 input=f806efdd55b4f5d8]*/
{
    SOCKET sock = (SOCKET)Socket;
    SOCKET base;
    DWORD bytes;
    int ret;
    int err = WSAEINVAL;

    /* Bound the number of layers, in case of a cycle */
    for (int layers = 0; layers < 16; layers++) {
        Py_BEGIN_ALLOW_THREADS
        ret = WSAIoctl(sock, SIO_BASE_HANDLE, NULL, 0, &base, sizeof(base),
                       &bytes, NULL, NULL);
        Py_END_ALLOW_THREADS
        if (ret != SOCKET_ERROR) {
            return Py_BuildValue(F_HANDLE, (HANDLE)base);
        }

        err = WSAGetLastError();
        if (err == WSAENOTSOCK) {
            return SetFromWindowsErr(err);
        }

        /* Some LSPs (Komodia) break SIO_BASE_HANDLE, and make
           SIO_BSP_HANDLE_SELECT return the same socket, but not
           SIO_BSP_HANDLE_POLL: use it to peel off one layer at a time, as
           wepoll and Trio do. */
        Py_BEGIN_ALLOW_THREADS
        ret = WSAIoctl(sock, SIO_BSP_HANDLE_POLL, NULL, 0, &base,
                       sizeof(base), &bytes, NULL, NULL);
        Py_END_ALLOW_THREADS
        if (ret == SOCKET_ERROR || base == sock) {
            return SetFromWindowsErr(err);
        }
        sock = base;
    }
    return SetFromWindowsErr(err);
}

/*
 * AFDPoller: a wepoll-style readiness poller for add_reader()/add_writer()
 * on asyncio's ProactorEventLoop.  It shares the IocpProactor's
 * own completion port (take_completion() below is called from
 * IocpProactor._process_completion_status() for every status, not just
 * these), the same way the AFD handles it opens already do, instead of
 * owning one of its own -- so its completions interleave with every other
 * operation's through one GetQueuedCompletionStatus() loop, just as they
 * already do today.
 *
 * Because of that sharing, this type must never block waiting for one of
 * its own completions: doing so could consume (and, via CONTAINING_RECORD,
 * misinterpret the memory behind) a completion that belongs to an
 * unrelated pending operation on the same port.  Both cancelling a
 * submitted poll (submit_poll()) and tearing the poller down rely on this:
 * neither waits here.  Tearing down instead relies on the caller
 * (IocpProactor.close()) having already drained every pending poll by
 * calling take_completion() for every status until pending_count() reaches
 * zero, the same way close() already drains self._cache before closing.
 *
 * AFD handles are pooled (AFD_GROUP_SIZE polls per handle: cancelling one
 * of N polls submitted on the same handle costs the kernel O(N) per the
 * design note by Trio, which this follows), and add_reader()/add_writer()
 * changes are only applied just before the next wait on the port (an
 * update queue, like wepoll's port_update_events()), so that several
 * changes to the same socket in one iteration end up as one submission.
 */

#define AFD_GROUP_SIZE 500

typedef enum {
    CANCEL_NONE = 0,
    CANCEL_RESUBMIT,  /* cancelled to replace with a new mask: see
                        * submit_poll() */
    CANCEL_FREE,      /* cancelled because the socket was unregistered: see
                        * socketstate_capsule_destructor() */
    CANCEL_SIMULATED, /* cancelled by simulate_completion(): report its
                        * injected (err, ready) once the real cancellation
                        * is confirmed, instead of resubmitting. */
} CancelReason;

typedef struct AfdGroup {
    HANDLE handle;
    Py_ssize_t size;
} AfdGroup;

typedef struct SocketState {
    OVERLAPPED overlapped;   /* reused for the socket's whole life */
    AFD_POLL_INFO afd_poll;  /* reused buffer */
    HANDLE base_socket;
    AfdGroup *group;
    DWORD want_mask;
    DWORD submitted_mask;    /* 0 if nothing currently submitted */
    PyObject *data;          /* opaque value given to register(), returned
                               * by take_completion() */
    PyObject *address_key;   /* int(&overlapped), cached since it never
                               * changes: avoids a PyLong_FromVoidPtr() call
                               * every time afdpoller_track() adds it to
                               * self->addresses in the hot submit path */
    int pending;             /* a poll is submitted and not yet completed */
    CancelReason cancel_reason;
    DWORD sim_err;           /* valid when cancel_reason == CANCEL_SIMULATED */
    DWORD sim_ready;
    int in_dirty;            /* already linked into the dirty list */
    struct SocketState *dirty_next;
} SocketState;

typedef struct {
    PyObject_HEAD
    HANDLE iocp;              /* borrowed from the IocpProactor; never
                               * closed by this object */
    AfdGroup *groups;
    Py_ssize_t ngroups;
    Py_ssize_t groups_cap;
    PyObject *sockets;        /* dict: int(base_socket) -> PyCapsule(state) */
    PyObject *addresses;      /* set: int(&state->overlapped), for every
                               * state currently pending, so that
                               * take_completion() can safely tell whether
                               * an address is one of ours before casting it
                               * with CONTAINING_RECORD */
    SocketState *dirty_head;  /* intrusive singly-linked list */
    Py_ssize_t pending_count; /* len(addresses); close() drains until this
                               * reaches 0 before discarding this object */
    Py_ssize_t group_size;    /* AFD_GROUP_SIZE, overridable (tests only)
                               * so the pool can be exercised without
                               * needing hundreds of real sockets */
} AFDPollerObject;

static void
afdpoller_mark_dirty(AFDPollerObject *self, SocketState *state)
{
    if (!state->in_dirty) {
        state->in_dirty = 1;
        state->dirty_next = self->dirty_head;
        self->dirty_head = state;
    }
}

static void
afdpoller_remove_from_dirty(AFDPollerObject *self, SocketState *state)
{
    if (!state->in_dirty) {
        return;
    }
    state->in_dirty = 0;
    if (self->dirty_head == state) {
        self->dirty_head = state->dirty_next;
    }
    else {
        SocketState *cur = self->dirty_head;
        while (cur != NULL && cur->dirty_next != state) {
            cur = cur->dirty_next;
        }
        if (cur != NULL) {
            cur->dirty_next = state->dirty_next;
        }
    }
    state->dirty_next = NULL;
}

static AfdGroup *
afdpoller_get_group(AFDPollerObject *self)
{
    for (Py_ssize_t i = 0; i < self->ngroups; i++) {
        if (self->groups[i].size < self->group_size) {
            return &self->groups[i];
        }
    }
    if (self->ngroups == self->groups_cap) {
        Py_ssize_t newcap = self->groups_cap ? self->groups_cap * 2 : 4;
        AfdGroup *newgroups = PyMem_Realloc(self->groups,
                                            newcap * sizeof(AfdGroup));
        if (newgroups == NULL) {
            PyErr_NoMemory();
            return NULL;
        }
        self->groups = newgroups;
        self->groups_cap = newcap;
    }
    HANDLE handle;
    Py_BEGIN_ALLOW_THREADS
    handle = CreateFileW(L"\\\\.\\GLOBALROOT\\Device\\Afd\\CPython",
                         SYNCHRONIZE,
                         FILE_SHARE_READ | FILE_SHARE_WRITE,
                         NULL, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, NULL);
    Py_END_ALLOW_THREADS
    if (handle == INVALID_HANDLE_VALUE) {
        PyErr_SetFromWindowsErr(0);
        return NULL;
    }
    if (CreateIoCompletionPort(handle, self->iocp, 0, 0) == NULL) {
        PyErr_SetFromWindowsErr(0);
        CloseHandle(handle);
        return NULL;
    }
    AfdGroup *group = &self->groups[self->ngroups++];
    group->handle = handle;
    group->size = 0;
    return group;
}

static int
afdpoller_track(AFDPollerObject *self, SocketState *state, int add)
{
    return add ? PySet_Add(self->addresses, state->address_key)
               : PySet_Discard(self->addresses, state->address_key);
}

/* Submit (or resubmit) the poll for state to match state->want_mask.
 * Never blocks: if a poll is already pending, it is cancelled and this
 * returns immediately, leaving the actual resubmission for a later
 * take_completion() call to do once that cancellation is confirmed (see
 * CANCEL_RESUBMIT above).
 *
 * Unless force is true, a poll already in flight that still covers
 * want_mask (because the interest only narrowed) is kept rather than
 * cancelled: like wepoll and mio, if it completes with an event nobody
 * wants any more, it is just re-armed with the narrower mask.  register()/
 * modify() pass force=true for add_reader()/add_writer(), since the
 * socket's handle may now belong to a different one and every add must
 * submit a fresh poll for it regardless of whether the mask changed;
 * take_completion()'s own re-arm after a completion does not need to
 * force it.
 *
 * Returns 0 on success, -1 with a Python exception set on failure. */
static int
afdpoller_submit(AFDPollerObject *self, SocketState *state, int force)
{
    if (!force && state->submitted_mask == state->want_mask) {
        return 0;
    }
    if (state->pending) {
        if (!force && state->want_mask
                && !(state->want_mask & ~state->submitted_mask)) {
            return 0;  /* narrowed; the poll in flight still covers it */
        }
        if (state->cancel_reason == CANCEL_NONE) {
            CancelIoEx(state->group->handle, &state->overlapped);
            state->cancel_reason = CANCEL_RESUBMIT;
        }
        return 0;
    }
    state->submitted_mask = 0;
    if (state->want_mask == 0) {
        return 0;
    }

    AfdGroup *group = state->group;
    if (group == NULL || group->size >= self->group_size) {
        group = afdpoller_get_group(self);
        if (group == NULL) {
            return -1;
        }
        state->group = group;
    }

    memset(&state->overlapped, 0, sizeof(state->overlapped));
    memset(&state->afd_poll, 0, sizeof(state->afd_poll));
    state->afd_poll.Timeout.QuadPart = INT64_MAX;
    state->afd_poll.NumberOfHandles = 1;
    state->afd_poll.Exclusive = FALSE;
    state->afd_poll.Handles[0].Handle = state->base_socket;
    state->afd_poll.Handles[0].Events = state->want_mask;

    if (afdpoller_track(self, state, 1) < 0) {
        return -1;
    }

    BOOL ok;
    Py_BEGIN_ALLOW_THREADS
    ok = DeviceIoControl(group->handle, IOCTL_AFD_POLL,
                         &state->afd_poll, sizeof(state->afd_poll),
                         &state->afd_poll, sizeof(state->afd_poll),
                         NULL, &state->overlapped);
    Py_END_ALLOW_THREADS
    DWORD err = ok ? ERROR_SUCCESS : GetLastError();
    if (err != ERROR_SUCCESS && err != ERROR_IO_PENDING) {
        afdpoller_track(self, state, 0);
        PyErr_SetFromWindowsErr(err);
        return -1;
    }
    state->pending = 1;
    state->submitted_mask = state->want_mask;
    group->size++;
    self->pending_count++;
    return 0;
}

static void
afdpoller_free_state(SocketState *state)
{
    Py_XDECREF(state->data);
    Py_XDECREF(state->address_key);
    PyMem_Free(state);
}

/* Runs when the socket is unregistered (dropped from the lookup dict).
 * If nothing is pending, free it now; otherwise cancel and let
 * take_completion() free it once that is confirmed -- never block here. */
static void
afdpoller_socketstate_destructor(PyObject *capsule)
{
    SocketState *state = PyCapsule_GetPointer(capsule, "AFDPoller.SocketState");
    if (state == NULL) {
        return;
    }
    if (state->pending) {
        if (state->cancel_reason == CANCEL_NONE) {
            CancelIoEx(state->group->handle, &state->overlapped);
        }
        state->cancel_reason = CANCEL_FREE;
    }
    else {
        afdpoller_free_state(state);
    }
}

static PyObject *
AFDPoller_new(PyTypeObject *type, PyObject *args, PyObject *kwds)
{
    PyObject *iocp_obj;
    Py_ssize_t group_size = AFD_GROUP_SIZE;
    if (!PyArg_ParseTuple(args, "O|n", &iocp_obj, &group_size)) {
        return NULL;
    }
    HANDLE iocp = PyLong_AsVoidPtr(iocp_obj);
    if (iocp == NULL && PyErr_Occurred()) {
        return NULL;
    }
    AFDPollerObject *self = (AFDPollerObject *)type->tp_alloc(type, 0);
    if (self == NULL) {
        return NULL;
    }
    self->iocp = iocp;
    self->groups = NULL;
    self->ngroups = 0;
    self->groups_cap = 0;
    self->dirty_head = NULL;
    self->pending_count = 0;
    self->group_size = group_size;
    self->sockets = PyDict_New();
    self->addresses = PySet_New(NULL);
    if (self->sockets == NULL || self->addresses == NULL) {
        Py_DECREF(self);
        return NULL;
    }
    return (PyObject *)self;
}

static void
AFDPoller_dealloc(AFDPollerObject *self)
{
    /* The caller must have already drained every pending poll (see the
     * file header); nothing can still be in flight against these handles. */
    Py_CLEAR(self->sockets);
    Py_CLEAR(self->addresses);
    for (Py_ssize_t i = 0; i < self->ngroups; i++) {
        CloseHandle(self->groups[i].handle);
    }
    PyMem_Free(self->groups);
    Py_TYPE(self)->tp_free((PyObject *)self);
}

static SocketState *
afdpoller_lookup(AFDPollerObject *self, HANDLE base_socket)
{
    PyObject *key = PyLong_FromVoidPtr((void *)base_socket);
    if (key == NULL) {
        return NULL;
    }
    PyObject *capsule = PyDict_GetItemWithError(self->sockets, key);
    Py_DECREF(key);
    if (capsule == NULL) {
        if (!PyErr_Occurred()) {
            PyErr_SetString(PyExc_KeyError, "socket not registered");
        }
        return NULL;
    }
    return (SocketState *)PyCapsule_GetPointer(capsule,
                                               "AFDPoller.SocketState");
}

static PyObject *
AFDPoller_register(AFDPollerObject *self, PyObject *args)
{
    PyObject *base_socket_obj;
    unsigned long events;
    PyObject *data;
    if (!PyArg_ParseTuple(args, "OkO", &base_socket_obj, &events, &data)) {
        return NULL;
    }
    HANDLE base_socket = PyLong_AsVoidPtr(base_socket_obj);
    if (base_socket == NULL && PyErr_Occurred()) {
        return NULL;
    }

    SocketState *state = PyMem_Malloc(sizeof(SocketState));
    if (state == NULL) {
        return PyErr_NoMemory();
    }
    memset(state, 0, sizeof(*state));
    state->base_socket = base_socket;
    state->want_mask = (DWORD)events;
    Py_INCREF(data);
    state->data = data;
    /* The address of state->overlapped is stable for the state's whole
     * life (it is never moved or reallocated), so this is computed once
     * rather than on every submission. */
    state->address_key = PyLong_FromVoidPtr(&state->overlapped);
    if (state->address_key == NULL) {
        afdpoller_free_state(state);
        return NULL;
    }

    PyObject *key = PyLong_FromVoidPtr((void *)base_socket);
    if (key == NULL) {
        afdpoller_free_state(state);
        return NULL;
    }
    PyObject *capsule = PyCapsule_New(state, "AFDPoller.SocketState",
                                      afdpoller_socketstate_destructor);
    if (capsule == NULL) {
        Py_DECREF(key);
        afdpoller_free_state(state);
        return NULL;
    }
    int rc = PyDict_SetItem(self->sockets, key, capsule);
    Py_DECREF(key);
    Py_DECREF(capsule);
    if (rc < 0) {
        return NULL;
    }
    /* Submitted synchronously, not through the dirty queue: add_reader()/
     * add_writer() rely on seeing a failure (e.g. the handle is already
     * invalid) raised from here, and on deciding for themselves, from
     * that, whether to unregister() this socket.  Only take_completion()'s
     * own re-arm after a poll completes is lazy. */
    if (afdpoller_submit(self, state, 1) < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}

static PyObject *
AFDPoller_modify(AFDPollerObject *self, PyObject *args)
{
    PyObject *base_socket_obj;
    unsigned long events;
    int force;
    if (!PyArg_ParseTuple(args, "Okp", &base_socket_obj, &events, &force)) {
        return NULL;
    }
    HANDLE base_socket = PyLong_AsVoidPtr(base_socket_obj);
    if (base_socket == NULL && PyErr_Occurred()) {
        return NULL;
    }
    SocketState *state = afdpoller_lookup(self, base_socket);
    if (state == NULL) {
        return NULL;
    }
    state->want_mask = (DWORD)events;
    if (afdpoller_submit(self, state, force) < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}

static PyObject *
AFDPoller_unregister(AFDPollerObject *self, PyObject *args)
{
    PyObject *base_socket_obj;
    if (!PyArg_ParseTuple(args, "O", &base_socket_obj)) {
        return NULL;
    }
    HANDLE base_socket = PyLong_AsVoidPtr(base_socket_obj);
    if (base_socket == NULL && PyErr_Occurred()) {
        return NULL;
    }
    SocketState *state = afdpoller_lookup(self, base_socket);
    if (state == NULL) {
        return NULL;
    }
    /* The dict holds the only reference to the capsule; dropping it runs
     * afdpoller_socketstate_destructor(), which cancels any pending poll
     * without blocking and defers the actual free to take_completion() if
     * needed. */
    afdpoller_remove_from_dirty(self, state);
    PyObject *key = PyLong_FromVoidPtr((void *)base_socket);
    if (key == NULL) {
        return NULL;
    }
    int rc = PyDict_DelItem(self->sockets, key);
    Py_DECREF(key);
    if (rc < 0) {
        return NULL;
    }
    Py_RETURN_NONE;
}

/* Resubmit the poll for every socket take_completion() marked dirty while
 * re-arming it after a completion.  register()/modify() submit
 * synchronously instead (see their comments) and never need this; call
 * just before next waiting on the completion port, like wepoll's
 * port_update_events(), to pick up the rest.
 *
 * Unlike register()/modify(), a failure here has no caller to raise it to
 * (this processes every dirty socket in one call, not one on behalf of a
 * particular add_reader()/add_writer() call): a socket found to be closed
 * (ERROR_INVALID_HANDLE or WSAENOTSOCK, the same as take_completion()
 * checks for) is reported as a (data, AFD_POLL_LOCAL_CLOSE) result instead,
 * the same as if its poll had completed that way.  Any other failure is
 * raised, same as register()/modify(); returns a list of (data, events) on
 * success, to report alongside take_completion()'s results. */
static PyObject *
AFDPoller_flush(AFDPollerObject *self, PyObject *Py_UNUSED(ignored))
{
    PyObject *result = PyList_New(0);
    if (result == NULL) {
        return NULL;
    }
    SocketState *state = self->dirty_head;
    self->dirty_head = NULL;
    while (state != NULL) {
        SocketState *next = state->dirty_next;
        state->in_dirty = 0;
        state->dirty_next = NULL;
        if (afdpoller_submit(self, state, 0) < 0) {
            PyObject *exc = PyErr_GetRaisedException();
            long winerror = -1;
            if (PyErr_GivenExceptionMatches(exc, PyExc_OSError)) {
                PyObject *we = PyObject_GetAttrString(exc, "winerror");
                if (we != NULL) {
                    winerror = PyLong_AsLong(we);
                    Py_DECREF(we);
                }
                else {
                    PyErr_Clear();
                }
            }
            if (winerror != ERROR_INVALID_HANDLE && winerror != WSAENOTSOCK) {
                PyErr_SetRaisedException(exc);
                Py_DECREF(result);
                return NULL;
            }
            Py_DECREF(exc);
            PyObject *item = Py_BuildValue("(Ok)", state->data,
                                           (unsigned long)AFD_POLL_LOCAL_CLOSE);
            if (item == NULL || PyList_Append(result, item) < 0) {
                Py_XDECREF(item);
                Py_DECREF(result);
                return NULL;
            }
            Py_DECREF(item);
        }
        state = next;
    }
    return result;
}

/* Build take_completion()'s (or simulate_completion()'s) result from err,
 * the real or injected outcome of the poll that just completed for s, and
 * re-arm it unless that outcome was a closed socket. */
static PyObject *
afdpoller_report(AFDPollerObject *self, SocketState *s, DWORD err)
{
    DWORD ready;
    if (err == ERROR_SUCCESS) {
        ready = s->afd_poll.Handles[0].Events;
    }
    else if (err == ERROR_INVALID_HANDLE || err == WSAENOTSOCK) {
        /* The socket was closed: treat it like AFD_POLL_LOCAL_CLOSE. */
        ready = AFD_POLL_LOCAL_CLOSE;
    }
    else {
        /* Some other failure: let the callbacks find out from their next
         * I/O call, and re-arm below (if the socket was closed in the
         * meantime, re-arming finds that out). */
        ready = (AFD_POLL_RECEIVE | AFD_POLL_ACCEPT | AFD_POLL_DISCONNECT |
                AFD_POLL_SEND | AFD_POLL_CONNECT_FAIL | AFD_POLL_ABORT)
                & ~AFD_POLL_LOCAL_CLOSE;
    }
    if (!(ready & AFD_POLL_LOCAL_CLOSE)) {
        /* Level triggered: re-arm for the same interest, unless the caller
         * changes it first (it sees this result before flush() runs
         * again).  A closed socket is not re-armed: the caller is expected
         * to unregister() it once it has woken reader/writer from this. */
        afdpoller_mark_dirty(self, s);
    }
    return Py_BuildValue("(Ok)", s->data, (unsigned long)ready);
}

static PyObject *
AFDPoller_take_completion(AFDPollerObject *self, PyObject *args)
{
    unsigned long long address_arg;
    if (!PyArg_ParseTuple(args, "K", &address_arg)) {
        return NULL;
    }
    OVERLAPPED *address = (OVERLAPPED *)(uintptr_t)address_arg;

    PyObject *key = PyLong_FromVoidPtr(address);
    if (key == NULL) {
        return NULL;
    }
    int contains = PySet_Contains(self->addresses, key);
    if (contains < 0) {
        Py_DECREF(key);
        return NULL;
    }
    if (!contains) {
        Py_DECREF(key);
        Py_RETURN_FALSE;  /* not one of ours */
    }
    if (PySet_Discard(self->addresses, key) < 0) {
        Py_DECREF(key);
        return NULL;
    }
    Py_DECREF(key);

    SocketState *s = CONTAINING_RECORD(address, SocketState, overlapped);
    s->pending = 0;
    s->group->size--;
    s->submitted_mask = 0;
    self->pending_count--;

    CancelReason reason = s->cancel_reason;
    s->cancel_reason = CANCEL_NONE;

    if (reason == CANCEL_FREE) {
        afdpoller_free_state(s);
        Py_RETURN_NONE;  /* handled; nothing to report */
    }
    if (reason == CANCEL_RESUBMIT) {
        /* This completion was for the poll cancelled to replace it; it is
         * safe to submit the new one now, and there is nothing to report
         * for this one.  force is irrelevant: state->pending is already 0,
         * so afdpoller_submit() cannot take the "keep it in flight" path
         * regardless. */
        if (afdpoller_submit(self, s, 0) < 0) {
            return NULL;
        }
        Py_RETURN_NONE;
    }
    if (reason == CANCEL_SIMULATED) {
        /* simulate_completion() injected this outcome and cancelled the
         * real poll to make room for it, but could not safely act on it
         * immediately: resubmitting then (reusing this same OVERLAPPED)
         * could have collided with this very completion, still in flight.
         * Now that it has arrived for real, it is safe to report. */
        DWORD err = s->sim_err;
        if (err == ERROR_SUCCESS) {
            s->afd_poll.Handles[0].Events = s->sim_ready;
        }
        return afdpoller_report(self, s, err);
    }

    /* Determined here, from the handle already on hand, rather than taken
     * from whatever dequeued this completion: GetQueuedCompletionStatusEx()
     * (unlike the single-status GetQueuedCompletionStatus()) does not give
     * a reliable per-entry error code, and the result is already available
     * without blocking once IOCP has reported the completion. */
    DWORD transferred;
    BOOL ok;
    Py_BEGIN_ALLOW_THREADS
    ok = GetOverlappedResult(s->group->handle, &s->overlapped, &transferred,
                             FALSE);
    Py_END_ALLOW_THREADS
    DWORD err = ok ? ERROR_SUCCESS : GetLastError();
    return afdpoller_report(self, s, err);
}

/* Test-only: queue a synthetic completion for base_socket's pending poll,
 * using the given err and (for err == ERROR_SUCCESS) ready instead of
 * asking the kernel for them.  This exercises the same real code
 * (afdpoller_report(), via take_completion()'s CANCEL_SIMULATED case) for
 * outcomes that are real -- the comments there and in _dispatch_fd_ready()
 * in windows_events.py describe when they happen -- but impractical to
 * trigger deterministically through a real socket.
 *
 * The result is not available immediately: the real pending poll is
 * cancelled to make room for it, and resubmitting (reusing the same
 * OVERLAPPED) before that cancellation is confirmed could collide with
 * it, the same hazard afdpoller_submit() defers CANCEL_RESUBMIT for.  So
 * this, too, only takes effect once take_completion() sees the real
 * cancellation go through -- the caller must run the loop (e.g. one
 * test_utils.run_briefly()) for it to be reported and dispatched. */
static PyObject *
AFDPoller_simulate_completion(AFDPollerObject *self, PyObject *args)
{
    PyObject *base_socket_obj;
    unsigned long err;
    unsigned long ready = 0;
    if (!PyArg_ParseTuple(args, "Ok|k", &base_socket_obj, &err, &ready)) {
        return NULL;
    }
    HANDLE base_socket = PyLong_AsVoidPtr(base_socket_obj);
    if (base_socket == NULL && PyErr_Occurred()) {
        return NULL;
    }
    SocketState *s = afdpoller_lookup(self, base_socket);
    if (s == NULL) {
        return NULL;
    }
    if (!s->pending) {
        PyErr_SetString(PyExc_ValueError, "no poll pending for this socket");
        return NULL;
    }
    if (s->cancel_reason != CANCEL_NONE) {
        PyErr_SetString(PyExc_ValueError,
            "a cancellation is already pending for this socket");
        return NULL;
    }

    s->sim_err = (DWORD)err;
    s->sim_ready = (DWORD)ready;
    s->cancel_reason = CANCEL_SIMULATED;
    CancelIoEx(s->group->handle, &s->overlapped);
    Py_RETURN_NONE;
}

static PyObject *
AFDPoller_pending_count(AFDPollerObject *self, PyObject *Py_UNUSED(ignored))
{
    return PyLong_FromSsize_t(self->pending_count);
}

/* Test-only: the number of polls currently in flight on each AFD group
 * handle, so tests can check the pool (AFD_GROUP_SIZE per handle, handles
 * reused once empty) without reaching into the handles themselves. */
static PyObject *
AFDPoller_group_sizes(AFDPollerObject *self, PyObject *Py_UNUSED(ignored))
{
    PyObject *result = PyList_New(self->ngroups);
    if (result == NULL) {
        return NULL;
    }
    for (Py_ssize_t i = 0; i < self->ngroups; i++) {
        PyObject *size = PyLong_FromSsize_t(self->groups[i].size);
        if (size == NULL) {
            Py_DECREF(result);
            return NULL;
        }
        PyList_SET_ITEM(result, i, size);
    }
    return result;
}

/* Test-only: whether base_socket has a poll currently submitted, and the
 * mask it covers, mirroring what used to be state.future/state.poll_mask
 * before the update queue and AFD pool moved to C. */
static PyObject *
AFDPoller_poll_state(AFDPollerObject *self, PyObject *args)
{
    PyObject *base_socket_obj;
    if (!PyArg_ParseTuple(args, "O", &base_socket_obj)) {
        return NULL;
    }
    HANDLE base_socket = PyLong_AsVoidPtr(base_socket_obj);
    if (base_socket == NULL && PyErr_Occurred()) {
        return NULL;
    }
    SocketState *s = afdpoller_lookup(self, base_socket);
    if (s == NULL) {
        return NULL;
    }
    return Py_BuildValue("(Ok)", s->pending ? Py_True : Py_False,
                         (unsigned long)s->submitted_mask);
}

static PyMethodDef AFDPoller_methods[] = {
    {"register", (PyCFunction)AFDPoller_register, METH_VARARGS,
     "register(base_socket, events, data)"},
    {"modify", (PyCFunction)AFDPoller_modify, METH_VARARGS,
     "modify(base_socket, events, force)"},
    {"unregister", (PyCFunction)AFDPoller_unregister, METH_VARARGS,
     "unregister(base_socket)"},
    {"flush", (PyCFunction)AFDPoller_flush, METH_NOARGS,
     "flush(): submit/cancel/replace polls for every dirty socket"},
    {"take_completion", (PyCFunction)AFDPoller_take_completion, METH_VARARGS,
     "take_completion(address) -> False | None | (data, events)"},
    {"simulate_completion", (PyCFunction)AFDPoller_simulate_completion,
     METH_VARARGS,
     "simulate_completion(base_socket, err, ready=0); reported once the "
     "loop is run; test-only"},
    {"pending_count", (PyCFunction)AFDPoller_pending_count, METH_NOARGS,
     "pending_count() -> int"},
    {"group_sizes", (PyCFunction)AFDPoller_group_sizes, METH_NOARGS,
     "group_sizes() -> [int, ...]; test-only"},
    {"poll_state", (PyCFunction)AFDPoller_poll_state, METH_VARARGS,
     "poll_state(base_socket) -> (pending, submitted_mask); test-only"},
    {NULL, NULL}
};

static PyMemberDef AFDPoller_members[] = {
    /* Settable (test-only): exercising the pool without hundreds of real
     * sockets means overriding this smaller, after construction (the
     * IocpProactor that owns this poller has already created it). */
    {"group_size", Py_T_PYSSIZET, offsetof(AFDPollerObject, group_size), 0,
     "Maximum polls in flight per AFD handle before opening another"},
    {NULL}
};

static PyTypeObject AFDPollerType = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "_overlapped.AFDPoller",
    .tp_basicsize = sizeof(AFDPollerObject),
    .tp_dealloc = (destructor)AFDPoller_dealloc,
    .tp_flags = Py_TPFLAGS_DEFAULT,
    .tp_methods = AFDPoller_methods,
    .tp_members = AFDPoller_members,
    .tp_new = AFDPoller_new,
};

static PyObject*
Overlapped_getaddress(PyObject *op, void *Py_UNUSED(closure))
{
    OverlappedObject *self = OverlappedObject_CAST(op);
    return PyLong_FromVoidPtr(&self->overlapped);
}

static PyObject*
Overlapped_getpending(PyObject *op, void *Py_UNUSED(closure))
{
    OverlappedObject *self = OverlappedObject_CAST(op);
    return PyBool_FromLong(!HasOverlappedIoCompleted(&self->overlapped) &&
                           self->type != TYPE_NOT_STARTED);
}

static int
Overlapped_traverse(PyObject *op, visitproc visit, void *arg)
{
    OverlappedObject *self = OverlappedObject_CAST(op);
    switch (self->type) {
    case TYPE_READ:
    case TYPE_ACCEPT:
        Py_VISIT(self->allocated_buffer);
        break;
    case TYPE_WRITE:
    case TYPE_WRITE_TO:
    case TYPE_READINTO:
        if (self->user_buffer.obj) {
            Py_VISIT(&self->user_buffer.obj);
        }
        break;
    case TYPE_READ_FROM:
        Py_VISIT(self->read_from.result);
        Py_VISIT(self->read_from.allocated_buffer);
        break;
    case TYPE_READ_FROM_INTO:
        Py_VISIT(self->read_from_into.result);
        if (self->read_from_into.user_buffer.obj) {
            Py_VISIT(&self->read_from_into.user_buffer.obj);
        }
        break;
    }
    return 0;
}

// UDP functions

/*
 * Note: WSAConnect does not support Overlapped I/O so this function should
 * _only_ be used for connectionless sockets (UDP).
 */

/*[clinic input]
_overlapped.WSAConnect

    client_handle as ConnectSocket: HANDLE
    address_as_bytes as AddressObj: object(subclass_of='&PyTuple_Type')
    /

Bind a remote address to a connectionless (UDP) socket.
[clinic start generated code]*/

static PyObject *
_overlapped_WSAConnect_impl(PyObject *module, HANDLE ConnectSocket,
                            PyObject *AddressObj)
/*[clinic end generated code: output=ea0b4391e94dad63 input=7cf65313d49c015a]*/
{
    char AddressBuf[sizeof(struct sockaddr_in6)];
    SOCKADDR *Address = (SOCKADDR*)AddressBuf;
    int Length;
    int err;

    Length = sizeof(AddressBuf);
    Length = parse_address(AddressObj, Address, Length);
    if (Length < 0) {
        return NULL;
    }

    Py_BEGIN_ALLOW_THREADS
    // WSAConnect does not support overlapped I/O so this call will
    // successfully complete immediately.
    err = WSAConnect((SOCKET)ConnectSocket, Address, Length,
                        NULL, NULL, NULL, NULL);
    Py_END_ALLOW_THREADS

    if (err == 0) {
        Py_RETURN_NONE;
    }
    else {
        return SetFromWindowsErr(WSAGetLastError());
    }
}

/*[clinic input]
_overlapped.Overlapped.WSASendTo

    handle: HANDLE
    buf as bufobj: Py_buffer
    flags: DWORD
    address_as_bytes as AddressObj: object(subclass_of='&PyTuple_Type')
    /

Start overlapped sendto over a connectionless (UDP) socket.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_WSASendTo_impl(OverlappedObject *self, HANDLE handle,
                                      Py_buffer *bufobj, DWORD flags,
                                      PyObject *AddressObj)
/*[clinic end generated code: output=3cdedc4cfaeb70cd input=31f44cd4ab92fc33]*/
{
    char AddressBuf[sizeof(struct sockaddr_in6)];
    SOCKADDR *Address = (SOCKADDR*)AddressBuf;
    int AddressLength;
    DWORD written;
    WSABUF wsabuf;
    int ret;
    DWORD err;

    // Parse the "to" address
    AddressLength = sizeof(AddressBuf);
    AddressLength = parse_address(AddressObj, Address, AddressLength);
    if (AddressLength < 0) {
        return NULL;
    }

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

#if SIZEOF_SIZE_T > SIZEOF_LONG
    if (bufobj->len > (Py_ssize_t)ULONG_MAX) {
        PyErr_SetString(PyExc_ValueError, "buffer too large");
        return NULL;
    }
#endif
    steal_buffer(&self->user_buffer, bufobj);

    self->type = TYPE_WRITE_TO;
    self->handle = handle;
    wsabuf.len = (DWORD)self->user_buffer.len;
    wsabuf.buf = self->user_buffer.buf;

    Py_BEGIN_ALLOW_THREADS
    ret = WSASendTo((SOCKET)handle, &wsabuf, 1, &written, flags,
                    Address, AddressLength, &self->overlapped, NULL);
    Py_END_ALLOW_THREADS

    self->error = err = (ret == SOCKET_ERROR ? WSAGetLastError() :
                                               ERROR_SUCCESS);

    switch(err) {
        case ERROR_SUCCESS:
        case ERROR_IO_PENDING:
            Py_RETURN_NONE;
        default:
            Overlapped_clear(self);
            return SetFromWindowsErr(err);
    }
}

/*[clinic input]
_overlapped.Overlapped.WSARecvFrom

    handle: HANDLE
    size: DWORD
    flags: DWORD = 0
    /

Start overlapped receive.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_WSARecvFrom_impl(OverlappedObject *self,
                                        HANDLE handle, DWORD size,
                                        DWORD flags)
/*[clinic end generated code: output=13832a2025b86860 input=1b2663fa130e0286]*/
{
    PyObject *buf;
    DWORD nread;
    WSABUF wsabuf;
    int ret;
    DWORD err;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

#if SIZEOF_SIZE_T <= SIZEOF_LONG
    size = Py_MIN(size, (DWORD)PY_SSIZE_T_MAX);
#endif
    buf = PyBytes_FromStringAndSize(NULL, Py_MAX(size, 1));
    if (buf == NULL) {
        return NULL;
    }

    wsabuf.buf = PyBytes_AS_STRING(buf);
    wsabuf.len = size;

    self->type = TYPE_READ_FROM;
    self->handle = handle;
    self->read_from.allocated_buffer = buf;
    memset(&self->read_from.address, 0, sizeof(self->read_from.address));
    self->read_from.address_length = sizeof(self->read_from.address);

    Py_BEGIN_ALLOW_THREADS
    ret = WSARecvFrom((SOCKET)handle, &wsabuf, 1, &nread, &flags,
                      (SOCKADDR*)&self->read_from.address,
                      &self->read_from.address_length,
                      &self->overlapped, NULL);
    Py_END_ALLOW_THREADS

    self->error = err = (ret < 0 ? WSAGetLastError() : ERROR_SUCCESS);
    switch (err) {
    case ERROR_BROKEN_PIPE:
        mark_as_completed(&self->overlapped);
        return SetFromWindowsErr(err);
    case ERROR_SUCCESS:
    case ERROR_MORE_DATA:
    case ERROR_IO_PENDING:
        Py_RETURN_NONE;
    default:
        Overlapped_clear(self);
        return SetFromWindowsErr(err);
    }
}


/*[clinic input]
_overlapped.Overlapped.WSARecvFromInto

    handle: HANDLE
    buf as bufobj: Py_buffer
    size: DWORD
    flags: DWORD = 0
    /

Start overlapped receive.
[clinic start generated code]*/

static PyObject *
_overlapped_Overlapped_WSARecvFromInto_impl(OverlappedObject *self,
                                            HANDLE handle, Py_buffer *bufobj,
                                            DWORD size, DWORD flags)
/*[clinic end generated code: output=30c7ea171a691757 input=4be4b08d03531e76]*/
{
    DWORD nread;
    WSABUF wsabuf;
    int ret;
    DWORD err;

    if (self->type != TYPE_NONE) {
        PyErr_SetString(PyExc_ValueError, "operation already attempted");
        return NULL;
    }

#if SIZEOF_SIZE_T > SIZEOF_LONG
    if (bufobj->len > (Py_ssize_t)ULONG_MAX) {
        PyErr_SetString(PyExc_ValueError, "buffer too large");
        return NULL;
    }
#endif

    if (bufobj->len < (Py_ssize_t)size) {
        PyErr_SetString(PyExc_ValueError, "nbytes is greater than the length of the buffer");
        return NULL;
    }

    wsabuf.buf = bufobj->buf;
    wsabuf.len = size;

    self->type = TYPE_READ_FROM_INTO;
    self->handle = handle;
    steal_buffer(&self->read_from_into.user_buffer, bufobj);
    memset(&self->read_from_into.address, 0, sizeof(self->read_from_into.address));
    self->read_from_into.address_length = sizeof(self->read_from_into.address);

    Py_BEGIN_ALLOW_THREADS
    ret = WSARecvFrom((SOCKET)handle, &wsabuf, 1, &nread, &flags,
                      (SOCKADDR*)&self->read_from_into.address,
                      &self->read_from_into.address_length,
                      &self->overlapped, NULL);
    Py_END_ALLOW_THREADS

    self->error = err = (ret < 0 ? WSAGetLastError() : ERROR_SUCCESS);
    switch (err) {
    case ERROR_BROKEN_PIPE:
        mark_as_completed(&self->overlapped);
        return SetFromWindowsErr(err);
    case ERROR_SUCCESS:
    case ERROR_MORE_DATA:
    case ERROR_IO_PENDING:
        Py_RETURN_NONE;
    default:
        Overlapped_clear(self);
        return SetFromWindowsErr(err);
    }
}


#include "clinic/overlapped.c.h"

static PyMethodDef Overlapped_methods[] = {
    _OVERLAPPED_OVERLAPPED_GETRESULT_METHODDEF
    _OVERLAPPED_OVERLAPPED_CANCEL_METHODDEF
    _OVERLAPPED_OVERLAPPED_READFILE_METHODDEF
    _OVERLAPPED_OVERLAPPED_READFILEINTO_METHODDEF
    _OVERLAPPED_OVERLAPPED_WSARECV_METHODDEF
    _OVERLAPPED_OVERLAPPED_WSARECVINTO_METHODDEF
    _OVERLAPPED_OVERLAPPED_WSARECVFROM_METHODDEF
    _OVERLAPPED_OVERLAPPED_WSARECVFROMINTO_METHODDEF
    _OVERLAPPED_OVERLAPPED_WRITEFILE_METHODDEF
    _OVERLAPPED_OVERLAPPED_WSASEND_METHODDEF
    _OVERLAPPED_OVERLAPPED_ACCEPTEX_METHODDEF
    _OVERLAPPED_OVERLAPPED_CONNECTEX_METHODDEF
    _OVERLAPPED_OVERLAPPED_DISCONNECTEX_METHODDEF
    _OVERLAPPED_OVERLAPPED_TRANSMITFILE_METHODDEF
    _OVERLAPPED_OVERLAPPED_CONNECTNAMEDPIPE_METHODDEF
    _OVERLAPPED_OVERLAPPED_WSARECVFROM_METHODDEF
    _OVERLAPPED_OVERLAPPED_WSASENDTO_METHODDEF
    _OVERLAPPED_OVERLAPPED_AFDPOLL_METHODDEF
    {NULL}
};

static PyMemberDef Overlapped_members[] = {
    {"error", Py_T_ULONG,
     offsetof(OverlappedObject, error),
     Py_READONLY, "Error from last operation"},
    {"event", T_HANDLE,
     offsetof(OverlappedObject, overlapped) + offsetof(OVERLAPPED, hEvent),
     Py_READONLY, "Overlapped event handle"},
    {NULL}
};

static PyGetSetDef Overlapped_getsets[] = {
    {"address", Overlapped_getaddress, NULL,
     "Address of overlapped structure"},
    {"pending", Overlapped_getpending, NULL,
     "Whether the operation is pending"},
    {NULL},
};

static PyType_Slot overlapped_type_slots[] = {
    {Py_tp_dealloc, Overlapped_dealloc},
    {Py_tp_doc, (char *)_overlapped_Overlapped__doc__},
    {Py_tp_traverse, Overlapped_traverse},
    {Py_tp_methods, Overlapped_methods},
    {Py_tp_members, Overlapped_members},
    {Py_tp_getset, Overlapped_getsets},
    {Py_tp_new, _overlapped_Overlapped},
    {0,0}
};

static PyType_Spec overlapped_type_spec = {
    .name = "_overlapped.Overlapped",
    .basicsize = sizeof(OverlappedObject),
    .flags = (Py_TPFLAGS_DEFAULT | Py_TPFLAGS_IMMUTABLETYPE),
    .slots = overlapped_type_slots
};

static PyMethodDef overlapped_functions[] = {
    _OVERLAPPED_CREATEIOCOMPLETIONPORT_METHODDEF
    _OVERLAPPED_GETQUEUEDCOMPLETIONSTATUS_METHODDEF
    {"GetQueuedCompletionStatusEx",
     (PyCFunction)overlapped_GetQueuedCompletionStatusEx, METH_VARARGS,
     "GetQueuedCompletionStatusEx(port, msecs) -> "
     "[(transferred, key, address), ...]"},
    _OVERLAPPED_POSTQUEUEDCOMPLETIONSTATUS_METHODDEF
    _OVERLAPPED_FORMATMESSAGE_METHODDEF
    _OVERLAPPED_BINDLOCAL_METHODDEF
    _OVERLAPPED_REGISTERWAITWITHQUEUE_METHODDEF
    _OVERLAPPED_UNREGISTERWAIT_METHODDEF
    _OVERLAPPED_UNREGISTERWAITEX_METHODDEF
    _OVERLAPPED_CREATEEVENT_METHODDEF
    _OVERLAPPED_SETEVENT_METHODDEF
    _OVERLAPPED_RESETEVENT_METHODDEF
    _OVERLAPPED_OVERLAPPED_CONNECTPIPE_METHODDEF
    _OVERLAPPED_WSACONNECT_METHODDEF
    _OVERLAPPED_CREATEAFDHANDLE_METHODDEF
    _OVERLAPPED_GETBASESOCKET_METHODDEF
    {NULL}
};

#define WINAPI_CONSTANT(fmt, con) \
    do { \
        if (PyModule_Add(module, #con, Py_BuildValue(fmt, con)) < 0 ) { \
            return -1; \
        } \
    } while (0)

static int
overlapped_exec(PyObject *module)
{
    /* Ensure WSAStartup() called before initializing function pointers */
    PyObject *socket_module = PyImport_ImportModule("_socket");
    if (!socket_module) {
        return -1;
    }

    Py_DECREF(socket_module);

    if (initialize_function_pointers() < 0) {
        return -1;
    }

    PyTypeObject *overlapped_type = (PyTypeObject *)PyType_FromModuleAndSpec(
        module, &overlapped_type_spec, NULL);
    if (overlapped_type == NULL) {
        return -1;
    }

    int rc = PyModule_AddType(module, overlapped_type);
    Py_DECREF(overlapped_type);
    if (rc < 0) {
        return -1;
    }

    if (PyType_Ready(&AFDPollerType) < 0) {
        return -1;
    }
    if (PyModule_AddType(module, &AFDPollerType) < 0) {
        return -1;
    }

    WINAPI_CONSTANT(F_DWORD,  ERROR_IO_PENDING);
    WINAPI_CONSTANT(F_DWORD,  ERROR_NETNAME_DELETED);
    WINAPI_CONSTANT(F_DWORD,  ERROR_OPERATION_ABORTED);
    WINAPI_CONSTANT(F_DWORD,  ERROR_SEM_TIMEOUT);
    WINAPI_CONSTANT(F_DWORD,  ERROR_PIPE_BUSY);
    WINAPI_CONSTANT(F_DWORD,  ERROR_PORT_UNREACHABLE);
    WINAPI_CONSTANT(F_DWORD,  INFINITE);
    WINAPI_CONSTANT(F_HANDLE, INVALID_HANDLE_VALUE);
    WINAPI_CONSTANT(F_HANDLE, NULL);
    WINAPI_CONSTANT(F_DWORD,  SO_UPDATE_ACCEPT_CONTEXT);
    WINAPI_CONSTANT(F_DWORD,  SO_UPDATE_CONNECT_CONTEXT);
    WINAPI_CONSTANT(F_DWORD,  TF_REUSE_SOCKET);
    WINAPI_CONSTANT(F_DWORD,  AFD_POLL_RECEIVE);
    WINAPI_CONSTANT(F_DWORD,  AFD_POLL_SEND);
    WINAPI_CONSTANT(F_DWORD,  AFD_POLL_DISCONNECT);
    WINAPI_CONSTANT(F_DWORD,  AFD_POLL_ABORT);
    WINAPI_CONSTANT(F_DWORD,  AFD_POLL_LOCAL_CLOSE);
    WINAPI_CONSTANT(F_DWORD,  AFD_POLL_ACCEPT);
    WINAPI_CONSTANT(F_DWORD,  AFD_POLL_CONNECT_FAIL);

    return 0;
}

static PyModuleDef_Slot overlapped_slots[] = {
    _Py_ABI_SLOT,
    {Py_mod_exec, overlapped_exec},
    {Py_mod_multiple_interpreters, Py_MOD_PER_INTERPRETER_GIL_SUPPORTED},
    {Py_mod_gil, Py_MOD_GIL_NOT_USED},
    {0, NULL}
};

static struct PyModuleDef overlapped_module = {
    .m_base = PyModuleDef_HEAD_INIT,
    .m_name = "_overlapped",
    .m_methods = overlapped_functions,
    .m_slots = overlapped_slots,
};

PyMODINIT_FUNC
PyInit__overlapped(void)
{
    return PyModuleDef_Init(&overlapped_module);
}
