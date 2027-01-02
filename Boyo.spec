import sys
import tomllib
from PyInstaller.utils.win32 import versioninfo as vi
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


# The Shell file properties and the package metadata use the same release number.
version = tomllib.loads((repo / 'pyproject.toml').read_text(encoding='utf-8'))['project']['version']
parts = tuple(map(int, version.split('.')))
if not 1 <= len(parts) <= 4 or any(not 0 <= n <= 65535 for n in parts):
    raise ValueError(f'Invalid Windows release version: {version}')
parts += (0,) * (4 - len(parts))
strings = {'ProductName': 'Boyo', 'FileDescription': 'Boyo 照片整理',
           'FileVersion': version, 'ProductVersion': version,
           'InternalName': 'Boyo', 'OriginalFilename': 'Boyo.exe'}
resource = vi.VSVersionInfo(
    ffi=vi.FixedFileInfo(filevers=parts, prodvers=parts, mask=0x3f, flags=0, OS=0x40004, fileType=1),
    kids=[vi.StringFileInfo([vi.StringTable('080404b0', [vi.StringStruct(k, v) for k, v in strings.items()])]),
          vi.VarFileInfo([vi.VarStruct('Translation', [0x0804, 1200])])],
)

archive = StartupPYZ(analysis.pure)
exe = EXE(
    archive, analysis.scripts, [], exclude_binaries=True, name='Boyo',
    console=False, version=resource, icon=str(repo / 'src/boyo/assets/boyo.ico'),
    contents_directory='app', upx=False,
)
bundle = COLLECT(exe, analysis.binaries, analysis.datas, name='Boyo', upx=False)
