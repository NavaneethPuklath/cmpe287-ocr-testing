# OCR Testing Suite

Everything in one folder, started with one command.

```
OCR-Testing-Suite/
├── START.command          ← run this (double-click in Finder, or ./START.command in a terminal)
├── suite.py               the launcher behind it (menu)
├── cmpe287-ocr-testing/   the website: analyse a document, dashboard, D3 results   (GitHub: NavaneethPuklath/cmpe287-ocr-testing)
├── Group7_D3/             D3 documents test suite + Android emulator tools          (GitHub: NavaneethPuklath/group7-d3-ocr-automation)
└── logs/                  website and emulator logs (created on first run)
```

## Start

```bash
cd ~/Desktop/JOB/OCR-Testing-Suite
./START.command
```

| Menu | What it does |
|---|---|
| 1 | Starts the website (http://127.0.0.1:8003) and opens **Analyse document**: upload one document, click the master page, scan all pages (46 checks each) |
| 2 | Starts the website and the Android emulator, lists what is on the emulator, exports Adobe Scan documents by name (or pulls a file such as `/sdcard/Download/letter.pdf`), asks for the master page, scans it in the website, prints every page's result and opens the report |
| 3 | Runs the D3 documents test suite (52 cases from scan1_test, scan_2, scan_3; Tesseract) and opens the results |
| 4 | Opens the D3 results on the website |
| 5 | Publishes the read-only results site to GitHub Pages |
| 6 | Stops the website (and, if you want, the emulator) |

One action without the menu: `./START.command 1` (or 2, 3 ...). Another port: `OCR_SUITE_PORT=8004 ./START.command`.

## Needs

* macOS with Python 3.11+, Tesseract (`brew install tesseract`)
* for menu 2: Android Studio with an emulator that has the Play Store, Adobe Scan installed and signed in,
  and the OCR Receiver helper (`Group7_D3/tools/receiver/build.sh`, installed once)

On a new computer, clone both repos into this folder layout, copy `cmpe287-ocr-testing/launcher/*` here,
and run it: the first start creates each project's Python environment.
