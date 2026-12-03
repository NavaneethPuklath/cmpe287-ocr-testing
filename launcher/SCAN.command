#!/bin/zsh
# Scan Adobe Scan documents from the Android emulator - made for Android Studio's Terminal.
#   ./SCAN.command scan_3            scan the Adobe Scan document "scan_3" (asks for the master page)
#   ./SCAN.command scan_3 scan_2     several documents
#   ./SCAN.command                   asks for the document name
# Starts the website and the emulator if needed; every question and result is shown in this terminal.
cd "$(dirname "$0")"
export OCR_SUITE_NO_BROWSER=1
exec /usr/bin/env python3 suite.py 2 "$@"
