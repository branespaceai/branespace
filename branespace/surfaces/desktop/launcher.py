"""The native launcher window's layout. Commands and lifecycle state belong to its caller."""

import sys
import tkinter as tk
from tkinter import font, ttk


def _style(root):
    styles = ttk.Style(root)
    if sys.platform == "linux" and styles.theme_use() in {"default", "classic", "alt", "clam"}:
        styles.theme_use("clam")
        styles.configure(".", background="#f5f4f8", foreground="#242334")
        styles.configure("Surface.TFrame", background="#ffffff")
        styles.configure("Surface.TLabel", background="#ffffff")
        styles.configure("Detail.Surface.TLabel", foreground="#514f60")
        styles.configure("Caption.TLabel", foreground="#5e5b6d")
        styles.configure(
            "TButton",
            background="#ffffff",
            bordercolor="#c5c2cf",
            lightcolor="#ffffff",
            darkcolor="#ffffff",
        )
        styles.map("TButton", background=[("pressed", "#e7e5ef"), ("active", "#f0eef6")])
        styles.configure(
            "Open.TButton",
            background="#5e40b0",
            foreground="white",
            lightcolor="#5e40b0",
            darkcolor="#5e40b0",
            bordercolor="#513697",
        )
        accent = [("disabled", "#dedce6"), ("pressed", "#483085"), ("active", "#503697")]
        styles.map(
            "Open.TButton",
            background=accent,
            lightcolor=accent,
            darkcolor=accent,
            foreground=[("disabled", "#595762"), ("!disabled", "white")],
        )
    styles.configure("TButton", padding=(12, 7))
    styles.configure("Options.TButton", anchor="w", padding=(12, 6))
    styles.configure("Disclosure.Toolbutton", padding=(8, 6))


class LauncherView:
    def __init__(self, root, actions, icon):
        _style(root)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)
        root.minsize(530, 245)
        face = font.nametofont("TkDefaultFont").actual("family")
        top = ttk.Frame(root, padding=(24, 22, 24, 20), style="Surface.TFrame")
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(1, weight=1)
        if icon is not None:
            root.iconphoto(True, icon)
            self.header_icon = icon.subsample(5)
            ttk.Label(top, image=self.header_icon, style="Surface.TLabel").grid(
                row=0, column=0, rowspan=2, sticky="nw", padx=(0, 16)
            )
        self.heading = ttk.Label(
            top, font=(face, 19, "bold"), style="Surface.TLabel", justify="left", wraplength=430
        )
        self.heading.grid(row=0, column=1, sticky="w")
        self.detail = ttk.Label(top, justify="left", wraplength=430, style="Detail.Surface.TLabel")
        self.detail.grid(row=1, column=1, sticky="ew", pady=(5, 0))
        main_actions = ttk.Frame(top, style="Surface.TFrame")
        main_actions.grid(row=2, column=1, sticky="w", pady=(16, 0))
        self.buttons = {}

        def button(parent, key, title, style):
            widget = ttk.Button(parent, text=title, command=actions[key], style=style)
            self.buttons[key] = widget
            return widget

        button(main_actions, "open", "Set up Branespace", "Open.TButton").grid(
            row=0, column=0, sticky="w"
        )
        button(main_actions, "check", "Check for updates…", "TButton").grid(
            row=0, column=1, padx=(8, 0)
        )
        self.open_progress = ttk.Progressbar(main_actions, mode="indeterminate", length=58)
        self.open_progress.grid(row=0, column=2, padx=(10, 0))
        self.open_progress.grid_remove()
        self.opening = False
        # A required repair stays directly reachable, including on narrow displays.
        button(main_actions, "update", "Review app update…", "TButton").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(8, 0)
        )

        bottom = ttk.Frame(root, padding=(24, 15, 24, 16))
        bottom.grid(row=1, column=0, sticky="nsew")
        bottom.columnconfigure(0, weight=1)
        ttk.Label(bottom, text="Workspace folder", style="Caption.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.location = ttk.Label(bottom, wraplength=330, justify="left")
        self.location.grid(row=1, column=0, sticky="w", padx=(0, 12))
        self.expanded = tk.BooleanVar(root, value=False)
        self.disclosure = ttk.Checkbutton(
            bottom,
            text="Workspace options  ▸",
            variable=self.expanded,
            style="Disclosure.Toolbutton",
            command=self._show_options,
        )
        self.disclosure.grid(row=0, column=1, rowspan=2, sticky="e")
        self.options = ttk.Frame(bottom)
        self.options.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        for column in (0, 1):
            self.options.columnconfigure(column, weight=1, uniform="options")
        background = ttk.Frame(self.options)
        background.grid(row=2, column=0, sticky="ew", padx=(0, 5))
        background.columnconfigure(0, weight=1)
        for key, title, row, column in (
            ("pair", "Pair this browser…", 0, 0),
            ("choose", "Choose instance…", 0, 1),
            ("storage", "Review storage…", 1, 0),
            ("refresh", "Refresh status", 1, 1),
            ("stop", "Stop Branespace…", 2, 1),
        ):
            button(self.options, key, title, "Options.TButton").grid(
                row=row, column=column, sticky="ew", padx=(0, 5) if column == 0 else (5, 0), pady=3
            )
        for row, (key, title) in enumerate(
            (
                ("enable", "Enable background startup"),
                ("disable", "Disable background startup…"),
            )
        ):
            button(background, key, title, "Options.TButton").grid(
                row=row, column=0, sticky="ew", pady=3
            )
        self.options.grid_remove()
        self.attention = False

        def wrap(event):
            available = max(160, event.width - 118)
            for label in (self.heading, self.detail):
                if label.winfo_pixels(label.cget("wraplength")) != available:
                    label.configure(wraplength=available)

        top.bind("<Configure>", wrap)

    def show_open_progress(self, opening):
        if self.opening == opening:
            return
        self.opening = opening
        if opening:
            self.open_progress.grid()
            self.open_progress.start()
        else:
            self.open_progress.stop()
            self.open_progress.grid_remove()

    def _show_options(self):
        if self.expanded.get():
            self.options.grid()
            self.disclosure.configure(text="Workspace options  ▾")
        else:
            self.options.grid_remove()
            self.disclosure.configure(text="Workspace options  ▸")

    def reveal_attention(self, required):
        if required and not self.attention:
            self.expanded.set(True)
            self._show_options()
        self.attention = required
