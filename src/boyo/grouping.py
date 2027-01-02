"""One review group per connected composition; deletion evidence stays direct."""
import hashlib
import json

GROUPING_VERSION = 'related-review-direct-suggestions-v6'
REVIEW_LIMIT = 10
REVIEW_MIN = 2


def group_members(group):
    members=group.get('members')
    if members is None:
        members=[group.get('keep'),*group.get('keeps',[]),*[m['id'] for m in group['candidates']]]
    return list(dict.fromkeys(aid for aid in members if aid is not None))


def group_references(group):
    return list(dict.fromkeys(aid for aid in group.get('keeps',[group.get('keep')]) if aid is not None))


def review_order(group, assets):
    photos = [assets[aid] for aid in group_members(group) if aid in assets]
    captures = [json.loads(photo.get('metadata', '{}')).get('capture', '') for photo in photos]
    stamp = min((value for value in captures if value), default='')
    path = min((photo['path'].casefold() for photo in photos), default='')
    return not bool(stamp), stamp, path


def member_context(group,aid):
    return group.get('contexts',{}).get(str(aid),group['id'])


def decision_contexts(group,ids):
    if 'contexts' not in group: return group['id']
    return {aid:member_context(group,aid) for aid in ids}


def _review_edges(group, members, neighbors):
    edges = {aid: {} for aid in members}
    for aid, others in group.get('matches', {}).items():
        aid = int(aid)
        if aid in edges:
            edges[aid].update({other: (64, 64, {}) for other in others if other in edges and other != aid})
    for item in group['candidates']:
        aid, ref = item['id'], item.get('reference', group['keep'])
        if aid in edges and ref in edges and aid != ref:
            weight = (item.get('phash_distance', 64), item.get('dhash_distance', 64), item.get('evidence', {}))
            edges[aid][ref] = edges[ref][aid] = weight
    for aid in edges:
        edges[aid].update({other: weight for other, weight in neighbors.get(aid, {}).items() if other in edges and other != aid})
    return edges


def _edge_rank(edge):
    phash, dhash = edge[:2]
    evidence = (edge[2] or {}) if len(edge) > 2 else {}
    return (evidence.get('method') != 'exact', -evidence.get('overlap', 0),
            -evidence.get('correlation', 0), phash, dhash)


def _place_single_photos(parts, order, edges):
    groups = [list(part) for part in parts if len(part) >= REVIEW_MIN]
    owners = {aid: part for part in groups for aid in part}
    unmatched = []
    for part in parts:
        if len(part) != 1: continue
        [aid] = part
        room = (other for other in edges[aid] if other in owners and len(owners[other]) < REVIEW_LIMIT)
        ref = min(room, key=lambda other: (_edge_rank(edges[aid][other]), order[other]), default=None)
        if ref is None:
            unmatched.append(aid)
        else:
            owners[aid] = owners[ref]
            owners[ref].append(aid)

    if len(unmatched) == 1:
        if not groups: return []
        [aid] = unmatched
        related = edges[aid].keys() & owners.keys()
        if related:
            ref = min(related, key=lambda other: (_edge_rank(edges[aid][other]), order[other]))
        else:
            room = [other for other, part in owners.items() if len(part) < REVIEW_LIMIT]
            ref = min(room or owners, key=lambda other: (abs(order[aid] - order[other]), order[other]))
        part = owners[ref]
        if len(part) < REVIEW_LIMIT:
            part.append(aid)
        else:
            if ref == part[0]:
                # Keep the comparison reference with the existing group.
                nearby = edges[aid]
                ref = min(part[1:], key=lambda other: (other not in nearby,
                          _edge_rank(nearby[other]) if other in nearby else (),
                          abs(order[aid] - order[other]), order[other]))
            part.remove(ref)
            groups.append([ref, aid])
        return groups

    # The parent's order keeps nearby shots together when direct matches are exhausted.
    unmatched.sort(key=order.__getitem__)
    for start in range(0, len(unmatched), REVIEW_LIMIT):
        part = unmatched[start:start + REVIEW_LIMIT]
        if len(part) == 1:
            part.insert(0, groups[-1].pop())
        groups.append(part)
    return groups


def partition_review(group, neighbors):
    """Keep related photos together and give every photo a comparison partner."""
    order = {aid: index for index, aid in enumerate(group_members(group))}
    edges = _review_edges(group, order, neighbors)

    remaining = set(order)
    parts = []
    while remaining:
        ref = min(remaining, key=lambda aid: (-min(REVIEW_LIMIT - 1, len(edges[aid].keys() & remaining)), order[aid]))
        nearby = sorted(edges[ref].keys() & remaining, key=lambda aid: (_edge_rank(edges[ref][aid]), order[aid]))
        if not nearby:
            parts.extend([aid] for aid in order if aid in remaining)
            break
        part = [ref, *nearby[:REVIEW_LIMIT - 1]]
        parts.append(part)
        remaining.difference_update(part)
    return _place_single_photos(parts, order, edges) if remaining else parts


def restrict_review(group, members):
    kept = set(members)
    refs = [aid for aid in group_references(group) if aid in kept]
    candidates = [item for item in group['candidates'] if item['id'] in kept
                  and item.get('reference', group['keep']) in refs]
    matches = {key: [other for other in others if other in kept]
               for key, others in group.get('matches', {}).items() if int(key) in kept}
    return {**group, 'members': members, 'keep': group['keep'] if group['keep'] in refs else (refs or members)[0],
            'keeps': refs, 'candidates': candidates, **({'matches': matches} if 'matches' in group else {}),
            'contexts': {str(aid): member_context(group, aid) for aid in members},
            'review_stamps': {key: stamp for key, stamp in group.get('review_stamps', {}).items() if int(key) in kept},
            'evidence_stamps': {key: stamp for key, stamp in group.get('evidence_stamps', {}).items() if int(key) in kept}}


def display_review_groups(group, present):
    members = [aid for aid in group_members(group) if aid in present]
    if len(members) < REVIEW_MIN: return []
    parts = group.get('review_parts')
    if not parts:
        return [{**group, 'members': members,
                 'candidates': [item for item in group['candidates'] if item['id'] in present],
                 'keeps': [aid for aid in group_references(group) if aid in present]}]

    allowed = set(members)
    visible = []
    for part in parts:
        active = [aid for aid in part if aid in allowed]
        if active: visible.append((part, active))
        allowed.difference_update(active)
    if allowed or any(len(active) < REVIEW_MIN for _, active in visible):
        active = [active for _, active in visible] + [[aid] for aid in members if aid in allowed]
        order = {aid: index for index, aid in enumerate(members)}
        fixed = _place_single_photos(active, order, _review_edges(group, members, {}))
        visible = [(part, part) for part in fixed]
    result = []
    for number, (part, active) in enumerate(visible, 1):
        signature = f"{group['id']}|" + ','.join(map(str, part))
        child = restrict_review(group, active)
        child.pop('review_parts', None)
        child.update(id=hashlib.sha256(signature.encode()).hexdigest()[:20], split_parent=group['id'],
                     split_number=number, split_total=len(visible))
        result.append(child)
    return result


def carry_review_splits(groups, old, excluded, neighbors):
    by_member = {}
    for group in old:
        if group.get('review_parts'):
            for aid in group_members(group): by_member[aid] = group
    for index, group in enumerate(groups):
        members = group_members(group)
        prior = {}
        for aid in members:
            parent = by_member.get(aid)
            if parent is not None:
                count, _ = prior.get(parent['id'], (0, parent))
                prior[parent['id']] = (count + 1, parent)
        count, parent = max(prior.values(), key=lambda entry: entry[0], default=(0, None))
        if count < 2: continue
        remaining = [aid for aid in members if aid not in excluded]
        if not remaining:
            groups[index] = None
            continue
        group = restrict_review(group, remaining)
        if len(remaining) > REVIEW_LIMIT:
            saved = parent['review_parts']
            saved_ids = {aid for part in saved for aid in part}
            if saved_ids == set(remaining):
                if any(len(part) < REVIEW_MIN for part in saved):
                    order = {aid: index for index, aid in enumerate(remaining)}
                    saved = _place_single_photos(saved, order, _review_edges(group, remaining, neighbors))
                group['review_parts'] = saved
            else:
                group['review_parts'] = partition_review(group, neighbors)
        groups[index] = group
    return [group for group in groups if group is not None]


def merge_review_groups(assets,neighbors,groups,scores,album,review_neighbors=None):
    """Merge only presentation. Never add a new deletion candidate or infer its reference."""
    by_id={a['id']:a for a in assets}
    adjacency={aid:set() for aid in by_id}
    for aid,edges in (review_neighbors if review_neighbors is not None else neighbors).items():
        if aid not in by_id: continue
        for other in edges:
            if other in by_id and other!=aid:
                adjacency[aid].add(other); adjacency[other].add(aid)
    components,component_by_id=[],{}
    for aid in by_id:
        if aid in component_by_id: continue
        number=len(components); queue=[aid]; component_by_id[aid]=number; members=[]
        while queue:
            current=queue.pop(); members.append(current)
            for other in sorted(adjacency[current]):
                if other not in component_by_id:
                    component_by_id[other]=number; queue.append(other)
        components.append(members)
    clustered={}
    for group in groups:
        clustered.setdefault(component_by_id[group['keep']],[]).append(group)
    def rank(aid):
        a=by_id[aid]
        return not a['protected'],a.get('decision')!='keep',-scores.get(aid,0),a['path']
    merged=[]
    for number,stars in clustered.items():
        proposed={m['id'] for star in stars for m in star['candidates']}
        refs=sorted((aid for aid in components[number] if aid not in proposed and by_id[aid].get('decision')!='delete'),key=rank)
        # Every star has a retained reference, even if all its candidates were explicitly deleted.
        primary=refs[0]
        candidates=[]; contexts={}; ordered=[]
        stars=sorted(stars,key=lambda star:rank(star['keep']))
        for star in stars:
            contexts[str(star['keep'])]=star['id']
            ordered.append(star['keep'])
            for member in star['candidates']:
                candidates.append({**member,'reference':star['keep']})
                contexts[str(member['id'])]=star['id']
                ordered.append(member['id'])
        included=set(ordered)
        for aid in sorted(components[number],key=rank):
            if aid not in included:
                ordered.append(aid); included.add(aid); contexts[str(aid)]='manual'
        ordered=[primary,*[aid for aid in ordered if aid!=primary]]
        same_members=len(stars)==1 and set(ordered)==set(group_members(stars[0]))
        identity=stars[0]['id'] if same_members else hashlib.sha256(
            (GROUPING_VERSION+'|'+album+'|'+','.join(map(str,sorted(ordered)))).encode()).hexdigest()[:20]
        merged.append({**stars[0],'id':identity,'keep':primary,'keeps':refs,'members':ordered,
                       'candidates':candidates,'contexts':contexts,'merged_groups':len(stars),
                       'matches':{str(aid):sorted(other for other in neighbors.get(aid,{}) if other in included) for aid in ordered},
                       'evidence_stamps': {str(aid):[by_id[aid]['size'],by_id[aid]['mtime_ns']]
                                           for aid in ordered if {'size','mtime_ns'}<=by_id[aid].keys()}})
    return merged
