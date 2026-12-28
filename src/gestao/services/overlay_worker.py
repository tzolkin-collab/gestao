"""As janelinhas que o Atom põe por cima dos programas. Roda num processo à parte
(`python -I overlay_worker.py '<json>'`), para um erro de desenho não tocar no app.

- `pausa`: a faixa "pausado" com Continuar e Encerrar. Escreve a escolha na saída.
- `apontar`: contorna um lugar da tela com uma frase. O mouse passa por ela. Fecha no tempo
  dado ou quando o usuário clica no lugar (escreve `clicou`).

Nenhuma tira o foco do programa em uso nem sai nas capturas de tela.
"""

import ctypes
import json
import os
import sys
import threading
import time

RED, INK, PAPER, SOFT, KEY = "#e5342b", "#141414", "#fafaf7", "#b9b9b4", "#010203"
FONT = "Segoe UI"


def _dress(window, through: bool, visible: bool) -> None:
    user32 = ctypes.windll.user32
    user32.GetParent.restype = ctypes.c_void_p
    user32.GetParent.argtypes = [ctypes.c_void_p]
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    window.update_idletasks()
    hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
    # sem foco, fora da barra de tarefas e, se for só aviso, transparente ao mouse
    style = user32.GetWindowLongW(hwnd, -20) | 0x08000000 | 0x80 | (0x80020 if through else 0)
    user32.SetWindowLongW(hwnd, -20, style)
    if not visible:
        user32.SetWindowDisplayAffinity(hwnd, 0x11)


def _window(tk):
    root = tk.Tk()
    root.withdraw()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg=KEY)
    root.attributes("-transparentcolor", KEY)
    return root


def _round(canvas, x1, y1, x2, y2, r, **options):
    points = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2]
    points += [x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(points, smooth=True, **options)


def pause(tk, data: dict) -> None:
    root, scale = _window(tk), float(data.get("escala", 1))

    def px(value: float) -> int:
        return round(value * scale)

    width, height = px(470), px(56)
    canvas = tk.Canvas(root, width=width, height=height, bg=KEY, highlightthickness=0)
    canvas.pack()
    _round(canvas, 1, 1, width - 1, height - 1, px(16), fill=INK)
    middle = height // 2
    canvas.create_text(
        px(20), middle, anchor="w", fill=PAPER, text=data.get("texto", ""),
        font=(FONT, -px(15), "bold"),
    )  # fmt: skip

    def button(right: int, wide: int, text: str, fill: str, ink: str, answer: str) -> None:
        tag = f"b-{answer}"
        _round(canvas, right - wide, px(11), right, height - px(11), px(10), fill=fill, tags=tag)
        canvas.create_text(
            right - wide // 2, middle, text=text, fill=ink, font=(FONT, -px(14)), tags=tag
        )

        def chosen(_event) -> None:
            print(answer, flush=True)
            root.destroy()

        canvas.tag_bind(tag, "<ButtonRelease-1>", chosen)
        canvas.tag_bind(tag, "<Enter>", lambda _e: canvas.configure(cursor="hand2"))
        canvas.tag_bind(tag, "<Leave>", lambda _e: canvas.configure(cursor=""))

    button(width - px(12), px(92), "Encerrar", "#2b2b2b", PAPER, "encerrar")
    button(width - px(112), px(100), "Continuar", PAPER, INK, "continuar")
    x, y, w, _ = data["tela"]
    root.geometry(f"{width}x{height}+{x + (w - width) // 2}+{y + px(24)}")
    _dress(root, through=False, visible=bool(data.get("visivel")))
    root.deiconify()
    root.mainloop()


def point(tk, data: dict) -> None:
    from tkinter import font as fonts

    root, scale = _window(tk), float(data.get("escala", 1))

    def px(value: float) -> int:
        return round(value * scale)

    sx, sy, sw, sh = data["tela"]
    left, top, wide, high = data["alvo"]
    text = str(data.get("texto", ""))
    canvas = tk.Canvas(root, width=sw, height=sh, bg=KEY, highlightthickness=0)
    canvas.pack()
    gap, line = px(6), max(3, px(4))
    x1, y1 = max(line, left - sx - gap), max(line, top - sy - gap)
    x2, y2 = min(sw - line, left - sx + wide + gap), min(sh - line, top - sy + high + gap)
    _round(canvas, x1, y1, x2, y2, px(10), fill="", outline=RED, width=line)
    if text:
        face = fonts.Font(root=root, family=FONT, size=-px(16), weight="bold")
        pad, room = px(14), min(px(360), sw - px(40))
        probe = canvas.create_text(0, 0, text=text, font=face, width=room, anchor="nw")
        box = canvas.bbox(probe)
        canvas.delete(probe)
        bw, bh = box[2] - box[0] + pad * 2, box[3] - box[1] + pad * 2
        bx = min(max(px(8), (x1 + x2 - bw) // 2), sw - bw - px(8))
        below = y2 + px(14) + bh < sh - px(8)
        by = y2 + px(14) if below else max(px(8), y1 - px(14) - bh)
        _round(canvas, bx, by, bx + bw, by + bh, px(12), fill=RED)
        tip = min(max((x1 + x2) // 2, bx + px(20)), bx + bw - px(20))
        edge, far = (by + 2, by - px(9)) if below else (by + bh - 2, by + bh + px(9))
        canvas.create_polygon(tip - px(9), edge, tip + px(9), edge, tip, far, fill=RED)
        canvas.create_text(
            bx + pad, by + pad, text=text, font=face, width=room, anchor="nw", fill="#ffffff"
        )
    root.geometry(f"{sw}x{sh}+{sx}+{sy}")
    _dress(root, through=True, visible=bool(data.get("visivel")))
    root.deiconify()

    user32, spot = ctypes.windll.user32, (ctypes.c_long * 2)()
    until = time.monotonic() + float(data.get("segundos", 8))
    user32.GetAsyncKeyState(1)  # descarta um clique de antes

    def look() -> None:
        if user32.GetAsyncKeyState(1) & 0x8001:
            user32.GetCursorPos(ctypes.byref(spot))
            if x1 <= spot[0] - sx <= x2 and y1 <= spot[1] - sy <= y2:
                print("clicou", flush=True)
                root.destroy()
                return
        if time.monotonic() > until:
            root.destroy()
            return
        root.after(30, look)

    look()
    root.mainloop()


def _until_closed() -> None:
    sys.stdin.read()  # só termina quando o app fecha a entrada (ou cai)
    os._exit(0)


def main() -> None:
    import tkinter as tk

    threading.Thread(target=_until_closed, daemon=True).start()

    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    data = json.loads(sys.argv[1])
    {"pausa": pause, "apontar": point}[data["modo"]](tk, data)


if __name__ == "__main__":
    main()
