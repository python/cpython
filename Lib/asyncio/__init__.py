"""The asyncio package, tracking PEP 3156."""

# flake8: noqa

import socket
import sys

# This relies on each of the submodules having an __all__ variable.
from .base_events import *
from .coroutines import *
from .events import *
from .exceptions import *
from .futures import *
from .protocols import *
from .runners import *
from .tasks import *
from .transports import *

# A star import cannot be lazy, so the names are listed explicitly.
lazy from .graph import (
    capture_call_graph,
    format_call_graph,
    print_call_graph,
    FrameCallGraphEntry,
    FutureCallGraph,
)
lazy from .guest import (
    start_guest_run,
)
lazy from .locks import (
    Lock,
    Event,
    Condition,
    Semaphore,
    BoundedSemaphore,
    Barrier,
)
lazy from .queues import (
    Queue,
    PriorityQueue,
    LifoQueue,
    QueueFull,
    QueueEmpty,
    QueueShutDown,
)
lazy from .streams import (
    StreamReader,
    StreamWriter,
    StreamReaderProtocol,
    open_connection,
    start_server,
)
lazy from .subprocess import (
    create_subprocess_exec,
    create_subprocess_shell,
)
lazy from .taskgroups import (
    TaskGroup,
)
lazy from .threads import (
    to_thread,
)
lazy from .timeouts import (
    Timeout,
    timeout,
    timeout_at,
)

__all__ = (
    'capture_call_graph',
    'format_call_graph',
    'print_call_graph',
    'FrameCallGraphEntry',
    'FutureCallGraph',
    'start_guest_run',
    'Lock',
    'Event',
    'Condition',
    'Semaphore',
    'BoundedSemaphore',
    'Barrier',
    'Queue',
    'PriorityQueue',
    'LifoQueue',
    'QueueFull',
    'QueueEmpty',
    'QueueShutDown',
    'StreamReader',
    'StreamWriter',
    'StreamReaderProtocol',
    'open_connection',
    'start_server',
    'create_subprocess_exec',
    'create_subprocess_shell',
    'TaskGroup',
    'to_thread',
    'Timeout',
    'timeout',
    'timeout_at',
)

if hasattr(socket, 'AF_UNIX'):
    lazy from .streams import (
        open_unix_connection,
        start_unix_server,
    )
    __all__ += (
        'open_unix_connection',
        'start_unix_server',
    )

__all__ += (base_events.__all__ +
            coroutines.__all__ +
            events.__all__ +
            exceptions.__all__ +
            futures.__all__ +
            protocols.__all__ +
            runners.__all__ +
            tasks.__all__ +
            transports.__all__)

if sys.platform == 'win32':  # pragma: no cover
    from .windows_events import *
    __all__ += windows_events.__all__
else:
    from .unix_events import *  # pragma: no cover
    __all__ += unix_events.__all__
