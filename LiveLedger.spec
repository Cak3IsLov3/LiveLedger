a = Analysis(
    ["main.py"],
    datas=[("liveledger/fees.yaml", "liveledger"), ("liveledger/demo", "liveledger/demo"),
           ("liveledger/overlay/page.html", "liveledger/overlay"), ("liveledger/overlay/remote.html", "liveledger/overlay"),
           ("liveledger/overlay/overlay.css", "liveledger/overlay")],
    excludes=["hypothesis", "setuptools", "pytest"],  # only for development
)
pyz = PYZ(a.pure)
# disable_windowed_traceback: a failing --self-test must exit, not wait behind a dialog.
exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="LiveLedger", console=False, disable_windowed_traceback=True)
