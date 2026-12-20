"""Small dependency-free toolbar icons with keyboard and mouse tooltips."""
import tkinter as tk
from tkinter import ttk

# Each icon consists of pen strokes on an 18-by-18 grid.
_PATHS = {
    "play": (((5, 3), (14, 8), (5, 14), (5, 3)),),
    "stop": (((4, 4), (13, 4), (13, 13), (4, 13), (4, 4)),),
    "record": (((6, 3), (11, 3), (14, 6), (14, 11), (11, 14), (6, 14), (3, 11), (3, 6), (6, 3)),
               ((6, 7), (11, 7), (11, 10), (6, 10), (6, 7))),
    "wave": (((1, 10), (4, 10), (6, 4), (8, 13), (11, 2), (13, 10), (16, 10)),),
    "search": (((3, 4), (5, 2), (9, 2), (12, 5), (12, 9), (9, 12), (5, 12), (2, 9), (2, 6), (3, 4)),
               ((11, 11), (15, 15))),
    "speaker": (((2, 6), (5, 6), (9, 3), (9, 14), (5, 11), (2, 11), (2, 6)),
                ((12, 6), (13, 8), (13, 9), (12, 11)), ((14, 4), (16, 7), (16, 10), (14, 13))),
    "muted": (((2, 6), (5, 6), (9, 3), (9, 14), (5, 11), (2, 11), (2, 6)),
              ((12, 7), (16, 11)), ((16, 7), (12, 11))),
    "folder": (((2, 14), (2, 4), (7, 4), (9, 6), (15, 6), (15, 8)),
               ((2, 14), (5, 8), (16, 8), (14, 14), (2, 14))),
    "star": (((8, 2), (10, 6), (15, 6), (11, 10), (13, 15), (8, 12), (4, 15), (5, 10), (1, 6), (6, 6), (8, 2)),),
    "edit": (((3, 14), (4, 10), (12, 2), (15, 5), (7, 13), (3, 14)), ((10, 4), (13, 7))),
    "trash": (((4, 5), (5, 15), (12, 15), (13, 5)), ((2, 5), (15, 5)),
              ((6, 5), (6, 2), (11, 2), (11, 5)), ((8, 8), (8, 12))),
    "export": (((2, 9), (2, 15), (15, 15), (15, 9)), ((8, 11), (8, 2)), ((4, 6), (8, 2), (12, 6))),
    "refresh": (((14, 6), (11, 3), (6, 3), (3, 6), (2, 9), (4, 13), (7, 15), (11, 14), (14, 11)),
                ((14, 2), (14, 6), (10, 6))),
    "pause": (((6, 3), (6, 14)), ((11, 3), (11, 14))),
    "plus": (((8, 3), (8, 14)), ((3, 8), (14, 8))),
    "gear": (((6, 2), (10, 2), (11, 4), (14, 4), (16, 8), (14, 10), (14, 13), (10, 15),
              (8, 14), (5, 15), (2, 12), (3, 9), (1, 7), (3, 4), (5, 4), (6, 2)),
             ((7, 6), (10, 6), (12, 8), (10, 11), (7, 11), (5, 8), (7, 6))),
}


def _image(button, icon, ink):
    image = tk.PhotoImage(master=button, width=18, height=18)
    pixels = set()
    for path in _PATHS[icon]:
        for (x, y), (x1, y1) in zip(path, path[1:]):
            steps = max(abs(x1 - x), abs(y1 - y), 1)
            for step in range(steps + 1):
                px, py = round(x + (x1 - x) * step / steps), round(y + (y1 - y) * step / steps)
                pixels.update(((px, py), (px + 1, py)))
    for px, py in pixels:
        image.put(ink, to=(px, py))
    return image


class IconButton(ttk.Button):
    """Keep the action text on the button while displaying only its image."""

    def __init__(self, parent, *, icon=None, icons=None, textvariable=None,
                 ink="#e9f3ff", **kwargs):
        if textvariable is not None:
            kwargs["textvariable"] = textvariable
        super().__init__(parent, compound="image", **kwargs)
        self._label_var = textvariable
        self._fixed_icon = icon
        self._icons = icons or {}
        self._images = {name: _image(self, name, ink)
                        for name in ({icon} if icon else set(self._icons.values()))}
        self._job = self._tip = None
        self._trace = textvariable.trace_add("write", self._update_icon) if textvariable else None
        for event in ("<Enter>", "<FocusIn>"):
            self.bind(event, self._schedule_tip, add="+")
        for event in ("<Leave>", "<FocusOut>", "<ButtonPress>", "<Unmap>"):
            self.bind(event, self._hide_tip, add="+")
        self.bind("<Destroy>", self._cleanup, add="+")
        self._update_icon()

    def action_label(self):
        return self._label_var.get() if self._label_var is not None else str(self.cget("text"))

    def _update_icon(self, *_):
        icon = self._fixed_icon or self._icons.get(self.action_label())
        self.configure(image=self._images[icon] if icon else "", compound="image" if icon else "text")
        if self._tip is not None:
            self._tip_label.configure(text=self.action_label())

    def _schedule_tip(self, _event):
        self._hide_tip()
        self._job = self.after(450, self._show_tip)

    def _show_tip(self):
        self._job = None
        if not self.winfo_viewable():
            return
        self._tip = tip = tk.Toplevel(self)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        self._tip_label = tk.Label(tip, text=self.action_label(), bg="#182838", fg="#e9f3ff",
                                   padx=8, pady=5, font=("Segoe UI", 9))
        self._tip_label.pack()
        w, h = self._tip_label.winfo_reqwidth(), self._tip_label.winfo_reqheight()
        x = min(self.winfo_rootx(), self.winfo_screenwidth() - w)
        y = self.winfo_rooty() + self.winfo_height() + 4
        if y + h > self.winfo_screenheight() - 40:
            y = self.winfo_rooty() - h - 4
        tip.geometry(f"{x:+d}{y:+d}")

    def _hide_tip(self, _event=None):
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None
        if self._tip is not None:
            tip, self._tip = self._tip, None
            if tip.winfo_exists():
                tip.destroy()

    def _cleanup(self, _event):
        self._hide_tip()
        if self._trace is not None:
            self._label_var.trace_remove("write", self._trace)
