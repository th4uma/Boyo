"""Focused tests for the controller boundaries, in addition to GUI regressions."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from boyo.config import default_workspace
from boyo.decision_writer import DecisionWriter
from boyo.file_workflow import FileWorkflow
from boyo.library_loader import LibraryLoader
from boyo.task_scheduler import TaskScheduler


class ApplicationServiceTests(unittest.TestCase):
    def test_workspace_defaults_only_use_documented_layout(self):
        for checkout, expected in [('/a/b/c/tools/Boyo/repo','/a/b/c'),
                                   ('/a/b/c/some/project/checkout','/a/b/c/some/project/checkout')]:
            with patch('boyo.config.application_dir',return_value=Path(checkout)):
                self.assertEqual(default_workspace(),Path(expected))

    def test_queue_deduplicates_reads_but_not_file_jobs(self):
        scheduler=TaskScheduler()
        scheduler.thread=object()
        store=SimpleNamespace(path=Path('test.sqlite3'))
        def request(kind,album='A'):
            return (None,None,dict(store=store,album=album,kind=kind,set_id=None))
        self.assertEqual(scheduler.submit(request('重新分析')),'queued')
        self.assertEqual(scheduler.submit(request('重新分析')),'queued')
        self.assertEqual(len(scheduler.queue),1)
        for _ in range(3):
            self.assertEqual(scheduler.submit(request('执行文件清单')),'queued')
        self.assertEqual(scheduler.submit(request('执行文件清单')),'full')
        self.assertEqual(len(scheduler.queue),4)

    def test_snapshot_loader_rejects_stale_generations(self):
        loader=LibraryLoader()
        try:
            loader.serial=4
            loader.context={'serial':4}
            self.assertFalse(loader.accept({'serial':3}))
            self.assertEqual(loader.context,{'serial':4})
            self.assertTrue(loader.accept({'serial':4}))
            self.assertIsNone(loader.context)
        finally:
            loader.close()

    def test_file_workflows_are_bound_to_album_and_bounded(self):
        flow=FileWorkflow()
        store=SimpleNamespace(path=Path('test.sqlite3'))
        a=dict(store=store,root=Path('workspace'),album='A')
        b=dict(a,album='B')
        for context in (a,b):
            flow.set_record(flow.key('orphan',context),dict(context=context,state='ready'))
        flow.invalidate_album(a)
        self.assertEqual(flow.records[flow.key('orphan',a)]['state'],'stale')
        self.assertEqual(flow.records[flow.key('orphan',b)]['state'],'ready')
        for i in range(20):
            context=dict(a,set_id=i)
            flow.set_record(flow.key('export',context),dict(context=context,state='ready'))
        self.assertEqual(len(flow.records),12)

    def test_writer_settles_overlapping_decisions_without_losing_pending_ids(self):
        writer=DecisionWriter(lambda *args: None)
        store=SimpleNamespace(path=Path('db'),decide_many=lambda *a,**kw:None)
        target=dict(store=store,album='A')
        key=(store.path,'A')
        try:
            writer.submit(target,lambda:({1:'keep'},'manual'),'manual',None,ids=(1,))
            writer.submit(target,lambda:({1:'delete',2:'keep'},'manual'),'manual',None,ids=(1,2))
            writer.pool.submit(lambda:None).result(timeout=5)
            writer.settle(key,(1,))
            self.assertEqual(writer.pending[key],1)
            self.assertEqual(dict(writer.ids[key]),{1:1,2:1})
            writer.settle(key,(1,2))
            self.assertFalse(writer.pending)
            self.assertNotIn(key,writer.ids)
        finally:
            writer.pool.shutdown(wait=True)

    def test_pending_view_retains_rescued_photos_in_same_round(self):
        from boyo.view_models import gallery_projection
        assets=[dict(id=1,role='ordinary_jpeg',decision='delete'),
                dict(id=2,role='ordinary_jpeg',decision='pending')]
        by_id={a['id']:a for a in assets}
        rows,queue=gallery_projection('待删 JPG',assets,by_id,None)
        self.assertEqual([a['id'] for a in rows],[1])
        assets[0]['decision']='keep'
        assets[1]['decision']='delete'
        rows,queue=gallery_projection('待删 JPG',assets,by_id,queue)
        self.assertEqual([a['id'] for a in rows],[1,2])

    def test_workspace_projection_reuses_unchanged_source_cache(self):
        from boyo.view_models import workspace_summary
        assets=[dict(id=1,path='photo.jpg',role='ordinary_jpeg',decision='delete',
                     protected=False,metadata='{}')]
        groups=[];quality=[]
        summary=workspace_summary(assets,groups,quality,None)
        self.assertEqual((summary['cull'],summary['pending']),(1,{1}))
        self.assertIs(workspace_summary(assets,groups,quality,summary),summary)
