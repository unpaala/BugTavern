# BugTavern Portable - Third-party notices

The Windows package includes the components listed below. See licenses/
for the original license texts and LICENSE for BugTavern's MIT license.

## 1. Python runtime

- Python 3.11.15 (Windows x64)
  - License: Python Software Foundation License Version 2 (PSF-2.0)
  - Copyright: Python Software Foundation and contributors
  - Source: https://www.python.org/
  - License file: licenses/Python-3.11.15/LICENSE.txt
  - Included files: _internal/python311.dll, standard library, *.pyd extensions

- Native libraries distributed with Python:
  - OpenSSL 3.5.7 (libssl-3-x64.dll, libcrypto-3-x64.dll)
    License: Apache License 2.0
    Source: https://www.openssl.org/
    License file: licenses/extra/OpenSSL-LICENSE.txt
  - libffi 8 (libffi-8.dll)
    License: MIT-style (libffi license), Copyright (c) 1996-2026 Anthony Green, Red Hat, Inc and others
    Source: https://github.com/libffi/libffi
    License file: licenses/extra/libffi-LICENSE.txt
  - SQLite 3.53.1 (sqlite3.dll)
    License: Public Domain (the SQLite authors have disclaimed copyright)
    Source: https://www.sqlite.org/
    Notice: licenses/extra/SQLite-copyright.txt
  - Microsoft Visual C++ Runtime (VCRUNTIME140.dll)
    Copyright: Microsoft Corporation
    License: Microsoft Visual Studio / Visual C++ Redistributable terms
    Source: https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist

## 2. Bootloader

PyInstaller 6.22.3 embeds its bootloader in BugTavern.exe.
License: GPL v2 or later with the PyInstaller exception, which allows
bundled applications to be distributed under other licenses.
Source: https://pyinstaller.org/
License file: licenses/PyInstaller-6.22.3/COPYING.txt
PyInstaller and pyinstaller-hooks-contrib are build tools and are not
included as importable packages.

## 3. Desktop and tray dependencies

Versions are pinned in requirements-desktop.txt.

- pywebview 6.2.1 — BSD-3-Clause — Copyright (c) 2014-2017, Roman Sirokov
  - Source: https://pywebview.flowrl.com/ | License: licenses/pywebview-6.2.1/LICENSE
  pywebview includes Microsoft.Web.WebView2.Core.dll and
  Microsoft.Web.WebView2.WinForms.dll from the Microsoft Edge WebView2 SDK.
  Copyright Microsoft Corporation. Distributed under the WebView2 SDK terms.
  https://learn.microsoft.com/microsoft-edge/webview2/

- pystray 0.19.5 — LGPLv3 — Copyright (c) 2018 Moses Palmér
  - Source: https://github.com/moses-palmer/pystray
  - License file: licenses/pystray-0.19.5/COPYING, COPYING.LGPL
  - Corresponding source: licenses/sources/pystray/ (pystray 0.19.5 Python source)

- Pillow 13.0.0 — MIT-CMU — Copyright (c) 2010-2026 Jeffrey A. Clark and contributors
  - Source: https://python-pillow.org/ | License: licenses/Pillow-13.0.0/LICENSE

- pythonnet 3.2.1 — MIT — Copyright (c) 2006-2025 The pythonnet contributors
  - Source: https://pythonnet.github.io/ | License: licenses/pythonnet-3.2.1/LICENSE
  - Authors: licenses/pythonnet-3.2.1/AUTHORS.md

- clr-loader 0.3.1 — MIT — Copyright (c) 2019-2026 Benedikt Reinartz
  - Source: https://github.com/pythonnet/clr-loader | License: licenses/clr_loader-0.3.1/LICENSE

- cffi 2.1.1 — MIT-0 — Copyright (c) 2013-2025 Armin Rigo, Maciej Fijalkowski and contributors
  - Source: https://cffi.readthedocs.io/ | License: licenses/cffi-2.1.1/LICENSE

- pycparser 3.12 — BSD-3-Clause — Copyright (c) 2008-2025, Eli Bendersky and contributors
  - Source: https://github.com/eliben/pycparser | License: licenses/pycparser-3.12/LICENSE

- bottle 0.13.5 — MIT — Copyright (c) 2009-2026, Marcel Hellkamp
  - Source: https://bottlepy.org/ | License: licenses/bottle-0.13.5/LICENSE

- proxy-tools 0.1.0 — BSD 2-Clause (source and upstream license)
  - Copyright (c) 2013 Armin Ronacher
  - Copyright (c) 2014 Jonathan Tushman
  - The [PyPI metadata](https://pypi.org/project/proxy-tools/0.1.0/) lists MIT.
    The distributed module identifies its license as BSD and matches the
    [upstream module](https://github.com/jtushman/proxy_tools/blob/master/proxy_tools/__init__.py).
  - The portable package includes the [upstream license](https://github.com/jtushman/proxy_tools/blob/master/LICENSE.txt)
    at `licenses/extra/proxy-tools-LICENSE.txt`.

- six 1.17.0 — MIT — Copyright (c) 2010-2024 Benjamin Peterson
  - Source: https://github.com/benjaminp/six | License: licenses/six-1.17.0/LICENSE

- typing_extensions 4.16.0 — PSF-2.0 — Copyright (c) Python Software Foundation
  - Source: https://github.com/python/typing_extensions | License: licenses/typing_extensions-4.16.0/LICENSE

- setuptools (if included) — MIT — Copyright (c) Python Packaging Authority
  - Source: https://github.com/pypa/setuptools | License: licenses/setuptools-*/LICENSE

## 4. Microsoft Edge WebView2 Runtime

The desktop app uses the system WebView2 Runtime. The runtime itself is
not included. If it is missing, BugTavern explains its purpose and names
the publisher before asking for consent. If you decline, nothing is
downloaded or installed. If you agree, BugTavern downloads the Evergreen
Bootstrapper from Microsoft and installs the runtime for the current user.

- Installer: https://go.microsoft.com/fwlink/p/?LinkId=2124703
- Reference: https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution

## 5. BugTavern

BugTavern 0.1.0 - MIT License - Copyright (c) 2026 unpaala. See [LICENSE](LICENSE).
