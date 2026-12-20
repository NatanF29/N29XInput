"""Interactive vector Xbox 360/One controller canvas monitor for N29XInput."""

from __future__ import annotations

import tkinter as tk
from typing import Callable

import customtkinter as ctk

from src.core.virtual_pad import AXIS_MAX, VirtualPadState

_FACE_COLORS: dict[str, tuple[str, str, str]] = {
    # (idle_fill, active_fill, border_color)
    "A": ("#143524", "#22c55e", "#4ade80"),
    "B": ("#3b181d", "#ef4444", "#f87171"),
    "X": ("#172947", "#3b82f6", "#60a5fa"),
    "Y": ("#3a3012", "#eab308", "#facc15"),
}


class XboxControllerCanvas(ctk.CTkFrame):
    """Stylized real-time Xbox controller visual monitor with clickable remap targets."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        *,
        on_target_clicked: Callable[[str], None] | None = None,
        width: int = 620,
        height: int = 310,
    ) -> None:
        super().__init__(master, fg_color="#10151f", corner_radius=12)
        self._on_target_clicked = on_target_clicked
        self._width = width
        self._height = height
        self._interactive = True
        self._mapping_target: str | None = None
        self._last_state = VirtualPadState()

        self.canvas = tk.Canvas(
            self,
            width=width,
            height=height,
            bg="#10151f",
            highlightthickness=0,
        )
        self.canvas.pack(padx=8, pady=6)

        self._target_tags: dict[str, str] = {}
        self._draw_controller()

    def set_interactive(self, enabled: bool) -> None:
        self._interactive = enabled
        cursor = "hand2" if enabled else "arrow"
        for tag in self._target_tags.values():
            self.canvas.tag_configure(tag) if False else None
            for item_id in self.canvas.find_withtag(tag):
                _ = item_id
        self.canvas.configure(cursor=cursor if self._mapping_target else "arrow")

    def set_mapping_target(self, target: str | None) -> None:
        self._mapping_target = target.upper() if target else None
        self.update_state(self._last_state)

    def _register_click(self, item_id: int, target_name: str) -> None:
        tag = f"target_{target_name}"
        self._target_tags[target_name] = tag
        self.canvas.addtag_withtag(tag, item_id)
        self.canvas.tag_bind(
            tag,
            "<Button-1>",
            lambda _evt, name=target_name: self._handle_target_click(name),
        )
        self.canvas.tag_bind(
            tag,
            "<Enter>",
            lambda _evt: self.canvas.configure(cursor="hand2" if self._interactive else "arrow"),
        )
        self.canvas.tag_bind(
            tag,
            "<Leave>",
            lambda _evt: self.canvas.configure(cursor="arrow"),
        )

    def _handle_target_click(self, target_name: str) -> None:
        if self._interactive and self._on_target_clicked is not None:
            self._on_target_clicked(target_name)

    def _draw_controller(self) -> None:
        c = self.canvas
        w = self._width

        # --- Triggers (LT / RT) at top shoulders ---
        self._lt_bg = c.create_rectangle(108, 12, 184, 34, fill="#161e2e", outline="#334155", width=1.5)
        self._lt_fill = c.create_rectangle(110, 14, 110, 32, fill="#38bdf8", outline="")
        self._lt_text = c.create_text(146, 23, text="LT 0%", fill="#cbd5e1", font=("Segoe UI", 9, "bold"))
        for item in (self._lt_bg, self._lt_fill, self._lt_text):
            self._register_click(item, "LT")

        self._rt_bg = c.create_rectangle(w - 184, 12, w - 108, 34, fill="#161e2e", outline="#334155", width=1.5)
        self._rt_fill = c.create_rectangle(w - 182, 14, w - 182, 32, fill="#38bdf8", outline="")
        self._rt_text = c.create_text(w - 146, 23, text="RT 0%", fill="#cbd5e1", font=("Segoe UI", 9, "bold"))
        for item in (self._rt_bg, self._rt_fill, self._rt_text):
            self._register_click(item, "RT")

        # --- Bumpers (LB / RB) ---
        self._lb_shape = c.create_polygon(
            98, 56, 118, 40, 206, 40, 214, 58,
            smooth=True, fill="#1e293b", outline="#475569", width=1.8,
        )
        self._lb_text = c.create_text(158, 50, text="LB", fill="#cbd5e1", font=("Segoe UI", 9, "bold"))
        self._register_click(self._lb_shape, "LB")
        self._register_click(self._lb_text, "LB")

        self._rb_shape = c.create_polygon(
            w - 214, 58, w - 206, 40, w - 118, 40, w - 98, 56,
            smooth=True, fill="#1e293b", outline="#475569", width=1.8,
        )
        self._rb_text = c.create_text(w - 158, 50, text="RB", fill="#cbd5e1", font=("Segoe UI", 9, "bold"))
        self._register_click(self._rb_shape, "RB")
        self._register_click(self._rb_text, "RB")

        # --- Main ergonomic Xbox shell silhouette ---
        shell_points = [
            120, 60,
            210, 56,
            310, 58,
            410, 56,
            500, 60,
            544, 112,
            558, 224,
            532, 286,
            476, 292,
            436, 232,
            396, 210,
            310, 210,
            224, 210,
            184, 232,
            144, 292,
            88, 286,
            62, 224,
            76, 112,
        ]
        c.create_polygon(
            shell_points,
            smooth=True,
            splinesteps=36,
            fill="#192130",
            outline="#334155",
            width=2.5,
        )
        # Subtle inner contour highlight
        c.create_line(130, 68, 310, 64, 490, 68, smooth=True, fill="#263349", width=1.5)

        # --- Center Guide (N29) + Back / Start ---
        self._guide_outer = c.create_oval(289, 76, 331, 118, fill="#142824", outline="#10b981", width=2)
        self._guide_text = c.create_text(310, 97, text="N29", fill="#e2e8f0", font=("Segoe UI", 9, "bold"))
        self._register_click(self._guide_outer, "GUIDE")
        self._register_click(self._guide_text, "GUIDE")

        self._back_btn = c.create_oval(246, 118, 270, 142, fill="#1e293b", outline="#475569", width=1.5)
        self._back_text = c.create_text(258, 130, text="⧉", fill="#cbd5e1", font=("Segoe UI", 9, "bold"))
        self._register_click(self._back_btn, "BACK")
        self._register_click(self._back_text, "BACK")

        self._start_btn = c.create_oval(350, 118, 374, 142, fill="#1e293b", outline="#475569", width=1.5)
        self._start_text = c.create_text(362, 130, text="≡", fill="#cbd5e1", font=("Segoe UI", 10, "bold"))
        self._register_click(self._start_btn, "START")
        self._register_click(self._start_text, "START")

        # --- Left Thumbstick (LS) ---
        self._ls_cx, self._ls_cy, self._stick_travel = 172, 126, 18
        c.create_oval(136, 90, 208, 162, fill="#111622", outline="#2d3a4f", width=2)
        c.create_line(142, 126, 202, 126, fill="#1e293b", dash=(2, 2))
        c.create_line(172, 96, 172, 156, fill="#1e293b", dash=(2, 2))
        self._ls_cap = c.create_oval(154, 108, 190, 144, fill="#243045", outline="#64748b", width=2)
        self._ls_label = c.create_text(172, 126, text="LS", fill="#cbd5e1", font=("Segoe UI", 8, "bold"))
        self._register_click(self._ls_cap, "LS")
        self._register_click(self._ls_label, "LS")

        # --- Right Thumbstick (RS) ---
        self._rs_cx, self._rs_cy = 376, 186
        c.create_oval(340, 150, 412, 222, fill="#111622", outline="#2d3a4f", width=2)
        c.create_line(346, 186, 406, 186, fill="#1e293b", dash=(2, 2))
        c.create_line(376, 156, 376, 216, fill="#1e293b", dash=(2, 2))
        self._rs_cap = c.create_oval(358, 168, 394, 204, fill="#243045", outline="#64748b", width=2)
        self._rs_label = c.create_text(376, 186, text="RS", fill="#cbd5e1", font=("Segoe UI", 8, "bold"))
        self._register_click(self._rs_cap, "RS")
        self._register_click(self._rs_label, "RS")

        # --- D-Pad (Cross with 4 clickable directional arms) ---
        dx, dy = 236, 186
        c.create_oval(dx - 34, dy - 34, dx + 34, dy + 34, fill="#111622", outline="#283347", width=1.5)
        c.create_rectangle(dx - 10, dy - 10, dx + 10, dy + 10, fill="#1e293b", outline="")
        self._dpad_items: dict[str, int] = {
            "DPAD_UP": c.create_rectangle(dx - 9, dy - 28, dx + 9, dy - 9, fill="#1e293b", outline="#475569", width=1.2),
            "DPAD_DOWN": c.create_rectangle(dx - 9, dy + 9, dx + 9, dy + 28, fill="#1e293b", outline="#475569", width=1.2),
            "DPAD_LEFT": c.create_rectangle(dx - 28, dy - 9, dx - 9, dy + 9, fill="#1e293b", outline="#475569", width=1.2),
            "DPAD_RIGHT": c.create_rectangle(dx + 9, dy - 9, dx + 28, dy + 9, fill="#1e293b", outline="#475569", width=1.2),
        }
        for name, item_id in self._dpad_items.items():
            self._register_click(item_id, name)

        # --- ABXY Face Buttons ---
        ax, ay, sep, br = 450, 126, 26, 14
        abxy_positions = {
            "A": (ax, ay + sep),
            "B": (ax + sep, ay),
            "X": (ax - sep, ay),
            "Y": (ax, ay - sep),
        }
        self._face_items: dict[str, tuple[int, int]] = {}
        for name, (bx, by) in abxy_positions.items():
            idle_fill, _active_fill, border = _FACE_COLORS[name]
            oval = c.create_oval(bx - br, by - br, bx + br, by + br, fill=idle_fill, outline=border, width=2)
            txt = c.create_text(bx, by, text=name, fill="#e2e8f0", font=("Segoe UI", 10, "bold"))
            self._face_items[name] = (oval, txt)
            self._register_click(oval, name)
            self._register_click(txt, name)

        # --- Stick Coordinate Readout Footer ---
        self._telemetry_text = c.create_text(
            w // 2,
            292,
            text="LS: (0, 0)   |   RS: (0, 0)",
            fill="#94a3b8",
            font=("Consolas", 9),
        )

    def update_state(self, state: VirtualPadState) -> None:
        self._last_state = state
        c = self.canvas
        pressed = state.pressed_buttons
        target = self._mapping_target

        # Triggers
        lt_ratio = max(0.0, min(1.0, state.left_trigger / 255.0))
        rt_ratio = max(0.0, min(1.0, state.right_trigger / 255.0))
        c.coords(self._lt_fill, 110, 14, 110 + (72 * lt_ratio), 32)
        c.coords(self._rt_fill, self._width - 182, 14, (self._width - 182) + (72 * rt_ratio), 32)
        c.itemconfigure(self._lt_text, text=f"LT {int(round(lt_ratio * 100))}%")
        c.itemconfigure(self._rt_text, text=f"RT {int(round(rt_ratio * 100))}%")
        c.itemconfigure(
            self._lt_bg,
            outline="#f59e0b" if target == "LT" else ("#38bdf8" if lt_ratio > 0.05 else "#334155"),
            width=2.5 if target == "LT" else 1.5,
        )
        c.itemconfigure(
            self._rt_bg,
            outline="#f59e0b" if target == "RT" else ("#38bdf8" if rt_ratio > 0.05 else "#334155"),
            width=2.5 if target == "RT" else 1.5,
        )

        # Bumpers
        for name, shape, txt in (
            ("LB", self._lb_shape, self._lb_text),
            ("RB", self._rb_shape, self._rb_text),
        ):
            is_down = name in pressed
            is_target = target == name
            c.itemconfigure(
                shape,
                fill="#22c55e" if is_down else "#1e293b",
                outline="#f59e0b" if is_target else ("#86efac" if is_down else "#475569"),
                width=2.8 if is_target else 1.8,
            )
            c.itemconfigure(txt, fill="#052e16" if is_down else "#cbd5e1")

        # Center buttons (BACK, START, GUIDE)
        for name, shape, txt, idle_fill, active_fill in (
            ("BACK", self._back_btn, self._back_text, "#1e293b", "#38bdf8"),
            ("START", self._start_btn, self._start_text, "#1e293b", "#38bdf8"),
            ("GUIDE", self._guide_outer, self._guide_text, "#142824", "#10b981"),
        ):
            is_down = name in pressed
            is_target = target == name
            c.itemconfigure(
                shape,
                fill=active_fill if is_down else idle_fill,
                outline="#f59e0b" if is_target else ("#f8fafc" if is_down else ("#10b981" if name == "GUIDE" else "#475569")),
                width=2.8 if is_target else 1.8,
            )
            c.itemconfigure(txt, fill="#052e16" if is_down else "#e2e8f0")

        # Left & Right Sticks
        for name, cx, cy, x_val, y_val, cap, lbl in (
            ("LS", self._ls_cx, self._ls_cy, state.left_x, state.left_y, self._ls_cap, self._ls_label),
            ("RS", self._rs_cx, self._rs_cy, state.right_x, state.right_y, self._rs_cap, self._rs_label),
        ):
            nx = max(-1.0, min(1.0, x_val / float(AXIS_MAX)))
            ny = max(-1.0, min(1.0, y_val / float(AXIS_MAX)))
            px = cx + (nx * self._stick_travel)
            py = cy - (ny * self._stick_travel)
            c.coords(cap, px - 18, py - 18, px + 18, py + 18)
            c.coords(lbl, px, py)

            is_down = name in pressed
            is_target = target == name
            c.itemconfigure(
                cap,
                fill="#10b981" if is_down else "#243045",
                outline="#f59e0b" if is_target else ("#6ee7b7" if is_down else "#64748b"),
                width=2.8 if is_target else 2.0,
            )
            c.itemconfigure(lbl, fill="#052e16" if is_down else "#cbd5e1")

        # D-Pad
        for name, item_id in self._dpad_items.items():
            is_down = name in pressed
            is_target = target == name
            c.itemconfigure(
                item_id,
                fill="#38bdf8" if is_down else "#1e293b",
                outline="#f59e0b" if is_target else ("#bae6fd" if is_down else "#475569"),
                width=2.5 if is_target else 1.2,
            )

        # ABXY
        for name, (oval, txt) in self._face_items.items():
            idle_fill, active_fill, border = _FACE_COLORS[name]
            is_down = name in pressed
            is_target = target == name
            c.itemconfigure(
                oval,
                fill=active_fill if is_down else idle_fill,
                outline="#f59e0b" if is_target else ("#f8fafc" if is_down else border),
                width=3.2 if is_target else (2.5 if is_down else 2.0),
            )
            c.itemconfigure(txt, fill="#090d14" if is_down else "#e2e8f0")

        c.itemconfigure(
            self._telemetry_text,
            text=f"LS: ({state.left_x:6d}, {state.left_y:6d})   |   RS: ({state.right_x:6d}, {state.right_y:6d})",
        )
