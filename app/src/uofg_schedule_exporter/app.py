# Desktop window: reads the WebAdvisor schedule in Chrome, lists its terms and
# sends the ticked ones to an .ics file, Google Calendar or Outlook. Jobs run on
# worker threads that report through a queue, so only the Tk thread touches
# widgets.
import logging
import queue
import threading
import tkinter as tk
from datetime import datetime
from tkinter import font as tkfont
from tkinter import ttk

import darkdetect

from . import RES_DIR
from .jobs import BUSY, TARGETS, describe, friendly, plural, read_schedule, run_export
from .schedule import Term
from .theme import FRAME_EDGE, RING, apply_styles

BUTTONS = {
    "google": "Add to Google Calendar",
    "outlook": "Add to Outlook",
    "ics": "Save .ics file",
}
WIDTH_EM = 27.5

log = logging.getLogger(__name__)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("UofG Schedule Exporter")
        self.messages: queue.Queue[tuple[str, dict]] = queue.Queue()
        self.closing = threading.Event()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.raw: dict | None = None
        self.jobs: dict[str, dict] = {}
        self.term_vars: dict[str, tk.BooleanVar] = {}
        self.term_boxes: list[ttk.Checkbutton] = []
        self.wrapped_labels: list[tuple[ttk.Label, int]] = []
        linespace = tkfont.nametofont("TkDefaultFont").metrics("linespace")
        self.em = em = round(linespace / 1.43)
        self.kept, self.icons = apply_styles(self, darkdetect.isDark() is True, em)
        self.pad = round(em * 1.25)
        self.cell = (round(em * 0.75), round(em * 0.625))

        for key in ("<Return>", "<KP_Enter>"):
            self.bind_class("TButton", key, lambda event: event.widget.invoke())

        self.minsize(round(WIDTH_EM * em), 0)
        self.body = ttk.Frame(self, padding=self.pad)
        self.body.pack(fill="both", expand=True)
        self.body.columnconfigure(0, weight=1)
        self.body.bind("<Configure>", self._rewrap)

        self.message = self._wrapped_label(
            self.body,
            "Sign in to WebAdvisor in the Chrome window this opens. Your terms then appear here.",
            inset=2 * RING,
        )
        self.message.grid(row=0, sticky="ew", padx=RING)
        self.open_button = ttk.Button(
            self.body,
            text="Open my schedule",
            style="Primary.TButton",
            command=self.open_schedule,
        )
        self.open_button.grid(row=1, sticky="ew", pady=(self._space(1.25, 1), 0))
        self.open_button.focus_set()

        self.form = ttk.Frame(self.body)
        self.form.columnconfigure(0, weight=1)
        heading = ttk.Label(self.form, text="Terms", style="Heading.TLabel")
        heading.grid(row=0, sticky="w", padx=RING)
        self.current_box = ttk.Frame(self.form, style="Group.TFrame", padding=FRAME_EDGE)
        self.current_box.columnconfigure(0, weight=1)
        self.current_box.grid(row=1, sticky="ew", pady=(self._space(0.5, 1), 0))
        self.earlier_button = ttk.Button(
            self.form,
            text="Earlier terms",
            image=self.icons.get("shut", ""),
            compound="left",
            style="Ghost.TButton",
            command=self.toggle_earlier,
        )
        self.earlier_button.grid(row=2, sticky="w", padx=RING, pady=(self._space(0.25, 1), 0))
        self.earlier_box = ttk.Frame(self.form, style="Group.TFrame", padding=FRAME_EDGE)
        self.earlier_box.columnconfigure(0, weight=1)
        self.earlier_box.grid(row=3, sticky="ew", pady=(self._space(0.25, 1), 0))
        self.earlier_box.grid_remove()
        self.no_terms = ttk.Label(self.form, text="Tick at least one term.", style="Secondary.TLabel")
        self.no_terms.grid(row=4, sticky="w", padx=RING, pady=(self._space(1.25, 1), 0))
        self.no_terms.grid_remove()
        self.buttons: dict[str, ttk.Button] = {}

        for row, (target, label) in enumerate(BUTTONS.items(), start=5):
            button = ttk.Button(
                self.form,
                text=label,
                style="Primary.TButton" if target == "google" else "TButton",
                command=lambda target=target: self.start_export(target),
            )
            gap = self._space(1.25, 1) if row == 5 else self._space(0.625, 2)
            button.grid(row=row, sticky="ew", pady=(gap, 0))
            self.buttons[target] = button

        self.results = ttk.Frame(self.body)
        self.results.columnconfigure(0, weight=1)
        self.results.grid(row=3, sticky="ew")
        self.after(100, self.poll)

    def _space(self, gap_em: float, rings: int) -> int:
        return max(0, round(gap_em * self.em) - rings * RING)

    def _wrapped_label(self, parent, text: str, style: str = "TLabel", inset: int = 0) -> ttk.Label:
        label = ttk.Label(parent, text=text, style=style, justify="left", padding=0)
        self._wrap(label, inset, max(self.body.winfo_width(), round(WIDTH_EM * self.em)))
        self.wrapped_labels = [(w, i) for w, i in self.wrapped_labels if w.winfo_exists()] + [(label, inset)]
        return label

    def _rewrap(self, event) -> None:
        self.wrapped_labels = [(label, inset) for label, inset in self.wrapped_labels if label.winfo_exists()]

        for label, inset in self.wrapped_labels:
            self._wrap(label, inset, event.width)

    def _wrap(self, label: ttk.Label, inset: int, width: int) -> None:
        label.configure(wraplength=width - 2 * self.pad - inset - self.em // 2)

    def open_schedule(self) -> None:
        screen_width, screen_height = (
            self.winfo_screenwidth(),
            self.winfo_screenheight(),
        )
        width, height = int(screen_width * 0.7), int(screen_height * 0.7)
        x, y = (screen_width - width) // 2, (screen_height - height) // 2
        self.open_button.state(["disabled"])
        self.message.configure(text="Waiting for your schedule in Chrome…")
        threading.Thread(
            target=read_schedule,
            args=((width, height, x, y), self.closing, self.post),
        ).start()

    def close(self) -> None:
        self.closing.set()
        self.destroy()

    def show_terms(self, raw: dict, current: list[Term], earlier: list[Term]) -> None:
        if not current and not earlier:
            self.message.configure(text="Your schedule has no classes with set times yet.")
            self.open_button.state(["!disabled"])
            return
        self.raw = raw

        for term in current:
            self._term_row(self.current_box, term, checked=True)
        if not current:
            empty = ttk.Label(self.current_box, text="No current or upcoming terms.", style="RowSecondary.TLabel")
            empty.grid(sticky="ew", ipadx=self.cell[0], ipady=self.cell[1])
        for term in earlier:
            self._term_row(self.earlier_box, term, checked=False)
        if not earlier:
            self.earlier_button.grid_remove()
        elif not current:
            self.toggle_earlier()
        self.message.grid_remove()
        self.open_button.grid_remove()
        self.form.grid(row=2, sticky="ew")
        self.results.grid_configure(pady=(self._space(1.25, 2), 0))
        self.update_buttons()
        self.term_boxes[0].focus_set()

    def _term_row(self, parent, term: Term, checked: bool) -> None:
        var = tk.BooleanVar(value=checked)
        var.trace_add("write", lambda *_: self.update_buttons())
        self.term_vars[term.code] = var

        if parent.grid_slaves():
            ttk.Frame(parent, style="Seam.TFrame", height=1).grid(sticky="ew")
        padding = tuple(side - self.em // 4 for side in self.cell)
        row = ttk.Frame(parent, style="Row.TFrame", padding=padding)
        row.grid(sticky="ew")
        row.columnconfigure(0, weight=1)
        box = ttk.Checkbutton(row, text=term.name, variable=var, style="Row.TCheckbutton")
        box.grid(row=0, column=0, sticky="w")
        self.term_boxes.append(box)
        parts = [plural(term.courses, "course")]

        if term.estimated:
            parts.append("break dates estimated")
        detail = ttk.Label(row, text=" · ".join(parts), style="RowDetail.TLabel")
        detail.grid(row=0, column=1, sticky="e")
        widgets = (row, box, detail)

        def paint(event) -> None:
            kind = "RowHover" if row.winfo_containing(event.x_root, event.y_root) in widgets else "Row"
            row.configure(style=f"{kind}.TFrame")
            box.configure(style=f"{kind}.TCheckbutton")
            detail.configure(style=f"{kind}Detail.TLabel")

        for widget in widgets:
            widget.bind("<Enter>", paint, add="+")
            widget.bind("<Leave>", paint, add="+")
        for widget in (row, detail):
            widget.bind("<Button-1>", lambda event: box.invoke())

    def toggle_earlier(self) -> None:
        shown = bool(self.earlier_box.grid_info())

        if shown:
            self.earlier_box.grid_remove()
        else:
            self.earlier_box.grid()
        self.earlier_button.configure(image=self.icons.get("shut" if shown else "open", ""))

    def selected_terms(self) -> list[str]:
        return [code for code, var in self.term_vars.items() if var.get()]

    def update_buttons(self) -> None:
        none = not self.selected_terms()

        if none:
            self.no_terms.grid()
        else:
            self.no_terms.grid_remove()
        for target, button in self.buttons.items():
            busy = self.jobs.get(target, {}).get("status") in BUSY
            button.state(["disabled"] if none or busy else ["!disabled"])

    def start_export(self, target: str) -> None:
        codes = self.selected_terms()

        if not codes or self.raw is None:
            return
        self.jobs[target] = {"status": "signing-in", "at": datetime.now()}
        self.render_result(target)
        self.update_buttons()
        threading.Thread(target=run_export, args=(target, self.raw, codes, self.post), daemon=True).start()

    def post(self, kind: str, payload: dict) -> None:
        self.messages.put((kind, payload))

    def poll(self) -> None:
        try:
            while not self.messages.empty():
                kind, payload = self.messages.get()

                if kind != "schedule":
                    self.jobs[kind] = {**payload, "at": datetime.now()}
                    self.render_result(kind)
                    self.update_buttons()
                elif "error" in payload:
                    self.message.configure(text=payload["error"])
                    self.open_button.state(["!disabled"])
                else:
                    self.show_terms(payload["raw"], payload["current"], payload["earlier"])
        except Exception as e:
            log.exception("Showing an update failed")
            self.message.configure(text=friendly(e))
            self.message.grid()

            if self.raw is None:
                self.open_button.state(["!disabled"])
        finally:
            self.after(100, self.poll)

    def render_result(self, target: str) -> None:
        index = list(TARGETS).index(target)

        for child in self.results.grid_slaves(row=index):
            child.destroy()
        job = self.jobs[target]
        state, status, text = describe(target, job)
        kind = state.title()
        padx, pady = self.cell
        card = ttk.Frame(self.results, style=f"{kind}.TFrame", padding=(padx + FRAME_EDGE, pady + FRAME_EDGE))
        card.grid(row=index, sticky="ew", pady=(0, self._space(0.5, 2)))
        card.columnconfigure(1, weight=1)
        head = ttk.Label(
            card, text=status, image=self.icons.get(state, ""), compound="left", style=f"{kind}Status.TLabel"
        )
        head.grid(row=0, column=0, sticky="w")
        name = ttk.Label(card, text=TARGETS[target], style=f"{kind}.TLabel")
        name.grid(row=0, column=1, sticky="w", padx=(self.em // 2, 0))

        if state != "running":
            stamp = f"{job['at']:%I:%M %p}".lstrip("0")
            ttk.Label(card, text=stamp, style=f"{kind}Time.TLabel").grid(row=0, column=2, sticky="e")
        if job["status"] == "running":
            bar = ttk.Progressbar(card, maximum=max(job["total"], 1), value=job["done"])
            bar.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(self.em // 4, 0))
        message = self._wrapped_label(card, text, f"{kind}.TLabel", inset=2 * (padx + FRAME_EDGE))
        message.grid(row=2, column=0, columnspan=3, sticky="w", pady=(self.em // 4, 0))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    RES_DIR.mkdir(exist_ok=True)
    App().mainloop()
