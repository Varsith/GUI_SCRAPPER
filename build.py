"""
Build Oracle Cloud Scraper for Distribution
=============================================
Creates a standalone app bundle that end users can run
without Python, pip, or any setup.

Usage:
    python build.py

End users only need: Chrome browser installed.
ChromeDriver auto-downloads via Selenium 4.6+ manager.
"""

import subprocess
import sys
import os
import platform


def build():
    system = platform.system()
    print("=" * 60)
    print(f"  Building Oracle Cloud Scraper ({system})")
    print("=" * 60)

    # 1. Install build dependencies
    deps = ["pyinstaller", "requests", "beautifulsoup4", "selenium", "certifi", "pillow"]
    for dep in deps:
        print(f"  Checking {dep}...")
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "--upgrade", dep],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    print("  ✓ All dependencies ready")

    # 2. Get certifi CA bundle path
    import certifi
    ca_bundle = certifi.where()
    print(f"  CA bundle: {ca_bundle}")

    # 3. Find main script
    script_dir = os.path.dirname(os.path.abspath(__file__))
    script = os.path.join(script_dir, "oracle_scraper_gui_csv.py")
    if not os.path.exists(script):
        print(f"  [ERROR] {script} not found")
        return False

    app_name = "OracleCloudScraper"
    sep = ";" if system == "Windows" else ":"

    # 4. Build
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--onedir",
        "--windowed",
        "--clean",
        "--name", app_name,

        # SSL certificates
        "--add-data", f"{ca_bundle}{sep}certifi",

        # Selenium internals (includes selenium-manager binary)
        "--collect-all", "selenium",
        "--collect-all", "certifi",

        # Hidden imports
        "--hidden-import", "requests",
        "--hidden-import", "urllib3",
        "--hidden-import", "charset_normalizer",
        "--hidden-import", "certifi",
        "--hidden-import", "bs4",
        "--hidden-import", "selenium",
        "--hidden-import", "selenium.webdriver",
        "--hidden-import", "selenium.webdriver.chrome",
        "--hidden-import", "selenium.webdriver.chrome.service",
        "--hidden-import", "selenium.webdriver.chrome.options",
        "--hidden-import", "selenium.webdriver.common",
        "--hidden-import", "selenium.webdriver.common.by",
        "--hidden-import", "selenium.webdriver.support",
        "--hidden-import", "selenium.webdriver.support.ui",
        "--hidden-import", "selenium.webdriver.support.expected_conditions",
        "--hidden-import", "PIL",
        "--hidden-import", "PIL.Image",
        "--hidden-import", "PIL.ImageTk",
        script
    ]

    print("\n  Building... (2-5 minutes)\n")
    result = subprocess.run(cmd)

    if result.returncode != 0:
        print("\n  [ERROR] Build failed.")
        return False

    dist_dir = os.path.join(script_dir, "dist")
    print()
    print("=" * 60)
    print("  ✓ BUILD SUCCESSFUL")
    print(f"  Output: {dist_dir}/{app_name}")
    print()

    if system == "Darwin":
        # Create distributable zip for Mac
        app_path = os.path.join(dist_dir, f"{app_name}.app")
        folder_path = os.path.join(dist_dir, app_name)
        zip_name = f"{app_name}_Mac.zip"

        if os.path.exists(app_path):
            target = app_path
        elif os.path.exists(folder_path):
            target = folder_path
        else:
            target = None

        if target:
            zip_path = os.path.join(dist_dir, zip_name)
            print(f"  Creating {zip_name}...")
            subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc",
                          "--keepParent", target, zip_path])
            size_mb = os.path.getsize(zip_path) / (1024*1024)
            print(f"  ✓ {zip_path} ({size_mb:.1f} MB)")

        print()
        print("  ── Share with end users ──")
        print(f"  Send them: dist/{zip_name}")
        print()
        print("  ── End user instructions ──")
        print("  1. Install Chrome: https://www.google.com/chrome/")
        print(f"  2. Unzip {zip_name}")
        print(f"  3. Right-click {app_name} → Open")
        print("     (first time only, bypasses macOS Gatekeeper)")
        print("  4. If blocked: System Settings → Privacy → Open Anyway")

    else:
        print("  ── Share with end users ──")
        print(f"  Zip the dist/{app_name} folder and send it.")
        print()
        print("  ── End user instructions ──")
        print("  1. Install Chrome: https://www.google.com/chrome/")
        print(f"  2. Unzip and run {app_name}.exe")

    print()
    print("  NOTE: No Python or ChromeDriver install needed.")
    print("  ChromeDriver auto-downloads on first SSO scrape.")
    print("=" * 60)
    return True


if __name__ == "__main__":
    build()
