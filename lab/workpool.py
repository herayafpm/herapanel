"""Run independent site tasks in parallel. Pure Python so it can be tested without root.

Rules: one task per site at a time, a cap on workers, and per-lane caps for heavy work.
Only the scheduler thread calls can() and submit(); worker threads only finish.
"""
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor

import obs


class Pool:
    def __init__(self, workers=4, lanes=None, connect=None):
        self.workers = workers
        self.lanes = dict(lanes or {})
        self.connect = connect
        self.executor = ThreadPoolExecutor(workers, thread_name_prefix='hera-task')
        self.lock = threading.Lock()
        self.busy = set()
        self.tasks = 0
        self.running = {}
        self.local = threading.local()

    @property
    def site(self):
        """Site the current thread works for. Used to scope temporary routes."""
        return getattr(self.local, 'site', None)

    @site.setter
    def site(self, name):
        self.local.site = name

    def can(self, name, lane=None, also=()):
        """`also` names more sites the task needs exclusively (a move that touches every site of an account)."""
        with self.lock:
            return (not ({name, *also} & self.busy) and self.tasks < self.workers
                    and (lane is None or self.running.get(lane, 0) < self.lanes.get(lane, self.workers)))

    def active(self):
        with self.lock:
            return self.tasks

    def submit(self, name, lane, task, *args, done=None, also=()):
        """Start task(db, *args). The caller must have checked can() just before."""
        names = {name, *also}
        with self.lock:
            if names & self.busy:
                raise RuntimeError('Site already busy: ' + name)
            self.busy |= names
            self.tasks += 1
            if lane:
                self.running[lane] = self.running.get(lane, 0) + 1

        def run():
            self.site = name
            db = self.connect() if self.connect else None
            try:
                task(db, *args)
            except Exception as exc:
                traceback.print_exc()
                obs.event('error', 'agent.task_failed', task=name, error=type(exc).__name__)
            finally:
                try:
                    if done:
                        done(name)
                except Exception as exc:
                    traceback.print_exc()
                    obs.event('error', 'agent.task_cleanup_failed', task=name, error=type(exc).__name__)
                if db is not None:
                    db.close()
                self.site = None
                with self.lock:
                    self.busy -= names
                    self.tasks -= 1
                    if lane:
                        self.running[lane] -= 1

        return self.executor.submit(run)

    def wait(self):
        self.executor.shutdown(wait=True)


class RouteTable:
    """Serialises route writes. Temporary routes (a site being provisioned or restored)
    stay registered under their owner until that owner clears them, so another task
    rewriting the config cannot drop them."""

    def __init__(self, render):
        self.lock = threading.RLock()
        self.extras = {}
        self.render = render

    def write(self, owner, compute, extra=None, token=None):
        with self.lock:
            extras = dict(self.extras)
            if extra:
                extras[owner or extra['linux_user']] = (extra, token)
            else:
                extras.pop(owner, None)
            active = list(compute())
            seen = {site['linux_user'] for site in active}
            private = None
            for site, secret in extras.values():
                if site['linux_user'] not in seen:
                    active.append(site)
                    seen.add(site['linux_user'])
                if secret:
                    if private:
                        raise RuntimeError('Only one private restore route is supported')
                    private = (site['linux_user'], secret)
            self.render(active, private)
            # Keep the registry unchanged when validation or rendering failed.
            self.extras = extras

    def release(self, owner, compute):
        """Drop an owner's temporary route and rewrite the config. True when something changed."""
        with self.lock:
            if owner not in self.extras:
                return False
            self.write(owner, compute)
            return True
