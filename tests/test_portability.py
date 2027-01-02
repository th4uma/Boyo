import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from boyo.config import Runtime
from boyo.portability import bind_workspace,repair_workspace,open_workspace,binding_path,legacy_path
from boyo.store import Store

class PortabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name).resolve();self.root=self.base/'original'
        self.runtime=Runtime(self.root/'tools/Boyo/local');self.runtime.prepare()
        self.photo=self.root/'album/jpg/photo.jpg';self.photo.parent.mkdir(parents=True);self.photo.write_bytes(b'unchanged photograph')
        self.store=Store(self.runtime.database(self.root));st=self.photo.stat()
        self.store.execute("INSERT INTO albums VALUES ('album',0,1,'[]')")
        self.store.execute("INSERT INTO assets(album,path,stem,role,logical_key,size,mtime_ns,decision) VALUES (?,?,?,?,?,?,?,'keep')",
                           ('album','album/jpg/photo.jpg','photo','ordinary_jpeg','album/photo',st.st_size,st.st_mtime_ns))
        self.runtime.save_settings({'workspace':str(self.root),'last_album':'album'})
        bind_workspace(self.runtime,self.root,self.store.path)

    def copy(self):
        target=self.base/'moved';shutil.copytree(self.root,target)
        return target,Runtime(target/'tools/Boyo/local')

    def test_cache_cleanup_only_removes_unreferenced_generated_files(self):
        from boyo.imaging import thumbnail_path, prune_thumbnail_cache, _thumbnail_key
        from boyo.tasks import Control
        asset=self.store.assets('album')[0]
        live=thumbnail_path(self.runtime,asset);live.write_bytes(b'keep')
        legacy=live.with_name(_thumbnail_key(asset,legacy=True)+'.webp');legacy.write_bytes(b'legacy')
        stale=live.with_name('f'*64+'.webp');stale.write_bytes(b'regenerable')
        unknown=live.with_name('not-a-generated-cache.webp');unknown.write_bytes(b'unknown')
        self.store.execute('UPDATE assets SET present=0 WHERE id=?',(asset['id'],))
        result=prune_thumbnail_cache(self.runtime,Control(),lambda *a:None)
        self.assertEqual((result['removed'],result['bytes']),(1,len(b'regenerable')))
        self.assertFalse(stale.exists())
        self.assertTrue(all(p.is_file() for p in (live,legacy,unknown,self.photo,self.store.path)))

    def test_schema_upgrade_creates_consistent_legacy_backup_and_refuses_newer_schema(self):
        import sqlite3
        from contextlib import closing
        from boyo.store import SCHEMA,SCHEMA_VERSION
        old=self.runtime.home/'data'/'library-legacy-test.sqlite3'
        conn=sqlite3.connect(old)
        conn.executescript(SCHEMA);conn.execute("INSERT INTO albums VALUES ('old',0,1,'[]')");conn.commit();conn.close()
        store=Store(old)
        self.assertEqual(store.one('SELECT path FROM albums')['path'],'old')
        self.assertEqual(store.one('PRAGMA user_version')['user_version'],SCHEMA_VERSION)
        backup=old.parent/'backups'/f'{old.stem}-before-schema-{SCHEMA_VERSION}.sqlite3'
        with closing(sqlite3.connect(backup)) as snap:
            self.assertEqual(snap.execute('PRAGMA user_version').fetchone()[0],0)
            self.assertEqual(snap.execute('PRAGMA quick_check').fetchone()[0],'ok')
            self.assertEqual(snap.execute('SELECT path FROM albums').fetchone()[0],'old')
        with store.connect() as db:db.execute(f'PRAGMA user_version={SCHEMA_VERSION+1}')
        with self.assertRaises(ValueError):Store(old)
        with closing(sqlite3.connect(old)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0],SCHEMA_VERSION+1)

    def test_distinct_library_cache_isolation_and_relocation_preserves_cache_key(self):
        from boyo.imaging import thumbnail_path
        a = self.store.assets('album')[0]
        old = thumbnail_path(self.runtime,a)
        target, runtime = self.copy()
        # Opening a second library with identical relative metadata must
        # not reuse thumbnails or geometric descriptors of the first one.
        distinct = open_workspace(self.runtime,target)
        distinct.execute("INSERT INTO albums VALUES ('album',0,1,'[]')")
        distinct.execute("INSERT INTO assets(album,path,stem,role,logical_key,size,mtime_ns) VALUES (?,?,?,?,?,?,?)",
                         tuple(a[k] for k in ('album','path','stem','role','logical_key','size','mtime_ns')))
        self.assertNotEqual(old,thumbnail_path(self.runtime,distinct.assets('album')[0]))
        # Explicit relocation preserves the original bound database identity.
        old_name = old.name
        relocated = runtime.home/'data'/self.store.path.name
        self.assertEqual(old_name,thumbnail_path(runtime,Store(relocated).assets('album')[0]).name)

    def test_copied_workspace_does_not_auto_rebind_even_with_same_photos(self):
        target,runtime=self.copy()
        self.assertEqual(Path(runtime.settings()['workspace']),self.root)
        self.assertNotEqual(runtime.database(target).name,self.store.path.name)

    def test_explicit_relocation_keeps_database_bytes_and_decision(self):
        target,runtime=self.copy();old_db=runtime.home/'data'/self.store.path.name
        before=old_db.read_bytes()
        self.assertEqual(repair_workspace(runtime,target,confirmed=True)['database'],self.store.path.name)
        self.assertEqual(runtime.database(target),old_db)
        self.assertEqual(old_db.read_bytes(),before)
        self.assertEqual(Path(runtime.settings()['workspace']),target)
        self.assertEqual(Store(old_db).one('SELECT decision FROM assets')['decision'],'keep')
        self.assertEqual(list(target.glob('*.json')),[])

    def test_explicit_relocation_requires_confirmation(self):
        target,runtime=self.copy();before=binding_path(runtime).read_bytes()
        with self.assertRaises(ValueError):repair_workspace(runtime,target)
        self.assertEqual(binding_path(runtime).read_bytes(),before)

    def test_old_root_reuse_is_a_distinct_database(self):
        target,runtime=self.copy();repair_workspace(runtime,target,confirmed=True)
        distinct=open_workspace(runtime,self.root)
        self.assertNotEqual(distinct.path.name,self.store.path.name)
        self.assertEqual(distinct.one('SELECT count(*) AS n FROM assets')['n'],0)

    def test_two_similar_libraries_remain_separate(self):
        target=self.base/'another';shutil.copytree(self.root/'album',target/'album')
        other=open_workspace(self.runtime,target)
        self.assertNotEqual(other.path,self.store.path)
        before=binding_path(self.runtime).read_bytes()
        with self.assertRaises(ValueError):repair_workspace(self.runtime,target,confirmed=True)
        self.assertEqual(binding_path(self.runtime).read_bytes(),before)

    def test_existing_legacy_database_conflict(self):
        target=self.base/'other';target.mkdir();Store(legacy_path(self.runtime,target))
        with self.assertRaises(ValueError):repair_workspace(self.runtime,target,confirmed=True)

    def test_v1_binding_legacy_pending_is_recovered(self):
        target,runtime=self.copy()
        binding_path(runtime).write_text(json.dumps({'version':1,'root':str(target),'database':self.store.path.name,'pending_settings_root':str(self.root)}))
        self.assertEqual(Path(runtime.settings()['workspace']),target)
        self.assertEqual(runtime.database(target).name,self.store.path.name)

    def test_missing_bound_database_never_creates_empty(self):
        self.store.path.unlink()
        with self.assertRaises(ValueError):open_workspace(self.runtime,self.root)
        self.assertFalse(self.store.path.exists())

    def test_corrupt_registry_fails_closed(self):
        binding_path(self.runtime).write_text('{"version":1,"database":"../evil.sqlite3"}')
        with self.assertRaises(ValueError):open_workspace(self.runtime,self.root)

    def test_failed_binding_write_keeps_previous_bytes(self):
        target=self.base/'moved';target.mkdir()
        before=binding_path(self.runtime).read_bytes();db=self.store.path.read_bytes()
        with patch('boyo.portability.atomic_json',side_effect=PermissionError('readonly')):
            with self.assertRaises(PermissionError):repair_workspace(self.runtime,target,confirmed=True)
        self.assertEqual(binding_path(self.runtime).read_bytes(),before)
        self.assertEqual(self.store.path.read_bytes(),db)
        self.assertEqual(Path(self.runtime.settings()['workspace']),self.root)

    def test_only_tool_moves_and_root_stays(self):
        moved=self.base/'tool-only/local';shutil.copytree(self.runtime.home,moved);runtime=Runtime(moved)
        self.assertEqual(Path(runtime.settings()['workspace']),self.root)
        self.assertEqual(runtime.database(self.root).name,self.store.path.name)

    def test_first_use_registers_without_writing_to_photo_tree(self):
        root=self.base/'new';root.mkdir();store=open_workspace(self.runtime,root)
        self.assertEqual(list(root.iterdir()),[])
        self.assertEqual(open_workspace(self.runtime,root).path,store.path)
        self.assertEqual(store.path.parent,self.runtime.home/'data')

    def test_repeated_relocation_uses_latest_saved_root(self):
        target=self.base/'moved';target.mkdir();other=self.base/'next';other.mkdir()
        repair_workspace(self.runtime,target,confirmed=True)
        self.runtime.save_settings(self.runtime.settings())
        repair_workspace(self.runtime,other,confirmed=True)
        self.assertEqual(Path(self.runtime.settings()['workspace']),other)
        self.assertEqual(self.runtime.database(other).name,self.store.path.name)

    def test_actual_windows_readonly_binding_keeps_old_database(self):
        import os,stat
        if os.name!='nt':self.skipTest('Windows readonly attribute')
        target=self.base/'new-location';target.mkdir()
        binding=binding_path(self.runtime);before=binding.read_bytes();db=self.store.path.read_bytes()
        os.chmod(binding,stat.S_IREAD)
        try:
            with self.assertRaises(PermissionError):repair_workspace(self.runtime,target,confirmed=True)
            self.assertEqual(binding.read_bytes(),before)
            self.assertEqual(self.store.path.read_bytes(),db)
        finally:os.chmod(binding,stat.S_IWRITE|stat.S_IREAD)

    def test_missing_settings_recovers_unique_existing_binding_without_new_database(self):
        (self.runtime.home/'settings/settings.json').unlink()
        self.assertEqual(Path(self.runtime.settings()['workspace']),self.root)
        self.assertEqual(open_workspace(self.runtime,self.root).path,self.store.path)

    def test_partial_legacy_settings_recover_only_the_unique_saved_binding(self):
        self.runtime.save_settings({'delay_ms': 60})
        settings = self.runtime.settings()
        self.assertEqual(Path(settings['workspace']), self.root)
        self.assertEqual(settings['delay_ms'], 0)
        self.assertEqual(open_workspace(self.runtime,self.root).path,self.store.path)

    def test_fresh_runtime_does_not_infer_gallery_from_program_location(self):
        fresh = Runtime(self.base/'fresh-program/local')
        fresh.prepare()
        self.assertIsNone(fresh.settings()['workspace'])
        self.assertEqual(list((fresh.home/'data').iterdir()), [])
        with self.assertRaises(ValueError):
            repair_workspace(fresh,self.root,confirmed=True)
        self.assertFalse(binding_path(fresh).exists())

if __name__=='__main__':unittest.main()
