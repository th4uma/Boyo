from __future__ import annotations

import hashlib
import io
import math
from pathlib import Path


from .fs import RAW_EXTS, sha256

FEATURE_VERSION = "imagehash-sift-focus-v2"


def load_preview(path):
    from PIL import Image, ImageOps
    path = Path(path)
    if path.suffix.lower() in RAW_EXTS:
        import rawpy
        with rawpy.imread(str(path)) as raw:
            # Deliberately do not develop full RAWs when embedded previews are absent.
            thumb = raw.extract_thumb()
            if thumb.format == rawpy.ThumbFormat.JPEG:
                with Image.open(io.BytesIO(thumb.data)) as im:
                    return ImageOps.exif_transpose(im).convert("RGB")
            return Image.fromarray(thumb.data).convert("RGB")
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im).convert("RGB")


def content_revision(asset):
    import json
    return json.loads(asset.get('metadata','{}')).get('content_revision')

def _thumbnail_key(asset, *, legacy=False):
    # Database identity, not the mutable absolute gallery path, separates
    # independent libraries while keeping relocation caches reusable.
    key = f"{asset['path']}|{asset['size']}|{asset['mtime_ns']}|{FEATURE_VERSION}"
    if not legacy:
        key = f"{asset.get('_library_id','unbound')}|{key}"
        # Retain ordinary fast version keys; only exceptional same-stamp
        # replacements discovered by a strong digest get a new cache key.
        revision=content_revision(asset)
        if revision:key += '|'+revision
    return hashlib.sha256(key.encode()).hexdigest()


def thumbnail_path(runtime, asset):
    return runtime.home / "cache" / "thumbs" / (_thumbnail_key(asset) + ".webp")


def prune_thumbnail_cache(runtime, control, progress):
    """Remove only obsolete generated cache keys not referenced by any library.

    Keep all historical asset references too; they can support local learning.
    Never inspect or remove a source photograph, database, model or backup.
    """
    import re
    import sqlite3
    from contextlib import closing
    from .fs import is_link
    from .portability import read_binding

    data = runtime.home/'data'
    folder = runtime.home/'cache'/'thumbs'
    if not folder.is_dir(): return {'removed':0,'bytes':0}
    if any(is_link(path) for path in (data,folder.parent,folder) if path.exists()):
        raise ValueError('缓存或数据库目录为链接，未清理')
    paths={p for p in data.glob('library*.sqlite3') if p.is_file()}
    for entry in read_binding(runtime)['entries']:
        p=data/entry['database']
        if not p.is_file(): raise ValueError('有绑定状态库缺失，未清理缓存')
        paths.add(p)
    if not paths: raise ValueError('没有状态库可用于确认缓存归属，未清理')
    retained=set()
    for path in paths:
        if not control.checkpoint(): return {'removed':0,'bytes':0,'cancelled':True}
        if is_link(path): raise ValueError('状态库为链接，未清理缓存')
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            for relative,size,mtime,metadata in db.execute('SELECT path,size,mtime_ns,metadata FROM assets'):
                asset={'path':relative,'size':size,'mtime_ns':mtime,'metadata':metadata,'_library_id':path.name.casefold()}
                retained.add(_thumbnail_key(asset))
                # A legacy thumbnail may be the only useful derivative of
                # a photo moved out long ago; retain any referenced legacy key.
                retained.add(_thumbnail_key(asset,legacy=True))
    removed=removed_bytes=0
    for i,path in enumerate(folder.iterdir()):
        if not control.checkpoint(): return {'removed':removed,'bytes':removed_bytes,'cancelled':True}
        if (not re.fullmatch(r'[a-f0-9]{64}\.(webp|npz)',path.name) or path.stem in retained or
                not path.is_file() or is_link(path)):
            continue
        try:
            size = path.stat().st_size
            path.unlink()
        except OSError:
            continue  # Antivirus/preview can briefly hold a cache file open.
        removed+=1;removed_bytes+=size
        if i%100==0: progress(0,1,f'已清理 {removed} 个无引用缓存')
    return {'removed':removed,'bytes':removed_bytes}


def extract(path, thumb_path, *, focus=None, digest=None):
    import imagehash
    import numpy as np
    from PIL import Image
    im = load_preview(path)
    original_width, original_height = im.size
    from .vision import save_descriptors
    from .quality import focus_measurements
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    focus = focus_measurements(im) if focus is None else focus
    save_descriptors(im, thumb_path)
    im.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
    phash, dhash = str(imagehash.phash(im)), str(imagehash.dhash(im))
    rgb = np.asarray(im, dtype=np.float32) / 255.0
    gray = rgb @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    gray8 = np.asarray(im.convert("L"), dtype=np.uint8)
    # Indicators produce review suggestions, never file operations.
    lap = (-4 * gray[1:-1, 1:-1] + gray[:-2, 1:-1] + gray[2:, 1:-1]
           + gray[1:-1, :-2] + gray[1:-1, 2:])
    sharp = min(1.0, math.log1p(float(lap.var()) * 10000) / 7.0) if lap.size else 0.0
    contrast = min(1.0, float(gray.std()) * 4)
    clipped = float(((gray < 0.02) | (gray > 0.98)).mean())
    saturation = float((rgb.max(axis=2) - rgb.min(axis=2)).mean())
    hist = np.bincount(gray8.ravel(), minlength=256).astype(float)
    hist /= max(hist.sum(), 1)
    entropy = float(-(hist[hist > 0] * np.log2(hist[hist > 0])).sum() / 8)
    brightness = float(gray.mean())
    means = rgb.mean(axis=(0, 1)).tolist()
    vector = [sharp, contrast, 1 - clipped, saturation, entropy, brightness, *means]
    quality = 0.5 * sharp + 0.2 * contrast + 0.15 * (1 - clipped) + 0.15 * entropy
    thumb = im.copy()
    thumb.thumbnail((360, 240), Image.Resampling.LANCZOS)
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    thumb.save(thumb_path, "WEBP", quality=80)
    return {"phash": phash, "dhash": dhash, "vector": vector, "quality": quality,
            "sha256": digest if digest else sha256(Path(path)),
            "width": original_width, "height": original_height,
            "metrics": {"sharpness": sharp, "contrast": contrast, "clipping": clipped,
                        "brightness": brightness, "entropy": entropy, **focus}, "error": None}


def hash_distance(a, b):
    import imagehash
    return imagehash.hex_to_hash(a) - imagehash.hex_to_hash(b)
