import sys
from pathlib import Path
from PyInstaller.utils.hooks import copy_metadata, get_package_paths

repo = Path(SPECPATH)
sys.path.insert(0, str(repo))
from release_notices import collect_notices
notice_dir = collect_notices(Path(get_package_paths('PySide6')[1]).parent, Path(workpath) / 'boyo-notices')
data = [(str(repo / 'src/boyo/assets'), 'boyo/assets'),
        (str(repo / 'LICENSE'), 'licenses'),
        (str(repo / 'THIRD_PARTY.md'), 'licenses'),
        (str(repo / 'docs/BINARY_DISTRIBUTION.md'), 'licenses'),
        (str(repo / 'licenses'), 'licenses/qt'),
        (str(notice_dir), 'licenses/dependencies')] + copy_metadata('timm')
vision = Path(get_package_paths('torchvision')[1])
binaries = [(str(path), 'torchvision') for path in vision.glob('*.pyd')]

analysis = Analysis(
    [str(repo / 'launcher.py')],
    pathex=[str(repo / 'src')],
    binaries=binaries,
    datas=data,
    hiddenimports=['sklearn.utils._typedefs', 'sklearn.utils._heap', 'sklearn.utils._sorting',
                   'sklearn.utils._vector_sentinel', 'scipy.special._ufuncs_cxx'],
    excludes=['tkinter', 'IPython', 'pytest', 'matplotlib', 'tensorboard'],
)
# PyInstaller's Windows Qt hook can include the unused GPL-only virtual keyboard plugin.
# The native Windows IME and ordinary keyboard input remain available.
# Boyo accepts photography formats only. QtGui's imageformat auto-collector
# includes qpdf.dll and pulls Qt6Pdf.dll (independent QtPDF version) even
# though no application module imports QtPdf or accepts PDF input.
def unused_qt_plugin(entry):
    basename = Path(entry[0]).name.lower()
    return 'virtualkeyboard' in entry[0].lower() or basename in {'qpdf.dll', 'qt6pdf.dll'}
analysis.binaries = [entry for entry in analysis.binaries if not unused_qt_plugin(entry)]
analysis.datas = [entry for entry in analysis.datas if not unused_qt_plugin(entry)]

# These packaging helpers are not used by the application at runtime.
# Keep the modules available to scientific dependencies without importing them at startup.
analysis.scripts = [entry for entry in analysis.scripts
                    if entry[0] not in {'pyi_rth_pkgres', 'pyi_rth_setuptools'}]

# Place startup modules together before the large analysis dependencies.
class StartupPYZ(PYZ):
    def __postinit__(self):
        startup = sys.stdlib_module_names | {'boyo', 'PySide6', 'shiboken6'}
        self.toc.sort(key=lambda entry: entry[0].partition('.')[0] not in startup)
        super().__postinit__()


archive = StartupPYZ(analysis.pure)
exe = EXE(
    archive, analysis.scripts, [], exclude_binaries=True, name='Boyo',
    console=False, icon=str(repo / 'src/boyo/assets/boyo.ico'),
    contents_directory='app', upx=False,
)
bundle = COLLECT(exe, analysis.binaries, analysis.datas, name='Boyo', upx=False)
