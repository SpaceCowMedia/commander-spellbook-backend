import _thread
import logging
import os
import signal
import threading
from types import FrameType
from django.utils.autoreload import DJANGO_AUTORELOAD_ENV, run_with_reloader
from django_tasks.backends.database.management.commands.db_worker import Command as DbWorkerCommand, Worker
from django_tasks.backends.database.models import DBTaskResult

logger = logging.getLogger(__name__)

STOP_TIMEOUT_ENV_VAR = 'TASK_STOP_TIMEOUT'
MEMINFO_PATH = '/proc/meminfo'
CGROUP_PATH = '/sys/fs/cgroup'
MEMORY_POLL_INTERVAL = 1.0
# leaves the time to record the failure before the OOM killer or the kubelet, which evicts pods under 100Mi, step in
MEMORY_RESERVE = 1024 ** 3
INTERRUPT_SIGNAL = getattr(signal, 'SIGUSR1', None) or getattr(signal, 'SIGBREAK')


class TaskInterrupted(KeyboardInterrupt):
    '''A KeyboardInterrupt passes through the task's handlers of Exception and makes psycopg cancel the query in flight.'''


def format_memory(value: int) -> str:
    return f'{value / 1024 ** 3:.2f} GiB'


def read_values(path: str, separator: str | None = None) -> dict[str, int]:
    with open(path) as file:
        return {name.strip(): int(value.split()[0]) for name, value in (line.split(separator, 1) for line in file)}


def available_memory(meminfo_path: str = MEMINFO_PATH, cgroup_path: str = CGROUP_PATH) -> int:
    '''The free memory and the page cache the kernel can drop at once, of the machine and, under a limit, of the
    container: the estimate the kubelet makes, stricter than MemAvailable.'''
    meminfo = read_values(meminfo_path, ':')
    available = (meminfo['MemFree'] + meminfo['Inactive(file)']) * 1024
    try:
        with open(os.path.join(cgroup_path, 'memory.max')) as limit_file:
            limit = limit_file.read().strip()
        with open(os.path.join(cgroup_path, 'memory.current')) as current_file:
            current = int(current_file.read())
        inactive_file = read_values(os.path.join(cgroup_path, 'memory.stat'))['inactive_file']
    except OSError:
        return available
    return available if limit == 'max' else min(available, int(limit) - current + inactive_file)


class StoppingWorker(Worker):
    '''Fails the running task instead of leaving it RUNNING: some time after a SIGTERM, or when memory runs low,
    before the worker is killed without the time to record anything.'''

    def __init__(self, *, stop_timeout: float, memory_reserve: int | None, **kwargs):
        super().__init__(**kwargs)
        self.stop_timeout = stop_timeout
        self.memory_reserve = memory_reserve
        self.interruptible = False
        self.interrupt_reason: str | None = None
        self.stop_timer: threading.Timer | None = None
        self.stopped = threading.Event()

    def configure_signals(self) -> None:
        super().configure_signals()
        signal.signal(INTERRUPT_SIGNAL, self.interrupt_task)

    def reset_signals(self) -> None:
        super().reset_signals()
        signal.signal(INTERRUPT_SIGNAL, signal.SIG_DFL)

    def run(self) -> None:
        if self.memory_reserve is not None:
            threading.Thread(target=self.watch_memory, args=(self.memory_reserve,), name='memory-guard', daemon=True).start()
        try:
            super().run()
        finally:
            self.stopped.set()

    def run_task(self, db_task_result: DBTaskResult) -> None:
        # once the outcome is being recorded, interrupting would leave the task running
        for method in ('set_succeeded', 'set_failed'):
            setattr(db_task_result, method, self.uninterruptible(getattr(db_task_result, method)))
        self.interruptible = True
        try:
            super().run_task(db_task_result)
        finally:
            self.interruptible = False
            if self.stop_timer is not None:
                self.stop_timer.cancel()

    def uninterruptible(self, method):
        def wrapper(*args, **kwargs):
            self.interruptible = False
            return method(*args, **kwargs)
        return wrapper

    def shutdown(self, signum: int, frame: FrameType | None) -> None:
        if not self.running_task:
            return super().shutdown(signum, frame)
        if not self.running:
            return self.request_interrupt(f'Received {signal.strsignal(signum)} again while the worker was stopping')
        self.running = False
        logger.warning('Received %s - stopping the running task unless it finishes within %s seconds', signal.strsignal(signum), self.stop_timeout)
        self.stop_timer = threading.Timer(
            self.stop_timeout,
            self.request_interrupt,
            args=(f'Received {signal.strsignal(signum)} and the task did not finish within the {self.stop_timeout} seconds it was given',),
        )
        self.stop_timer.daemon = True
        self.stop_timer.start()

    def request_interrupt(self, reason: str) -> None:
        '''Where threads can be signalled, the signal also wakes the main thread up from a blocking call.'''
        if self.interrupt_reason is None:
            self.interrupt_reason = reason
        if hasattr(signal, 'pthread_kill'):
            signal.pthread_kill(threading.main_thread().ident, INTERRUPT_SIGNAL)  # type: ignore[arg-type]
        else:
            _thread.interrupt_main(INTERRUPT_SIGNAL)

    def interrupt_task(self, signum: int, frame: FrameType | None) -> None:
        if self.interrupt_reason is None:
            return self.shutdown(signum, frame)
        if self.interruptible:
            self.interruptible = False
            self.running = False
            raise TaskInterrupted(self.interrupt_reason)

    def watch_memory(self, reserve: int) -> None:
        while not self.stopped.wait(MEMORY_POLL_INTERVAL):
            if not self.running_task:
                continue
            available = available_memory()
            if available < reserve:
                logger.error('%s of memory left, under the reserve of %s - stopping the running task', format_memory(available), format_memory(reserve))
                self.request_interrupt(f'Only {format_memory(available)} of memory was left, under the reserve of {format_memory(reserve)}')
                return


class Command(DbWorkerCommand):
    help = f'Runs the database task worker, failing the running task {STOP_TIMEOUT_ENV_VAR} seconds after a SIGTERM, or on Linux when less than {format_memory(MEMORY_RESERVE)} of memory is left'

    def handle(self, *, verbosity: int, reload: bool, **options) -> None:
        self.configure_logging(verbosity)
        if reload and options['batch']:
            logger.warning('--reload and --batch cannot be specified together, disabling autoreload')
            reload = False
        stop_timeout = float(os.environ.get(STOP_TIMEOUT_ENV_VAR, '0'))
        # elsewhere the system swaps instead of killing the worker, and an allocation that fails raises a MemoryError
        memory_reserve = MEMORY_RESERVE if os.path.exists(MEMINFO_PATH) else None
        worker = StoppingWorker(
            stop_timeout=stop_timeout,
            memory_reserve=memory_reserve,
            queue_names=options['queue_name'].split(','),
            interval=options['interval'],
            batch=options['batch'],
            backend_name=options['backend_name'],
            startup_delay=options['startup_delay'],
            max_tasks=options['max_tasks'],
            worker_id=options['worker_id'],
        )
        if reload:
            if os.environ.get(DJANGO_AUTORELOAD_ENV) == 'true':
                worker.configure_signals()
            run_with_reloader(worker.run)
        else:
            worker.configure_signals()
            worker.run()
