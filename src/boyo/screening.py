"""A review profile, never a reset of decisions or learning feedback."""
SECONDARY = 'secondary-v1'
SECONDARY_STRENGTH = '高强度'


def is_secondary(settings):
    return settings.get('screening_mode') == SECONDARY


def suggestion_is_current(group, asset, stamp):
    """Only the decisions this pass actually examined may be reconsidered."""
    baseline = group.get('review_stamps', {}).get(str(asset['id']))
    return bool(baseline and baseline == stamp and asset['decision'] in {'pending', 'keep'})


def evidence_matches_asset(group, asset):
    if not asset:
        return False
    baseline = group.get('evidence_stamps', {}).get(str(asset['id']))
    if baseline is None and group.get('screening_mode') == SECONDARY:
        # Older secondary groups already stored complete identity stamps.
        baseline = group.get('review_stamps', {}).get(str(asset['id']))
    return bool(baseline and baseline[:2] == [asset['size'], asset['mtime_ns']])


def evidence_is_current(group, asset, root):
    from .fs import checked
    if not evidence_matches_asset(group,asset): return False
    baseline = [asset['size'], asset['mtime_ns']]
    try: stat = checked(root,asset['path'],True).stat()
    except (OSError,ValueError): return False
    return [stat.st_size,stat.st_mtime_ns] == baseline[:2]
