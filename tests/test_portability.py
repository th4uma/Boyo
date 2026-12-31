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

if __name__=='__main__':unittest.main()
