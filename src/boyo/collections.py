from __future__ import annotations

import time
import uuid
from pathlib import Path

from .tasks import TaskCancelled


from .imaging import hash_distance
from .fs import cached_digest


class Collections:
    """Collection membership never writes reviews or preference training data."""
    def __init__(self, store, root):
        self.store, self.root = store, Path(root)

    def membership_names(self):
        return self.store.rows('SELECT i.logical_key,s.name FROM set_items i JOIN photo_sets s ON s.id=i.set_id')

    def member_counts(self):
        return {row['set_id']: row['n'] for row in self.store.rows(
            'SELECT set_id,COUNT(*) AS n FROM set_items GROUP BY set_id')}

    def name_entry(self, set_id):
        return self.store.one('SELECT name FROM photo_sets WHERE id=?', (set_id,))

    def available_candidates(self, album, assets, *, role=None):
        rows = self.store.member_rows()
        used = {r['logical_key'] for r in rows}
        used_hash = {r['current_hash'] for r in rows if r['current_hash']}
        hashes = self.store.digest_snapshot(album)
        eligible = {'ordinary_jpeg', 'selected_jpeg', 'finished', 'extra_image'}

        def used_content(asset):
            row = hashes.get(asset['path'])
            return (row is not None
                    and (row['size'], row['mtime_ns']) == (asset['size'], asset['mtime_ns'])
                    and row['sha256'] in used_hash)

        return [a for a in assets if a['decision'] != 'delete' and a['role'] in eligible
                and a['logical_key'] not in used
                and not used_content(a)
                and (role is None or a['role'] == role)]

    def _asset_digest(self, asset, control=None):
        return cached_digest(self.store,self.root,asset['path'],
                             expected=(asset['size'],asset['mtime_ns']),control=control)

    def _prepare_member_digests(self, control=None):
        # Upgrade old/stale digest caches lazily without changing membership.
        for row in self.store.member_rows():
            if row['present'] and not row['current_hash']:
                self._asset_digest(row,control)

    @staticmethod
    def _used_members(rows, except_slot=None):
        included=[r for r in rows if (r['set_id'],r['slot'])!=except_slot]
        return ({r['logical_key'] for r in included},{r['current_hash'] for r in included if r['current_hash']})

    @staticmethod
    def _check_member(asset, digest, used):
        keys,hashes=used
        if asset['logical_key'] in keys or digest in hashes:
            raise ValueError(f"照片已被图集使用（关联或相同内容）：{Path(asset['path']).name}")
        keys.add(asset['logical_key']);hashes.add(digest)

    def member_conflicts(self, set_id, *, verified=None):
        rows=self.store.member_rows()
        if verified:
            for row in rows:
                if row['asset_id'] in verified:row['current_hash']=verified[row['asset_id']]
        by_hash={}
        for row in rows:
            if row['current_hash']:by_hash.setdefault(row['current_hash'],[]).append(row)
        conflicts={}
        names=None
        for row in rows:
            matches=by_hash.get(row['current_hash'],[])
            if row['set_id']!=set_id or len(matches)<2:continue
            if names is None:
                names={r['id']:r['name'] for r in self.store.rows('SELECT id,name FROM photo_sets')}
            others=[f"{names[m['set_id']]} 第 {m['slot']+1} 张（{Path(m['path']).name}）"
                    for m in matches if (m['set_id'],m['slot'])!=(set_id,row['slot'])]
            conflicts[row['slot']]='内容重复：'+ '、'.join(others)
        return conflicts

    def live_member_hashes(self,set_id,control=None):
        from .fs import checked,sha256
        rows=self.store.member_rows()
        sizes={r['size'] for r in rows if r['set_id']==set_id and r['present']}
        verified={}
        for row in rows:
            if not row['present'] or row['size'] not in sizes:continue
            if control and not control.checkpoint():raise TaskCancelled('已取消导出检查')
            try:
                p=checked(self.root,row['path'],True);st=p.stat()
                stamp=(row['size'],row['mtime_ns'])
                if (st.st_size,st.st_mtime_ns)!=stamp:raise ValueError('图集照片已变化，请重新扫描')
                value=sha256(p,control);st=p.stat()
                if (st.st_size,st.st_mtime_ns)!=stamp:raise ValueError('图集照片已变化，请重新扫描')
            except TaskCancelled:raise
            except (OSError,ValueError):
                if row['set_id']==set_id:raise
                # An unavailable different album cannot be a live peer.
                continue
            verified[row['asset_id']]=value
        return verified

    def conflicted_slots(self, set_id):
        return set(self.member_conflicts(set_id))

    @staticmethod
    def _validate_asset(album, asset):
        if not asset or asset['album'] != album or not asset['present']:
            raise ValueError('照片必须属于当前拍摄组')
        if asset['role'] not in {'ordinary_jpeg','selected_jpeg','finished','extra_image'} or asset['decision']=='delete':
            raise ValueError(f"待删或非图片文件不能加入图集：{asset['path']}")

    @classmethod
    def _verify_asset(cls, db, asset):
        fresh=db.execute('SELECT * FROM assets WHERE id=?',(asset['id'],)).fetchone()
        cls._validate_asset(asset['album'],fresh)
        if any(fresh[k]!=asset[k] for k in ('logical_key','size','mtime_ns','role')):
            raise ValueError(f"照片状态已变化：{asset['path']}")

    def _add_many(self, album, set_id, ids, control=None, *, slot=None, locked=True, batch=False):
        self._prepare_member_digests(control)
        candidates=[]
        for aid in ids:
            if control and not control.checkpoint(): raise TaskCancelled('已取消，本次未加入图集')
            asset=self.store.asset(aid)
            self._validate_asset(album,asset)
            candidates.append((asset,self._asset_digest(asset,control)))
        if not candidates: raise ValueError('没有选中的照片')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self.store.sync_set_hashes(db)
            target=set_id or self._create(db,album,None)
            entry=db.execute('SELECT album FROM photo_sets WHERE id=?',(target,)).fetchone()
            if not entry or entry['album']!=album: raise ValueError('当前图集已变化')
            rows=self.store.member_rows(db)
            occupied={r['slot'] for r in rows if r['set_id']==target}
            new_rows=[];used=self._used_members(rows)
            for asset,digest in candidates:
                if control and control.cancel.is_set(): raise TaskCancelled('已取消，本次未加入图集')
                self._verify_asset(db,asset)
                self._check_member(asset,digest,used)
                chosen=slot if slot is not None else next((i for i in range(1 if batch and asset['role']!='finished' else 0,1000) if i not in occupied),None)
                if chosen is None or chosen in occupied: raise ValueError('位置已占用，请先移出原照片')
                if chosen==0 and asset['role']!='finished': raise ValueError('第 1 张必须来自成片；请先选封面或自动补齐')
                occupied.add(chosen)
                new_rows.append((target,chosen,asset['id'],asset['logical_key'],int(locked),digest))
            db.executemany('INSERT INTO set_items VALUES (?,?,?,?,?,?)',new_rows)
        return {'set_id':target,'count':len(occupied),'message':'手选照片已锁定'}

    def add_batch(self, album, set_id, ids, control):
        return self._add_many(album,set_id,ids,control,batch=True)

    @staticmethod
    def _create(db, album, name):
        set_id=uuid.uuid4().hex
        if not name:
            used={r['name'] for r in db.execute('SELECT name FROM photo_sets WHERE album=?',(album,))}
            index=1
            while f"图集{index:03d}" in used: index+=1
            name=f"图集{index:03d}"
        db.execute('INSERT INTO photo_sets(id,album,name,created) VALUES (?,?,?,?)',(set_id,album,name,time.time()))
        return set_id

    def create(self, album, name=None):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            return self._create(db,album,name)

    def items(self, set_id):
        return self.store.rows("""SELECT a.*,s.slot,s.locked FROM set_items s JOIN assets a ON a.id=s.asset_id
                                  WHERE s.set_id=? ORDER BY slot""", (set_id,))

    def list(self, album):
        return self.store.rows("SELECT * FROM photo_sets WHERE album=? ORDER BY created", (album,))

    def options(self,set_id):
        return self.store.one('SELECT * FROM set_options WHERE set_id=?',(set_id,)) or {'requested':9,'second_cover':0}

    def save_options(self,set_id,count,second_cover):
        self.store.execute('INSERT OR REPLACE INTO set_options VALUES (?,?,?)',(set_id,count,int(second_cover)))

    def add(self, set_id, asset_id, slot=None, locked=True):
        entry=self.store.one('SELECT album FROM photo_sets WHERE id=?',(set_id,))
        if not entry: raise ValueError('图集不存在')
        self._add_many(entry['album'],set_id,[asset_id],slot=slot,locked=locked)

    def remove(self, set_id, slot):
        # Preserve slot numbers, including the vacant cover slot, until explicit reordering.
        self.store.execute("DELETE FROM set_items WHERE set_id=? AND slot=?", (set_id, slot))

    def replace(self,set_id,slot,asset_id):
        entry=self.store.one('SELECT album FROM photo_sets WHERE id=?',(set_id,))
        if not entry: raise ValueError('图集不存在')
        asset=self.store.asset(asset_id)
        self._validate_asset(entry['album'],asset)
        self._prepare_member_digests()
        digest=self._asset_digest(asset)
        if slot==0 and asset['role']!='finished': raise ValueError('第 1 张必须来自成片')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self.store.sync_set_hashes(db)
            self._verify_asset(db,asset)
            self._check_member(asset,digest,self._used_members(self.store.member_rows(db),(set_id,slot)))
            db.execute('DELETE FROM set_items WHERE set_id=? AND slot=?',(set_id,slot))
            db.execute('INSERT INTO set_items VALUES (?,?,?,?,1,?)',(set_id,slot,asset_id,asset['logical_key'],digest))

    def create_and_generate(self,album,count=9,second_cover=False,control=None):
        set_id=self.create(album)
        try: return {**self.generate(set_id,count,second_cover,control=control),'set_id':set_id}
        except Exception:
            self.drop(set_id)
            raise

    def lock(self, set_id, slot, value):
        self.store.execute("UPDATE set_items SET locked=? WHERE set_id=? AND slot=?", (int(value), set_id, slot))

    def reorder(self, set_id, slot, delta):
        target = slot + delta
        if target < 0:
            return
        items = {i["slot"]: i for i in self.items(set_id)}
        if target not in items or slot not in items:
            return
        if (slot == 0 and items[target]["role"] != "finished") or (target == 0 and items[slot]["role"] != "finished"):
            raise ValueError("首图必须来自成片")
        with self.store.connect() as db:
            db.execute("UPDATE set_items SET slot=-1 WHERE set_id=? AND slot=?", (set_id, slot))
            db.execute("UPDATE set_items SET slot=? WHERE set_id=? AND slot=?", (slot, set_id, target))
            db.execute("UPDATE set_items SET slot=? WHERE set_id=? AND slot=-1", (target, set_id))

    def drop(self, set_id):
        self.store.execute("DELETE FROM photo_sets WHERE id=?", (set_id,))

    def generate(self, set_id, count=9, second_cover=False, *, replace_unlocked=True, control=None):
        import numpy as np
        if not 1 <= count <= 30:
            raise ValueError("图集数量范围为 1—30")
        photo_set = self.store.one("SELECT * FROM photo_sets WHERE id=?", (set_id,))
        if not photo_set:
            raise ValueError("图集不存在")
        existing = self.items(set_id)
        locked = [i for i in existing if i["locked"] or not replace_unlocked]
        if any(i["slot"] >= count for i in locked):
            raise ValueError("锁定位置超出新数量，请先解锁或增大数量")
        self._prepare_member_digests(control)
        occupied_rows=self.store.member_rows()
        occupied_rows=[r for r in occupied_rows if r['set_id']!=set_id or r['locked'] or not replace_unlocked]
        used = {r['logical_key'] for r in occupied_rows}
        used_hashes = {r['current_hash'] for r in occupied_rows}
        assets = [a for a in self.store.assets(photo_set["album"]) if a["logical_key"] not in used
                  and a["decision"] != "delete" and a["role"] in {"ordinary_jpeg", "finished"}]
        snapshot=self.store.feature_snapshot(photo_set['album'])
        features = {a['id']:snapshot.get(a['path']) for a in assets+locked}
        assets = [a for a in assets if features[a["id"]] and not features[a["id"]].get("error")
                  and features[a["id"]].get("sha256") not in used_hashes]
        covers = [a for a in assets if a["role"] == "finished"]
        ordinary = [a for a in assets if a["role"] == "ordinary_jpeg"]
        chosen = {i["slot"]: i for i in locked}
        if 0 not in chosen:
            if not covers:
                raise ValueError("没有未使用且已分析的成片可作封面。请先分析，或手动关联/释放已用图片。")
            chosen[0] = max(covers, key=lambda a: features[a["id"]]["quality"])
        if chosen[0]["role"] != "finished":
            raise ValueError("锁定的首图必须来自成片")

        def difference(a, b):
            fa, fb = features.get(a["id"]), features.get(b["id"])
            if not fa or not fb:
                return 0.0
            structure = hash_distance(fa["phash"], fb["phash"]) / 64
            color = float(np.linalg.norm(np.asarray(fa["vector"][-3:]) - np.asarray(fb["vector"][-3:]))) / 1.733
            return 0.8 * structure + 0.2 * color

        for slot in range(count):
            if control and not control.checkpoint(): raise TaskCancelled('已取消组图，已有位置保留')
            if slot in chosen:
                continue
            keys = {i["logical_key"] for i in chosen.values()}
            hashes = {features[i["id"]].get("sha256") for i in chosen.values() if features.get(i["id"])}
            pool = covers if slot == 1 and second_cover else ordinary
            pool = [a for a in pool if a["logical_key"] not in keys and features[a["id"]].get("sha256") not in hashes]
            if not pool and slot == 1 and second_cover:
                pool = [a for a in ordinary if a["logical_key"] not in keys and features[a["id"]].get("sha256") not in hashes]
            if not pool:
                break  # Never repeat a photo to meet a quota.
            # Diversity/coverage policy, independent from the personal preference model.
            chosen[slot] = max(pool, key=lambda a: 0.8 * min(difference(a, b) for b in chosen.values()) + 0.2 * features[a["id"]]["quality"])
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self.store.sync_set_hashes(db)
            for asset in chosen.values():
                fresh=db.execute('SELECT * FROM assets WHERE id=?',(asset['id'],)).fetchone()
                if not fresh or not fresh['present'] or fresh['decision']=='delete' or any(fresh[k]!=asset[k] for k in ('logical_key','size','mtime_ns')):
                    raise ValueError('组图期间照片状态已变化，原图集保留，请重试')
            if replace_unlocked: db.execute("DELETE FROM set_items WHERE set_id=? AND locked=0", (set_id,))
            occupied = {i["slot"] for i in locked}
            used=self._used_members(self.store.member_rows(db))
            for slot, a in chosen.items():
                if slot not in occupied:
                    self._check_member(a,features[a['id']]['sha256'],used)
                    db.execute("INSERT INTO set_items(set_id,slot,asset_id,logical_key,locked,content_hash) VALUES (?,?,?,?,0,?)",
                               (set_id, slot, a["id"], a["logical_key"], features[a["id"]]["sha256"]))
            db.execute('INSERT OR REPLACE INTO set_options VALUES (?,?,?)',(set_id,count,int(second_cover)))
        return {"count": len(chosen), "requested": count,
                "message": "按结构与色彩差异组图；当前不理解具体房间/铭牌等语义，也不使用个人偏好。"}
