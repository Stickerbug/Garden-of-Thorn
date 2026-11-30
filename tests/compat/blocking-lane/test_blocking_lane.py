"""Native-thread compatibility exercise; touches only a synthetic WAL file."""

from __future__ import annotations

import asyncio
from contextlib import closing
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from gtn.infrastructure.blocking_lane import BoundedBlockingLane, LaneDraining, LaneFull


async def wait(flag: asyncio.Event) -> None:
    await asyncio.wait_for(flag.wait(), 5)


class BlockingLaneTests(unittest.IsolatedAsyncioTestCase):
    async def test_admitted_writes_survive_cancel_and_drain_without_overflow_writes(self):
        with TemporaryDirectory(prefix='gtn-blocking-lane-') as tmp:
            path = Path(tmp) / 'synthetic.sqlite3'
            with closing(sqlite3.connect(path)) as setup, setup:
                self.assertEqual(setup.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
                setup.execute('CREATE TABLE receipts (seq INTEGER PRIMARY KEY, amount INTEGER NOT NULL)')
            loop = asyncio.get_running_loop()
            owner_thread = threading.current_thread()
            started = asyncio.Event()
            release = threading.Event()
            observed = []

            def write(seq, amount):
                observed.append((seq, threading.current_thread()))
                # One connection belongs to the worker throughout the transaction;
                # don't leak the connection to the loop or share it across workers.
                with closing(sqlite3.connect(path, timeout=1)) as conn, conn:
                    conn.execute('INSERT INTO receipts VALUES (?, ?)', (seq, amount))
                    if seq == 1:
                        loop.call_soon_threadsafe(started.set)
                        if not release.wait(6):
                            raise TimeoutError('test did not release the first write')
                return seq, amount

            def read():
                with closing(sqlite3.connect(path, timeout=1)) as conn:
                    return conn.execute('SELECT seq, amount FROM receipts ORDER BY seq').fetchall()

            async def intercept(receipt, began):
                began.set()
                return await receipt.result()

            lane = BoundedBlockingLane(workers=1, queued=1)
            close_b = None
            try:
                first = lane.submit(lambda: write(1, 29))
                await wait(started)
                second = lane.submit(lambda: write(2, 2))
                self.assertEqual(lane.unfinished, 2)
                with self.assertRaises(LaneFull):
                    lane.submit(lambda: write(90, 90))
                tasks_and_flags = [(asyncio.create_task(intercept(item, flag)), flag)
                                   for item, flag in ((first, asyncio.Event()), (second, asyncio.Event()))]
                for task, flag in tasks_and_flags:
                    await wait(flag)
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                self.assertEqual(lane.unfinished, 2)
                with self.assertRaises(LaneFull):
                    lane.submit(lambda: write(91, 91))
                self.assertEqual(await asyncio.to_thread(read), [])  # WAL: active transaction not yet visible
                self.assertEqual([seq for seq, _ in observed], [1])

                lane.start_draining()
                with self.assertRaises(LaneDraining):
                    lane.submit(lambda: write(92, 92))
                close_began = asyncio.Event()

                async def close_waiter():
                    close_began.set()
                    await lane.aclose()

                close_a = asyncio.create_task(close_waiter())
                await wait(close_began)
                close_a.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await close_a
                self.assertEqual(lane.unfinished, 2)
                close_b = asyncio.create_task(lane.aclose())
            finally:
                release.set()
                await asyncio.wait_for(lane.aclose(), 6)
                if close_b is not None:
                    await close_b
            self.assertEqual(await first.result(), (1, 29))
            self.assertEqual(await second.result(), (2, 2))
            self.assertEqual(await asyncio.to_thread(read), [(1, 29), (2, 2)])
            self.assertEqual([seq for seq, _ in observed], [1, 2])
            self.assertIs(observed[0][1], observed[1][1])
            self.assertIsNot(observed[0][1], owner_thread)
            self.assertFalse(observed[0][1].is_alive())
            self.assertEqual(lane.unfinished, 0)
            with self.assertRaises(LaneDraining):
                lane.submit(lambda: write(93, 93))

    async def test_failed_sql_transaction_remains_failed_and_releases_capacity(self):
        with TemporaryDirectory(prefix='gtn-blocking-lane-') as tmp:
            path = Path(tmp) / 'synthetic.sqlite3'
            with closing(sqlite3.connect(path)) as setup, setup:
                setup.execute('CREATE TABLE balances (value INTEGER NOT NULL)')
                setup.execute('INSERT INTO balances VALUES (29)')

            def fail():
                with closing(sqlite3.connect(path, timeout=1)) as conn, conn:
                    conn.execute('UPDATE balances SET value = 999')
                    conn.execute('UPDATE balances SET value = NULL')

            def next_write():
                with closing(sqlite3.connect(path, timeout=1)) as conn, conn:
                    before = conn.execute('SELECT value FROM balances').fetchone()[0]
                    conn.execute('UPDATE balances SET value = value + 2')
                    return before, conn.execute('SELECT value FROM balances').fetchone()[0]

            lane = BoundedBlockingLane(workers=1, queued=0)
            try:
                failing = lane.submit(fail)
                for _ in range(2):
                    with self.assertRaises(sqlite3.IntegrityError):
                        await failing.result()
                self.assertEqual(lane.unfinished, 0)
                self.assertEqual(await lane.submit(next_write).result(), (29, 31))
            finally:
                await lane.aclose()

    async def test_two_workers_overlap_but_third_never_starts(self):
        loop = asyncio.get_running_loop()
        starts = [asyncio.Event(), asyncio.Event()]
        release = threading.Event()

        def sync(index):
            loop.call_soon_threadsafe(starts[index].set)
            if not release.wait(6):
                raise TimeoutError('test did not release both workers')
            return threading.current_thread()

        lane = BoundedBlockingLane(workers=2, queued=0)
        try:
            a = lane.submit(lambda: sync(0))
            b = lane.submit(lambda: sync(1))
            for flag in starts:
                await wait(flag)
            self.assertEqual(lane.unfinished, 2)
            with self.assertRaises(LaneFull):
                lane.submit(lambda: self.fail('refused work executed'))
        finally:
            release.set()
            await lane.aclose()
        ta, tb = await a.result(), await b.result()
        self.assertIsNot(ta, tb)
        self.assertFalse(ta.is_alive())
        self.assertFalse(tb.is_alive())

    async def test_explicit_loop_ownership_and_no_submit_after_empty_close(self):
        lane = BoundedBlockingLane(workers=1, queued=0)
        receipt = lane.submit(lambda: 'detached result')
        try:
            self.assertEqual(await receipt.result(), 'detached result')

            async def foreign():
                with self.assertRaisesRegex(RuntimeError, 'another loop'):
                    lane.submit(lambda: self.fail('foreign submission executed'))
                with self.assertRaisesRegex(RuntimeError, 'another loop'):
                    await receipt.result()
                with self.assertRaisesRegex(RuntimeError, 'another loop'):
                    await lane.aclose()

            await asyncio.to_thread(lambda: asyncio.run(foreign()))
        finally:
            await lane.aclose()
        self.assertEqual(lane.unfinished, 0)
        with self.assertRaises(LaneDraining):
            lane.submit(lambda: self.fail('closed submission executed'))

    async def test_rejects_invalid_capacity_without_starting_threads(self):
        for workers, queued in ((0, 0), (1, -1), (True, 1), (1, False), (1.0, 1)):
            with self.subTest(workers=workers, queued=queued), self.assertRaises(ValueError):
                BoundedBlockingLane(workers=workers, queued=queued)


if __name__ == '__main__':
    unittest.main(verbosity=2)
