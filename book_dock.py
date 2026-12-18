"""Present the shared book list without moving the owner window or its navigation."""
import tkinter as tk
from tkinter import ttk
from weakref import ref

import book_dock_win


class BookDock:
    def __init__(self, parent):
        self.parent = parent
        self.owner = parent.winfo_toplevel()
        self.host = ttk.Frame(parent)
        self.host.place(x=0, y=0)
        # Only a classic Frame can be promoted with Tk's wm manage. Its children
        # keep their widget paths, selection, bindings and outstanding callbacks.
        self.panel_parent = tk.Frame(parent, borderwidth=0, highlightthickness=0)
        self.content = self.panel = None
        self.visible = False
        self.prefer_exterior = False
        self.width_dip = 0  # Zero follows the automatic layout. Stored in 96-DPI units.
        self.on_width_changed = None
        self.mode = "hidden"
        self.side = "left"
        self.top = 0
        self.focus_anchor = self.on_close = self.on_mode_changed = None
        self._previous_focus = None
        self._managed = self._syncing = False
        self._bounds = self._pending = self._size = None
        self._work_layout = None
        self._panel_layout = None
        self._drag_width = self._width_focus = None
        self.grip = ttk.Frame(self.panel_parent, cursor="sb_h_double_arrow", takefocus=True)
        self._edge = ttk.Separator(self.grip, orient="vertical")
        self._edge.place(relx=.5, anchor="n", width=1, relheight=1)
        self._guide = ttk.Frame(parent, style="Write.Rule.TFrame", takefocus=False)
        for widget in (self.grip, self._edge):
            widget.bind("<ButtonPress-1>", self._start_drag)
            widget.bind("<B1-Motion>", self._drag)
            widget.bind("<ButtonRelease-1>", self._end_drag)
            widget.bind("<Double-Button-1>", lambda _e: self._set_width(0))
        self.grip.bind("<Escape>", lambda _e: self._cancel_drag())
        self.grip.bind("<Home>", lambda _e: self._set_width(0))
        self.grip.bind("<Left>", lambda _e: self._nudge(-16))
        self.grip.bind("<Right>", lambda _e: self._nudge(16))
        self.action_rows = ()
        self._close_command = self.panel_parent.register(self._request_close)

        # Bind only the owner. A Toplevel's ordinary bindings also receive every
        # child's Configure/Map event, including paints inside the book table.
        self._tag = f"BookDockOwner{id(self)}"
        self.owner.bindtags((self._tag, *self.owner.bindtags()))
        self._schedule_command = self.owner.register(self._owner_moved)
        for event in ("<Configure>", "<Map>", "<Unmap>"):
            self.owner.tk.call("bind", self._tag, event, self._schedule_command)

    def panel_width(self):
        return max(240, min(320, int(self.parent.winfo_fpixels("1i") * 2.7)))

    def _request_close(self):
        if self.on_close:
            self.on_close()
        else:
            self.set_open(False)

    def set_open(self, visible):
        if visible and not self.visible:
            widget = self.owner.focus_get()
            self._previous_focus = ref(widget) if widget is not None else None
        self.visible = visible
        self.layout()

    def layout(self):
        if self.content is None:
            return
        self._size = self._client_size()
        if self.panel is None:
            self._place_work(0)
        else:
            self._present()

    def _client_size(self):
        return max(1, self.parent.winfo_width()), max(1, self.parent.winfo_height())

    def _owner_moved(self):
        # The embedded list follows its parent; only an exterior preference
        # needs to reconsider a move between screens or the available space.
        if self.prefer_exterior:
            self._schedule()

    def _schedule(self):
        if self.visible and self._pending is None:
            self._pending = self.parent.after_idle(self._refresh_position)

    def _refresh_position(self):
        self._pending = None
        self._present()

    def _present(self):
        if self.panel is None or self._syncing:
            return
        self._syncing = True
        try:
            self._arrange()
        finally:
            self._syncing = False

    def _arrange(self):
        previous = self.mode
        if not self.visible and previous == "hidden":
            self._place_work(0)
            return
        state = self.owner.state()
        if self.visible and state in ("iconic", "withdrawn") and previous != "hidden":
            if previous == "exterior":
                self._withdraw()
            return

        focused = self.owner.focus_get()
        # A menu or modal descendant owns its own focus; leave that window alone.
        shelf_focus = focused if focused is not None and self.panel_parent in self._parents(focused) and (
            focused.winfo_toplevel() in (self.owner, self.panel_parent)) else None

        inset = 0
        if not self.visible:
            if self._managed:
                self._withdraw()
            else:
                self.panel_parent.place_forget()
            mode = "hidden"
        else:
            if self.panel.winfo_manager() != "place":
                self.panel.place(relwidth=1, relheight=1)
            mode = "inset"
            if (self.prefer_exterior and state == "normal"
                    and not self.owner.tk.getboolean(self.owner.attributes("-fullscreen"))):
                try:
                    width = self.panel_width()
                    for side in (self.side, "right" if self.side == "left" else "left"):
                        bounds = book_dock_win.exterior_bounds(self.owner, side, width)
                        if bounds is not None:
                            self._exterior(bounds)
                            mode = "exterior"
                            break
                except (tk.TclError, OSError):
                    # An unavailable native wrapper can still be presented in this window.
                    pass
            if mode == "inset":
                self._size = self._client_size()
                inset = self._inset_width()
                if self._managed:
                    self._withdraw()
                    self.panel_parent.tk.call("wm", "forget", self.panel_parent)
                    self._managed = False
                right = self.side == "right"
                geometry = (right, inset, self.top)
                if previous != "inset" or self._panel_layout != geometry:
                    self.panel_parent.place(relx=int(right), x=-inset if right else 0, y=self.top,
                                            width=inset, relheight=1, height=-self.top)
                    self.panel_parent.lift()
                    self.grip.place(relx=0 if right else 1, anchor="nw" if right else "ne",
                                    y=0, width=7, relheight=1)
                    self.grip.lift()
                    self._panel_layout = geometry

        # The owner move event can arrive before the work page's debounced
        # resize. Apply the current client extent immediately on a transition.
        if mode != previous and mode != "inset":
            self._size = self._client_size()
        self._place_work(inset)
        if mode != previous:
            self.mode = mode
            if mode != "inset":
                self._cancel_drag()
                self.grip.place_forget()
            if mode == "inset":
                # On first map Tk measures the sidebar's button rows at idle.
                self._schedule()
            if self.on_mode_changed:
                self.on_mode_changed(mode)
            if mode == "hidden" and shelf_focus:
                prior = self._previous_focus() if self._previous_focus else None
                self._focus_when_mapped(prior, self.focus_anchor)
            elif shelf_focus:
                self._focus_when_mapped(shelf_focus)
        if mode == "hidden":
            self._previous_focus = None

    def _bounded_width(self, desired):
        width = self._size[0]
        minimum = max((row.winfo_reqwidth() + 16 for row in self.action_rows), default=170)
        maximum = min(width * 2 // 5, width - min(self.owner.minsize()[0], 640))
        return min(max(1, width - 1), max(170, minimum, min(desired, maximum)))

    def _inset_width(self):
        if self.width_dip:
            preferred = round(self.width_dip * self.parent.winfo_fpixels("1i") / 96)
        else:
            # Use spare space for book titles, retaining the existing work area at minimum size.
            spare = self._size[0] - self.owner.minsize()[0]
            preferred = min(self.panel_width(), max(spare, min(252, 170 + spare)))
        return self._bounded_width(preferred)

    def _start_drag(self, event):
        focused = self.owner.focus_get()
        self._width_focus = ref(focused) if focused is not None and focused is not self.grip else None
        self.grip.focus_set()
        self._drag_start = event.x_root
        self._drag_origin = self._drag_width = self._inset_width()
        return "break"

    def _drag(self, event):
        if self._drag_width is None:
            return
        delta = event.x_root - self._drag_start
        width = self._bounded_width(self._drag_origin + (delta if self.side == "left" else -delta))
        if width != self._drag_width:
            self._drag_width = width
            boundary = width if self.side == "left" else self._size[0] - width
            self._guide.place(x=boundary, y=self.top, width=2, relheight=1, height=-self.top)
            self._guide.lift()

    def _end_drag(self, event):
        if self._drag_width is not None:
            self._drag(event)
            width = self._drag_width
            self._cancel_drag()
            if width != self._drag_origin:
                self._set_width(width)
        return "break"

    def _cancel_drag(self):
        self._drag_width = None
        self._guide.place_forget()
        if self._width_focus is not None and self.owner.focus_get() is self.grip:
            self._focus_when_mapped(self._width_focus())
        self._width_focus = None
        return "break"

    def _nudge(self, step):
        width = self._inset_width() + (step if self.side == "left" else -step)
        return self._set_width(self._bounded_width(width))

    def _set_width(self, pixels):
        self._cancel_drag()
        value = round(pixels * 96 / self.parent.winfo_fpixels("1i"))
        if value != self.width_dip:
            self.width_dip = value
            self.layout()
            if self.on_width_changed:
                self.on_width_changed(value)
        return "break"

    def _place_work(self, inset):
        left = inset if self.side == "left" else 0
        width, height = self._size
        layout = (left, inset, width, height)
        if self._work_layout == layout:
            return
        # Resize both layers together. A relative host would repaint at the
        # native drag rate even while the notebook skips intermediate sizes.
        available = max(1, width - inset)
        self.host.place(x=left, width=available, height=height)
        self._work_layout = layout
        self.content.place(x=0, y=0, width=available, height=height)

    @staticmethod
    def _parents(widget):
        while widget is not None:
            yield widget
            widget = widget.master

    @staticmethod
    def _focus_when_mapped(*widgets):
        for widget in widgets:
            if widget is not None and widget.winfo_exists():
                widget.focus_set()
                return

    def _withdraw(self):
        if self.panel_parent.tk.call("wm", "state", self.panel_parent) != "withdrawn":
            self.panel_parent.tk.call("wm", "withdraw", self.panel_parent)
        self._bounds = None

    def _exterior(self, bounds):
        frame = self.panel_parent
        wm = frame.tk.call
        if not self._managed:
            frame.place_forget()
            wm("wm", "manage", frame)
            self._managed = True
            wm("wm", "overrideredirect", frame, True)
            wm("wm", "attributes", frame, "-toolwindow", True)
            wm("wm", "protocol", frame, "WM_DELETE_WINDOW", self._close_command)
        if self._bounds is None:
            # Tk creates/recreates the native wrapper on map. Attach it while
            # transparent, before exposing it at its signed monitor coordinates.
            wm("wm", "attributes", frame, "-alpha", 0)
            wm("wm", "geometry", frame, f"{bounds[2]}x{bounds[3]}")
            wm("wm", "deiconify", frame)
            frame.update_idletasks()
            book_dock_win.attach(self.owner, frame)
            book_dock_win.move(frame, bounds)
            wm("wm", "attributes", frame, "-alpha", 1)
        elif self._bounds != bounds:
            book_dock_win.move(frame, bounds)
        self._bounds = bounds

    def close(self):
        if self._pending is not None:
            self.parent.after_cancel(self._pending)
            self._pending = None
        self.visible = False
        self.owner.bindtags(tuple(tag for tag in self.owner.bindtags() if tag != self._tag))
        for event in ("<Configure>", "<Map>", "<Unmap>"):
            self.owner.tk.call("bind", self._tag, event, "")
        self.owner.deletecommand(self._schedule_command)
        self.panel_parent.destroy()
        self._guide.destroy()
        self.action_rows = ()
        self.panel = self._previous_focus = self.focus_anchor = None
        self.on_close = self.on_mode_changed = self.on_width_changed = None
