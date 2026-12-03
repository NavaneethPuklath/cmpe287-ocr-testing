#!/bin/zsh
# OCR Testing Suite - double-click in Finder, or run ./START.command in a terminal (VS Code).
#   ./START.command        menu
#   ./START.command 1      open the website (analyse a document)
#   ./START.command 2      scan documents from the Android emulator
cd "$(dirname "$0")"
exec /usr/bin/env python3 suite.py "$@"
