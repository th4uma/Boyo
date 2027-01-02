"""Analysis and review job factories. No widgets, no implicit current workspace."""
from .grouping import group_references, group_members, decision_contexts, partition_review
from .screening import SECONDARY, suggestion_is_current, evidence_is_current

def scan_job(context, settings, scanner):
    store,runtime,root,album=(context[k] for k in ('store','runtime','root','album'))
    def work(progress,control):
        result = scanner(store, root).scan(root / album, progress, control.cancel, control)
        if not result["complete"]:
            return {**result, "cancelled": control.cancel.is_set()}
        if not control.checkpoint():
            return {**result, "cancelled": True}
        progress(0, 1, "扫描完成，正在开始分析…")
        from .analysis import analyze
        result["analysis"] = analyze(store, runtime, root, album, settings, progress, control)
        return result
    return work


def analysis_job(context,settings):
    store,runtime,root,album=(context[k] for k in ('store','runtime','root','album'))
    def work(progress,control):
        from .analysis import analyze
        return analyze(store,runtime,root,album,settings,progress,control)
    return work


def quality_job(context,settings,scanner):
    store,runtime,root,album=(context[k] for k in ('store','runtime','root','album'))
    def work(progress,control):
        scanned=scanner(store,root).scan(root/album,progress,control.cancel,control)
        if not scanned['complete']: return {**scanned,'cancelled':control.cancel.is_set()}
        if not control.checkpoint(): return {'cancelled':True}
        from .quality import screen_quality
        return screen_quality(store,runtime,root,album,settings,progress,control)
    return work

def adoption_decisions(store,root,album,group):
    fresh={a['id']:a for a in store.assets(album)}
    secondary=group.get('screening_mode')==SECONDARY
    stamps=store.review_stamps(album) if secondary else {}
    refs={aid for aid in group_references(group) if aid in fresh and fresh[aid]['present'] and fresh[aid]['decision']!='delete'
          and evidence_is_current(group, fresh[aid], root)}
    if secondary:
        refs={aid for aid in refs if group.get('review_stamps',{}).get(str(aid),[])[:2]==stamps.get(str(aid),[])[:2]
              and evidence_is_current(group,fresh[aid],root)}
    decisions={}
    for member in group['candidates']:
        aid=member['id'];asset=fresh.get(aid);ref=member.get('reference',group['keep'])
        direct=ref in group.get('matches',{}).get(str(aid),[]) if 'matches' in group else True
        eligible=(suggestion_is_current(group,asset,stamps.get(str(aid))) if secondary and asset else bool(asset and asset['decision']=='pending'))
        if eligible:eligible=evidence_is_current(group,asset,root)
        if asset and asset['present'] and asset['role']=='ordinary_jpeg' and not asset['protected'] and eligible and aid not in refs and ref in refs and direct:
            decisions[aid]='delete'
            if fresh[ref]['decision']=='pending' and not fresh[ref]['protected']:decisions[ref]='keep'
    return decisions,decision_contexts(group,decisions)

def split_job(context,group,photos):
    parent=group['id']
    def work(progress, control):
        from .imaging import FEATURE_VERSION, thumbnail_path
        from .matching import find_neighbors
        from .vision import descriptor_path
        store, runtime, album = (context[k] for k in ('store','runtime','album'))
        snapshot = store.feature_snapshot(album, FEATURE_VERSION, asset_ids=(a['id'] for a in photos))
        ready, features = [], {}
        for asset in photos:
            feature = snapshot.get(asset['path'], {})
            if feature.get('phash') and feature.get('dhash') and descriptor_path(thumbnail_path(runtime, asset)).is_file():
                ready.append(asset)
                features[asset['id']] = feature
        related = {}
        if len(ready) >= 2:
            result = find_neighbors(store,runtime,album,ready,features,group.get('strength','保守'),progress,control,
                                    review_neighbors=related, scoped=True)
            if result is None: return {'cancelled': True}
        parts = partition_review(group, related)
        if not control.checkpoint(): return {'cancelled': True}
        if not store.set_review_parts(album,parent,group_members(group),parts):
            return {'changed': True}
        return {'parts':len(parts)}

    return work

def secondary_job(context,settings,scanner,decision_pool,notify):
    store,runtime,root,album=(context[k] for k in ('store','runtime','root','album'))
    reset_count = None

    def clear_marks(control):
        if control.cancel.is_set():return None
        count = store.reset_review_marks(album)
        notify(context)
        return count

    def work(progress,control):
        nonlocal reset_count
        scanned=scanner(store,root).scan(root/album,progress,control.cancel,control)
        if not scanned['complete']:return {**scanned,'cancelled':control.cancel.is_set(),'reset_count':reset_count}
        if reset_count is None and control.checkpoint():
            reset_count = decision_pool.submit(clear_marks,control).result()
        if not control.checkpoint():return {'cancelled':True,'reset_count':reset_count}
        from .analysis import analyze
        return {**analyze(store,runtime,root,album,settings,progress,control),'reset_count':reset_count}
    return work
