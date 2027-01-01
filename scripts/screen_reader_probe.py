"""Bounded real Orca/AT-SPI smoke probe in isolated Xephyr and session DBus.

Use /usr/bin/python3 scripts/screen_reader_probe.py --output .local/closeout/orca-run
Synthetic loopback Kosh only. Captures generated speech text, not human listening.
"""

import argparse
import ctypes
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:8892"

BROWSER = r"""
import {chromium} from 'PLAYWRIGHT';
import fs from 'node:fs';
import {execFileSync} from 'node:child_process';
const native = key => execFileSync('/usr/bin/python3',['PROBE','--key',key]);
const output = process.argv[2];
const browser = await chromium.launch({headless:false, executablePath:'/usr/bin/google-chrome',
  args:['--force-renderer-accessibility', '--no-first-run'], env:process.env});
const context = await browser.newContext({viewport:{width:1440,height:1000},
  reducedMotion:'reduce'});
let posts = 0;
await context.route('**/api/companion/ask', route => {
  if (route.request().method() === 'POST') { posts++; return route.abort(); }
  return route.continue();
});
const page = await context.newPage();
page.setDefaultTimeout(15000);
const results = [];
async function mark(step) {
  await page.waitForTimeout(800);
  results.push({step, focused:await page.evaluate(() => {
    const node = document.activeElement;
    return {tag:node?.tagName,
      name:node?.getAttribute('aria-label') ?? node?.textContent?.trim().slice(0,100),
      id:node?.id, role:node?.getAttribute('role'), pressed:node?.getAttribute('aria-pressed')};
  })});
}
try {
  await page.goto('http://127.0.0.1:8892/', {waitUntil:'networkidle'});
  await page.getByRole('heading',{name:'Overview'}).waitFor();
  await page.bringToFront();
  execFileSync('wmctrl',['-a','Kosh']);
  await page.getByRole('heading',{name:'Overview'}).click();
  await page.evaluate(() => { document.body.tabIndex = -1; document.body.focus(); });
  native('Tab');
  await mark('first-tab-skip-link');
  native('Return');
  await mark('skip-target-main');
  if (await page.locator('#main-content').evaluate(n => n !== document.activeElement))
    throw Error('Skip did not focus main');
  const theme = page.getByRole('button',{name:/Switch to (light|dark) mode/});
  await theme.focus(); await mark('theme-name-role');
  const holding = page.locator('svg [data-instrument="KOSH-EQUITY"]');
  await holding.focus(); await mark('allocation-name-value-unpressed');
  native('Return'); await mark('allocation-selected');
  if (await holding.getAttribute('aria-pressed') !== 'true')
    throw Error('Allocation selection failed');
  await page.getByRole('button',{name:'Clear selection', exact:true}).focus();
  native('Return'); await mark('selection-cleared');
  const trigger = page.getByRole('button',{name:'Ask Kosh',exact:true});
  await trigger.focus(); native('Return');
  await page.getByRole('textbox',{name:'Your question',exact:true}).waitFor();
  await mark('desktop-panel-focus');
  native('Escape'); await mark('desktop-close-restores-trigger');
  if (await trigger.evaluate(n => n !== document.activeElement))
    throw Error('Desktop focus did not restore');
  await page.setViewportSize({width:390,height:844});
  await trigger.focus(); native('Return');
  const tray = page.getByRole('complementary',{name:'Ask Kosh',exact:true});
  await tray.waitFor(); await mark('mobile-compact-open');
  const compact = (await tray.boundingBox()).height;
  const mobile = await tray.boundingBox();
  const mobileInput = await tray.getByRole('textbox',{name:'Your question'}).boundingBox();
  if (mobile.y < 0 || mobile.y + compact > 844 || !mobileInput ||
      mobileInput.y + mobileInput.height > 844 ||
      await page.locator('.app-frame').evaluate(n => n.inert))
    throw Error(
      'Mobile Quick Ask obscures the composer or disables the workspace: ' +
      JSON.stringify({mobile, mobileInput}),
    );
  const position = tray.locator('summary[aria-label="Ask window position and size"]');
  await position.focus(); native('Return'); await mark('mobile-position-actions');
  const enlarge = tray.getByRole('button',{name:'Large view',exact:true});
  await enlarge.focus(); native('Return'); await mark('mobile-large-view');
  if ((await tray.boundingBox()).height <= compact)
    throw Error('The large view did not increase the sheet height');
  if (await page.locator('.app-frame').evaluate(n => n.inert))
    throw Error('Quick Ask became modal');
  native('Escape'); await mark('mobile-close-position-actions');
  await tray.getByRole('textbox',{name:'Your question'}).focus();
  native('Escape'); await mark('mobile-close-restores-trigger');
  if (await trigger.evaluate(n => n !== document.activeElement))
    throw Error('Mobile focus did not restore');
  await page.getByRole('link',{name:'Kosh AI',exact:true}).focus(); native('Return');
  await page.getByRole('heading',{name:'Kosh AI',exact:true}).waitFor();
  await mark('mobile-ai-workspace-focus');
  if (posts !== 0) throw Error('A question submission was attempted');
  fs.writeFileSync(output,JSON.stringify({status:'passed',browser:browser.version(),posts,results},null,2));
} catch (error) {
  fs.writeFileSync(output,JSON.stringify({status:'failed',browser:browser.version(),
    error:String(error),posts,results},null,2));
  throw error;
} finally { await browser.close(); }
"""


def inside(output: Path) -> None:
    import pyatspi

    processes = []
    logs = []
    events = output / "atspi-events.jsonl"
    event_count = 0

    def observe(event: object) -> None:
        nonlocal event_count
        try:
            app = event.source.getApplication().name
            if app not in {"Google Chrome", "Chromium", "google-chrome"} or event_count >= 400:
                return
            event_count += 1
            with events.open("a") as target:
                target.write(
                    json.dumps(
                        {
                            "event": event.type,
                            "detail": event.detail1,
                            "role": event.source.getRoleName(),
                            "name": event.source.name[:300],
                        }
                    )
                    + "\n"
                )
        except Exception:
            pass

    def launch(name: str, command: list[str]) -> None:
        log = (output / (name + ".log")).open("w")
        logs.append(log)
        processes.append(subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT))

    try:
        launch("window-manager", ["metacity", "--sm-disable"])
        speech_config = output / "speech-config"
        speech_config.mkdir()
        speech_socket = Path(os.environ["XDG_RUNTIME_DIR"]) / "speech.sock"
        (speech_config / "speechd.conf").write_text(
            'LogLevel 3\nAddModule "dummy" "sd_dummy"\nDefaultModule dummy\n'
            'AudioOutputMethod "alsa"\nAudioALSADevice "null"\n'
        )
        launch(
            "speech-dispatcher",
            [
                "speech-dispatcher",
                "-s",
                "-t",
                "0",
                "-C",
                str(speech_config),
                "-S",
                str(speech_socket),
                "-P",
                str(output / "speech.pid"),
                "-L",
                str(output),
            ],
        )
        os.environ["SPEECHD_ADDRESS"] = "unix_socket:" + str(speech_socket)
        orca_debug = output / "orca-debug.log"
        launch(
            "orca",
            [
                "orca",
                "--user-prefs",
                str(output / "orca-prefs"),
                "--disable",
                "braille",
                "--debug-file",
                str(orca_debug),
            ],
        )
        pyatspi.Registry.registerEventListener(
            observe,
            "object:state-changed:focused",
            "object:state-changed:pressed",
            "object:property-change:accessible-name",
        )
        listener = threading.Thread(target=pyatspi.Registry.start, daemon=True)
        listener.start()
        for _ in range(180):
            assert processes[-1].poll() is None, "Isolated Orca did not stay running"
            if orca_debug.exists() and "ORCA: Starting ATSPI registry." in orca_debug.read_text():
                break
            time.sleep(0.25)
        else:
            raise RuntimeError("Orca did not finish starting; inspect orca-debug.log")
        browser = output / "browser.mjs"
        browser.write_text(
            BROWSER.replace(
                "PLAYWRIGHT", str(ROOT / "frontend/node_modules/playwright/index.mjs")
            ).replace("PROBE", str(Path(__file__).resolve()))
        )
        with (output / "browser.log").open("w") as log:
            result = subprocess.run(
                ["node", str(browser), str(output / "browser-result.json")],
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=115,
            )
        pyatspi.Registry.stop()
        result_file = output / "browser-result.json"
        speech = [line for line in orca_debug.read_text().splitlines() if "SPEECH OUTPUT:" in line]
        (output / "speech-output.txt").write_text("\n".join(speech) + "\n")
        assert result.returncode == 0 and result_file.exists(), (
            "Browser probe failed; inspect private log"
        )
        assert speech, "Real Orca produced no speech text; screen-reader check remains incomplete"
        assert event_count > 0, "No browser AT-SPI events observed"
        print(
            json.dumps(
                {
                    "browser": json.loads(result_file.read_text()),
                    "atspi_events": event_count,
                    "orca_speech_entries": len(speech),
                }
            )
        )
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        for log in logs:
            log.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--inside", action="store_true")
    parser.add_argument("--key", choices=("Tab", "ShiftTab", "Return", "Escape"))
    args = parser.parse_args()
    if args.key:
        assert os.environ.get("DISPLAY") == ":98", "Native keys require the isolated display"
        x11 = ctypes.CDLL("libX11.so.6")
        xtst = ctypes.CDLL("libXtst.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XStringToKeysym.restype = ctypes.c_ulong
        x11.XKeysymToKeycode.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
        x11.XFlush.argtypes = (ctypes.c_void_p,)
        xtst.XTestFakeKeyEvent.argtypes = (
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_ulong,
        )
        display = x11.XOpenDisplay(None)
        assert display, "No isolated X display"
        key = "Tab" if args.key == "ShiftTab" else args.key
        code = x11.XKeysymToKeycode(display, x11.XStringToKeysym(key.encode()))
        shift = x11.XKeysymToKeycode(display, x11.XStringToKeysym(b"Shift_L"))
        if args.key == "ShiftTab":
            xtst.XTestFakeKeyEvent(display, shift, 1, 0)
        xtst.XTestFakeKeyEvent(display, code, 1, 0)
        xtst.XTestFakeKeyEvent(display, code, 0, 0)
        if args.key == "ShiftTab":
            xtst.XTestFakeKeyEvent(display, shift, 0, 0)
        x11.XFlush(display)
        return
    assert args.output, "--output is required"
    output = args.output.resolve()
    if args.inside:
        inside(output)
        return
    with urlopen(URL + "/api/companion", timeout=4) as response:
        state = json.load(response)
    assert state["sample"] and state["setup"]["complete"], "Requires completed synthetic book"
    assert subprocess.run(["pgrep", "-x", "orca"], capture_output=True).returncode != 0, (
        "An existing Orca is running; refusing to disturb it"
    )
    assert not output.exists(), "Use a new output directory to preserve earlier attempts"
    output.mkdir(parents=True, mode=0o700)
    env = dict(os.environ, DISPLAY=":98", GTK_A11Y="atspi", NO_AT_BRIDGE="0")
    env.pop("AT_SPI_BUS_ADDRESS", None)
    for variable, suffix in (
        ("XDG_CONFIG_HOME", "config"),
        ("XDG_DATA_HOME", "data"),
        ("XDG_CACHE_HOME", "cache"),
    ):
        directory = output / suffix
        directory.mkdir(mode=0o700)
        env[variable] = str(directory)
    with (
        TemporaryDirectory(prefix="kosh-sr-", dir="/tmp") as runtime,
        (output / "xephyr.log").open("w") as log,
    ):
        env["XDG_RUNTIME_DIR"] = runtime
        xephyr = subprocess.Popen(
            ["Xephyr", ":98", "-screen", "1440x1000", "-nolisten", "tcp", "-noreset"],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            time.sleep(1)
            assert xephyr.poll() is None, "Nested display failed to start"
            subprocess.run(
                [
                    "dbus-run-session",
                    "--",
                    "/usr/bin/python3",
                    str(Path(__file__).resolve()),
                    "--inside",
                    "--output",
                    str(output),
                ],
                env=env,
                timeout=175,
                check=True,
            )
        finally:
            xephyr.terminate()
            xephyr.wait(timeout=5)


if __name__ == "__main__":
    main()
