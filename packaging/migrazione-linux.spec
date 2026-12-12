# PyInstaller bundle. Build from the repository root with tools/build-portable.sh.
import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).parent
datas = collect_data_files('migrazione', includes=['knowledge/*.toml', 'locale/*.po', 'gui/fonts/*', 'data/*'])
binaries = []
if os.environ.get('MIGRAZIONE_RESTIC'):
    binaries.append((os.environ['MIGRAZIONE_RESTIC'], 'migrazione/data/bin'))
a = Analysis([str(root / 'src/migrazione/__main__.py')], pathex=[str(root / 'src')], binaries=binaries, datas=datas,
             hiddenimports=['migrazione.gui.app', 'migrazione.locale', 'migrazione.data'], hookspath=[], runtime_hooks=[], excludes=[])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='migrazione-linux',
          debug=False, strip=False, upx=False, console=True)
