"""Build-only notice collection; never imported by the photo application."""
from importlib import metadata
import json
from pathlib import Path
import shutil
import sys


def collect_notices(site_root, output):
    site_root=Path(site_root).resolve(); output=Path(output).resolve()
    output.mkdir(parents=True,exist_ok=True)
    entries=[]
    distributions=list(metadata.distributions(path=[str(site_root)]))
    try: distributions.append(metadata.distribution("PyInstaller"))
    except metadata.PackageNotFoundError: pass
    seen=set()
    for dist in distributions:
        name=dist.metadata.get("Name") or "unknown"
        version=dist.version; key=(name.lower(),version)
        if key in seen: continue
        seen.add(key)
        safe="".join(c if c.isalnum() or c in "._+-" else "_" for c in f"{name}-{version}")
        directory=output/safe; directory.mkdir(parents=True,exist_ok=True)
        notices=[]
        for entry in dist.files or ():
            parts=entry.parts
            if not parts or any(part==".." for part in parts):continue
            if not any(part.lower().startswith(("license","licence","notice","copying","copyright")) for part in parts):continue
            if not parts[0].lower().endswith(".dist-info"):continue
            source=Path(dist.locate_file(entry))
            if not source.is_file(): continue
            target=directory.joinpath(*parts[1:])
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,target);notices.append(target.relative_to(output).as_posix())
        entries.append({"name":name,"version":version,"license_expression":dist.metadata.get("License-Expression"),
                        "license":dist.metadata.get("License"),"license_files":sorted(notices)})
    python_license=Path(sys.base_prefix)/"LICENSE.txt"
    if python_license.is_file():
        shutil.copyfile(python_license,output/"Python-LICENSE.txt")
    (output/"distribution-licenses.json").write_text(json.dumps(sorted(entries,key=lambda e:e["name"].lower()),
                                                                    ensure_ascii=False,indent=2),encoding="utf8")
    return output
