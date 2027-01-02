"""Album read snapshots, generation cancellation and concurrent decision overlays."""
from concurrent.futures import ThreadPoolExecutor
import json
import os

from .fs import EXCLUDED
from .screening import SECONDARY


def list_albums(root):
    with os.scandir(root) as entries:
        return sorted(p.name for p in entries if not p.name.startswith('.')
                      and p.name.lower() not in EXCLUDED and p.is_dir())


def read_review(store,album):
    groups=store.groups(album)
    run=store.analysis_summary(album)
    stamps=store.review_stamps(album) if any(g.get('screening_mode')==SECONDARY for g in groups) else {}
    return groups,json.loads(run['summary']) if run else None,stamps


def read_quality(store,runtime,album,assets):
    report=store.quality_report(album)
    mode=(report or {}).get('summary',{}).get('screening_mode')
    results=[]
    for result in (report or {}).get('results',[]):
        a=assets.get(result['id'])
        if a and a['role']=='ordinary_jpeg' and not a['protected'] and (a['size'],a['mtime_ns'])==(result['size'],result['mtime_ns']):
            results.append(result)
    if results:
        from .preferences import load_model,quality_hint
        model=load_model(runtime,store.path)
        for result in results:
            result['personal_keep']=quality_hint(model,assets[result['id']],{'metrics':result['metrics']}) if model else None
        results.sort(key=lambda r:(r['severity']!='明显问题',
            r['personal_keep'] if r['personal_keep'] is not None else .5,r['metrics'].get('acutance',1),r['path']))
    return bool(report),mode,results


class LibraryLoader:
    """Keep pending reads independent of GUI controls and drop stale generations."""
    def __init__(self):
        self.serial = 0
        self.future = None
        self.context = None
        self.changes = {}
        # One superseded blocking read must not delay the latest album.
        # At most two active reads, and only the newest queued future survives.
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='boyo-library')

    def submit(self, context, *, asynchronous, emit, finish):
        self.serial += 1
        self.changes = {}
        context = dict(context, serial=self.serial)
        self.context = context
        if self.future is not None:
            self.future.cancel()

        def current(): return context['serial']==self.serial

        def read():
            try:
                if not current():return
                store, album = context['store'], context['album']
                assets = store.assets(album)
                if not current():return
                by_id = {a['id']: a for a in assets}
                review=read_review(store,album)
                if not current():return
                quality=read_quality(store,context['runtime'],album,by_id)
                if not current():return
                result=(assets,by_id,review,quality)
            except Exception as exc:
                if not current():return
                if asynchronous:
                    emit(context, None, str(exc))
                else:
                    raise
            else:
                (emit if asynchronous else finish)(context, result, None)

        if asynchronous:
            self.future = self.pool.submit(read)
        else:
            read()

    def accept(self, context):
        if context['serial'] != self.serial:
            return False
        self.context = None
        return True

    def close(self):
        self.serial += 1
        self.pool.shutdown(wait=True, cancel_futures=True)
