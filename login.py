import io
import os
import sys
import time

from PIL import Image
from selenium import webdriver
from selenium.webdriver import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

# 登录界面是 Unity WebGL 渲染在 canvas 里的，DOM 中没有输入框，只能按坐标点击。
# 以下坐标是控件中心点相对 canvas 的比例（按当前 4.0.52 版登录界面实测）。
# 用比例而不是固定像素，窗口尺寸变化时也能点中。
EMAIL_POINT = (0.743, 0.287)
PASSWD_POINT = (0.743, 0.397)
LOGIN_POINT = (0.744, 0.590)

# 登录页的 canvas 内部分辨率是 2560x1440。Actions 的无 GPU runner 用 SwiftShader 软件渲染
# 这个分辨率会把渲染进程压死（截图 10s 超时、画面全黑）。在 createUnityInstance 读取
# canvas 之前把内部分辨率降到 1280x720；CSS 显示尺寸不变，登录界面比例也不变。
SHRINK_CANVAS_SCRIPT = """
(function () {
  const originalQuerySelector = Document.prototype.querySelector;
  Document.prototype.querySelector = function (selector) {
    const el = originalQuerySelector.call(this, selector);
    if (el && el.id === 'unity-canvas') {
      el.width = 1280;
      el.height = 720;
    }
    return el;
  };
})();
"""


def env_seconds(name, default):
    """允许用环境变量覆盖等待时间（本地调试用），未设置时用默认值。"""
    return int(os.environ.get(name, default))


CANVAS_TIMEOUT = 60          # 等待 canvas 元素出现
RENDER_TIMEOUT = 180         # 等待 WebGL 画面真正渲染出来
LOGIN_SCREEN_SETTLE = env_seconds("LOGIN_SCREEN_SETTLE", 75)  # 画面出现后继续等游戏加载到登录界面
AFTER_LOGIN_WAIT = env_seconds("AFTER_LOGIN_WAIT", 120)       # 点击登录后等待进入游戏


def load_accounts():
    """读取账号配置。

    优先用环境变量 EMAIL / PASSWD（workflow 里通过 env 传入，密码里的特殊字符不会被
    shell 解释）；未设置时兼容命令行参数：python login.py email1 email2 passwd1 passwd2。
    多个账号用空格分隔，顺序一一对应。
    """
    if "EMAIL" in os.environ or "PASSWD" in os.environ:
        emails = os.environ.get("EMAIL", "").split()
        passwds = os.environ.get("PASSWD", "").split()
    else:
        args = sys.argv[1:]
        half = len(args) // 2
        emails, passwds = args[:half], args[half:]

    if len(emails) != len(passwds):
        raise SystemExit(
            f"账号配置有误：{len(emails)} 个邮箱对应 {len(passwds)} 个密码，数量必须一致"
        )
    if not emails:
        raise SystemExit("未读取到账号，请检查仓库 Secrets 里的 EMAIL / PASSWD 是否已配置")
    return list(zip(emails, passwds))


def screenshot_stats(driver, path=None):
    """截屏并统计亮度。返回 (是否黑屏, 非黑像素占比)。"""
    png = driver.get_screenshot_as_png()
    if path:
        with open(path, "wb") as f:
            f.write(png)
    img = Image.open(io.BytesIO(png)).convert("L")
    hist = img.histogram()
    total = sum(hist)
    bright = sum(hist[20:])  # 亮度 >= 20 的像素数
    ratio = bright / total if total else 0.0
    return ratio < 0.01, ratio


def wait_for_rendered(driver, index, timeout=RENDER_TIMEOUT):
    """等待 WebGL 画面真正渲染出来。

    Actions 的 runner 没有 GPU，新版 Chrome 必须加 --enable-unsafe-swiftshader 才会用
    SwiftShader 做软件渲染。否则 canvas 一直是黑的，后面所有点击都落空，脚本却仍然
    “成功”退出。这里轮询截屏，一直黑屏就直接报错，避免假成功。
    """
    deadline = time.time() + timeout
    last_ratio = 0.0
    while time.time() < deadline:
        blank, last_ratio = screenshot_stats(driver)
        if not blank:
            return last_ratio
        time.sleep(5)
    try:
        driver.save_screenshot(f"error_canvas_{index}.png")
    except Exception:
        pass
    raise RuntimeError(
        f"游戏画面在 {timeout}s 内一直是黑屏（非黑像素占比 {last_ratio:.2%}），WebGL 没有渲染出来"
    )


def click_canvas_at(driver, screen, point):
    """按比例点击 canvas 上的位置。

    move_to_element_with_offset 的偏移相对元素中心点，所以用 (比例-0.5)*尺寸 换算。
    """
    width = screen.size["width"]
    height = screen.size["height"]
    dx = int(round((point[0] - 0.5) * width))
    dy = int(round((point[1] - 0.5) * height))
    ActionChains(driver).move_to_element_with_offset(screen, dx, dy).click().perform()


def build_options():
    options = webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1280,800")
    # 无 GPU 的 Linux runner 必须显式允许 SwiftShader 软件渲染，否则 WebGL 画面全黑
    options.add_argument("--enable-unsafe-swiftshader")
    options.add_argument("--use-gl=angle")
    options.add_argument("--use-angle=swiftshader")
    options.add_argument("--ignore-gpu-blocklist")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    return options


def login_account(index, email, passwd):
    driver = webdriver.Chrome(options=build_options())
    try:
        # 必须在页面脚本执行前注入：降低 Unity canvas 的内部分辨率，软件渲染才跑得动
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": SHRINK_CANVAS_SCRIPT},
        )
        driver.get("https://game.maj-soul.net/1/")
        print(f"Account {index} loading game...", flush=True)

        try:
            screen = WebDriverWait(driver, CANVAS_TIMEOUT).until(
                EC.presence_of_element_located((By.TAG_NAME, "canvas"))
            )
        except Exception:
            try:
                driver.save_screenshot(f"error_canvas_{index}.png")
            except Exception:
                pass
            raise

        wait_for_rendered(driver, index)
        time.sleep(LOGIN_SCREEN_SETTLE)

        # 邮箱
        click_canvas_at(driver, screen, EMAIL_POINT)
        time.sleep(2)
        ActionChains(driver).send_keys(email).perform()
        time.sleep(2)

        # 密码
        click_canvas_at(driver, screen, PASSWD_POINT)
        time.sleep(2)
        ActionChains(driver).send_keys(passwd).perform()
        time.sleep(2)

        # 登录
        click_canvas_at(driver, screen, LOGIN_POINT)
        print(f"Account {index} entering game...", flush=True)
        time.sleep(AFTER_LOGIN_WAIT)

        blank, ratio = screenshot_stats(driver, f"login_success_{index}.png")
        if blank:
            raise RuntimeError(
                f"点击登录后画面仍是黑屏（非黑像素占比 {ratio:.2%}）"
            )
        print(f"Account {index} login completed", flush=True)
    finally:
        driver.quit()


def main():
    accounts = load_accounts()
    print(f"Config {len(accounts)} accounts", flush=True)
    failures = []
    for index, (email, passwd) in enumerate(accounts, start=1):
        print("----------------------------")
        try:
            login_account(index, email, passwd)
        except Exception as exc:
            failures.append(index)
            print(f"Account {index} FAILED: {exc}", flush=True)
    if failures:
        raise SystemExit(f"以下账号登录失败: {failures}")


if __name__ == "__main__":
    main()
