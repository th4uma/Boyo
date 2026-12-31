"""Pure view projections: preserve the existing order and session rescue state."""
import json
from .grouping import display_review_groups, group_members, review_order


def gallery_projection(mode, assets, by_id, pending_ids):
    if mode == '待删 JPG':
        if pending_ids is None:
            pending_ids=[a['id'] for a in assets if a['role']=='ordinary_jpeg' and a['decision']=='delete']
        known=set(pending_ids)
        pending_ids.extend(a['id'] for a in assets if a['role']=='ordinary_jpeg' and a['decision']=='delete' and a['id'] not in known)
        return [by_id[aid] for aid in pending_ids if aid in by_id],pending_ids
    pictures=[a for a in assets if a['role'] in {'ordinary_jpeg','selected_jpeg','finished','extra_image'}]
    role={'普通 JPG':'ordinary_jpeg','精选':'selected_jpeg','成片':'finished'}.get(mode)
    if role:
        pictures=[a for a in pictures if a['role']==role]
    elif mode=='受保护图片':
        pictures=[a for a in pictures if a['protected']]
    return pictures,pending_ids


def review_projection(groups, assets):
    data=[]
    parents=[group for group in groups if group.get('kind')!='quality']
    parents.sort(key=lambda group: review_order(group, assets))
    number=0
    for group in parents:
        children=display_review_groups(group,assets)
        if not children:
            continue
        number+=1
        total=len([aid for aid in group_members(group) if aid in assets])
        for child in children:
            child['review_number']=number
            child['parent_count']=total
        data.extend(children)
    rows={}
    for row, group in enumerate(data):
        for aid in group_members(group):
            rows.setdefault(aid,[]).append(row)
    return data,rows


def review_anchor(groups,previous,anchor_group,anchor_photo):
    if anchor_group is not None:
        rows=[row for row,group in enumerate(groups)
              if anchor_group in (group['id'],group.get('split_parent'))]
        if rows:
            previous=next((row for row in rows if anchor_photo in groups[row]['members']),rows[0])
    return max(0,min(previous,len(groups)-1))


def workspace_summary(assets, groups, quality_results, cached):
    sources=(assets,groups,quality_results)
    if cached and all(a is b for a,b in zip(cached['sources'],sources)):
        return cached
    photos=[a for a in assets if a['role']=='ordinary_jpeg']
    ordinary={a['id'] for a in photos}
    protected={a['id'] for a in photos if a['protected']}
    failed=[a for a in photos if json.loads(a['metadata']).get('read_error')]
    members={aid for group in groups for aid in group_members(group)}
    similar=(members & ordinary)-protected
    quality={row['id'] for row in quality_results}
    return dict(sources=sources,photos=len(photos),protected=len(protected),
                cull=len(ordinary-protected-{a['id'] for a in failed}),similar=len(similar),
                quality=len(quality),both=len(similar|quality),
                selected=sum(a['role'] in {'selected_jpeg','finished'} for a in assets),
                pending={a['id'] for a in photos if a['decision']=='delete'},
                tooltip=f'相似与废片按照片去重合并；只读保护参照 {len(members & protected)} 张另计。无法读取 {len(failed)} 张，不计入可精简数。\n'+'\n'.join(a['path'] for a in failed))


def quality_projection(results,severity,issue_filter):
    rows=[r for r in results if r['severity']==severity[1:]] if severity!='全部候选' else results
    if not issue_filter:
        return rows
    words={1:('模糊','虚焦'),2:('软','细节'),3:('曝光','过曝','过暗'),4:('运动','手抖','拖影')}[issue_filter]
    return [row for row in rows if any(word in ' '.join(issue['label'] for issue in row['issues']) for word in words)]


def set_slot_projection(items, requested_count, has_set):
    by_slot={asset['slot']:asset for asset in items}
    size=max(requested_count,max(by_slot,default=-1)+1) if has_set else 0
    return by_slot,size
