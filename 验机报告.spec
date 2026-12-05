# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['../../宸ュ叿婧愮爜/楠屾満鎶ュ憡/main.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=['smart', 'nvme_smart'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='楠屾満鎶ュ憡',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version='D:/鑲ラ奔鐨勫/宸ュ叿婧愮爜/楠屾満鎶ュ憡/version_info.txt',
    uac_admin=True,
)

