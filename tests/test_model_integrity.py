import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from boyo.config import Runtime
from boyo.embeddings import FrozenEncoder, verify_weights, weights_path
from boyo.model_setup import prepare


class ModelIntegrityTests(unittest.TestCase):
    def test_same_size_tampering_rejected_even_with_restored_timestamp(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=Runtime(Path(folder))
            path=weights_path(runtime);path.parent.mkdir(parents=True)
            valid=b'authentic';bad=b'tampered!'
            self.assertEqual(len(valid),len(bad))
            path.write_bytes(valid)
            with patch('boyo.embeddings.WEIGHTS_SHA256',hashlib.sha256(valid).hexdigest()):
                verify_weights(path)
                info=path.stat()
                path.write_bytes(bad)
                os.utime(path,ns=(info.st_atime_ns,info.st_mtime_ns))
                with self.assertRaisesRegex(ValueError,'SHA-256'):
                    FrozenEncoder(runtime)

    def test_installer_does_not_accept_forged_manifest_and_same_length_weight(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime=Runtime(Path(folder))
            path=weights_path(runtime);path.parent.mkdir(parents=True)
            valid=b'authentic';digest=hashlib.sha256(valid).hexdigest()
            path.write_bytes(valid)
            manifest={'sha256':digest,'bytes':len(valid)}
            path.with_name('manifest.json').write_text(json.dumps(manifest),encoding='utf8')
            with patch('boyo.embeddings.WEIGHTS_SHA256',digest), patch.dict(os.environ,{}), patch.object(sys,'pycache_prefix',sys.pycache_prefix):
                with patch('huggingface_hub.hf_hub_download',side_effect=RuntimeError('offline fixture')) as download:
                    self.assertEqual(prepare(Path(folder)),manifest)
                    download.assert_not_called()
                    path.write_bytes(b'tampered!')
                    with self.assertRaisesRegex(RuntimeError,'offline fixture'):
                        prepare(Path(folder))
                    download.assert_called_once()
