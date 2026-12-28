"""Local assistant for adding a photograph to this Astro site.

Run after installing Pillow:  py -m pip install -r requirements-photo-publisher.txt
Then:                         py photo_publisher.py
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import ExifTags, Image, ImageOps, ImageTk
try:
    from pillow_heif import register_heif_opener
except ImportError:  # JPEG/PNG/WebP remain usable when HEIC support is not installed.
    register_heif_opener = None


# The packaged app lives beside the project files; during normal Python use,
# the source file itself occupies that same location.
ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
ASSET_DIR = ROOT / "assets" / "images"
CONTENT_DIR = ROOT / "src" / "content" / "panoramas"
FULL_DIR = ROOT / "public" / "images" / "full"
DISPLAY_WIDTH = 2000
USER_AGENT = "personal-photo-journal/1.0 (local desktop tool)"
MONTHS_PT = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)

# Paleta "atlas": azul-marinho, papel frio e verde-mar.
INK = "#132A3E"
PAGE = "#E9EFF2"
CARD = "#FFFFFF"
LINE = "#C3D0D8"
MUTED = "#566B7C"
SEA = "#0F6E74"
SEA_DARK = "#0A5358"
TABLE = "#0E1F2E"  # "mesa de luz" atrás da foto
TABLE_TEXT = "#A9BCCB"

if register_heif_opener:
    register_heif_opener()


def quoted(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def slugify(value: str) -> str:
    # Separa os acentos das letras e os descarta: "França" -> "franca".
    value = unicodedata.normalize("NFKD", value)
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = value.lower().strip()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-")


def number(value) -> float:
    return float(value.numerator) / float(value.denominator) if hasattr(value, "numerator") else float(value)


def gps_decimal(values, reference) -> float:
    degrees, minutes, seconds = (number(item) for item in values)
    result = degrees + minutes / 60 + seconds / 3600
    return -result if str(reference).upper() in {"S", "W"} else result


def read_photo_metadata(path: Path) -> dict[str, str]:
    with Image.open(path) as source:
        exif = source.getexif()
        values = {ExifTags.TAGS.get(key, key): value for key, value in exif.items()}
        # With JPEGs from iPhone, Pillow may expose GPSInfo as an integer
        # pointer in the top-level EXIF table. get_ifd resolves that pointer.
        try:
            gps_info = exif.get_ifd(34853)  # GPSInfo EXIF tag
        except (KeyError, TypeError, AttributeError):
            gps_info = values.get("GPSInfo", {})
        if not hasattr(gps_info, "items"):
            gps_info = {}
        gps = {ExifTags.GPSTAGS.get(key, key): value for key, value in gps_info.items()}
        date = str(values.get("DateTimeOriginal") or values.get("DateTime") or "")
        result = {"date": "", "latitude": "", "longitude": ""}
        if date:
            try:
                result["date"] = datetime.strptime(date, "%Y:%m:%d %H:%M:%S").date().isoformat()
            except ValueError:
                pass
        if "GPSLatitude" in gps and "GPSLongitude" in gps:
            result["latitude"] = f"{gps_decimal(gps['GPSLatitude'], gps.get('GPSLatitudeRef', 'N')):.6f}"
            result["longitude"] = f"{gps_decimal(gps['GPSLongitude'], gps.get('GPSLongitudeRef', 'E')):.6f}"
        return result


class Publisher(tk.Tk):
    def __init__(self):
        if sys.platform == "win32":  # texto nítido em telas com escala acima de 100%
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except (AttributeError, OSError):
                pass
        super().__init__()
        self.title("Adicionar foto ao diário do explorador")
        self.scale = max(1.0, self.winfo_fpixels("1i") / 96)
        width = min(self._px(1120), self.winfo_screenwidth() - 40)
        height = min(self._px(780), self.winfo_screenheight() - 90)
        self.geometry(f"{width}x{height}")
        self.minsize(min(self._px(960), width), min(self._px(700), height))
        self.configure(background=PAGE)
        self.source_image = None
        self.source: Path | None = None
        self.preview_image = None
        self.last_entry_paths: list[Path] = []
        self.vars = {name: tk.StringVar() for name in ("title", "title_en", "slug", "date", "country", "country_en", "latitude", "longitude", "alt", "alt_en", "stamp")}
        self._auto_slug = ""
        self.vars["title"].trace_add("write", self._sync_slug_from_title)
        self.date_day = tk.StringVar()
        self.date_month = tk.StringVar()
        self.date_year = tk.StringVar()
        self.vars["date"].trace_add("write", self._sync_date_parts_from_iso)
        self.include_full = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="Escolha uma foto para começar.")
        self._build()

    def _sync_slug_from_title(self, *_):
        # Acompanha o título, a menos que o endereço tenha sido editado à mão.
        if self.vars["slug"].get() in ("", self._auto_slug):
            self._auto_slug = slugify(self.vars["title"].get())
            self.vars["slug"].set(self._auto_slug)

    def _px(self, value: int) -> int:
        return round(value * self.scale)

    def _style(self):
        families = set(tkfont.families(self))
        pick = lambda *names: next((n for n in names if n in families), "TkDefaultFont")
        body = pick("Segoe UI", "Helvetica Neue", "DejaVu Sans")
        display = pick("Georgia", "DejaVu Serif")
        self.font_body = (body, 10)
        self.font_bold = (body, 10, "bold")
        self.font_title = (display, 17)

        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", font=self.font_body, background=PAGE, foreground=INK)
        style.configure("Muted.TLabel", foreground=MUTED)
        style.configure("Section.TLabel", font=(display, 12))
        style.configure("Header.TFrame", background=INK)
        style.configure("Header.TLabel", background=INK, foreground="#FFFFFF", font=self.font_title)
        style.configure("HeaderSub.TLabel", background=INK, foreground=TABLE_TEXT)

        for name in ("TEntry", "TSpinbox", "TCombobox"):
            style.configure(name, fieldbackground=CARD, bordercolor=LINE, lightcolor=LINE, darkcolor=LINE,
                            padding=self._px(5), arrowcolor=INK, arrowsize=self._px(12))
            style.map(name, bordercolor=[("focus", SEA)], lightcolor=[("focus", SEA)],
                      fieldbackground=[("readonly", CARD)],
                      selectbackground=[("readonly", CARD)], selectforeground=[("readonly", INK)])

        pad = (self._px(14), self._px(7))
        style.configure("TButton", padding=pad, background=CARD, bordercolor=LINE, lightcolor=CARD, darkcolor=CARD, focuscolor=SEA)
        style.map("TButton", background=[("disabled", PAGE), ("active", "#DCE6EB")],
                  foreground=[("disabled", "#8A9BA8")], lightcolor=[("disabled", PAGE)], darkcolor=[("disabled", PAGE)])
        style.configure("Primary.TButton", font=self.font_bold, foreground="#FFFFFF", background=SEA,
                        bordercolor=SEA, lightcolor=SEA, darkcolor=SEA, focuscolor="#FFFFFF")
        style.map("Primary.TButton", background=[("active", SEA_DARK)], lightcolor=[("active", SEA_DARK)], darkcolor=[("active", SEA_DARK)])
        style.configure("TCheckbutton", focuscolor=SEA)
        style.map("TCheckbutton", background=[("active", PAGE)], indicatorbackground=[("selected", SEA)], indicatorforeground=[("selected", "#FFFFFF")])

    def _text_box(self, parent, height: int) -> tk.Text:
        box = tk.Text(parent, height=height, width=30, wrap="word", font=self.font_body, undo=True,
                      background=CARD, foreground=INK, insertbackground=INK, relief="flat",
                      padx=self._px(7), pady=self._px(6), highlightthickness=1,
                      highlightbackground=LINE, highlightcolor=SEA)
        # Tab passa para o próximo campo em vez de inserir tabulação.
        box.bind("<Tab>", lambda e: (e.widget.tk_focusNext().focus_set(), "break")[1])
        return box

    def _build(self):
        self._style()
        px = self._px
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Frame(self, style="Header.TFrame", padding=(px(20), px(12)))
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text="Diário do explorador", style="Header.TLabel").pack(side="left")
        ttk.Label(header, text="Nova foto", style="HeaderSub.TLabel").pack(side="left", padx=(px(14), 0), pady=(px(6), 0))

        body = ttk.Frame(self, padding=(px(20), px(16)))
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=2, uniform="body")
        body.columnconfigure(1, weight=3, uniform="body")
        body.rowconfigure(0, weight=1)

        photo = ttk.Frame(body)
        photo.grid(row=0, column=0, sticky="nsew", padx=(0, px(20)))
        photo.columnconfigure(0, weight=1)
        photo.rowconfigure(0, weight=1)
        self.preview = tk.Canvas(photo, width=1, height=1, background=TABLE, highlightthickness=0, cursor="hand2")
        self.preview.grid(row=0, column=0, sticky="nsew")
        self.preview.bind("<Configure>", lambda _: self._draw_preview())
        self.preview.bind("<Button-1>", lambda _: self.choose())
        self.file_label = ttk.Label(photo, text="Nenhum arquivo selecionado", style="Muted.TLabel", width=1)
        self.file_label.grid(row=1, column=0, sticky="ew", pady=(px(8), px(6)))
        ttk.Button(photo, text="Escolher foto…", command=self.choose).grid(row=2, column=0, sticky="ew")

        form = ttk.Frame(body)
        form.grid(row=0, column=1, sticky="nsew")
        form.columnconfigure((0, 1), weight=1, uniform="lang")
        row = 0

        def place(widget, column, span=1, **options):
            gap = (0, px(6)) if column == 0 and span == 1 else ((px(6), 0) if column == 1 else 0)
            widget.grid(row=row, column=column, columnspan=span, padx=gap, **options)

        def label(text, column, span=1):
            place(ttk.Label(form, text=text, style="Muted.TLabel"), column, span, sticky="w", pady=(px(8), px(3)))

        def entry(key, column, span=1):
            place(ttk.Entry(form, textvariable=self.vars[key], width=20, font=self.font_body), column, span, sticky="ew")

        def pair(text_pt, key_pt, text_en, key_en):
            nonlocal row
            label(text_pt, 0)
            label(text_en, 1)
            row += 1
            entry(key_pt, 0)
            entry(key_en, 1)
            row += 1

        def section(text, top):
            nonlocal row
            place(ttk.Label(form, text=text, style="Section.TLabel"), 0, sticky="w", pady=(top, 0))
            row += 1

        section("Texto", 0)
        pair("Título", "title", "Título em inglês", "title_en")
        pair("Descrição da imagem", "alt", "Descrição em inglês", "alt_en")

        label("Comentário", 0)
        label("Comentário em inglês", 1)
        row += 1
        self.comment = self._text_box(form, 3)
        self.comment_en = self._text_box(form, 3)
        place(self.comment, 0, sticky="nsew")
        place(self.comment_en, 1, sticky="nsew")
        form.rowconfigure(row, weight=1)
        row += 1

        section("Lugar e data", px(12))
        ttk.Button(form, text="Buscar país e cidade pelo GPS", command=self.reverse_geocode).grid(
            row=row - 1, column=1, sticky="e", pady=(px(12), 0))
        pair("País", "country", "País em inglês", "country_en")
        label("Carimbo do país (opcional)", 0, 2)
        row += 1
        stamps = sorted(path.name for path in (ROOT / "assets" / "Stamps" / "countries" / "web").glob("*.svg"))
        place(ttk.Combobox(form, textvariable=self.vars["stamp"], values=stamps, state="readonly"), 0, 2, sticky="ew")
        row += 1
        pair("Latitude", "latitude", "Longitude", "longitude")
        label("Data", 0, 2)
        row += 1
        self._build_date_input(form, row)
        row += 1
        label("Endereço da página (slug)", 0, 2)
        row += 1
        entry("slug", 0)
        place(ttk.Checkbutton(form, text="Criar também WebP em resolução total", variable=self.include_full), 1, sticky="w")

        footer = ttk.Frame(self, padding=(px(20), 0, px(20), px(14)))
        footer.grid(row=2, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)
        ttk.Separator(footer).grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, px(12)))
        status = ttk.Label(footer, textvariable=self.status, style="Muted.TLabel", width=1)
        status.grid(row=1, column=0, sticky="ew", padx=(0, px(12)))
        status.bind("<Configure>", lambda e: e.widget.configure(wraplength=e.width))
        ttk.Button(footer, text="Preparar no projeto", style="Primary.TButton", command=self.publish).grid(row=1, column=1, padx=(0, px(8)))
        self.github_button = ttk.Button(footer, text="Publicar no GitHub", command=self.publish_to_github, state="disabled")
        self.github_button.grid(row=1, column=2)

    def _build_date_input(self, parent, row: int):
        frame = ttk.Frame(parent)
        frame.grid(row=row, column=0, columnspan=2, sticky="w")
        year_limit = datetime.now().year + 1
        day = ttk.Spinbox(frame, from_=1, to=31, width=4, textvariable=self.date_day, font=self.font_body)
        month = ttk.Combobox(frame, values=MONTHS_PT, width=11, textvariable=self.date_month, state="readonly", font=self.font_body)
        year = ttk.Spinbox(frame, from_=1900, to=year_limit, width=6, textvariable=self.date_year, font=self.font_body)
        day.grid(row=0, column=0)
        ttk.Label(frame, text="de").grid(row=0, column=1, padx=self._px(6))
        month.grid(row=0, column=2)
        ttk.Label(frame, text="de").grid(row=0, column=3, padx=self._px(6))
        year.grid(row=0, column=4)
        ttk.Button(frame, text="Hoje", command=self._set_today).grid(row=0, column=5, padx=(self._px(10), 0))
        for control in (day, month, year):
            control.bind("<FocusOut>", self._sync_iso_from_date_parts)
            control.bind("<Return>", self._sync_iso_from_date_parts)
        month.bind("<<ComboboxSelected>>", self._sync_iso_from_date_parts)

    def _set_today(self):
        today = datetime.now().date()
        self.vars["date"].set(today.isoformat())

    def _sync_date_parts_from_iso(self, *_):
        value = self.vars["date"].get().strip()
        try:
            date = datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            return
        self.date_day.set(str(date.day))
        self.date_month.set(MONTHS_PT[date.month - 1])
        self.date_year.set(str(date.year))

    def _sync_iso_from_date_parts(self, *_):
        try:
            self._date_from_parts()
        except ValueError:
            # Keep partial typing intact; publish will explain invalid dates.
            pass

    def _date_from_parts(self) -> str:
        day, month, year = self.date_day.get().strip(), self.date_month.get().strip(), self.date_year.get().strip()
        if not any((day, month, year)):
            return ""
        if not all((day, month, year)):
            raise ValueError("Complete dia, mês e ano da data.")
        if month not in MONTHS_PT:
            raise ValueError("Escolha um mês válido.")
        try:
            value = datetime(int(year), MONTHS_PT.index(month) + 1, int(day)).date().isoformat()
        except ValueError as error:
            raise ValueError("Informe uma data válida.") from error
        self.vars["date"].set(value)
        return value

    def choose(self):
        name = filedialog.askopenfilename(filetypes=[("Fotos", "*.jpg *.jpeg *.png *.webp *.heic *.heif *.JPG *.JPEG *.PNG *.WEBP *.HEIC *.HEIF"), ("Todos", "*.*")])
        if not name:
            return
        self.source = Path(name)
        try:
            metadata = read_photo_metadata(self.source)
            for key, value in metadata.items():
                if value:
                    self.vars[key].set(value)
            stem = self.source.stem.replace("_", " ").replace("-", " ")
            self.vars["slug"].set("")  # será preenchido a partir do título
            self.vars["title"].set(stem.title())
            self.vars["alt"].set(f"Fotografia: {stem}")
            self._show_preview()
            self.file_label.config(text=self.source.name)
            self.status.set("EXIF lido. Revise os campos antes de publicar.")
        except Exception as error:
            messagebox.showerror("Não foi possível abrir a foto", str(error))

    def _show_preview(self):
        with Image.open(self.source) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((1600, 1600))
            self.source_image = image
        self._draw_preview()

    def _draw_preview(self):
        canvas = self.preview
        width, height = canvas.winfo_width(), canvas.winfo_height()
        canvas.delete("all")
        if self.source_image is None:
            canvas.create_text(width / 2, height / 2, text="Clique para escolher uma foto",
                               fill=TABLE_TEXT, font=self.font_body, width=max(width - 30, 1), justify="center")
            return
        margin = self._px(14)
        image = self.source_image.copy()
        image.thumbnail((max(width - 2 * margin, 1), max(height - 2 * margin, 1)))
        self.preview_image = ImageTk.PhotoImage(image)
        canvas.create_image(width / 2, height / 2, image=self.preview_image)

    def reverse_geocode(self):
        try:
            lat, lon = float(self.vars["latitude"].get()), float(self.vars["longitude"].get())
        except ValueError:
            messagebox.showwarning("GPS ausente", "Informe latitude e longitude, ou escolha uma foto que tenha GPS no EXIF.")
            return
        self.status.set("Consultando OpenStreetMap…")
        threading.Thread(target=self._geocode_request, args=(lat, lon), daemon=True).start()

    def _geocode_request(self, lat: float, lon: float):
        try:
            query = urllib.parse.urlencode({"format": "jsonv2", "lat": lat, "lon": lon, "zoom": 10, "addressdetails": 1})
            request = urllib.request.Request(f"https://nominatim.openstreetmap.org/reverse?{query}", headers={"User-Agent": USER_AGENT, "Accept-Language": "pt"})
            with urllib.request.urlopen(request, timeout=15) as response:
                address = json.load(response).get("address", {})
            country = address.get("country", "")
            city = address.get("city") or address.get("town") or address.get("village") or ""
            self.after(0, lambda: self._apply_place(country, city))
        except Exception as error:
            message = f"Não foi possível consultar o local: {error}"
            self.after(0, lambda: self.status.set(message))

    def _apply_place(self, country: str, city: str):
        if country:
            self.vars["country"].set(country)
        if city and not self.vars["title"].get().strip():
            self.vars["title"].set(city)
        self.status.set(f"Sugestão encontrada: {city + ', ' if city else ''}{country}. Você pode editar tudo.")

    def publish(self):
        if not self.source:
            messagebox.showwarning("Falta uma foto", "Escolha uma foto primeiro.")
            return
        values = {key: var.get().strip() for key, var in self.vars.items()}
        values["slug"] = slugify(values["slug"])
        try:
            values["date"] = self._date_from_parts()
        except ValueError as error:
            messagebox.showwarning("Data inválida", str(error))
            return
        if not all(values[key] for key in ("title", "title_en", "slug", "date", "country", "country_en", "alt", "alt_en")):
            messagebox.showwarning("Campos obrigatórios", "Preencha os campos em PT-BR e inglês, além de slug, data e país.")
            return
        try:
            datetime.strptime(values["date"], "%Y-%m-%d")
            lat = float(values["latitude"]) if values["latitude"] else None
            lon = float(values["longitude"]) if values["longitude"] else None
            if lat is None or lon is None:
                raise ValueError("Preencha latitude e longitude para posicionar a entrada no atlas.")
            self._write_entry(values, lat, lon)
        except Exception as error:
            messagebox.showerror("Não foi possível publicar", str(error))

    def _write_entry(self, values: dict[str, str], lat: float | None, lon: float | None):
        ASSET_DIR.mkdir(parents=True, exist_ok=True)
        CONTENT_DIR.mkdir(parents=True, exist_ok=True)
        FULL_DIR.mkdir(parents=True, exist_ok=True)
        image_path = ASSET_DIR / f"{values['slug']}.webp"
        entry_path = CONTENT_DIR / f"{values['slug']}.md"
        full_path = FULL_DIR / f"{values['slug']}.webp"
        if entry_path.exists() or image_path.exists():
            raise FileExistsError(f"Já existe uma entrada ou imagem com o slug “{values['slug']}”.")
        with Image.open(self.source) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            original_width, original_height = image.size
            display = image.copy()
            if display.width > DISPLAY_WIDTH:
                display.thumbnail((DISPLAY_WIDTH, 100000))
            display.save(image_path, "WEBP", quality=88, method=6)
            full_block = ""
            if self.include_full.get():
                image.save(full_path, "WEBP", quality=92, method=6)
                full_block = f"full:\n  src: /images/full/{values['slug']}.webp\n  width: {original_width}\n  height: {original_height}\n"
        coordinates = "" if lat is None else f"latitude: {lat}\nlongitude: {lon}\n"
        comment = self.comment.get("1.0", "end-1c").strip()
        comment_en = self.comment_en.get("1.0", "end-1c").strip()
        markdown = f"---\ntitle: {quoted(values['title'])}\ntitleEn: {quoted(values['title_en'])}\ncountry: {quoted(values['country'])}\ncountryEn: {quoted(values['country_en'])}\ndate: {quoted(values['date'])}\n{coordinates}image: ../../../assets/images/{values['slug']}.webp\n{full_block}alt: {quoted(values['alt'])}\naltEn: {quoted(values['alt_en'])}\n"
        if values["stamp"]:
            markdown += f"stamp: {quoted(values['stamp'])}\n"
        if comment_en:
            markdown += f"noteEn: {quoted(comment_en)}\n"
        markdown += "---\n"
        if comment:
            markdown += f"\n{comment}\n"
        entry_path.write_text(markdown, encoding="utf-8")
        self.last_entry_paths = [image_path, entry_path]
        if values["stamp"]:
            self.last_entry_paths.append(ROOT / "assets" / "Stamps" / "countries" / "web" / values["stamp"])
        if self.include_full.get():
            self.last_entry_paths.append(full_path)
        self.github_button.state(["!disabled"])
        self.status.set(f"Pronto: {entry_path.relative_to(ROOT)} e {image_path.relative_to(ROOT)}")
        messagebox.showinfo("Foto adicionada", "Os arquivos foram criados. Clique em ‘Publicar no GitHub’ para enviar o diário ao site.")

    def publish_to_github(self):
        if not self.last_entry_paths:
            messagebox.showwarning("Nenhuma entrada nova", "Primeiro prepare uma foto neste programa. Depois ela poderá ser enviada ao GitHub.")
            return
        self.github_button.state(["disabled"])
        self.status.set("Enviando a entrada ao GitHub…")
        threading.Thread(target=self._git_publish, daemon=True).start()

    def _git_publish(self):
        safe_root = f"safe.directory={ROOT.as_posix()}"
        base = ["git", "-c", safe_root]
        relative_paths = [str(path.relative_to(ROOT)) for path in self.last_entry_paths]
        title = self.vars["title"].get().strip() or "nova entrada"
        try:
            subprocess.run(base + ["add", "--", *relative_paths], cwd=ROOT, check=True, capture_output=True, text=True)
            staged = subprocess.run(base + ["diff", "--cached", "--quiet"], cwd=ROOT, capture_output=True, text=True)
            if staged.returncode == 0:
                raise RuntimeError("Não há arquivos novos para enviar.")
            if staged.returncode != 1:
                raise RuntimeError(staged.stderr.strip() or "Não foi possível conferir os arquivos preparados.")
            subprocess.run(base + ["commit", "-m", f"Adiciona {title}"], cwd=ROOT, check=True, capture_output=True, text=True)
            subprocess.run(base + ["push"], cwd=ROOT, check=True, capture_output=True, text=True)
        except (OSError, subprocess.CalledProcessError, RuntimeError) as error:
            details = error.stderr.strip() if isinstance(error, subprocess.CalledProcessError) else str(error)
            self.after(0, lambda: self._git_finished(False, details))
            return
        self.after(0, lambda: self._git_finished(True, ""))

    def _git_finished(self, success: bool, details: str):
        self.github_button.state(["!disabled"])
        if success:
            self.status.set("Enviado ao GitHub. O Pages atualizará em alguns minutos.")
            messagebox.showinfo("Publicado", "A entrada foi enviada ao GitHub. O site será atualizado automaticamente em alguns minutos.")
        else:
            self.status.set("Não foi possível enviar ao GitHub.")
            messagebox.showerror("Falha ao publicar no GitHub", details or "Confira sua conexão e autenticação do GitHub.")


if __name__ == "__main__":
    Publisher().mainloop()
