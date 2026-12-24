import io
import sys
import time

from PIL import Image
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# Shrink the Unity canvas resolution before createUnityInstance runs, to make
# software WebGL (SwiftShader) usable on a GPU-less CI runner.
SHRINK_SCRIPT = """
(function(){
  const orig = Document.prototype.querySelector;
  Document.prototype.querySelector = function(sel) {
    const el = orig.call(this, sel);
    if (el && el.id === 'unity-canvas') {
      el.width = %d;
      el.height = %d;
      console.log('[probe] canvas set to ' + el.width + 'x' + el.height);
    }
    return el;
  };
})();
"""

BASE_ARGS = [
    "--headless=new",
    "--disable-blink-features=AutomationControlled",
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--window-size=1280,800",
    "--enable-unsafe-swiftshader",
    "--ignore-gpu-blocklist",
]


def run(tag, width, height, extra_args, wait_s=150):
    print(f"=== {tag}: canvas {width}x{height} extra={extra_args} ===", flush=True)
    options = webdriver.ChromeOptions()
    for a in BASE_ARGS + extra_args:
        options.add_argument(a)
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    options.set_capability("goog:loggingPrefs", {"browser": "ALL"})
    driver = webdriver.Chrome(options=options)
    t0 = time.time()
    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": SHRINK_SCRIPT % (width, height)},
        )
        driver.get("https://game.maj-soul.net/1/")
        print(f"[{tag}] t={time.time()-t0:.1f} page loaded", flush=True)
        WebDriverWait(driver, 90).until(EC.presence_of_element_located((By.TAG_NAME, "canvas")))
        print(f"[{tag}] t={time.time()-t0:.1f} canvas present", flush=True)

        good = 0
        last_shot = 0
        while time.time() - t0 < wait_s:
            time.sleep(10)
            try:
                info = driver.execute_script(
                    "var c=document.querySelector('canvas');"
                    "return {w:c.width,h:c.height,unity:typeof window.unityInstance,"
                    "rect:(function(){var r=c.getBoundingClientRect();return [r.x,r.y,r.width,r.height];})()};"
                )
                print(f"[{tag}] t={time.time()-t0:.1f} info={info}", flush=True)
            except Exception as e:
                print(f"[{tag}] t={time.time()-t0:.1f} info FAILED {str(e)[:160]!r}", flush=True)
            if time.time() - last_shot >= 20:
                last_shot = time.time()
                try:
                    png = driver.get_screenshot_as_png()
                    img = Image.open(io.BytesIO(png)).convert("L")
                    hist = img.histogram()
                    ratio = sum(hist[20:]) / sum(hist)
                    print(f"[{tag}] t={time.time()-t0:.1f} screenshot ok {img.size} bright={ratio:.3%}", flush=True)
                    with open(f"{tag}_{int(time.time()-t0):03d}.png", "wb") as f:
                        f.write(png)
                    if ratio > 0.02:
                        good += 1
                        if good >= 3:
                            print(f"[{tag}] rendered OK, stopping early", flush=True)
                            break
                except Exception as e:
                    print(f"[{tag}] t={time.time()-t0:.1f} screenshot FAILED {str(e)[:160]!r}", flush=True)
        print(f"[{tag}] done, total={time.time()-t0:.1f}s", flush=True)
        try:
            for e in driver.get_log("browser"):
                if e.get("level") in ("SEVERE", "WARNING") and "AudioContext" not in e.get("message", ""):
                    print(f"[{tag}] CONSOLE {e.get('level')} {e.get('message','')[:240]}", flush=True)
        except Exception as e:
            print(f"[{tag}] get_log failed {e!r}", flush=True)
    except Exception as e:
        print(f"[{tag}] FATAL {e!r}", flush=True)
        try:
            driver.save_screenshot(f"{tag}_fatal.png")
        except Exception:
            pass
    finally:
        try:
            driver.quit()
        except Exception as e:
            print(f"[{tag}] quit error {e!r}", flush=True)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode in ("all", "sw1280"):
        run("sw1280", 1280, 720, ["--use-gl=angle", "--use-angle=swiftshader"])
    if mode in ("all", "sw800"):
        run("sw800", 800, 450, ["--use-gl=angle", "--use-angle=swiftshader"])
