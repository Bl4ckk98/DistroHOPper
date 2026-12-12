# PyInstaller bundle. Build from the repository root with tools/build-portable.sh.
import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).parent
datas = collect_data_files('distrohopper', includes=['knowledge/*.toml', 'locale/*.po', 'gui/fonts/*', 'data/*'])
binaries = []
if os.environ.get('DISTROHOPPER_RESTIC'):
    binaries.append((os.environ['DISTROHOPPER_RESTIC'], 'distrohopper/data/bin'))
a = Analysis([str(root / 'src/distrohopper/__main__.py')], pathex=[str(root / 'src')], binaries=binaries, datas=datas,
             hiddenimports=['distrohopper.gui.app', 'distrohopper.locale', 'distrohopper.data'], hookspath=[], runtime_hooks=[], excludes=[])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='distrohopper',
          debug=False, strip=False, upx=False, console=True)
