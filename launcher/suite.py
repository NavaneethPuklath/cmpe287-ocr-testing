#!/usr/bin/env python3
"""OCR Testing Suite - one launcher for everything.

    ./START.command          (or double-click START.command in Finder)

Menu:
  1  Open the website: Analyse a document (upload one file, pick the master page, scan)
  2  Scan documents from the Android emulator in the website (Adobe Scan documents or files)
  3  Run the D3 documents test suite (52 cases, Tesseract) and show the results
  4  Show the D3 results on the website
  5  Publish the read-only results site to GitHub Pages
  6  Stop the website and the emulator
  0  Quit (leaves the website running)

Folder layout (keep it): this file, cmpe287-ocr-testing/ (website), Group7_D3/ (D3 automation).
Only the Python standard library is used here; each project runs in its own .venv.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(ROOT, "cmpe287-ocr-testing")
D3 = os.path.join(ROOT, "Group7_D3")
LOGS = os.path.join(ROOT, "logs")
PORT = int(os.environ.get("OCR_SUITE_PORT", "8003"))
URL = "http://127.0.0.1:%d" % PORT
SDK = os.environ.get("ANDROID_HOME") or os.path.expanduser("~/Library/Android/sdk")
ADB = os.path.join(SDK, "platform-tools", "adb")
EMULATOR = os.path.join(SDK, "emulator", "emulator")
SERVER_PID = os.path.join(LOGS, "server.pid")


def say(msg=""):
    print(msg, flush=True)


def py(project):
    return os.path.join(project, ".venv", "bin", "python")


# ------------------------------------------------------------------ setup
def ensure_setup():
    """Create each project's .venv on first run (fresh clone / new computer)."""
    for project in (APP, D3):
        if not os.path.isdir(project):
            sys.exit("Missing folder %s - keep cmpe287-ocr-testing and Group7_D3 next to suite.py" % project)
        if not os.path.exists(py(project)):
            say("First run: creating the Python environment for %s (a few minutes) ..." % os.path.basename(project))
            subprocess.check_call([sys.executable, "-m", "venv", os.path.join(project, ".venv")])
            subprocess.check_call([py(project), "-m", "pip", "install", "-q", "-r", os.path.join(project, "requirements.txt")])
    if not shutil.which("tesseract"):
        say("! Tesseract is not installed. Install it with:  brew install tesseract")
    os.makedirs(LOGS, exist_ok=True)


# ------------------------------------------------------------------ website
def http_get(path, timeout=5):
    with urllib.request.urlopen(URL + path, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def website_state():
    """'ok' = this suite's current website; 'stale' = something else / an old copy on the port; 'down'."""
    try:
        status, page = http_get("/")
        js_status, _ = http_get("/static/app.js")
    except Exception as e:
        return "stale" if "refused" not in str(e).lower() and "timed out" not in str(e).lower() else "down"
    return "ok" if status == 200 and js_status == 200 and "Analyse document" in page else "stale"


def port_pids():
    out = subprocess.run(["lsof", "-tiTCP:%d" % PORT, "-sTCP:LISTEN"], capture_output=True, text=True).stdout
    return [int(p) for p in out.split()]


def start_website():
    state = website_state()
    if state == "ok":
        return True
    if state == "stale":
        pids = port_pids()
        say("Port %d is used by another (older) server%s." % (PORT, " (pid %s)" % ", ".join(map(str, pids)) if pids else ""))
        if input("Stop it and start the current website? [Y/n] ").strip().lower() in ("", "y", "yes"):
            for pid in pids:
                os.kill(pid, signal.SIGTERM)
            time.sleep(2)
        else:
            say("Set another port with:  OCR_SUITE_PORT=8004 ./START.command")
            return False
    say("Starting the website on %s ..." % URL)
    log = open(os.path.join(LOGS, "server.log"), "a")
    proc = subprocess.Popen([py(APP), "-m", "uvicorn", "src.api.app:app", "--host", "127.0.0.1", "--port", str(PORT)],
                            cwd=APP, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    open(SERVER_PID, "w").write(str(proc.pid))
    for _ in range(60):
        if website_state() == "ok":
            say("Website running: %s   (log: logs/server.log)" % URL)
            return True
        if proc.poll() is not None:
            break
        time.sleep(1)
    say("The website did not start - see logs/server.log")
    return False


def stop_website():
    stopped = False
    if os.path.exists(SERVER_PID):
        try:
            os.killpg(int(open(SERVER_PID).read()), signal.SIGTERM)
            stopped = True
        except (ProcessLookupError, ValueError, PermissionError):
            pass
        os.remove(SERVER_PID)
    for _ in range(10):                      # wait until it has really shut down
        if website_state() == "down":
            break
        time.sleep(0.5)
    say("Website stopped." if stopped else "The website was not started by this launcher.")


def open_page(fragment=""):
    link = URL + "/" + ("#" + fragment if fragment else "")
    if os.environ.get("OCR_SUITE_NO_BROWSER"):            # e.g. SCAN.command in Android Studio's terminal
        say("Website: %s" % link)
        return
    webbrowser.open(link)


# ------------------------------------------------------------------ emulator
def adb(*args):
    return subprocess.run([ADB] + list(args), capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()


def emulator_ready():
    return os.path.exists(ADB) and adb("shell", "getprop", "sys.boot_completed").strip() == "1"


def start_emulator():
    if emulator_ready():
        return True
    if not os.path.exists(EMULATOR):
        say("Android SDK not found at %s. Install Android Studio (or set ANDROID_HOME)." % SDK)
        return False
    avds = subprocess.run([EMULATOR, "-list-avds"], capture_output=True, text=True).stdout.split()
    if not avds:
        say("No Android virtual device. Create one in Android Studio > Device Manager (with Play Store).")
        return False
    say("Starting the Android emulator (%s) ..." % avds[0])
    subprocess.Popen([EMULATOR, "-avd", avds[0], "-netdelay", "none", "-netspeed", "full"],
                     stdout=open(os.path.join(LOGS, "emulator.log"), "a"), stderr=subprocess.STDOUT, start_new_session=True)
    for i in range(120):
        if emulator_ready():
            say("Emulator ready.")
            return True
        time.sleep(3)
    say("The emulator did not finish booting - see logs/emulator.log")
    return False


def stop_emulator():
    if os.path.exists(ADB) and adb("get-state") == "device":
        adb("emu", "kill")
        say("Emulator stopped.")
    else:
        say("No emulator running.")


# ------------------------------------------------------------------ actions
def action_open_website():
    if start_website():
        open_page("doctests")
        say("Opened %s - Analyse document: choose a file, click the master page, then Scan." % URL)


def action_scan_from_emulator(preset=None):
    if not (start_website() and start_emulator()):
        return
    items = list(preset or [])
    if not items:
        say("\nOn the emulator:")
        subprocess.run([py(D3), "emulator_to_dashboard.py", "--list"], cwd=D3)
        say("\nWhat should be scanned?")
        say("  - Adobe Scan document names, separated by spaces   e.g.  scan_3 scan_2")
        say("  - or a file on the emulator                         e.g.  /sdcard/Download/letter.pdf")
        say("  (copy a file onto the emulator: drag it onto the emulator window, it lands in /sdcard/Download)")
        items = input("Document name(s): ").split()
    if not items:
        return
    names = [x for x in items if not x.startswith("/")]
    pulls = [x for x in items if x.startswith("/")]
    # names given on the command line (SCAN.command scan_3): the master page is asked per document,
    # after its page count is shown
    master = "" if preset else input("Master page for every document (Enter = ask for each): ").strip()
    cmd = [py(D3), "emulator_to_dashboard.py", *names, "--url", URL]
    for p in pulls:
        cmd += ["--pull", p]
    if master.isdigit():
        cmd += ["--master", master]
    say("\nDon't touch the emulator while Adobe Scan documents are exported.\n")
    subprocess.run(cmd, cwd=D3)
    open_page("doctests")


def action_run_d3_suite():
    say("Running the 52 document test cases with Tesseract (about a minute) ...")
    r = subprocess.run([py(D3), "-W", "ignore", "run_tests.py", "--ocr", "tesseract"], cwd=D3,
                       capture_output=True, text=True)
    out = r.stdout + r.stderr
    tail = out[out.find("OCR engine:"):] if "OCR engine:" in out else out[-3000:]
    say(tail)
    if start_website():
        open_page("d3/documents")


def action_show_d3():
    if start_website():
        open_page("d3/documents")


def action_publish():
    say("Publishing the read-only results site to GitHub Pages ...")
    subprocess.run(["zsh", os.path.join(APP, "scripts", "publish_pages.sh")], cwd=APP)


def action_stop():
    stop_website()
    if input("Stop the Android emulator too? [y/N] ").strip().lower() in ("y", "yes"):
        stop_emulator()


MENU = [
    ("1", "Open the website - analyse a document (upload, pick master page, scan)", action_open_website),
    ("2", "Scan documents from the Android emulator in the website", action_scan_from_emulator),
    ("3", "Run the D3 documents test suite (Tesseract) and show the results", action_run_d3_suite),
    ("4", "Show the D3 results on the website", action_show_d3),
    ("5", "Publish the results site to GitHub Pages", action_publish),
    ("6", "Stop the website (and optionally the emulator)", action_stop),
]


def main():
    os.chdir(ROOT)
    ensure_setup()
    if len(sys.argv) > 1:                     # e.g. ./START.command 1   (run one action and exit)
        if sys.argv[1] == "2" and len(sys.argv) > 2:      # ./START.command 2 scan_3 scan_2   (names given)
            return action_scan_from_emulator(sys.argv[2:])
        for key, _, fn in MENU:
            if sys.argv[1] == key:
                return fn()
        sys.exit("Unknown action %s (use 1-6)" % sys.argv[1])
    while True:
        say("\n================ OCR Testing Suite ================")
        say("website: %s (%s)   emulator: %s" % (URL, website_state(), "ready" if emulator_ready() else "off"))
        for key, label, _ in MENU:
            say("  %s  %s" % (key, label))
        say("  0  Quit (the website keeps running)")
        choice = input("Choose: ").strip()
        if choice in ("0", "q", "quit", "exit"):
            return
        for key, _, fn in MENU:
            if choice == key:
                try:
                    fn()
                except KeyboardInterrupt:
                    say("\n(cancelled)")
                break
        else:
            say("Type a number from the menu.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        say("")
