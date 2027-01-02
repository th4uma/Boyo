"""Regression coverage for 0.8.12 audit findings using only synthetic photos."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
import json
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
from PySide6.QtWidgets import QApplication
from boyo.analysis import analyze
from boyo.collections import Collections
from boyo.config import Runtime
from boyo.decision_writer import DecisionWriter
from boyo.gui import MainWindow
from boyo.imaging import FEATURE_VERSION, thumbnail_path
from boyo.library_loader import LibraryLoader
from boyo.operations import Operations
from boyo.preferences import feedback_data
from boyo.scanner import Scanner
from boyo.store import Store, decision_identity, STALE_DECISION
from boyo.task_scheduler import TaskScheduler
from boyo.tasks import Control, TaskCancelled


class AuditRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='boyo-audit-')
        self.root=Path(self.tmp.name)/'photos'
        self.album=self.root/'A'
        for d in ('jpg','raw','成片','精选/jpg','精选/raw'):
            (self.album/d).mkdir(parents=True,exist_ok=True)
        self.runtime=Runtime(Path(self.tmp.name)/'local')
        self.runtime.prepare()
        self.store=Store(self.runtime.database(self.root))
        self.scanner=Scanner(self.store,self.root)
        self.ops=Operations(self.store,self.root)
        self.windows=[]
        self.release=threading.Event()

    def tearDown(self):
        self.release.set()
        for win in self.windows:
            win.close()
            win.settings_writer.pool.shutdown(wait=True)
            win.decision_pool.shutdown(wait=True)
            win.thumbnail_loader.pool.waitForDone(2000)
            win.thumbnail_loader.cache_pool.waitForDone(2000)
            win.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def wait(self,condition,timeout=5):
        until=time.monotonic()+timeout
        while not condition() and time.monotonic()<until:
            self.app.processEvents();time.sleep(.005)
        self.assertTrue(condition())

    def window(self,**kwargs):
        settings=self.runtime.settings()
        self.windows.append(MainWindow(self.store,self.runtime,self.root,settings,**kwargs))
        return self.windows[-1]

    def jpg(self,relative,color='red',size=(96,72)):
        p=self.album/relative
        Image.new('RGB',size,color).save(p,'JPEG')
        return p

    def raw(self,name='photo.arw'):
        p=self.album/'raw'/name;p.write_bytes(b'synthetic RAW '+name.encode())
        return p

    def scan(self):
        self.assertTrue(self.scanner.scan(self.album)['complete'])

    def asset(self,path):
        return next(a for a in self.store.assets('A') if a['path']=='A/'+path)

    def pending_pair(self):
        jpg=self.jpg('jpg/photo.jpg');raw=self.raw()
        self.scan();self.store.decide([self.asset('jpg/photo.jpg')['id']],'delete','manual')
        return jpg,raw

    def test_new_raw_in_old_delete_plan_is_refused_before_first_move(self):
        jpg,raw=self.pending_pair()
        plan=self.ops.deletion('A');self.assertEqual(len(plan['actions']),2)
        alternate=self.raw('photo.nef')
        with self.assertRaisesRegex(ValueError,'配对'):
            self.ops.execute(plan['id'])
        self.assertTrue(jpg.exists() and raw.exists() and alternate.exists())
        self.assertEqual(self.store.rows('SELECT * FROM journal'),[])
        self.assertEqual(self.ops.deletion('A')['actions'],[])

    def test_new_raw_in_old_orphan_plan_is_refused(self):
        raw=self.raw();plan=self.ops.orphan_raws('A');self.assertEqual(len(plan['actions']),1)
        alternate=self.raw('photo.nef')
        with self.assertRaises(ValueError):self.ops.execute(plan['id'])
        self.assertTrue(raw.exists() and alternate.exists())
        self.assertEqual(self.ops.orphan_raws('A')['actions'],[])

    def test_new_xmp_requires_fresh_plan_including_xmp(self):
        jpg,raw=self.pending_pair();plan=self.ops.deletion('A');xmp=raw.with_suffix('.xmp')
        xmp.write_text('edit',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'重新生成'):self.ops.execute(plan['id'])
        self.assertTrue(all(p.exists() for p in (jpg,raw,xmp)))
        fresh=self.ops.deletion('A');self.assertEqual(len(fresh['actions']),3)
        self.assertEqual(self.ops.execute(fresh['id'])['done'],3)
        self.assertFalse(any(p.exists() for p in (jpg,raw,xmp)))

    def test_click_queued_before_rescan_cannot_label_new_file(self):
        p=self.jpg('jpg/photo.jpg');self.scan()
        a=self.asset('jpg/photo.jpg');win=self.window()
        win.decision_pool.submit(self.release.wait)
        win.submit_decisions({a['id']:'delete'},'manual')
        self.jpg('jpg/photo.jpg','blue',(135,79));self.scan()
        self.assertNotEqual(decision_identity(self.asset('jpg/photo.jpg')),decision_identity(a))
        self.release.set();self.wait(lambda:not win.saving_decisions)
        self.assertEqual(self.store.asset(a['id'])['decision'],'pending')
        self.assertEqual(self.store.rows('SELECT * FROM feedback'),[])
        self.assertIn(STALE_DECISION,win.status.text())
        self.assertEqual(win.asset_by_id[a['id']]['size'],p.stat().st_size)

    def test_commit_rejects_entire_batch_when_one_visible_identity_changed(self):
        self.jpg('jpg/one.jpg');self.jpg('jpg/two.jpg');self.scan()
        rows=self.store.assets('A');versions={a['id']:decision_identity(a) for a in rows}
        self.jpg('jpg/two.jpg','green',(160,81));self.scan()
        with self.assertRaisesRegex(ValueError,STALE_DECISION):
            self.store.decide_many(dict.fromkeys(versions,'delete'),'manual',expected=versions)
        self.assertTrue(all(a['decision']=='pending' for a in self.store.assets('A')))
        self.assertEqual(self.store.rows('SELECT * FROM feedback'),[])

    def test_moved_file_with_failed_completion_note_is_reconciled_not_replayed(self):
        jpg,raw=self.pending_pair();plan=self.ops.deletion('A');write=self.store.execute
        failed=threading.Event()
        def fail_done(sql,args=()):
            if sql.startswith("UPDATE journal SET state='done'") and not failed.is_set():
                failed.set()
                raise sqlite3.OperationalError('transient completion failure')
            return write(sql,args)
        with patch.object(self.store,'execute',side_effect=fail_done):
            result=self.ops.execute(plan['id'])
        self.assertEqual(result['done'],0);self.assertEqual(result['state'],'partial')
        self.assertFalse(jpg.exists());self.assertTrue(raw.exists())
        self.assertTrue((self.root/plan['actions'][0]['dst']).exists())
        self.assertEqual(self.store.one('SELECT state FROM journal')['state'],'intent')
        self.assertTrue(self.store.has_interrupted_operations('A'))
        self.assertEqual(self.ops.reconcile_interrupted('A')['repaired'],1)
        self.assertFalse(self.store.has_interrupted_operations('A'))
        journal=self.store.one('SELECT * FROM journal')
        self.assertEqual(journal['state'],'done')
        self.ops.restore(journal['id']);self.assertTrue(jpg.exists() and raw.exists())

    def synthetic_features(self):
        features=[]
        from boyo.fs import sha256
        for a in self.store.assets('A'):
            if a['role']!='ordinary_jpeg':continue
            thumb=thumbnail_path(self.runtime,a)
            thumb.write_bytes(b'cached thumbnail');thumb.with_suffix('.npz').write_bytes(b'cached descriptor')
            features.append((a,{'sha256':sha256(self.root/a['path']),'phash':'000000000000000f',
                'dhash':'000000000000003f','vector':[0.]*9,'quality':.5,'metrics':{}}))
        self.store.save_features(features,FEATURE_VERSION)

    def run_analysis(self,strength):
        return analyze(self.store,self.runtime,self.root,'A',{'strength':strength,'analysis_workers':1},lambda *a:None,Control())

    def test_partial_analysis_signature_cannot_reuse_unrelated_group_rows(self):
        self.jpg('jpg/one.jpg','red');self.jpg('jpg/two.jpg','blue');self.scan();self.synthetic_features()
        geometric={'inliers':20,'inlier_ratio':.7,'overlap':.85,'spread':.4,'correlation':.93}
        with patch('boyo.quality.screen_quality',return_value={'cancelled':False,'candidates':0}),patch('boyo.vision.Matcher.compare',return_value=geometric):
            self.assertEqual(self.run_analysis('适中')['groups'],1)
            bad=self.album/'jpg/broken.jpg';bad.write_bytes(b'bad JPEG');self.scan()
            partial=self.run_analysis('保守')
            self.assertTrue(partial['failures']);self.assertEqual(partial['groups'],0)
            bad.unlink();self.scan()
            result=self.run_analysis('适中')
            self.assertFalse(result['reused_groups']);self.assertEqual(result['groups'],1)
            self.assertEqual(len(self.store.groups('A')),1)
            self.assertTrue(self.run_analysis('适中')['reused_groups'])

    def test_same_stem_ordinary_photos_participate_in_visual_comparison(self):
        self.jpg('abc.jpg','red');same=self.jpg('jpg/abc.jpg','blue')
        shutil.copy2(same,self.album/'jpg/other.jpg');self.scan();self.synthetic_features()
        with patch('boyo.quality.screen_quality',return_value={'cancelled':False,'candidates':0}),patch('boyo.vision.Matcher.compare',return_value=None):
            self.assertEqual(self.run_analysis('保守')['groups'],1)
        g=self.store.groups('A')[0]
        self.assertEqual(set(g['members']),{self.asset('jpg/abc.jpg')['id'],self.asset('jpg/other.jpg')['id']})

    def test_member_content_conflict_visible_in_native_grid_summary_and_export_preview(self):
        a=self.jpg('成片/one.jpg','red');b=self.jpg('成片/two.jpg','blue');self.scan()
        c=Collections(self.store,self.root);s1=c.create('A','一');s2=c.create('A','二')
        c.add(s1,self.asset('成片/one.jpg')['id']);c.add(s2,self.asset('成片/two.jpg')['id'])
        shutil.copyfile(a,b)
        stamp=b.stat();os.utime(b,ns=(stamp.st_atime_ns,stamp.st_mtime_ns+2_000_000_000));self.scan()
        win=self.window(initial_view='图集')
        self.assertEqual(win.selected_set(),s1)
        self.assertIn('内容重复',win.set_summary.text());self.assertIn('二',win.set_grid.item(0).toolTip())
        plan=self.ops.export_set(s1);self.assertIn('内容重复',plan['warnings'][0])
        self.assertEqual(self.ops.execute(plan['id'])['done'],1)
        self.assertEqual(len(c.items(s1)),1);self.assertEqual(len(c.items(s2)),1)

    def same_stamp_pair(self, first, second):
        a=self.jpg(first,'red');b=self.jpg(second,'blue')
        size=max(a.stat().st_size,b.stat().st_size)
        for p in (a,b):
            data=p.read_bytes()
            if len(data)<size:p.write_bytes(data+b'\0'*(size-len(data)))
        return a,b

    def overwrite_same_stamp(self, target, source):
        before=target.stat()
        self.assertEqual(before.st_size,source.stat().st_size)
        target.write_bytes(source.read_bytes())
        os.utime(target,ns=(before.st_atime_ns,before.st_mtime_ns))
        after=target.stat()
        self.assertEqual((after.st_size,after.st_mtime_ns),(before.st_size,before.st_mtime_ns))

    def test_same_stamp_replacement_rejects_old_known_view_before_marking(self):
        from boyo.fs import cached_digest
        a,b=self.same_stamp_pair('jpg/photo.jpg','jpg/new.jpg');self.scan()
        old=self.asset('jpg/photo.jpg');cached_digest(self.store,self.root,old['path'])
        win=self.window();self.assertTrue(win.asset_by_id[old['id']]['_sha256'])
        self.overwrite_same_stamp(a,b)
        win.submit_decisions({old['id']:'delete'},'manual')
        self.wait(lambda:not win.saving_decisions)
        self.assertEqual(self.store.asset(old['id'])['decision'],'pending')
        self.assertIn(STALE_DECISION,win.status.text())
        from boyo.fs import sha256
        updated=win.asset_by_id[old['id']]
        self.assertEqual(updated['_sha256'],sha256(a))
        self.assertNotEqual(thumbnail_path(self.runtime,old),thumbnail_path(self.runtime,updated))
        win.submit_decisions({old['id']:'delete'},'manual');self.wait(lambda:not win.saving_decisions)
        self.assertEqual(self.store.asset(old['id'])['decision'],'delete')

    def test_same_stamp_replacement_after_mark_cannot_move_even_if_cache_refreshed(self):
        from boyo.fs import sha256
        a,b=self.same_stamp_pair('jpg/photo.jpg','jpg/new.jpg');self.scan()
        old=self.asset('jpg/photo.jpg');win=self.window()
        win.submit_decisions({old['id']:'delete'},'manual');self.wait(lambda:not win.saving_decisions)
        original=sha256(a)
        self.assertEqual(self.store.one('SELECT sha256 FROM decision_digests WHERE asset_id=?',(old['id'],))['sha256'],original)
        self.overwrite_same_stamp(a,b)
        # Simulate a later regenerable digest writer observing the new file.
        self.store.execute('INSERT OR REPLACE INTO digests VALUES (?,?,?,?)',(old['path'],old['size'],old['mtime_ns'],sha256(a)))
        plan=self.ops.deletion('A')
        self.assertEqual(plan['actions'][0]['sha256'],original)
        result=self.ops.execute(plan['id']);self.assertEqual(result['done'],0)
        self.assertTrue(a.exists());self.assertTrue(b.exists())

    def test_same_stamp_member_change_is_visible_and_export_never_uses_old_preview(self):
        from boyo.fs import sha256
        a,b=self.same_stamp_pair('成片/one.jpg','成片/two.jpg');self.scan()
        c=Collections(self.store,self.root);s1=c.create('A','一');s2=c.create('A','二')
        c.add(s1,self.asset('成片/one.jpg')['id']);c.add(s2,self.asset('成片/two.jpg')['id'])
        stale=self.ops.export_set(s2);self.assertEqual(stale['warnings'],[])
        self.overwrite_same_stamp(b,a)
        live=self.ops.export_set(s2);self.assertIn('内容重复',live['warnings'][0])
        self.assertEqual(live['actions'][0]['sha256'],sha256(a))
        self.assertEqual(self.ops.execute(stale['id'])['done'],0)
        self.scan();self.assertEqual(c.conflicted_slots(s2),{0})
        win=self.window(initial_view='图集')
        self.assertIn('内容重复',win.set_summary.text())
        self.assertEqual(len(c.items(s2)),1)

    def test_learning_reads_only_selected_feedback_and_keeps_moved_label(self):
        for i in range(100):self.jpg(f'jpg/{i:03d}.jpg',size=(96+i,72))
        self.scan()
        for a in self.store.assets('A'):
            self.store.save_feature(a,FEATURE_VERSION,{'vector':[0.]*9,'quality':.5,'metrics':{}})
        aid=self.asset('jpg/030.jpg')['id'];self.store.decide([aid],'delete','manual')
        self.store.execute('UPDATE assets SET present=0 WHERE id=?',(aid,))
        seen=[];rows=self.store.rows
        def read(sql,args=()):
            result=rows(sql,args)
            if 'SELECT c.path,c.data' in sql:seen.append(len(result))
            return result
        with patch.object(self.store,'rows',side_effect=read):
            result=feedback_data(self.store)
        self.assertEqual(set(result),{aid});self.assertEqual(seen,[1,0])

    def test_xmp_validation_scales_linearly_and_checks_cancel(self):
        class Counting(list):
            reads=0
            def __iter__(self):
                for a in super().__iter__():
                    self.reads+=1;yield a
        def measure(n,cancel=False):
            assets=Counting();actions=[]
            for i in range(n):
                for j,(role,ext,folder) in enumerate((('ordinary_jpeg','jpg','jpg'),('ordinary_raw','arw','raw'),('sidecar','xmp','raw'))):
                    aid=3*i+j+1;key=str(i)
                    assets.append({'id':aid,'role':role,'logical_key':key,'stem':key,'path':f'A/{folder}/{i}.{ext}',
                                   'decision':'delete','protected':0,'metadata':'{}'})
                    actions.append({'asset_id':aid})
            byid={a['id']:a for a in assets};assets.reads=0
            ctrl=Control();self.ops.control=ctrl
            if cancel:ctrl.cancel.set()
            plan={'kind':'delete','actions':actions}
            self.ops._validate_raw_plan(plan,assets,byid,set(byid))
            return assets.reads
        self.assertEqual(measure(60),2*measure(30))
        with self.assertRaises(TaskCancelled):measure(60,True)

    def test_latest_album_finishes_while_obsolete_read_blocked(self):
        self.jpg('jpg/photo.jpg');self.scan();loader=LibraryLoader()
        entered=threading.Event();latest=threading.Event();seen=[];rows=self.store.assets
        def read(album):
            if album=='old':entered.set();self.release.wait(5)
            return rows('A')
        def emit(context,data,error):
            seen.append(context['album'])
            if context['album']=='new':latest.set()
        def submit(album):
            loader.submit(dict(store=self.store,album=album,runtime=self.runtime),asynchronous=True,emit=emit,finish=None)
        try:
            with patch.object(self.store,'assets',side_effect=read):
                submit('old');self.assertTrue(entered.wait(1))
                submit('new');self.assertTrue(latest.wait(2));self.assertFalse(self.release.is_set())
                self.release.set();loader.close()
            self.assertEqual(seen,['new'])
        finally:
            self.release.set();loader.close()

    def test_interrupted_read_uses_reserved_waiting_slot(self):
        scheduler=TaskScheduler()
        def request(kind):return (None,None,dict(store=self.store,root=self.root,album='A',kind=kind))
        r=request('重新分析');job=Mock(context=r[2],request=r,error=None,restart=False)
        job.control=Control();job.stop=job.control.cancel.set
        scheduler.running.append(job)
        self.assertEqual(scheduler.submit(request('加入精选')),'queued');self.assertTrue(job.restart)
        self.assertEqual(scheduler.submit(request('文件1')),'queued')
        self.assertEqual(scheduler.submit(request('文件2')),'queued')
        self.assertEqual(scheduler.submit(request('文件3')),'full')
        scheduler.finish(job)
        self.assertEqual(len(scheduler.queue),scheduler.max_waiting)
        self.assertEqual([r[2]['kind'] for r in scheduler.queue][:2],['加入精选','重新分析'])

    def test_initial_explicit_view_overrides_saved_position_exactly_once(self):
        self.jpg('jpg/photo.jpg');self.scan()
        settings=self.runtime.settings();settings['ui_positions']={self.store.path.stem+'|A':{'workspace':'sets'}}
        self.runtime.save_settings(settings)
        win=self.window(initial_view='文件整理',defer_loading=True)
        self.wait(lambda:win.loaded)
        self.assertEqual(win.workspaces.currentIndex(),1);self.assertEqual(win.tabs.currentIndex(),2)
        self.assertIsNone(win.initial_view)
        win.workspaces.setCurrentIndex(2);win.refresh()
        self.wait(lambda:win.read_context is None)
        self.assertEqual(win.tabs.currentIndex(),3)


if __name__=='__main__':
    unittest.main()
