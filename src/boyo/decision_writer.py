"""Serialize photo decisions, count in-flight work and notify GUI after persistence."""
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor


class DecisionWriter:
    def __init__(self, notify):
        self.notify = notify
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='boyo-decisions')
        self.pending = Counter()
        self.ids = defaultdict(Counter)

    def submit(self, target, prepare, source, done, *, ids=(), persist=True, expected=None):
        store, album = target['store'], target['album']
        key = (store.path, album)
        ids = tuple(ids)
        self.pending[key] += 1
        self.ids[key].update(ids)

        def save():
            decisions, error = {}, None
            try:
                decisions, context = prepare()
                if decisions and persist:
                    kwargs={}
                    if expected is not None:
                        from .store import decision_content
                        kwargs={'expected':expected,'content':decision_content(target['root'],decisions,expected,store)}
                    store.decide_many(decisions, context, source=source, **kwargs)
            except Exception as exc:
                error = str(exc)
            try:
                self.notify(key, (decisions, source, done, ids), error)
            except RuntimeError:
                # GUI has closed; persistence is already complete.
                pass

        self.pool.submit(save)

    def settle(self, key, ids):
        self.pending[key] -= 1
        if not self.pending[key]:
            del self.pending[key]
            self.ids.pop(key, None)
        else:
            counts = self.ids[key]
            counts.subtract(ids)
            for aid in ids:
                if counts[aid] == 0:
                    del counts[aid]
