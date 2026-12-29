"""Tabbed text editor GUI demonstrating the plugbus plugin system.

Run from the repository root with::

    uv run python examples/demo.py

Requires tkinter (bundled with most Python installs). The editor hosts a
PluginManager wired to ``examples/plugins``; the Plugins dialog lets you load
and unload plugins live and shows each plugin's capabilities, dependencies and
conflicts. Example plugins demonstrate: functions, hooks, events, dependencies
(clock), conflicts (strict_greeter vs greet), bundled resources (wordcount),
and capabilities.
"""

from __future__ import annotations

import queue
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from plugbus import PluginManager, PluginFinder

PLUGIN_DIR = Path(__file__).resolve().parent / "plugins"


class EditorApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("plugbus Demo - Tabbed Text Editor")
        self.root.geometry("1000x700")

        self.manager = PluginManager(PluginFinder([PLUGIN_DIR]))
        self.log_queue: "queue.Queue[str]" = queue.Queue()
        self.current_file: Path | None = None

        self._build_menu()
        self._build_ui()
        self._poll_log()
        self._poll_events()

        self._log("plugbus ready. Discoverable plugins: "
                  + ", ".join(sorted(i.name for i in self.manager.discovered())))
        self.refresh_plugin_list()

    # -- UI construction -------------------------------------------------
    def _build_menu(self) -> None:
        menubar = tk.Menu(self.root)

        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="New", command=self.new_file)
        file_menu.add_command(label="Open...", command=self.open_file)
        file_menu.add_command(label="Save", command=self.save_file)
        file_menu.add_command(label="Save As...", command=self.save_file_as)
        file_menu.add_separator()
        file_menu.add_command(label="Plugins...", command=self.open_plugin_dialog)
        file_menu.add_command(label="Reload all plugins", command=self.reload_all)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.root.quit)
        menubar.add_cascade(label="File", menu=file_menu)

        plugin_menu = tk.Menu(menubar, tearoff=0)
        plugin_menu.add_command(label="Load selected plugin", command=self.load_selected_plugin)
        plugin_menu.add_command(label="Unload selected plugin", command=self.unload_selected_plugin)
        plugin_menu.add_command(label="Refresh list", command=self.refresh_plugin_list)
        menubar.add_cascade(label="Plugin", menu=plugin_menu)

        self.root.config(menu=menubar)

    def _build_ui(self) -> None:
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=6, pady=(6, 0))

        # Persistent log tab.
        self.log_tab = ttk.Frame(self.notebook)
        self.log_text = tk.Text(self.log_tab, wrap="word", state="disabled")
        self.log_text.pack(fill="both", expand=True)
        self.notebook.add(self.log_tab, text="Log")

        # Tools tab: run a plugin function and view recent events.
        self.tools_tab = ttk.Frame(self.notebook)
        self._build_tools_tab(self.tools_tab)
        self.notebook.add(self.tools_tab, text="Tools")

        self.status = tk.StringVar(value="Ready")
        bar = tk.Label(self.root, textvariable=self.status, anchor="w", relief="sunken")
        bar.pack(fill="x", side="bottom")

        # Start with one empty editor tab.
        self.editor_tabs = {}
        self.new_file()

    def _new_editor_tab(self, title: str = "Untitled", text: str = "") -> tk.Text:
        frame = ttk.Frame(self.notebook)
        text_widget = tk.Text(frame, wrap="word", undo=True)
        text_widget.pack(fill="both", expand=True)
        scroll = ttk.Scrollbar(frame, command=text_widget.yview)
        text_widget.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.notebook.add(frame, text=title)
        text_widget.insert("1.0", text)
        self._log(f"Opened editor tab '{title}'")
        return text_widget

    def _current_text(self) -> tk.Text | None:
        current = self.notebook.select()
        if not current:
            return None
        frame = self.notebook.nametowidget(current)
        for child in frame.winfo_children():
            if isinstance(child, tk.Text):
                return child
        return None

    def _tab_title(self) -> str:
        current = self.notebook.select()
        if not current:
            return "Untitled"
        return self.notebook.tab(current, "text")

    # -- file operations -------------------------------------------------
    def new_file(self) -> None:
        self._new_editor_tab("Untitled")
        self.status.set("New file")

    def open_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Open file",
            filetypes=[("All files", "*.*"), ("Text", "*.txt"), ("Python", "*.py")],
        )
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            messagebox.showerror("Open failed", str(exc))
            return
        self.current_file = Path(path)
        self._new_editor_tab(Path(path).name, text)
        self.status.set(f"Open: {path}")

    def save_file(self) -> None:
        text = self._current_text()
        if text is None:
            return
        if self.current_file is None:
            return self.save_file_as()
        try:
            self.current_file.write_text(text.get("1.0", "end-1c"), encoding="utf-8")
            self.status.set(f"Saved: {self.current_file}")
            self._log(f"Saved {self.current_file}")
        except OSError as exc:
            messagebox.showerror("Save failed", str(exc))

    def save_file_as(self) -> None:
        text = self._current_text()
        if text is None:
            return
        path = filedialog.asksaveasfilename(
            title="Save file as",
            defaultextension=".txt",
            filetypes=[("All files", "*.*"), ("Text", "*.txt"), ("Python", "*.py")],
        )
        if not path:
            return
        try:
            Path(path).write_text(text.get("1.0", "end-1c"), encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("Save failed", str(exc))
            return
        self.current_file = Path(path)
        # Rename the current tab to the file name.
        current = self.notebook.select()
        if current:
            self.notebook.tab(current, text=Path(path).name)
        self.status.set(f"Saved: {path}")
        self._log(f"Saved {path}")

    # -- plugin dialog ---------------------------------------------------
    def open_plugin_dialog(self) -> None:
        if hasattr(self, "_plugin_dialog") and self._plugin_dialog.winfo_exists():
            self._plugin_dialog.lift()
            return

        dialog = tk.Toplevel(self.root)
        self._plugin_dialog = dialog
        dialog.title("Plugins")
        dialog.geometry("720x480")
        dialog.transient(self.root)
        dialog.grab_set()

        toolbar = ttk.Frame(dialog)
        toolbar.pack(fill="x", padx=6, pady=6)
        ttk.Button(toolbar, text="Refresh", command=self.refresh_plugin_list).pack(side="left")
        ttk.Button(toolbar, text="Load selected", command=self.load_selected_plugin).pack(side="left", padx=4)
        ttk.Button(toolbar, text="Unload selected", command=self.unload_selected_plugin).pack(side="left", padx=4)

        columns = ("name", "version", "status", "capabilities", "deps", "conflicts", "entry")
        tree = ttk.Treeview(dialog, columns=columns, show="headings")
        headings = {
            "name": "Name", "version": "Version", "status": "Status",
            "capabilities": "Capabilities", "deps": "Dependencies",
            "conflicts": "Conflicts", "entry": "Entry point",
        }
        widths = {"name": 140, "version": 80, "status": 90, "capabilities": 160,
                  "deps": 220, "conflicts": 160, "entry": 200}
        for col in columns:
            tree.heading(col, text=headings[col])
            tree.column(col, width=widths[col], anchor="w")
        scroll = ttk.Scrollbar(dialog, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        scroll.pack(side="right", fill="y", padx=(0, 6), pady=(0, 6))

        self._plugin_tree = tree
        self._plugin_paths: dict[str, Path] = {}

        # Log area inside the dialog.
        log_frame = ttk.Frame(dialog)
        log_frame.pack(fill="both", expand=False, padx=6, pady=(0, 6))
        self._plugin_log = tk.Text(log_frame, height=6, wrap="word", state="disabled")
        self._plugin_log.pack(fill="both", expand=True)

        self.refresh_plugin_list()

        # Bind a double-click to toggle load/unload.
        tree.bind("<Double-1>", self._on_tree_double_click)

    def _plugin_log_write(self, message: str) -> None:
        if not hasattr(self, "_plugin_log") or not self._plugin_log.winfo_exists():
            return
        self._plugin_log.configure(state="normal")
        self._plugin_log.insert("end", message + "\n")
        self._plugin_log.see("end")
        self._plugin_log.configure(state="disabled")

    def refresh_plugin_list(self) -> None:
        if not hasattr(self, "_plugin_tree") or not self._plugin_tree.winfo_exists():
            return
        tree = self._plugin_tree
        for item in tree.get_children():
            tree.delete(item)

        discovered = {i.name: i for i in self.manager.discovered()}
        for name in sorted(discovered):
            info = discovered[name]
            loaded = self.manager.is_loaded(name)
            status = "loaded" if loaded else "available"
            deps = ", ".join(str(d) for d in info.dependencies) or "-"
            conflicts = ", ".join(info.conflicts) or "-"
            tree.insert(
                "", "end", iid=name,
                values=(info.name, info.version, status,
                        ", ".join(info.capabilities) or "-",
                        deps, conflicts, info.entry_point or "-"),
            )

    def _selected_plugin(self) -> str | None:
        if not hasattr(self, "_plugin_tree"):
            return None
        selection = self._plugin_tree.selection()
        return selection[0] if selection else None

    def _on_tree_double_click(self, event) -> None:
        # Toggle load/unload on double-click.
        name = self._selected_plugin()
        if not name:
            return
        if self.manager.is_loaded(name):
            self.unload_selected_plugin()
        else:
            self.load_selected_plugin()

    def load_selected_plugin(self) -> None:
        name = self._selected_plugin()
        if not name:
            return
        self.load_plugin(name)

    def unload_selected_plugin(self) -> None:
        name = self._selected_plugin()
        if not name:
            return
        self.unload_plugin(name)

    def _try_load(self, name: str) -> tuple[bool, str]:
        """Attempt to load ``name`` without UI dialogs; return (ok, message)."""
        try:
            info = self.manager.load(name).info
            msg = f"Loaded {info.name} {info.version} (capabilities: {', '.join(info.capabilities) or '-'})"
            self._log(f"Loaded plugin {info.name} {info.version}")
            self._plugin_log_write(msg)
            self.refresh_run_choices()
            self.refresh_events()
            return True, msg
        except Exception as exc:  # noqa: BLE001 - surface any load error in the UI
            self._log(f"Failed to load {name}: {exc}")
            self._plugin_log_write(f"Failed to load {name}: {exc}")
            return False, str(exc)

    def _try_unload(self, name: str) -> tuple[bool, str]:
        """Attempt to unload ``name`` without UI dialogs; return (ok, message)."""
        try:
            self.manager.unload(name)
            msg = f"Unloaded {name}"
            self._log(f"Unloaded plugin {name}")
            self._plugin_log_write(msg)
            self.refresh_run_choices()
            self.refresh_events()
            return True, msg
        except Exception as exc:  # noqa: BLE001
            self._log(f"Failed to unload {name}: {exc}")
            self._plugin_log_write(f"Failed to unload {name}: {exc}")
            return False, str(exc)

    def load_plugin(self, name: str) -> None:
        ok, msg = self._try_load(name)
        if not ok:
            messagebox.showerror("Load failed", msg)
        self.refresh_plugin_list()

    def unload_plugin(self, name: str) -> None:
        ok, msg = self._try_unload(name)
        if not ok:
            messagebox.showerror("Unload failed", msg)
        self.refresh_plugin_list()

    def reload_all(self) -> None:
        try:
            self.manager.load_all()
            msg = "Reloaded all plugins"
            self._log(msg)
            self._plugin_log_write(msg)
        except Exception as exc:  # noqa: BLE001
            self._log(f"Reload error: {exc}")
            self._plugin_log_write(f"Reload error: {exc}")
            messagebox.showerror("Reload failed", str(exc))
        finally:
            self.refresh_plugin_list()

    # -- tools tab ---------------------------------------------------------
    def _build_tools_tab(self, parent: ttk.Frame) -> None:
        # Run a plugin function.
        run_frame = ttk.LabelFrame(parent, text="Run plugin function", padding=8)
        run_frame.pack(fill="x", padx=6, pady=6)

        ttk.Label(run_frame, text="Plugin").grid(row=0, column=0, sticky="w")
        self.run_plugin_var = tk.StringVar()
        self.run_plugin_combo = ttk.Combobox(run_frame, textvariable=self.run_plugin_var, width=24)
        self.run_plugin_combo.grid(row=0, column=1, padx=4, pady=2)
        self.run_plugin_combo.bind("<<ComboboxSelected>>", self._on_run_plugin_selected)
        ttk.Button(run_frame, text="Refresh list", command=self.refresh_run_choices).grid(row=0, column=2, padx=4)

        ttk.Label(run_frame, text="Function").grid(row=1, column=0, sticky="w")
        self.run_func_var = tk.StringVar()
        self.run_func_combo = ttk.Combobox(run_frame, textvariable=self.run_func_var, width=24)
        self.run_func_combo.grid(row=1, column=1, padx=4, pady=2)

        ttk.Label(run_frame, text="Args (comma-separated)").grid(row=2, column=0, sticky="w")
        self.run_args_var = tk.StringVar()
        ttk.Entry(run_frame, textvariable=self.run_args_var, width=40).grid(row=2, column=1, columnspan=2, sticky="ew", padx=4, pady=2)

        ttk.Button(run_frame, text="Run", command=self.run_plugin_function).grid(row=3, column=1, sticky="e", pady=4)

        self.run_output = tk.Text(run_frame, height=5, wrap="word")
        self.run_output.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(4, 0))

        # Recent events (from the eventshow plugin, refreshed periodically).
        events_frame = ttk.LabelFrame(parent, text="Recent events (eventshow plugin)", padding=8)
        events_frame.pack(fill="both", expand=True, padx=6, pady=6)
        self.events_text = tk.Text(events_frame, wrap="word", height=10)
        self.events_text.pack(fill="both", expand=True)
        ttk.Button(events_frame, text="Refresh events", command=self.refresh_events).pack(anchor="e", pady=(4, 0))

        self._events_job = None
        self.refresh_run_choices()

    def refresh_run_choices(self) -> None:
        # List discovered plugins (not just loaded ones) so they're always visible,
        # annotating which are loaded. Selecting an unloaded plugin and pressing
        # Run will load it first.
        discovered = {i.name: i for i in self.manager.discovered()}
        choices = []
        for name in sorted(discovered):
            choices.append(f"{name} [loaded]" if self.manager.is_loaded(name) else f"{name} [available]")
        self.run_plugin_combo["values"] = choices
        if choices and not self.run_plugin_var.get():
            self.run_plugin_var.set(choices[0])
        self._refresh_functions()

    def _selected_run_plugin(self) -> str | None:
        """Resolve the combobox value (possibly 'name [loaded/available]') to a name."""
        value = self.run_plugin_var.get().strip()
        if not value:
            return None
        # Strip the " [status]" suffix if present.
        for suffix in (" [loaded]", " [available]"):
            if value.endswith(suffix):
                return value[: -len(suffix)]
        return value

    def _on_run_plugin_selected(self, _event=None) -> None:
        # Selecting an unloaded plugin loads it so its functions are available.
        name = self._selected_run_plugin()
        if name and not self.manager.is_loaded(name):
            ok, _msg = self._try_load(name)
            if not ok:
                self.run_output.insert("end", f"Failed to load {name}: {_msg}\n")
        self._refresh_functions()

    def _refresh_functions(self) -> None:
        name = self._selected_run_plugin()
        funcs = []
        if name and self.manager.is_loaded(name):
            try:
                funcs = self.manager.get_api(name).function_names()
            except Exception:  # noqa: BLE001
                funcs = []
        self.run_func_combo["values"] = funcs
        if funcs and not self.run_func_var.get():
            self.run_func_var.set(funcs[0])

    def _parse_args(self, raw: str) -> list:
        raw = (raw or "").strip()
        if not raw:
            return []
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        out = []
        for p in parts:
            # Try to coerce to int/float, else keep string.
            try:
                out.append(int(p))
                continue
            except ValueError:
                pass
            try:
                out.append(float(p))
                continue
            except ValueError:
                pass
            out.append(p)
        return out

    def run_plugin_function(self) -> None:
        name = self._selected_run_plugin()
        func = self.run_func_var.get().strip()
        if not name or not func:
            self.run_output.delete("1.0", "end")
            self.run_output.insert("end", "Select a plugin and function.\n")
            return
        self.run_output.delete("1.0", "end")
        # If the plugin isn't loaded yet, load it first so the function exists.
        if not self.manager.is_loaded(name):
            ok, msg = self._try_load(name)
            if not ok:
                self.run_output.insert("end", f"Failed to load {name}: {msg}\n")
                return
        try:
            result = self.manager.call(name, func, *self._parse_args(self.run_args_var.get()))
            self.run_output.insert("end", f"{name}.{func}{self._parse_args(self.run_args_var.get())} -> {result!r}\n")
            self._log(f"Ran {name}.{func} -> {result!r}")
        except Exception as exc:  # noqa: BLE001 - show any error in the output box
            self.run_output.insert("end", f"{name}.{func} error: {exc}\n")
            self._log(f"{name}.{func} error: {exc}")
        self.run_output.see("end")

    def refresh_events(self) -> None:
        if not self.events_text.winfo_exists():
            return
        self.events_text.configure(state="normal")
        self.events_text.delete("1.0", "end")
        try:
            if self.manager.is_loaded("eventshow"):
                events = self.manager.call("eventshow", "recent_events", 25)
                if not events:
                    self.events_text.insert("end", "(no events recorded yet)\n")
                for ev in events:
                    args = ", ".join(repr(a) for a in ev.get("args", []))
                    kwargs = {k: v for k, v in ev.get("kwargs", {}).items() if k != "api"}
                    kw_str = (", " + ", ".join(f"{k}={v!r}" for k, v in kwargs.items())) if kwargs else ""
                    self.events_text.insert("end", f"{ev.get('name')}({args}{kw_str})\n")
            else:
                self.events_text.insert("end", "(eventshow plugin not loaded)\n")
        except Exception as exc:  # noqa: BLE001
            self.events_text.insert("end", f"error: {exc}\n")
        self.events_text.configure(state="disabled")

    def _poll_events(self) -> None:
        self.refresh_events()
        self._events_job = self.root.after(1000, self._poll_events)

    def _log(self, message: str) -> None:
        self.log_queue.put(message)

    # -- log polling ------------------------------------------------------
    def _poll_log(self) -> None:
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.log_text.configure(state="normal")
                self.log_text.insert("end", msg + "\n")
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
        except queue.Empty:
            pass
        self.root.after(200, self._poll_log)


def main() -> None:
    root = tk.Tk()
    EditorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()