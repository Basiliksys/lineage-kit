#!/usr/bin/env python3
"""Зручний графічний інтерфейс для вибору й експорту сторінок PDF у JPG або легкий PDF.

Використовує лише PyMuPDF, Pillow та вбудований tkinter (працює офлайн).
"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import pymupdf as fitz
from PIL import Image, ImageTk

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SLICES_DIR = REPO_ROOT / "exports" / "gemini_slices"

# Palette — warm archival slate + amber accent
BG = "#16191f"
PANEL = "#1f242d"
FIELD = "#282e39"
BORDER = "#363e4d"
TEXT = "#e6e9ef"
MUTED = "#94a0b3"
ACCENT = "#d4943a"
ACCENT_HOVER = "#e3a64c"
OK_COLOR = "#5bb974"

WIDTH_OPTIONS = {
    "1280 px (швидко)": 1280,
    "1600 px (рекомендовано)": 1600,
    "2000 px (дрібний почерк)": 2000,
    "Оригінал": 0,
}


def parse_page_spec(spec: str, total_pages: int) -> list[int]:
    """Parse mixed comma-separated pages and ranges (e.g. '2, 9, 10, 779-817')."""
    if total_pages < 1:
        raise ValueError("PDF не містить сторінок.")
    raw = (spec or "").strip()
    if not raw:
        raise ValueError("Вкажи хоча б одну сторінку (напр., 2, 9, 10 або 779-817).")

    pages: set[int] = set()
    for part in raw.replace(";", ",").replace("–", "-").replace("—", "-").split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            pieces = [x.strip() for x in token.split("-", 1)]
            if len(pieces) != 2 or not pieces[0].isdigit() or not pieces[1].isdigit():
                raise ValueError(f"Невірний діапазон: «{token}»")
            a, b = int(pieces[0]), int(pieces[1])
            if a > b:
                a, b = b, a
            if b < 1 or a > total_pages:
                raise ValueError(f"Діапазон {a}-{b} поза межами PDF (1-{total_pages}).")
            pages.update(range(max(1, a), min(total_pages, b) + 1))
        else:
            if not token.isdigit():
                raise ValueError(f"Невірний номер сторінки: «{token}»")
            n = int(token)
            if not (1 <= n <= total_pages):
                raise ValueError(f"Сторінка {n} поза межами PDF (1-{total_pages}).")
            pages.add(n)

    if not pages:
        raise ValueError("Не знайдено жодної коректної сторінки.")
    return sorted(pages)


class PdfToImagesApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("PDF → Зображення (Lineage)")
        self.root.geometry("1120x740")
        self.root.minsize(920, 620)
        self.root.configure(bg=BG)

        self.doc: fitz.Document | None = None
        self.pdf_path: Path | None = None
        self.total_pages = 0
        self.preview_page = 1
        self._preview_photo: ImageTk.PhotoImage | None = None
        self._busy = False
        self._cancel_export = threading.Event()

        self.var_pdf = tk.StringVar()
        self.var_pages = tk.StringVar()
        self.var_mode = tk.StringVar(value="jpg")
        self.var_width = tk.StringVar(value="1600 px (рекомендовано)")
        self.var_quality = tk.IntVar(value=88)
        self.var_out = tk.StringVar(value=str(DEFAULT_SLICES_DIR))
        self.var_status = tk.StringVar(value="Обери PDF-файл, щоб почати.")
        self.var_meta = tk.StringVar(value="Файл не обрано")
        self.var_preview_num = tk.StringVar(value="1")

        self._setup_styles()
        self._build_ui()
        self.root.bind("<Left>", lambda _e: self._step_preview(-1))
        self.root.bind("<Right>", lambda _e: self._step_preview(1))
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_styles(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(".", background=PANEL, foreground=TEXT, fieldbackground=FIELD)
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI Semibold", 13))
        style.configure("Section.TLabel", background=PANEL, foreground=ACCENT, font=("Segoe UI Semibold", 9))
        style.configure("TRadiobutton", background=PANEL, foreground=TEXT, font=("Segoe UI", 10))
        style.map("TRadiobutton", background=[("active", PANEL)], foreground=[("active", TEXT)])
        style.configure(
            "TButton",
            background=FIELD,
            foreground=TEXT,
            bordercolor=BORDER,
            padding=(10, 6),
            font=("Segoe UI", 9),
        )
        style.map("TButton", background=[("active", "#323a48")])
        style.configure(
            "Accent.TButton",
            background=ACCENT,
            foreground="#111317",
            bordercolor=ACCENT,
            padding=(14, 9),
            font=("Segoe UI Semibold", 10),
        )
        style.map("Accent.TButton", background=[("active", ACCENT_HOVER), ("disabled", "#55442b")])
        style.configure(
            "TCombobox",
            fieldbackground=FIELD,
            background=FIELD,
            foreground=TEXT,
            arrowcolor=TEXT,
            bordercolor=BORDER,
            padding=4,
        )
        style.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", TEXT)])
        style.configure("Horizontal.TProgressbar", troughcolor=FIELD, background=ACCENT, bordercolor=BORDER)

    def _build_ui(self) -> None:
        container = tk.Frame(self.root, bg=BG)
        container.pack(fill="both", expand=True, padx=14, pady=14)
        container.columnconfigure(0, weight=0, minsize=390)
        container.columnconfigure(1, weight=1)
        container.rowconfigure(0, weight=1)

        # Left control panel
        left = ttk.Frame(container, style="Panel.TFrame", padding=18)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left.configure(borderwidth=1, relief="solid")

        ttk.Label(left, text="PDF → Зображення для Gemini", style="Title.TLabel").pack(anchor="w")
        ttk.Label(left, text="Швидке перетворення сторінок рукописних сканів без OCR.", style="Muted.TLabel").pack(
            anchor="w", pady=(2, 14)
        )

        # 1. File picker
        ttk.Label(left, text="1. PDF-ФАЙЛ", style="Section.TLabel").pack(anchor="w")
        pdf_row = ttk.Frame(left, style="Panel.TFrame")
        pdf_row.pack(fill="x", pady=(4, 2))
        self.entry_pdf = tk.Entry(
            pdf_row,
            textvariable=self.var_pdf,
            bg=FIELD,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            font=("Segoe UI", 9),
        )
        self.entry_pdf.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 6))
        ttk.Button(pdf_row, text="Обрати PDF…", command=self._choose_pdf).pack(side="right")
        ttk.Label(left, textvariable=self.var_meta, style="Muted.TLabel").pack(anchor="w", pady=(0, 14))

        # 2. Pages
        ttk.Label(left, text="2. СТОРІНКИ (напр., 2, 9, 10, 779-817)", style="Section.TLabel").pack(anchor="w")
        self.entry_pages = tk.Entry(
            left,
            textvariable=self.var_pages,
            bg=FIELD,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            font=("Segoe UI", 11),
        )
        self.entry_pages.pack(fill="x", ipady=7, pady=(4, 4))
        hint_row = ttk.Frame(left, style="Panel.TFrame")
        hint_row.pack(fill="x", pady=(0, 14))
        ttk.Button(hint_row, text="Усі сторінки", command=self._fill_all_pages).pack(side="left", padx=(0, 6))
        ttk.Button(hint_row, text="Очистити", command=lambda: self.var_pages.set("")).pack(side="left")

        # 3. Format & quality
        ttk.Label(left, text="3. ФОРМАТ ТА ЯКІСТЬ", style="Section.TLabel").pack(anchor="w")
        mode_row = ttk.Frame(left, style="Panel.TFrame")
        mode_row.pack(fill="x", pady=(4, 8))
        ttk.Radiobutton(
            mode_row, text="Зображення (JPG)", variable=self.var_mode, value="jpg", command=self._toggle_jpg_opts
        ).pack(side="left", padx=(0, 14))
        ttk.Radiobutton(
            mode_row, text="Легкий PDF-фрагмент", variable=self.var_mode, value="pdf", command=self._toggle_jpg_opts
        ).pack(side="left")

        self.jpg_opts = ttk.Frame(left, style="Panel.TFrame")
        self.jpg_opts.pack(fill="x", pady=(0, 14))
        ttk.Label(self.jpg_opts, text="Ширина:", style="Muted.TLabel").grid(row=0, column=0, sticky="w", pady=4)
        self.combo_width = ttk.Combobox(
            self.jpg_opts,
            textvariable=self.var_width,
            values=list(WIDTH_OPTIONS.keys()),
            state="readonly",
            width=24,
        )
        self.combo_width.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=4)

        ttk.Label(self.jpg_opts, text="Якість JPG:", style="Muted.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        q_frame = ttk.Frame(self.jpg_opts, style="Panel.TFrame")
        q_frame.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=4)
        self.scale_q = tk.Scale(
            q_frame,
            from_=70,
            to=95,
            orient="horizontal",
            variable=self.var_quality,
            bg=PANEL,
            fg=TEXT,
            troughcolor=FIELD,
            highlightthickness=0,
            showvalue=True,
            length=180,
        )
        self.scale_q.pack(fill="x")
        self.jpg_opts.columnconfigure(1, weight=1)

        # 4. Output folder
        ttk.Label(left, text="4. ПАПКА ЗБЕРЕЖЕННЯ", style="Section.TLabel").pack(anchor="w")
        out_row = ttk.Frame(left, style="Panel.TFrame")
        out_row.pack(fill="x", pady=(4, 16))
        self.entry_out = tk.Entry(
            out_row,
            textvariable=self.var_out,
            bg=FIELD,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            font=("Segoe UI", 9),
        )
        self.entry_out.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 6))
        ttk.Button(out_row, text="Папка…", command=self._choose_out).pack(side="right")

        # Actions
        self.btn_export = ttk.Button(left, text="Експортувати", style="Accent.TButton", command=self._start_export)
        self.btn_export.pack(fill="x", pady=(4, 8))

        self.progress = ttk.Progressbar(left, mode="determinate", style="Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(0, 6))

        self.lbl_status = ttk.Label(left, textvariable=self.var_status, style="Muted.TLabel", wraplength=340)
        self.lbl_status.pack(anchor="w", pady=(0, 10))

        ttk.Button(left, text="Відкрити папку з результатом", command=self._open_out_dir).pack(fill="x", side="bottom")

        # Right preview panel
        right = ttk.Frame(container, style="Panel.TFrame", padding=12)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)

        nav = ttk.Frame(right, style="Panel.TFrame")
        nav.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Button(nav, text="◀", width=3, command=lambda: self._step_preview(-1)).pack(side="left")
        entry_pnum = tk.Entry(
            nav,
            textvariable=self.var_preview_num,
            width=6,
            justify="center",
            bg=FIELD,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            font=("Segoe UI", 10),
        )
        entry_pnum.pack(side="left", ipady=4, padx=6)
        entry_pnum.bind("<Return>", lambda _e: self._jump_preview())
        self.lbl_total = ttk.Label(nav, text="/ 0", style="Muted.TLabel")
        self.lbl_total.pack(side="left", padx=(0, 6))
        ttk.Button(nav, text="▶", width=3, command=lambda: self._step_preview(1)).pack(side="left")
        ttk.Button(nav, text="+ Додати сторінку у список", command=self._add_current_page).pack(side="right")

        self.canvas = tk.Label(
            right,
            bg="#111419",
            fg=MUTED,
            text="Тут з’явиться прев’ю сторінки\n\nНатисни «Обрати PDF…» зліва",
            font=("Segoe UI", 11),
            anchor="center",
        )
        self.canvas.grid(row=1, column=0, sticky="nsew")
        self.canvas.bind("<Configure>", lambda _e: self._render_preview_debounced())
        self._resize_job: str | None = None

    def _toggle_jpg_opts(self) -> None:
        state = "normal" if self.var_mode.get() == "jpg" else "disabled"
        self.combo_width.configure(state="readonly" if state == "normal" else "disabled")
        self.scale_q.configure(state=state)

    def _choose_pdf(self) -> None:
        initial = DEFAULT_SLICES_DIR if DEFAULT_SLICES_DIR.exists() else Path.home() / "Downloads"
        fp = filedialog.askopenfilename(
            title="Обери PDF-файл",
            initialdir=str(initial),
            filetypes=[("PDF файли", "*.pdf"), ("Усі файли", "*.*")],
        )
        if not fp:
            return
        try:
            doc = fitz.open(fp)
        except Exception as exc:
            messagebox.showerror("Помилка", f"Не вдалося відкрити PDF:\n{exc}")
            return
        if self.doc is not None:
            self.doc.close()
        self.doc = doc
        self.pdf_path = Path(fp)
        self.total_pages = len(doc)
        self.preview_page = 1
        size_mb = self.pdf_path.stat().st_size / 1e6
        self.var_pdf.set(str(self.pdf_path))
        self.var_meta.set(f"{self.total_pages} стор.  •  {size_mb:.1f} MB")
        self.lbl_total.configure(text=f"/ {self.total_pages}")
        self.var_preview_num.set("1")
        out_default = DEFAULT_SLICES_DIR / f"{self.pdf_path.stem}_jpg"
        self.var_out.set(str(out_default))
        self.var_status.set("Готово. Вкажи номери сторінок і натисни «Експортувати».")
        self._render_preview()

    def _choose_out(self) -> None:
        d = filedialog.askdirectory(title="Обери папку збереження", initialdir=self.var_out.get() or str(DEFAULT_SLICES_DIR))
        if d:
            self.var_out.set(d)

    def _fill_all_pages(self) -> None:
        if self.total_pages > 0:
            self.var_pages.set(f"1-{self.total_pages}")

    def _add_current_page(self) -> None:
        if self.doc is None:
            return
        cur = self.var_pages.get().strip()
        p = str(self.preview_page)
        self.var_pages.set(f"{cur}, {p}" if cur else p)

    def _step_preview(self, delta: int) -> None:
        if self.doc is None:
            return
        new_p = max(1, min(self.total_pages, self.preview_page + delta))
        if new_p != self.preview_page:
            self.preview_page = new_p
            self.var_preview_num.set(str(new_p))
            self._render_preview()

    def _jump_preview(self) -> None:
        if self.doc is None:
            return
        raw = self.var_preview_num.get().strip()
        if raw.isdigit():
            self.preview_page = max(1, min(self.total_pages, int(raw)))
            self.var_preview_num.set(str(self.preview_page))
            self._render_preview()

    def _render_preview_debounced(self) -> None:
        if self.doc is None:
            return
        if self._resize_job:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(120, self._render_preview)

    def _render_preview(self) -> None:
        if self.doc is None:
            return
        cw = max(200, self.canvas.winfo_width() - 16)
        ch = max(200, self.canvas.winfo_height() - 16)
        page = self.doc[self.preview_page - 1]
        scale = min(1.5, cw / max(page.rect.width, 1.0), ch / max(page.rect.height, 1.0))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        self._preview_photo = ImageTk.PhotoImage(img)
        self.canvas.configure(image=self._preview_photo, text="")

    def _start_export(self) -> None:
        if self._busy:
            return
        if self.doc is None or self.pdf_path is None:
            messagebox.showwarning("Немає PDF", "Спочатку обери PDF-файл.")
            return
        try:
            pages = parse_page_spec(self.var_pages.get(), self.total_pages)
        except ValueError as exc:
            messagebox.showwarning("Перевір сторінки", str(exc))
            return

        out_dir = Path(self.var_out.get().strip() or DEFAULT_SLICES_DIR)
        mode = self.var_mode.get()
        max_w = WIDTH_OPTIONS.get(self.var_width.get(), 1600)
        quality = int(self.var_quality.get())

        self._busy = True
        self._cancel_export.clear()
        self.btn_export.configure(state="disabled")
        self.progress.configure(value=0, maximum=len(pages))
        self.var_status.set(f"Експортую {len(pages)} стор.…")

        t = threading.Thread(
            target=self._run_export,
            args=(self.pdf_path, pages, out_dir, mode, max_w, quality),
            daemon=True,
        )
        t.start()

    MAX_EXPORT_PIXELS = 40_000_000

    def _run_export(
        self,
        pdf_path: Path,
        pages: list[int],
        out_dir: Path,
        mode: str,
        max_w: int,
        quality: int,
    ) -> None:
        doc = None
        sub = None
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            doc = fitz.open(str(pdf_path))
            if mode == "jpg":
                for idx, p in enumerate(pages, start=1):
                    if self._cancel_export.is_set():
                        return
                    page = doc[p - 1]
                    scale = min(2.0, max_w / max(page.rect.width, 1.0)) if max_w > 0 else 1.0
                    est_px = (page.rect.width * scale) * (page.rect.height * scale)
                    if est_px > self.MAX_EXPORT_PIXELS:
                        scale *= (self.MAX_EXPORT_PIXELS / est_px) ** 0.5
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
                    pix.save(str(out_dir / f"page_{p:04d}.jpg"), jpg_quality=quality)
                    if not self._cancel_export.is_set():
                        self.root.after(0, self._update_progress, idx, len(pages), f"Збережено page_{p:04d}.jpg ({idx}/{len(pages)})")
                msg = f"Готово! Збережено {len(pages)} JPG у:\n{out_dir}"
            else:
                sub = fitz.open()
                for idx, p in enumerate(pages, start=1):
                    if self._cancel_export.is_set():
                        return
                    sub.insert_pdf(doc, from_page=p - 1, to_page=p - 1)
                    if not self._cancel_export.is_set():
                        self.root.after(0, self._update_progress, idx, len(pages), f"Додаю стор. {p} ({idx}/{len(pages)})")
                label = f"{pages[0]}-{pages[-1]}" if len(pages) > 1 else f"{pages[0]}"
                out_pdf = out_dir / f"{pdf_path.stem}_pp_{label}.pdf"
                sub.save(str(out_pdf), deflate=True, garbage=3)
                mb = out_pdf.stat().st_size / 1e6
                msg = f"Готово! Створено {out_pdf.name} ({mb:.2f} MB)"
            if not self._cancel_export.is_set():
                self.root.after(0, self._finish_export, True, msg)
        except Exception as exc:
            if not self._cancel_export.is_set():
                self.root.after(0, self._finish_export, False, f"Помилка експорту: {exc}")
        finally:
            if sub is not None:
                sub.close()
            if doc is not None:
                doc.close()

    def _update_progress(self, value: int, total: int, text: str) -> None:
        self.progress.configure(value=value, maximum=total)
        self.var_status.set(text)

    def _finish_export(self, ok: bool, msg: str) -> None:
        self._busy = False
        self.btn_export.configure(state="normal")
        self.var_status.set(msg.replace("\n", " "))
        if ok:
            self.lbl_status.configure(foreground=OK_COLOR)
            messagebox.showinfo("Експорт завершено", msg)
            self.lbl_status.configure(foreground=MUTED)
        else:
            messagebox.showerror("Помилка", msg)

    def _open_out_dir(self) -> None:
        out_dir = Path(self.var_out.get().strip() or DEFAULT_SLICES_DIR)
        out_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(out_dir))

    def _on_close(self) -> None:
        self._cancel_export.set()
        if self.doc is not None:
            self.doc.close()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    PdfToImagesApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
