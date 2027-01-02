"""Explicit relocation of a library; all metadata stays inside local/."""
import hashlib
import json
import os
from pathlib import Path
from .settings_io import atomic_json

def binding_path(runtime):
    return runtime.home / 'settings' / 'workspace-binding.json'

def normalized(path):
    return os.path.normcase(str(Path(path).resolve())).casefold()

def _valid_name(name):
    return isinstance(name,str) and Path(name).name == name and name.startswith('library-') and name.endswith('.sqlite3')

def read_binding(runtime):
    try:
        raw=json.loads(binding_path(runtime).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'version':2,'entries':[],'redirect':None}
    except (ValueError,OSError) as error:
        raise ValueError('无法读取图库绑定；请检查工具 local/settings，未创建新库。') from error
    try:
        if raw['version']==1:
            raw={'version':2,'entries':[{'root':raw['root'],'database':raw['database']}],
                 'redirect':{'old':raw['pending_settings_root'],'new':raw['root']} if raw.get('pending_settings_root') else None}
        entries=raw['entries']
        if raw['version']!=2 or not isinstance(entries,list): raise ValueError()
        roots,names=set(),set()
        for item in entries:
            root,name=item['root'],item['database']
            if not isinstance(root,str) or not Path(root).is_absolute() or not _valid_name(name): raise ValueError()
            key=normalized(root)
            if key in roots or name.casefold() in names: raise ValueError()
            roots.add(key);names.add(name.casefold())
        redirect=raw.get('redirect')
        if redirect is not None:
            if not all(isinstance(redirect[k],str) and Path(redirect[k]).is_absolute() for k in ('old','new')) or normalized(redirect['new']) not in roots:
                raise ValueError()
        return raw
    except (ValueError,KeyError,TypeError,AttributeError) as error:
        raise ValueError('图库绑定损坏；请恢复工具 local/settings，未创建新库。') from error

def _entry(catalog,workspace):
    key=normalized(workspace)
    return next((item for item in catalog['entries'] if normalized(item['root'])==key),None)

def _database_path(runtime,name):
    path=runtime.home/'data'/name
    if path.resolve().parent!=(runtime.home/'data').resolve(): raise ValueError('状态库必须位于工具 local/data。')
    return path

def bound_database(runtime,workspace):
    item=_entry(read_binding(runtime),workspace)
    if item is None:return None
    path=_database_path(runtime,item['database'])
    if not path.is_file():raise ValueError('已绑定数据库缺失；请恢复 local/data，不会建立空库替代。')
    return path

def legacy_path(runtime,workspace):
    key=hashlib.sha256(str(Path(workspace).resolve()).casefold().encode()).hexdigest()[:16]
    return runtime.home/'data'/f'library-{key}.sqlite3'

def database_for(runtime,workspace):
    catalog=read_binding(runtime)
    if _entry(catalog,workspace):return bound_database(runtime,workspace)
    base=legacy_path(runtime,workspace)
    path=base;reserved={item['database'].casefold() for item in catalog['entries']};index=1
    while path.name.casefold() in reserved:
        path=base.with_name(base.stem+'-'+str(index)+'.sqlite3');index+=1
    return _database_path(runtime,path.name)

def bind_workspace(runtime,workspace,database):
    root,database=Path(workspace).resolve(strict=True),Path(database).resolve(strict=True)
    if not root.is_dir() or database.parent!=(runtime.home/'data').resolve() or not _valid_name(database.name):
        raise ValueError('图库必须为目录，状态库必须位于工具 local/data。')
    catalog=read_binding(runtime);existing=_entry(catalog,root)
    if existing:
        if existing['database']!=database.name:raise ValueError('该图库已经绑定另一状态库。')
        return existing
    if any(item['database'].casefold()==database.name.casefold() for item in catalog['entries']):
        raise ValueError('状态库已绑定其他图库，请使用重新定位。')
    item={'root':str(root),'database':database.name};catalog['entries'].append(item)
    redirect=catalog.get('redirect')
    if redirect and normalized(redirect['old'])==normalized(root):catalog['redirect']=None
    atomic_json(binding_path(runtime),catalog)
    return item

def open_workspace(runtime,workspace):
    from .store import Store
    root=Path(workspace).resolve(strict=True)
    if not root.is_dir():raise ValueError('图库目录不存在。')
    database=database_for(runtime,root)
    store=Store(database)
    bind_workspace(runtime,root,database)
    return store

def relocated_settings(runtime,settings):
    catalog = read_binding(runtime)
    workspace = settings.get('workspace')
    if not workspace:
        # A known existing library is evidence; the program directory is not.
        entries = catalog['entries']
        return {**settings, 'workspace': entries[0]['root']} if len(entries) == 1 else settings
    if not isinstance(workspace, str) or not Path(workspace).is_absolute():
        raise ValueError('图库设置不是有效的绝对路径，请检查原配置。')
    # Redirect exists only after explicit relocation or interrupted legacy migration.
    redirect = catalog.get('redirect')
    if redirect and normalized(workspace) == normalized(redirect['old']):
        return {**settings, 'workspace': redirect['new']}
    return settings

def repair_workspace(runtime,workspace,*,previous=None,confirmed=False):
    if not confirmed:raise ValueError('必须确认选择的是原图库的新位置。')
    old_root = previous or runtime.settings()['workspace']
    if not old_root:
        raise ValueError('没有原图库记录，不能重新定位。')
    old = Path(old_root).resolve()
    new=Path(workspace).resolve(strict=True)
    if not new.is_dir():raise ValueError('图库目录不存在。')
    catalog=read_binding(runtime);original=_entry(catalog,old);database=database_for(runtime,old)
    if not database.is_file():raise ValueError('原状态库不存在，不会创建空库替代。')
    if normalized(old)==normalized(new):return bind_workspace(runtime,old,database)
    if _entry(catalog,new):raise ValueError('目标已绑定另一图库，不会覆盖。')
    other=legacy_path(runtime,new)
    if other!=database and other.is_file():raise ValueError('目标已有独立旧状态库，不会覆盖。')
    item={'root':str(new),'database':database.name}
    if original:catalog['entries'][catalog['entries'].index(original)]=item
    else:catalog['entries'].append(item)
    # Preserve an unfinished earlier redirect if repeated before settings saves.
    redirect=catalog.get('redirect')
    prior=str(old)
    if redirect and normalized(redirect['new'])==normalized(old):
        try:
            saved=json.loads((runtime.home/'settings/settings.json').read_text(encoding='utf-8'))
            if saved.get('workspace') and normalized(saved['workspace'])==normalized(redirect['old']):prior=redirect['old']
        except FileNotFoundError:pass
    catalog['redirect']={'old':prior,'new':str(new)}
    atomic_json(binding_path(runtime),catalog)
    return item
