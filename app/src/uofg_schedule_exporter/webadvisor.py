# Opens the WebAdvisor PrintSchedule page in Chrome, waits while the user signs
# in, and returns the page's `result` object, the same data the extension reads.
import threading
from datetime import date

from selenium import webdriver
from selenium.common.exceptions import (
    NoSuchWindowException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.support.ui import WebDriverWait

SCHEDULE_URL = "https://colleague-ss.uoguelph.ca/Student/Planning/DegreePlans/PrintSchedule"
SIGN_IN_SECONDS = 600
RESULT_READY = "return typeof window.result === 'object' && window.result !== null"


def current_term_code(today: date) -> str:
    season = "W" if today.month <= 4 else "S" if today.month <= 8 else "F"
    return f"{season}{today:%y}"


def _loaded(driver) -> bool:
    return driver.current_url.startswith(SCHEDULE_URL) and driver.execute_script(RESULT_READY)


def fetch_schedule(window: tuple[int, int, int, int], closing: threading.Event) -> dict | None:
    width, height, x, y = window
    options = webdriver.ChromeOptions()
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_argument(f"--window-size={width},{height}")
    options.add_argument(f"--window-position={x},{y}")
    options.add_argument(f"--app={SCHEDULE_URL}?termId={current_term_code(date.today())}")
    options.add_argument("--log-level=3")

    try:
        driver = webdriver.Chrome(options=options)
    except WebDriverException as e:
        raise RuntimeError("Could not start Google Chrome. Install it and try again.") from e
    try:
        WebDriverWait(driver, SIGN_IN_SECONDS).until(lambda d: closing.is_set() or _loaded(d))

        if closing.is_set():
            return None
        return driver.execute_script("return window.result")
    except TimeoutException as e:
        raise RuntimeError("WebAdvisor sign-in took longer than 10 minutes.") from e
    except NoSuchWindowException as e:
        raise RuntimeError("The Chrome window closed before the schedule loaded.") from e
    finally:
        driver.quit()
