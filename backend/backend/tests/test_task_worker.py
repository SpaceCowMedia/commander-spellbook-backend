import os
import signal
import tempfile
import threading
import time
from unittest.mock import patch
from django.tasks import task
from django.test import SimpleTestCase, TransactionTestCase
from django_tasks.backends.database.models import DBTaskResult
from django_tasks.base import TaskResultStatus
from backend.management.commands.task_worker import INTERRUPT_SIGNAL, StoppingWorker, available_memory

TASK_DURATION = 30.0


@task()
def long_task() -> str:
    deadline = time.monotonic() + TASK_DURATION
    while time.monotonic() < deadline:
        time.sleep(0.01)
    return 'finished'


@task()
def short_task() -> str:
    return 'finished'


class MemoryTests(SimpleTestCase):
    def write(self, directory: str, name: str, content: str) -> str:
        path = os.path.join(directory, name)
        with open(path, 'w') as file:
            file.write(content)
        return path

    def test_available_memory_is_the_free_memory_and_the_inactive_page_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            meminfo = self.write(directory, 'meminfo', 'MemTotal:       16000 kB\nMemFree:          600 kB\nMemAvailable:    5000 kB\nActive(file):    1000 kB\nInactive(file):   300 kB\nHugePages_Total:       0\n')
            self.assertEqual(available_memory(meminfo, os.path.join(directory, 'no-cgroup')), 900 * 1024)
            self.write(directory, 'memory.max', 'max\n')
            self.write(directory, 'memory.current', '100000\n')
            self.write(directory, 'memory.stat', 'anon 60000\nactive_file 10000\ninactive_file 30000\n')
            self.assertEqual(available_memory(meminfo, directory), 900 * 1024)
            self.write(directory, 'memory.max', '200000\n')
            self.assertEqual(available_memory(meminfo, directory), 130000)


class StoppingWorkerTests(TransactionTestCase):
    def setUp(self):
        signals = (signal.SIGINT, signal.SIGTERM, getattr(signal, 'SIGQUIT', signal.SIGINT), INTERRUPT_SIGNAL)
        self.handlers = {s: signal.getsignal(s) for s in signals}
        self.addCleanup(lambda: [signal.signal(s, h) for s, h in self.handlers.items()])

    def worker(self, stop_timeout: float = 0.0, memory_reserve: int | None = None) -> StoppingWorker:
        worker = StoppingWorker(
            stop_timeout=stop_timeout,
            memory_reserve=memory_reserve,
            queue_names=['default'],
            interval=0.1,
            batch=True,
            backend_name='default',
            startup_delay=False,
            max_tasks=None,
            worker_id='test-worker',
        )
        worker.configure_signals()
        return worker

    def run_until_stopped(self, worker: StoppingWorker, signals: list[tuple[float, int]], enqueued) -> DBTaskResult:
        result = enqueued.enqueue()
        for delay, signum in signals:
            timer = threading.Timer(delay, signal.raise_signal, args=(signum,))
            timer.start()
            self.addCleanup(timer.cancel)
        started = time.monotonic()
        try:
            worker.run()
        except SystemExit:
            pass
        self.assertLess(time.monotonic() - started, TASK_DURATION / 2)
        return DBTaskResult.objects.get(pk=result.id)

    def assertInterrupted(self, db_task_result: DBTaskResult, reason: str):
        self.assertEqual(db_task_result.status, TaskResultStatus.FAILED)
        self.assertEqual(db_task_result.exception_class_path, 'backend.management.commands.task_worker.TaskInterrupted')
        self.assertIn(reason, db_task_result.traceback)

    def test_a_sigterm_fails_the_task_that_does_not_finish_in_time(self):
        db_task_result = self.run_until_stopped(self.worker(stop_timeout=0.2), [(0.2, signal.SIGTERM)], long_task)
        self.assertInterrupted(db_task_result, 'did not finish within the 0.2 seconds it was given')

    def test_a_second_sigterm_fails_the_task_at_once(self):
        worker = self.worker(stop_timeout=TASK_DURATION)
        db_task_result = self.run_until_stopped(worker, [(0.2, signal.SIGTERM), (0.4, signal.SIGTERM)], long_task)
        self.assertInterrupted(db_task_result, 'again while the worker was stopping')

    def test_a_task_finishing_in_time_succeeds_and_the_worker_stops(self):
        worker = self.worker(stop_timeout=TASK_DURATION)
        result = short_task.enqueue()
        with patch.object(StoppingWorker, 'run_task', autospec=True, side_effect=self.signal_then_run(StoppingWorker.run_task)):
            worker.run()
        db_task_result = DBTaskResult.objects.get(pk=result.id)
        self.assertEqual(db_task_result.status, TaskResultStatus.SUCCEEDED)
        self.assertFalse(worker.running)

    def signal_then_run(self, run_task):
        def wrapper(worker, db_task_result):
            worker.running_task = True
            signal.raise_signal(signal.SIGTERM)
            return run_task(worker, db_task_result)
        return wrapper

    def test_running_low_on_memory_fails_the_task(self):
        with patch('backend.management.commands.task_worker.available_memory', return_value=1024 ** 3):
            db_task_result = self.run_until_stopped(self.worker(memory_reserve=2 * 1024 ** 3), [], long_task)
        self.assertInterrupted(db_task_result, 'Only 1.00 GiB of memory was left, under the reserve of 2.00 GiB')

    def test_enough_memory_left_lets_the_task_finish(self):
        with patch('backend.management.commands.task_worker.available_memory', return_value=2 * 1024 ** 3):
            worker = self.worker(memory_reserve=1024 ** 3)
            result = short_task.enqueue()
            worker.run()
        self.assertEqual(DBTaskResult.objects.get(pk=result.id).status, TaskResultStatus.SUCCEEDED)
