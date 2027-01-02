"""File-plan worker factories and state keyed by source database, workspace, album and set."""
from collections import OrderedDict
from .operations import Operations


class FileWorkflow:
    def __init__(self):
        self.records = OrderedDict()
        self.closed_exports = set()

    @staticmethod
    def key(kind, context):
        return (str(context['store'].path), str(context['root']), context['album'],
                kind, context.get('set_id') if kind == 'export' else None)

    def set_record(self, key, record):
        self.records[key] = record
        self.records.move_to_end(key)
        while len(self.records) > 12:
            expired, _ = self.records.popitem(last=False)
            self.closed_exports.discard(expired)

    def invalidate_album(self, context):
        for key, record in list(self.records.items()):
            saved = record.get('context', {})
            if (record['state'] == 'ready' and saved.get('album') == context['album']
                    and saved.get('root') == context['root'] and saved.get('store') is context['store']):
                self.set_record(key, dict(record, state='stale',
                    message='照片组已更新，请重新检查后执行。'))

    def cancel_queued(self, requests):
        for _, _, context in requests:
            key = context.get('operation_key')
            record = self.records.get(key)
            if record and record['state'] == 'busy':
                self.set_record(key, dict(record, state='ready' if record.get('plan') else 'cancelled',
                    message='排队已取消，可重新操作。'))

    @staticmethod
    def check_job(context, kind):
        service = Operations(context['store'], context['root'])
        album = context['album']

        def work(progress, control):
            service.control, service.progress = control, progress
            if kind == 'export':
                return service.export_set(context['set_id'])
            if kind == 'fill_raw':
                return service.fill_selected_raws(album)
            if kind == 'orphan':
                return service.orphan_raws(album)
            raise ValueError(kind)
        return work

    @staticmethod
    def execute_job(context, plan):
        service = Operations(context['store'], context['root'])

        def work(progress, control):
            return dict(service.execute(plan['id'], progress, control), plan=plan)
        return work

    @staticmethod
    def deletion_job(context, ids):
        service = Operations(context['store'], context['root'])
        album = context['album']

        def work(progress, control):
            service.control, service.progress = control, progress
            plan = service.deletion(album, True, asset_ids=ids)
            result = service.execute(plan['id'], progress, control) if plan['actions'] else dict(done=0,total=0,state='empty',error='')
            return dict(result, plan=plan)
        return work

    @staticmethod
    def selection_job(context, asset, remove):
        def work(progress, control):
            service = Operations(context['store'], context['root'])
            operation = service.remove_selected if remove else service.add_to_selected
            return operation(context['album'], asset, progress, control)
        return work

    @staticmethod
    def reconcile_job(context):
        service = Operations(context['store'], context['root'])
        return lambda progress, control: service.reconcile_interrupted(context['album'], progress, control)

    @staticmethod
    def restore_job(context, journal_id):
        service = Operations(context['store'], context['root'])
        return lambda progress, control: service.restore(journal_id)

    @staticmethod
    def style_job(context, service, set_id, reference):
        def work(progress, control):
            import tempfile
            service.cache_root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='job-', dir=service.cache_root) as job:
                prepared = service.prepare(set_id, reference, job, progress, control)
                if not control.checkpoint():
                    return {'cancelled': True}
                operations = Operations(context['store'], context['root'], render_cache_root=service.cache_root)
                operations.control, operations.progress = control, progress
                plan = operations.export_styled_set(set_id, prepared)
                result = operations.execute(plan['id'], progress, control)
                return {**result, 'folder': plan['output_folder'], 'warnings': prepared['warnings'], 'conflicts':plan['warnings']}
        return work
