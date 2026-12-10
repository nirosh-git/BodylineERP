# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller Spec-Datei für Bodyline ERP Desktop
================================================
Erstellt eine einzelne EXE-Datei für Windows 11.

Build-Befehl:
    pyinstaller bodyline.spec

Ergebnis:
    dist/BodylineERP/BodylineERP.exe
"""

import os

block_cipher = None
BASE = os.path.abspath('.')

a = Analysis(
    ['bodyline_desktop.py'],
    pathex=[BASE],
    binaries=[],
    datas=[
        # Templates
        ('app/templates', 'app/templates'),
        # Static files (CSS, JS, Barcodes, PDFs)
        ('app/static', 'app/static'),
    ],
    hiddenimports=[
        # FastAPI & Starlette
        'uvicorn',
        'uvicorn.logging',
        'uvicorn.loops',
        'uvicorn.loops.auto',
        'uvicorn.protocols',
        'uvicorn.protocols.http',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.websockets',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.lifespan',
        'uvicorn.lifespan.on',
        'fastapi',
        'starlette',
        'starlette.routing',
        'starlette.responses',
        'starlette.middleware',
        'starlette.staticfiles',
        'starlette.templating',
        # SQLAlchemy
        'sqlalchemy',
        'sqlalchemy.ext.declarative',
        'sqlalchemy.orm',
        'sqlalchemy.sql.default_comparator',
        # Jinja2
        'jinja2',
        'jinja2.ext',
        # Andere Dependencies
        'multipart',
        'bcrypt',
        'bcrypt._bcrypt',
        'itsdangerous',
        'aiofiles',
        'reportlab',
        'reportlab.lib',
        'reportlab.pdfgen',
        'reportlab.graphics',
        'reportlab.graphics.barcode',
        'reportlab.platypus',
        'PIL',
        'openpyxl',
        'barcode',
        'barcode.codex',
        'barcode.ean',
        'barcode.writer',
        # WebView
        'webview',
        # App-Module
        'app',
        'app.main',
        'app.database',
        'app.auth',
        'app.templates_config',
        'app.models',
        'app.models.user',
        'app.models.member',
        'app.models.contract',
        'app.models.article',
        'app.models.invoice',
        'app.models.checkin',
        'app.models.pos',
        'app.routers',
        'app.routers.auth',
        'app.routers.members',
        'app.routers.contracts',
        'app.routers.articles',
        'app.routers.invoices',
        'app.routers.checkin',
        'app.routers.pos',
        'app.routers.reports',
        'app.routers.system',
        'app.services',
        'app.services.pdf_service',
        'app.services.barcode_service',
        'app.services.besr_service',
        # Anyio backends
        'anyio._backends._asyncio',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        'matplotlib',
        'numpy',
        'scipy',
        'pandas',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='BodylineERP',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,  # Kein Konsolenfenster (GUI-App)
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    # Windows-Icon (optional):
    # icon='app/static/img/bodyline.ico',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='BodylineERP',
)
