"""Use the executable's own local directory; development may isolate a test runtime."""
import os
import sys
from pathlib import Path


def application_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def runtime_home():
    app = application_dir()
    if getattr(sys, "frozen", False):
        return app / "local"
    override = os.environ.get("BOYO_LOCAL")
    return Path(override).resolve() if override else app.parent / "local"


def prepare_runtime(local):
    """Configure all application processes before loading scientific libraries."""
    local = Path(local).resolve()
    tmp, cache = local / "tmp", local / "cache"
    pycache = cache / "pycache"
    for folder in (tmp, pycache, cache / "huggingface", cache / "matplotlib", cache / "qt"):
        folder.mkdir(parents=True, exist_ok=True)
    sys.pycache_prefix = str(pycache)
    os.environ.update({
        "BOYO_LOCAL": str(local), "TEMP": str(tmp), "TMP": str(tmp),
        "PYTHONPYCACHEPREFIX": str(pycache),
        "HF_HOME": str(cache / "huggingface"), "TORCH_HOME": str(cache / "torch"),
        "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
        "MPLCONFIGDIR": str(cache / "matplotlib"), "XDG_CACHE_HOME": str(cache),
        "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1", "NUMEXPR_NUM_THREADS": "1",
    })
