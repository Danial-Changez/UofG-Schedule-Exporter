# Reading the schedule page through a fake Chrome driver.
import threading

from uofg_schedule_exporter import webadvisor


class FakeDriver:
    def __init__(self, url, ready=True):
        self.current_url = url
        self.ready = ready
        self.quit_called = False

    def execute_script(self, script):
        return self.ready if script == webadvisor.RESULT_READY else {"Terms": []}

    def quit(self):
        self.quit_called = True


def test_reads_the_result_only_from_the_schedule_page():
    page = f"{webadvisor.SCHEDULE_URL}?termId=F25"
    assert webadvisor._loaded(FakeDriver(page))
    assert not webadvisor._loaded(FakeDriver(page, ready=False))
    assert not webadvisor._loaded(FakeDriver(f"https://example.com/?next={page}"))


def test_quits_chrome_when_the_window_closes_during_sign_in(monkeypatch):
    driver = FakeDriver("https://login.microsoftonline.com/", ready=False)
    monkeypatch.setattr(webadvisor.webdriver, "Chrome", lambda options: driver)
    closing = threading.Event()
    closing.set()

    assert webadvisor.fetch_schedule((800, 600, 0, 0), closing) is None
    assert driver.quit_called
