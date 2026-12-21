import contextlib
import io
import logging
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from typing import Callable
from tkinter import filedialog, messagebox, simpledialog, ttk

from config import SUHU_INKUBATOR_MAKS, SUHU_INKUBATOR_MIN, Tape, Tempe
from cuaca import cari_lokasi, deteksi_lokasi_ip, label_lokasi, suhu_di
from exceptions import CuacaGagalError, EksporGagalError, InputTidakValidError
from exporter import simpan_semua
from ilustrasi import gambar_ilustrasi
from komponen_ui import Kartu, TombolBulat
from models.kedelai import Kedelai
from models.mesin_inkubator import MesinInkubator
from models.singkong import Singkong
from grafik import GrafikPH
from perbandingan import Skenario, bandingkan

# Palet: netral hangat + satu aksen hijau (warna tempe/daun pisang).
# Warna status hanya dipakai untuk menandai status bahan.
BG = "#F6F4EF"
PANEL = "#FFFFFF"
GARIS = "#DAD6CC"
TEKS = "#1F2421"
TEKS_LEMAH = "#5C635E"
AKSEN = "#2F6B4F"
AKSEN_HOVER = "#255640"
AKSEN_LEMBUT = "#E4EEE8"
AKSEN_LEMBUT_HOVER = "#D3E3DA"
MERAH = "#B3261E"
MERAH_LEMBUT = "#FBEAE9"

WARNA_STATUS = {
    "MENTAH": TEKS_LEMAH,
    "FERMENTASI": "#8A5A00",
    "MATANG": AKSEN,
    "BUSUK": MERAH,
}

FONT = "Segoe UI"

# Mode realtime: 1 jam simulasi = 1 jam nyata. Kecilkan angka ini untuk uji cepat.
DETIK_PER_JAM = 3600

# Singkong butuh wadah kedap udara, kedelai butuh udara. Wadah yang salah langsung
# membuat model menandai BUSUK, jadi GUI mengaturnya otomatis dari pilihan bahan.
BAHAN = {
    "singkong": {
        "kelas": Singkong,
        "label": "Singkong",
        "hasil": "Tape",
        "kedap_udara": True,
        "wadah": "Wadah kedap udara (anaerob)",
    },
    "kedelai": {
        "kelas": Kedelai,
        "label": "Kedelai",
        "hasil": "Tempe",
        "kedap_udara": False,
        "wadah": "Wadah berlubang, butuh udara (aerob)",
    },
}

LABEL_STATUS = {
    "MENTAH": "Mentah",
    "FERMENTASI": "Fermentasi",
    "MATANG": "Matang",
    "BUSUK": "Busuk",
}

# Warna segmen garis waktu animasi per status
WARNA_SEGMEN = {"MENTAH": "#B9B4A8", "FERMENTASI": "#E0A93A", "MATANG": AKSEN, "BUSUK": MERAH}
INTERVAL_ANIM_MS = 300


def hari_dari_jam(jam):
    return jam // 24


@dataclass(frozen=True)
class Cuaca:
    lokasi: dict
    suhu: float
    dari_ip: bool

    @classmethod
    def ambil(cls, cari: Callable[[], dict], dari_ip: bool):
        lokasi = cari()
        suhu = suhu_di(lokasi)
        if not SUHU_INKUBATOR_MIN <= suhu <= SUHU_INKUBATOR_MAKS:
            raise CuacaGagalError(f"Suhu {suhu:g} °C di luar rentang inkubator.")
        return cls(lokasi, suhu, dari_ip)


@dataclass
class Field:
    kotak: Kartu
    entry: tk.Entry
    pesan: tk.Label
    bantuan: str


class AplikasiFermentasi(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Monitor Fermentasi")
        self.geometry("1040x920")
        self.minsize(900, 860)
        self.configure(bg=BG)

        self.mesin: MesinInkubator | None = None
        self.kunci_bahan = "singkong"
        self.suhu_dipakai = 0.0
        self.jam_target = 0

        self.realtime_aktif = False
        self._id_tik: str | None = None
        self._batas_waktu = 0.0

        # Hasil perbandingan terakhir. Dihapus saat Simulasi atau Realtime baru dijalankan.
        self._banding = None
        self._kunci_banding: str | None = None

        # Suhu dari API disimpan terpisah supaya angka di input manual tidak tertimpa.
        self._cuaca: Cuaca | None = None
        self.var_menit = tk.StringVar(value="15")
        self._id_cuaca = None
        self._versi_lokasi = 0
        self._hasil_cuaca: Cuaca | str
        self._thread_cuaca: threading.Thread | None = None

        self.var_bahan = tk.StringVar(value="singkong")
        self.var_berat = tk.StringVar(value="0.3")
        self.var_suhu = tk.StringVar(value="30")
        self.var_jam = tk.StringVar(value="48")
        self.var_interval = tk.StringVar(value="1")
        self.interval_tabel = 1
        self.var_mode_suhu = tk.StringVar(value="manual")
        self.var_kota = tk.StringVar()

        # Animasi proses: jalan otomatis dari awal sampai akhir saat Simulasi ditekan
        self.frame_anim = 0          # posisi di riwayat (indeks jam)
        self.tick_anim = 0           # penghitung frame untuk gerak ilustrasi
        self._id_anim: str | None = None
        self.anim_berjalan = False

        self._atur_gaya_tabel()
        self._bangun_header()

        isi = tk.Frame(self, bg=BG)
        isi.pack(fill="both", expand=True, padx=24, pady=(0, 24))
        isi.columnconfigure(1, weight=1)
        isi.rowconfigure(0, weight=1)
        # Daftar area yang bisa digulir dengan roda mouse; dipakai satu handler saja
        self._kanvas_gulir: list[tk.Canvas] = []
        self._bangun_form(isi)
        self._bangun_hasil(isi)
        self.bind_all("<MouseWheel>", self._gulir_roda)

        self._pilih_bahan("singkong")
        self._pilih_mode_suhu("manual")
        self._perbarui_tombol_jalan()

        self.var_kota.trace_add("write", lambda *_: self._kota_berubah())
        self.var_menit.trace_add("write", lambda *_: self._jadwal_cuaca())
        self.bind("<Return>", lambda _e: self.jalankan_simulasi())
        self.protocol("WM_DELETE_WINDOW", self._tutup)

    # Bagian tampilan

    def _atur_gaya_tabel(self):
        gaya = ttk.Style(self)
        gaya.theme_use("clam")
        gaya.configure(
            "Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEKS,
            rowheight=26, font=(FONT, 10), borderwidth=0,
        )
        gaya.configure(
            "Treeview.Heading", background=BG, foreground=TEKS_LEMAH,
            font=(FONT, 9, "bold"), relief="flat", borderwidth=0,
        )
        gaya.map("Treeview", background=[("selected", AKSEN_LEMBUT)], foreground=[("selected", TEKS)])
        gaya.configure("Vertical.TScrollbar", background=BG, troughcolor=PANEL, borderwidth=0, arrowsize=12)

    def _bangun_header(self):
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=24, pady=(20, 16))
        tk.Label(header, text="Simulasi Fermentasi", bg=BG, fg=TEKS, font=(FONT, 18, "bold")).pack(anchor="w")
        tk.Label(
            header,
            text="Pilih bahan, atur berat dan suhu inkubator, lalu lihat perubahan pH per jam.",
            bg=BG, fg=TEKS_LEMAH, font=(FONT, 10),
        ).pack(anchor="w", pady=(2, 0))

    def _kartu(self, induk, **opsi):
        return Kartu(induk, latar=BG, warna=PANEL, garis=GARIS, **opsi)

    def _tombol_utama(self, induk, teks, perintah, **opsi):
        return TombolBulat(
            induk, teks, perintah, latar=PANEL, warna=AKSEN, warna_teks="#FFFFFF",
            warna_hover=AKSEN_HOVER, **opsi,
        )

    def _tombol_lembut(self, induk, teks, perintah, **opsi):
        return TombolBulat(
            induk, teks, perintah, latar=PANEL, warna=AKSEN_LEMBUT, warna_teks=AKSEN,
            warna_hover=AKSEN_LEMBUT_HOVER, **opsi,
        )

    def _judul(self, induk, teks):
        tk.Label(induk, text=teks, bg=PANEL, fg=TEKS, font=(FONT, 10, "bold")).pack(anchor="w")

    def _label_pesan(self, induk):
        pesan = tk.Label(
            induk, bg=PANEL, fg=TEKS_LEMAH, font=(FONT, 9), anchor="w", justify="left", wraplength=270,
        )
        pesan.pack(fill="x", pady=(4, 10))
        return pesan

    def _kotak_input(self, induk, var, satuan=None):
        kotak = Kartu(induk, latar=PANEL, warna=PANEL, garis=GARIS, padx=8, pady=4)
        entry = tk.Entry(
            kotak.isi, textvariable=var, font=(FONT, 11), relief="flat", bd=0,
            bg=PANEL, fg=TEKS, insertbackground=TEKS,
        )
        entry.pack(side="left", fill="x", expand=True, padx=(2, 0), pady=4)
        if satuan:
            tk.Label(kotak.isi, text=satuan, bg=PANEL, fg=TEKS_LEMAH, font=(FONT, 10)).pack(side="right", padx=(0, 4))
        entry.bind("<FocusIn>", lambda _e: kotak.atur_garis(AKSEN))
        entry.bind("<FocusOut>", lambda _e: kotak.atur_garis(GARIS))
        return kotak, entry

    def _field(self, induk, judul, satuan, var, bantuan):
        self._judul(induk, judul)
        kotak, entry = self._kotak_input(induk, var, satuan)
        kotak.pack(fill="x", pady=(6, 0))
        field = Field(kotak, entry, self._label_pesan(induk), bantuan)
        self._tandai(field)
        return field

    def _pilihan(self, induk, opsi, perintah, font):
        # Deretan tombol yang hanya satu boleh aktif, seperti radio button.
        baris = tk.Frame(induk, bg=PANEL)
        baris.columnconfigure(tuple(range(len(opsi))), weight=1, uniform="pilihan")
        tombol = {}
        for i, (kunci, teks) in enumerate(opsi):
            t = TombolBulat(
                baris, teks, lambda k=kunci: perintah(k), latar=PANEL,
                warna=PANEL, warna_teks=TEKS, garis=GARIS, font=font, pady=6,
            )
            t.grid(row=0, column=i, sticky="nsew", padx=(0, 6) if i < len(opsi) - 1 else 0)
            tombol[kunci] = t
        return baris, tombol

    def _bangun_form(self, induk):
        # Form dibungkus area yang bisa digulir, supaya tombol dan teks di bawah tidak terpotong
        kartu = self._kartu(induk)
        kartu.grid(row=0, column=0, sticky="ns", padx=(0, 16))

        kanvas_form = tk.Canvas(kartu.isi, bg=PANEL, highlightthickness=0, width=300)
        gulir = ttk.Scrollbar(kartu.isi, orient="vertical", command=kanvas_form.yview)
        kanvas_form.configure(yscrollcommand=gulir.set)
        gulir.pack(side="right", fill="y")
        kanvas_form.pack(side="left", fill="both", expand=True)

        form = tk.Frame(kanvas_form, bg=PANEL, padx=20, pady=20)
        jendela = kanvas_form.create_window((0, 0), window=form, anchor="nw")
        form.bind("<Configure>", lambda _e: kanvas_form.configure(scrollregion=kanvas_form.bbox("all")))
        kanvas_form.bind("<Configure>", lambda e: kanvas_form.itemconfigure(jendela, width=e.width))
        self._kanvas_gulir.append(kanvas_form)

        self._judul(form, "Bahan")
        opsi_bahan = [(k, f"{b['label']}\n({b['hasil']})") for k, b in BAHAN.items()]
        baris, self.tombol_bahan = self._pilihan(form, opsi_bahan, self._pilih_bahan, (FONT, 10, "bold"))
        baris.pack(fill="x", pady=(6, 0))
        self.label_wadah = tk.Label(form, bg=PANEL, fg=TEKS_LEMAH, font=(FONT, 9), anchor="w")
        self.label_wadah.pack(fill="x", pady=(6, 14))

        self.field_berat = self._field(form, "Berat bahan", "kg", self.var_berat, "Lebih dari 0.")
        self._bangun_field_suhu(form)
        self.field_jam = self._field(form, "Lama inkubasi", "jam", self.var_jam, "Bilangan bulat, lebih dari 0.")
        self.field_interval = self._field(
            form, "Tabel tiap", "jam", self.var_interval,
            "Tampilkan baris tiap N jam. Isi 1 untuk semua jam. Animasi juga melompat sesuai nilai ini.",
        )

        # Simulasi menghitung semua jam sekaligus; Realtime maju satu jam tiap satu jam nyata.
        baris_jalan = tk.Frame(form, bg=PANEL)
        baris_jalan.pack(fill="x", pady=(8, 8))
        baris_jalan.columnconfigure((0, 1), weight=1, uniform="jalan")
        self.tombol_simulasi = self._tombol_utama(baris_jalan, "Simulasi", self.jalankan_simulasi, pady=10)
        self.tombol_simulasi.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.tombol_realtime = TombolBulat(
            baris_jalan, "Realtime", self.mulai_atau_hentikan_realtime, latar=PANEL,
            warna=PANEL, warna_teks=AKSEN, warna_hover=AKSEN_LEMBUT, garis=AKSEN, pady=10,
        )
        self.tombol_realtime.grid(row=0, column=1, sticky="nsew")

        self.tombol_banding = self._tombol_lembut(form, "Bandingkan dengan suhu lain", self.bandingkan)
        self.tombol_banding.pack(fill="x", pady=(0, 8))

        self.tombol_simpan = self._tombol_lembut(form, "Simpan hasil (CSV, JSON, TXT)", self.simpan)
        self.tombol_simpan.pack(fill="x")

    def _gulir_roda(self, e):
        # Gulir area yang sedang ditunjuk mouse saja, bukan semua area sekaligus
        ditunjuk = self.winfo_containing(e.x_root, e.y_root)
        if ditunjuk is None:
            return
        for kanvas in self._kanvas_gulir:
            induk = str(kanvas)
            if str(ditunjuk) == induk or str(ditunjuk).startswith(induk + "."):
                kanvas.yview_scroll(int(-e.delta / 120), "units")
                return

    def _bangun_field_suhu(self, induk):
        self._judul(induk, "Suhu lingkungan")
        opsi_mode = [("manual", "Isi manual"), ("cuaca", "Dari cuaca kota")]
        baris, self.tombol_mode_suhu = self._pilihan(induk, opsi_mode, self._pilih_mode_suhu, (FONT, 9))
        baris.pack(fill="x", pady=(6, 6))

        # Satu slot, dua isi: kotak suhu (manual) atau kotak kota + tombol (cuaca).
        slot = tk.Frame(induk, bg=PANEL)
        slot.pack(fill="x")

        kotak_suhu, entry_suhu = self._kotak_input(slot, self.var_suhu, "°C")
        self.baris_manual = kotak_suhu

        self.baris_cuaca = tk.Frame(slot, bg=PANEL)
        baris_kota = tk.Frame(self.baris_cuaca, bg=PANEL)
        baris_kota.pack(fill="x")
        kotak_kota, entry_kota = self._kotak_input(baris_kota, self.var_kota)
        kotak_kota.pack(side="left", fill="x", expand=True)
        placeholder = tk.Label(
            entry_kota, text="Kota/Kabupaten", font=entry_kota["font"],
            bg=PANEL, fg=TEKS_LEMAH, cursor="xterm", bd=0, padx=0, pady=0,
        )

        def tampilkan_placeholder(*_):
            if self.var_kota.get() or entry_kota.focus_get() == entry_kota:
                placeholder.place_forget()
            else:
                placeholder.place(x=2, rely=0.5, anchor="w")

        placeholder.bind("<Button-1>", lambda _: entry_kota.focus_set())
        entry_kota.bind("<FocusIn>", lambda _: placeholder.place_forget(), add="+")
        entry_kota.bind("<FocusOut>", tampilkan_placeholder, add="+")
        self.var_kota.trace_add("write", tampilkan_placeholder)
        tampilkan_placeholder()
        self.tombol_ambil = self._tombol_lembut(
            baris_kota, "Ambil suhu", self.ambil_cuaca_kota, font=(FONT, 9, "bold"), lebar=96,
        )
        self.tombol_ambil.pack(side="right", fill="y", padx=(6, 0))
        entry_kota.bind("<Return>", lambda _e: (self.ambil_cuaca_kota(), "break")[1])

        # Hanya jalan saat diklik, karena IP user dikirim ke layanan lokasi.
        self.tombol_ip = tk.Button(
            self.baris_cuaca, text="Pakai lokasi perangkat (dari IP)", command=self.ambil_cuaca_ip,
            bg=PANEL, fg=AKSEN, activebackground=PANEL, activeforeground=AKSEN_HOVER,
            disabledforeground=TombolBulat.TEKS_NONAKTIF, font=(FONT, 9, "underline"),
            relief="flat", bd=0, padx=0, pady=2, cursor="hand2",
        )
        self.tombol_ip.pack(anchor="w", pady=(6, 0))
        self.field_menit = self._field(
            self.baris_cuaca, "Perbarui suhu setiap", "menit", self.var_menit,
            "Pembaruan dimulai setelah suhu pertama diterima.",
        )

        # Kedua kotak berbagi satu label pesan di bawah slot.
        pesan = self._label_pesan(induk)
        self.field_suhu = Field(
            kotak_suhu, entry_suhu, pesan,
            f"Rentang {SUHU_INKUBATOR_MIN:g}–{SUHU_INKUBATOR_MAKS:g} °C.",
        )
        self.field_kota = Field(
            kotak_kota, entry_kota, pesan,
            "Ketik nama kota lalu tekan Ambil suhu, atau pakai lokasi perangkat. Butuh internet.",
        )

    def _bangun_hasil(self, induk):
        # Panel kanan dibungkus area yang bisa digulir, supaya semua kartu tetap bisa dilihat
        luar = tk.Frame(induk, bg=BG)
        luar.grid(row=0, column=1, sticky="nsew")
        luar.columnconfigure(0, weight=1)
        luar.rowconfigure(0, weight=1)

        kanvas_kanan = tk.Canvas(luar, bg=BG, highlightthickness=0)
        gulir_kanan = ttk.Scrollbar(luar, orient="vertical", command=kanvas_kanan.yview)
        kanvas_kanan.configure(yscrollcommand=gulir_kanan.set)
        kanvas_kanan.grid(row=0, column=0, sticky="nsew")
        gulir_kanan.grid(row=0, column=1, sticky="ns")

        kanan = tk.Frame(kanvas_kanan, bg=BG)
        jendela_kanan = kanvas_kanan.create_window((0, 0), window=kanan, anchor="nw")
        kanan.bind("<Configure>", lambda _e: kanvas_kanan.configure(scrollregion=kanvas_kanan.bbox("all")))
        kanvas_kanan.bind("<Configure>", lambda e: kanvas_kanan.itemconfigure(jendela_kanan, width=e.width))
        self._kanvas_gulir.append(kanvas_kanan)
        kanan.columnconfigure(0, weight=1)

        # Baris 0: ringkasan status, pH, dan jam
        ringkas = self._kartu(kanan, padx=6, pady=6)
        ringkas.grid(row=0, column=0, sticky="ew")
        self.nilai = {}
        self.sel_biasa = []
        for i, (kunci, judul) in enumerate([("status", "Status"), ("ph", "pH"), ("jam", "Jam")]):
            sel = tk.Frame(ringkas.isi, bg=PANEL)
            sel.grid(row=0, column=i, sticky="w", padx=14, pady=(8, 8))
            self.sel_biasa.append(sel)
            tk.Label(sel, text=judul, bg=PANEL, fg=TEKS_LEMAH, font=(FONT, 9)).pack(anchor="w")
            self.nilai[kunci] = tk.Label(sel, text="–", bg=PANEL, fg=TEKS, font=(FONT, 16, "bold"))
            self.nilai[kunci].pack(anchor="w")
            ringkas.isi.columnconfigure(i, weight=1)
        tk.Frame(ringkas.isi, bg=GARIS, height=1).grid(row=1, column=0, columnspan=4, sticky="ew", padx=8)
        # Menjelaskan asal angka di atas: hasil akhir simulasi, atau posisi realtime saat ini.
        self.label_mode = tk.Label(
            ringkas.isi, text="Belum dijalankan.", bg=PANEL, fg=TEKS_LEMAH, font=(FONT, 9), anchor="w",
        )
        self.label_mode.grid(row=2, column=0, columnspan=4, sticky="ew", padx=14, pady=(6, 4))

        # Mode perbandingan: ringkasan dua suhu berdampingan, kiri dan kanan, di tempat ringkasan biasa
        self.ringkas_banding = tk.Frame(ringkas.isi, bg=PANEL)
        self.ringkas_banding.grid(row=0, column=0, columnspan=4, sticky="ew", padx=14, pady=(8, 8))
        self.ringkas_banding.columnconfigure((0, 1), weight=1, uniform="banding")
        self.nilai_banding = {}
        for kolom, huruf in enumerate(("a", "b")):
            blok = tk.Frame(self.ringkas_banding, bg=PANEL)
            blok.grid(row=0, column=kolom, sticky="nw", padx=(0, 24) if kolom == 0 else (0, 0))
            nama = tk.Label(blok, text="–", bg=PANEL, fg=TEKS, font=(FONT, 11, "bold"))
            nama.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
            isi = {"nama": nama}
            for j, (kunci, judul) in enumerate([("status", "Status"), ("ph", "pH"), ("matang", "Matang")]):
                tk.Label(blok, text=judul, bg=PANEL, fg=TEKS_LEMAH, font=(FONT, 9)).grid(
                    row=1, column=j, sticky="w", padx=(0, 18))
                isi[kunci] = tk.Label(blok, text="–", bg=PANEL, fg=TEKS, font=(FONT, 12, "bold"))
                isi[kunci].grid(row=2, column=j, sticky="w", padx=(0, 18))
            self.nilai_banding[huruf] = isi
        self.ringkas_banding.grid_remove()

        # Baris 1: grafik pH per jam (satu seri, atau dua seri saat perbandingan)
        grafik_kartu = self._kartu(kanan, padx=10, pady=10)
        grafik_kartu.grid(row=1, column=0, sticky="ew", pady=(16, 0))
        self.judul_grafik = tk.Label(grafik_kartu.isi, text="Grafik pH per jam", bg=PANEL, fg=TEKS,
                                     font=(FONT, 10, "bold"))
        self.judul_grafik.pack(anchor="w", padx=6)
        self.grafik_biasa = tk.Frame(grafik_kartu.isi, bg=PANEL)
        self.grafik_biasa.pack(fill="x", pady=(8, 0))
        self.grafik = GrafikPH(self.grafik_biasa, lebar=520, tinggi=200, bg=PANEL)
        self.grafik.pack(fill="x")

        # Mode perbandingan: dua grafik terpisah, satu per suhu, supaya garisnya tidak saling menutupi
        self.grafik_banding = tk.Frame(grafik_kartu.isi, bg=PANEL)
        self.grafik_banding.columnconfigure((0, 1), weight=1)
        self.grafik_a = GrafikPH(self.grafik_banding, lebar=260, tinggi=200, bg=PANEL)
        self.grafik_a.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self.grafik_b = GrafikPH(self.grafik_banding, lebar=260, tinggi=200, bg=PANEL)
        self.grafik_b.grid(row=0, column=1, sticky="ew", padx=(8, 0))

        # Baris 2: animasi proses
        anim = self._kartu(kanan, padx=10, pady=10)
        anim.grid(row=2, column=0, sticky="ew", pady=(16, 0))
        self.judul_anim = tk.Label(anim.isi, text="Animasi proses", bg=PANEL, fg=TEKS,
                                   font=(FONT, 10, "bold"))
        self.judul_anim.pack(anchor="w", padx=6)

        # Dua tampilan animasi: biasa (satu bahan) dan perbandingan (dua jalur berdampingan)
        self.anim_biasa = tk.Frame(anim.isi, bg=PANEL)
        self.anim_biasa.pack(fill="x")

        self.kanvas_ilustrasi = tk.Canvas(self.anim_biasa, bg=PANEL, height=190, highlightthickness=0)
        self.kanvas_ilustrasi.pack(fill="x", pady=(8, 6))
        self.kanvas_ilustrasi.bind("<Configure>", lambda _e: self._gambar_animasi())

        self.kanvas_anim = tk.Canvas(self.anim_biasa, bg=PANEL, height=30, highlightthickness=0)
        self.kanvas_anim.pack(fill="x", pady=(0, 4))
        self.kanvas_anim.bind("<Configure>", lambda _e: self._gambar_animasi())
        self.label_anim = tk.Label(self.anim_biasa, text="", bg=PANEL, fg=TEKS_LEMAH,
                                   font=(FONT, 9), anchor="w")
        self.label_anim.pack(fill="x", padx=6)

        self.anim_banding = tk.Frame(anim.isi, bg=PANEL)
        self.jalur_a = self._bangun_jalur(self.anim_banding, 0)
        self.jalur_b = self._bangun_jalur(self.anim_banding, 1)

        # Baris 2: riwayat per jam dalam bentuk tabel
        tabel = self._kartu(kanan, padx=10, pady=10)
        tabel.grid(row=3, column=0, sticky="nsew", pady=(16, 0))
        self.judul_tabel = tk.Label(tabel.isi, text="Riwayat per jam", bg=PANEL, fg=TEKS, font=(FONT, 10, "bold"))
        self.judul_tabel.pack(anchor="w", padx=6, pady=(0, 6))
        wadah = tk.Frame(tabel.isi, bg=PANEL)
        wadah.pack(fill="both", expand=True)
        self.wadah_biasa = wadah

        kolom = [("jam", "JAM", 60), ("hari", "HARI", 60), ("status", "STATUS", 130), ("ph", "pH", 80)]
        self.tabel = ttk.Treeview(wadah, columns=[k for k, _, _ in kolom], show="headings", height=6)
        for kunci, judul, lebar in kolom:
            self.tabel.heading(kunci, text=judul, anchor="w")
            self.tabel.column(kunci, width=lebar, anchor="w")
        for status, warna in WARNA_STATUS.items():
            self.tabel.tag_configure(status, foreground=warna)
        gulir = ttk.Scrollbar(wadah, orient="vertical", command=self.tabel.yview)
        self.tabel.configure(yscrollcommand=gulir.set)
        self.tabel.pack(side="left", fill="both", expand=True)
        gulir.pack(side="right", fill="y")

        # Mode perbandingan: dua tabel berdampingan, kiri untuk A dan kanan untuk B
        self.wadah_banding = tk.Frame(tabel.isi, bg=PANEL)
        self.wadah_banding.columnconfigure((0, 1), weight=1, uniform="tabel")
        self.wadah_banding.rowconfigure(1, weight=1)
        self.cap_tabel_a = tk.Label(self.wadah_banding, bg=PANEL, fg=TEKS, font=(FONT, 10, "bold"))
        self.cap_tabel_a.grid(row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 4))
        self.cap_tabel_b = tk.Label(self.wadah_banding, bg=PANEL, fg=TEKS, font=(FONT, 10, "bold"))
        self.cap_tabel_b.grid(row=0, column=1, sticky="w", padx=(8, 0), pady=(0, 4))

        kolom_b = [("jam", "JAM", 50), ("hari", "HARI", 60), ("status", "STATUS", 110), ("ph", "pH", 60)]
        gulir_b = ttk.Scrollbar(self.wadah_banding, orient="vertical",
                                command=lambda *a: (self.tabel_a.yview(*a), self.tabel_b.yview(*a)))
        self.tabel_a = ttk.Treeview(self.wadah_banding, columns=[k for k, _, _ in kolom_b],
                                    show="headings", height=6)
        self.tabel_b = ttk.Treeview(self.wadah_banding, columns=[k for k, _, _ in kolom_b],
                                    show="headings", height=6)
        for t in (self.tabel_a, self.tabel_b):
            for kunci, judul, lebar in kolom_b:
                t.heading(kunci, text=judul, anchor="w")
                t.column(kunci, width=lebar, anchor="w")
            for status, warna in WARNA_STATUS.items():
                t.tag_configure(status, foreground=warna)
        # Kedua tabel selalu di posisi gulir yang sama, apa pun yang menggerakkannya
        self.tabel_a.configure(yscrollcommand=lambda f, l: self._sinkron_tabel(self.tabel_a, self.tabel_b, gulir_b, f, l))
        self.tabel_b.configure(yscrollcommand=lambda f, l: self._sinkron_tabel(self.tabel_b, self.tabel_a, gulir_b, f, l))
        self.tabel_a.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        self.tabel_b.grid(row=1, column=1, sticky="nsew", padx=(8, 0))
        gulir_b.grid(row=1, column=2, sticky="ns")

    # Pilihan di form

    def _warnai_pilihan(self, tombol, terpilih, warna, warna_teks, warna_hover):
        for kunci, t in tombol.items():
            if kunci == terpilih:
                t.atur(warna=warna, warna_teks=warna_teks, warna_hover=warna_hover, garis=warna)
            else:
                t.atur(warna=PANEL, warna_teks=TEKS, warna_hover=BG, garis=GARIS)

    def _pilih_bahan(self, kunci):
        self.var_bahan.set(kunci)
        self._warnai_pilihan(self.tombol_bahan, kunci, AKSEN, "#FFFFFF", AKSEN_HOVER)
        self.label_wadah.configure(text=BAHAN[kunci]["wadah"])
        self._reset_tampilan_bahan()

    def _reset_tampilan_bahan(self):
        # Pindah bahan langsung menampilkan kondisi awal bahan yang dipilih, tanpa menunggu simulasi.
        self._hentikan_animasi()
        self.mesin = None
        self._banding = None
        self._atur_mode_anim()
        self.grafik.set_data({})
        self.realtime_aktif = False
        self._perbarui_tombol_jalan()
        self.tabel.delete(*self.tabel.get_children())
        for kunci in self.nilai:
            self.nilai[kunci].configure(text="–", fg=TEKS)
        self.label_mode.configure(text="Belum dijalankan.", fg=TEKS_LEMAH)
        self.tombol_simpan.atur(aktif=False)
        self._gambar_animasi()

    def _pilih_mode_suhu(self, mode):
        if mode != self.var_mode_suhu.get():
            self._kota_berubah()
        self.var_mode_suhu.set(mode)
        # Mode suhu kontrol sekunder, jadi yang aktif cukup hijau muda.
        self._warnai_pilihan(self.tombol_mode_suhu, mode, AKSEN_LEMBUT, AKSEN, AKSEN_LEMBUT_HOVER)

        self.baris_manual.pack_forget()
        self.baris_cuaca.pack_forget()
        if mode == "manual":
            self.baris_manual.pack(fill="x")
            self._tandai(self.field_suhu)
        else:
            self.baris_cuaca.pack(fill="x")
            self._tandai(self.field_kota, sukses=self._cuaca is not None)

    def _tandai(self, field, error=None, sukses=False):
        # Tanpa error: tampilkan teks bantuan. Dengan error: teks dan bingkai jadi merah.
        if error:
            field.pesan.configure(text=error, fg=MERAH)
            field.kotak.atur_garis(MERAH)
        else:
            field.pesan.configure(text=field.bantuan, fg=AKSEN if sukses else TEKS_LEMAH)
            field.kotak.atur_garis(GARIS)

    # Suhu dari cuaca

    def _kota_berubah(self):
        self._versi_lokasi += 1
        self._batal_cuaca()
        self._cuaca = None
        self.field_kota.bantuan = "Tekan Ambil suhu atau gunakan lokasi perangkat."
        if self.var_mode_suhu.get() == "cuaca":
            self._tandai(self.field_kota)

    def ambil_cuaca_kota(self):
        kota = self.var_kota.get().strip()
        if not kota:
            self._tandai(self.field_kota, "Isi nama kota dulu, misalnya Bandung.")
            return
        self._ambil_cuaca(lambda: cari_lokasi(kota), f"Mencari suhu di {kota}…")

    def ambil_cuaca_ip(self):
        self._ambil_cuaca(deteksi_lokasi_ip, "Mendeteksi lokasi perangkat dari IP…", dari_ip=True)

    def _batal_cuaca(self):
        if self._id_cuaca is not None:
            self.after_cancel(self._id_cuaca)
            self._id_cuaca = None

    def _menit_cuaca(self):
        # Saat trace_add berjalan, teks Entry masih bisa berisi nilai lama.
        teks = self.var_menit.get().strip()
        if teks.isdecimal() and len(teks) <= 4 and 1 <= int(teks) <= 1440:
            self._tandai(self.field_menit)
            return int(teks)
        self._tandai(self.field_menit, "Isi 1–1440 menit. Pembaruan otomatis dijeda.")
        return None

    def _jadwal_cuaca(self):
        self._batal_cuaca()
        menit = self._menit_cuaca()
        if menit and self._cuaca and not self._thread_cuaca:
            self._id_cuaca = self.after(menit * 60000, self._ulang_cuaca)

    def _ulang_cuaca(self):
        self._id_cuaca = None
        cuaca = self._cuaca
        if cuaca:
            self._ambil_cuaca(lambda: cuaca.lokasi, "Memperbarui suhu…")

    def _ambil_cuaca(self, cari: Callable[[], dict], pesan_tunggu: str, dari_ip=False):
        if self._thread_cuaca or not self._menit_cuaca():
            return
        self._batal_cuaca()
        self._versi_request = self._versi_lokasi
        self.tombol_ambil.atur(teks="Mengambil…", aktif=False)
        self.tombol_ip.configure(state="disabled")
        self.field_kota.pesan.configure(text=pesan_tunggu, fg=TEKS_LEMAH)

        def kerja():
            try:
                self._hasil_cuaca = Cuaca.ambil(cari, dari_ip)
            except CuacaGagalError as error:
                self._hasil_cuaca = str(error)
            except Exception:
                logging.exception("Gagal membaca cuaca")
                self._hasil_cuaca = "Gagal membaca cuaca. Coba lagi."

        self._thread_cuaca = threading.Thread(target=kerja, daemon=True)
        self._thread_cuaca.start()
        self.after(100, self._cek_cuaca)

    def _cek_cuaca(self):
        if self._thread_cuaca.is_alive():
            self.after(100, self._cek_cuaca)
            return

        self._thread_cuaca = None
        self.tombol_ambil.atur(teks="Ambil suhu", aktif=True)
        self.tombol_ip.configure(state="normal")
        if self._versi_request != self._versi_lokasi:
            return
        hasil = self._hasil_cuaca
        if isinstance(hasil, Cuaca):
            self._terapkan_cuaca(hasil)
        else:
            pesan = hasil
            if self._cuaca:
                pesan += f" Masih memakai {self._cuaca.suhu:g} °C di {label_lokasi(self._cuaca.lokasi)}."
            self._tandai(self.field_kota, pesan)
        self._jadwal_cuaca()

    def _terapkan_cuaca(self, cuaca: Cuaca):
        if cuaca.dari_ip:
            self.var_kota.set(cuaca.lokasi["nama"])
        self._cuaca = cuaca
        if self.realtime_aktif and self._realtime_cuaca:
            self.mesin.suhu_lingkungan = self.suhu_dipakai = cuaca.suhu
            self._perbarui_judul_animasi()
        lokasi = label_lokasi(cuaca.lokasi)
        waktu = time.strftime("%H:%M:%S")
        self.field_kota.bantuan = f"{lokasi}, {cuaca.suhu:g} °C. Data Open-Meteo diambil pukul {waktu}."
        self._tandai(self.field_kota, sukses=True)

    # Membaca dan memeriksa input

    def _baca_angka(self, field, ubah, syarat, pesan_salah):
        try:
            nilai = ubah(field.entry.get().strip().replace(",", "."))
            if syarat(nilai):
                self._tandai(field)
                return nilai
        except ValueError:
            pass
        self._tandai(field, pesan_salah)
        return None

    def _baca_suhu(self):
        if self.var_mode_suhu.get() == "manual":
            return self._baca_angka(
                self.field_suhu, float, lambda s: SUHU_INKUBATOR_MIN <= s <= SUHU_INKUBATOR_MAKS,
                f"Isi angka {SUHU_INKUBATOR_MIN:g}–{SUHU_INKUBATOR_MAKS:g}.",
            )
        if self._cuaca is None:
            self._tandai(self.field_kota, "Ambil suhu dari kota dulu, atau pilih Isi manual.")
            return None
        return self._cuaca.suhu

    def _siapkan_mesin(self):
        # Baca form dan buat mesin baru. Kembalikan False kalau ada input yang salah.
        berat = self._baca_angka(self.field_berat, float, lambda b: b > 0, "Isi angka lebih dari 0, misalnya 0.3.")
        suhu = self._baca_suhu()
        jam = self._baca_angka(self.field_jam, int, lambda j: j > 0, "Isi bilangan bulat lebih dari 0.")
        interval = self._baca_angka(
            self.field_interval, int, lambda n: n > 0, "Isi bilangan bulat lebih dari 0.",
        )
        if berat is None or suhu is None or jam is None or interval is None:
            return False

        kunci = self.var_bahan.get()
        info = BAHAN[kunci]
        try:
            bahan = info["kelas"](berat_awal=berat)
            self.mesin = MesinInkubator(suhu_lingkungan=suhu, kedap_udara=info["kedap_udara"], bahan=bahan)
        except InputTidakValidError as e:
            messagebox.showerror("Input tidak valid", str(e), parent=self)
            return False

        self.kunci_bahan = kunci
        self._banding = None
        self._atur_mode_anim()
        self.suhu_dipakai = suhu
        self.jam_target = jam
        self.interval_tabel = interval
        self._hentikan_animasi()
        self.frame_anim = 0
        self.tick_anim = 0
        return True

    def _majukan(self, jam):
        # Model mencetak laporan ke konsol; di GUI cukup tabel, jadi output ditahan.
        with contextlib.redirect_stdout(io.StringIO()):
            self.mesin.jalankan_simulasi(jam=jam, interval_cetak=1)

    # Mode simulasi: semua jam dihitung sekaligus, lalu animasi berjalan dari awal sampai akhir

    def jalankan_simulasi(self):
        if self.realtime_aktif or not self._siapkan_mesin():
            return
        self._majukan(self.jam_target)
        self._tampilkan_hasil()
        self.label_mode.configure(
            text=f"Mode simulasi: {self.jam_target} jam dihitung langsung, hasil di atas adalah kondisi akhir.",
            fg=TEKS_LEMAH,
        )
        self._mulai_anim_dari_awal()

    # Mode realtime: maju satu jam setiap DETIK_PER_JAM detik

    def mulai_atau_hentikan_realtime(self):
        if self.realtime_aktif:
            jam = self.mesin.bahan.waktu_jam
            self._akhiri_realtime(f"Realtime dihentikan di jam {jam} dari {self.jam_target}.")
            return
        if not self._siapkan_mesin():
            return
        self.realtime_aktif = True
        self._realtime_cuaca = self.var_mode_suhu.get() == "cuaca"
        self._perbarui_tombol_jalan()
        self._tampilkan_hasil()
        self._jadwalkan_jam_berikutnya()

    def _perbarui_tombol_jalan(self):
        self.tombol_simulasi.atur(aktif=not self.realtime_aktif)
        if self.realtime_aktif:
            self.tombol_realtime.atur(
                teks="Hentikan realtime", warna_teks=MERAH, garis=MERAH, warna_hover=MERAH_LEMBUT,
            )
        else:
            self.tombol_realtime.atur(teks="Realtime", warna_teks=AKSEN, garis=AKSEN, warna_hover=AKSEN_LEMBUT)

    def _jadwalkan_jam_berikutnya(self):
        # Pakai jam monotonic, bukan menjumlah after(), supaya tidak melenceng berjam-jam.
        self._batas_waktu = time.monotonic() + DETIK_PER_JAM
        self._tik()

    def _tik(self):
        self._id_tik = None
        if not self.realtime_aktif:
            return
        sisa = self._batas_waktu - time.monotonic()
        if sisa <= 0:
            self._maju_satu_jam()
            return
        self.label_mode.configure(
            text=f"Realtime berjalan: jam {self.mesin.bahan.waktu_jam} dari {self.jam_target}. "
                 f"Update berikutnya dalam {format_sisa(sisa)}.",
            fg=AKSEN,
        )
        self._id_tik = self.after(min(1000, int(sisa * 1000) + 1), self._tik)

    def _maju_satu_jam(self):
        self._majukan(1)
        self._tampilkan_hasil()

        bahan = self.mesin.bahan
        if bahan.status == "BUSUK":
            # Bahan busuk tidak berubah lagi, jadi tidak perlu menunggu jam berikutnya.
            self._akhiri_realtime(f"Realtime berhenti di jam {bahan.waktu_jam}: bahan BUSUK.")
        elif bahan.waktu_jam >= self.jam_target:
            self._akhiri_realtime(f"Realtime selesai: {self.jam_target} jam sudah berjalan.")
        else:
            self._jadwalkan_jam_berikutnya()

    def _akhiri_realtime(self, pesan):
        if self._id_tik:
            self.after_cancel(self._id_tik)
            self._id_tik = None
        self.realtime_aktif = False
        self._perbarui_tombol_jalan()
        self._tampilkan_hasil()
        self.label_mode.configure(text=pesan, fg=TEKS_LEMAH)
        self.bell()

    # Menampilkan hasil

    def _perbarui_judul_animasi(self):
        nama = BAHAN[self.kunci_bahan]["label"]
        self.judul_anim.configure(text=f"Animasi proses · {nama} · {self.suhu_dipakai:g} °C")

    def _tampilkan_hasil(self):
        bahan = self.mesin.bahan
        status = bahan.status
        self.nilai["status"].configure(text=status, fg=WARNA_STATUS.get(status, TEKS))
        self.nilai["ph"].configure(text=f"{bahan.get_ph():.2f}")
        self.nilai["jam"].configure(text=f"{bahan.waktu_jam} / {self.jam_target}")
        self.tombol_simpan.atur(aktif=bool(self.mesin.riwayat))

        self.tabel.delete(*self.tabel.get_children())
        riwayat = self.mesin.riwayat
        for r in riwayat:
            # Baris ditampilkan tiap N jam, plus baris terakhir supaya kondisi akhir selalu terlihat
            if r["jam"] % self.interval_tabel != 0 and r is not riwayat[-1]:
                continue
            nilai = (r["jam"], f"hari {hari_dari_jam(r['jam'])}", r["status"], f"{r['ph']:.2f}")
            self.tabel.insert("", "end", values=nilai, tags=(r["status"],))
        baris = self.tabel.get_children()
        if self.realtime_aktif and baris:
            self.tabel.see(baris[-1])

        self._perbarui_grafik()

        self._perbarui_judul_animasi()

        # Realtime: animasi selalu menyusul jam terbaru
        if self.realtime_aktif:
            self.frame_anim = len(self._urutan_anim()) - 1
            self._pastikan_anim_jalan()
        self._gambar_animasi()

    # Grafik pH dan perbandingan

    def _perbarui_grafik(self):
        if self._banding is not None:
            return  # grafik perbandingan tetap tampil sampai Simulasi atau Realtime dijalankan lagi
        nama = f"{BAHAN[self.kunci_bahan]['label']} {self.suhu_dipakai:g} °C"
        self.grafik.set_data({nama: self.mesin.riwayat})

    def bandingkan(self):
        if self.realtime_aktif:
            messagebox.showinfo("Realtime berjalan", "Hentikan realtime dulu sebelum membandingkan.", parent=self)
            return

        # Berat, suhu, dan jam memakai pembacaan form yang sama seperti Simulasi.
        berat = self._baca_angka(self.field_berat, float, lambda b: b > 0, "Isi angka lebih dari 0, misalnya 0.3.")
        suhu_a = self._baca_suhu()
        jam = self._baca_angka(self.field_jam, int, lambda j: j > 0, "Isi bilangan bulat lebih dari 0.")
        interval = self._baca_angka(
            self.field_interval, int, lambda n: n > 0, "Isi bilangan bulat lebih dari 0.",
        )
        if berat is None or suhu_a is None or jam is None or interval is None:
            return
        self.interval_tabel = interval

        # Suhu pembanding memakai rentang yang sama dengan form: SUHU_INKUBATOR_MIN sampai MAKS.
        suhu_b = simpledialog.askfloat(
            "Suhu pembanding",
            f"Suhu pembanding ({SUHU_INKUBATOR_MIN:g}–{SUHU_INKUBATOR_MAKS:g} °C):",
            parent=self, minvalue=SUHU_INKUBATOR_MIN, maxvalue=SUHU_INKUBATOR_MAKS,
        )
        if suhu_b is None:
            return

        # Wadah kedap udara ikut pilihan bahan, sama seperti di Simulasi. Aturan itu tidak diubah.
        self._kunci_banding = self.var_bahan.get()
        info = BAHAN[self._kunci_banding]
        try:
            hasil = bandingkan(
                Skenario(f"{info['label']} {suhu_a:g} °C", info["kelas"], berat, suhu_a, info["kedap_udara"]),
                Skenario(f"{info['label']} {suhu_b:g} °C", info["kelas"], berat, suhu_b, info["kedap_udara"]),
                jam=jam,
            )
        except InputTidakValidError as e:
            messagebox.showerror("Input tidak valid", str(e), parent=self)
            return

        self._banding = hasil
        self._atur_mode_anim()
        self.jalur_a["judul"].configure(text=hasil["a"]["nama"])
        self.jalur_b["judul"].configure(text=hasil["b"]["nama"])
        self.judul_anim.configure(text=f"Animasi perbandingan · {info['label']}")
        self.judul_tabel.configure(
            text=f"Riwayat perbandingan · A: {hasil['a']['nama']} · B: {hasil['b']['nama']}")
        self._isi_tabel_banding()
        self.tombol_simpan.atur(aktif=True)
        self._mulai_anim_dari_awal()
        self.grafik_a.set_data({hasil["a"]["nama"]: hasil["a"]["riwayat"]})
        self.grafik_b.set_data({hasil["b"]["nama"]: hasil["b"]["riwayat"]})
        self.judul_grafik.configure(text=f"Grafik pH per jam · perbandingan {info['label']}")
        for huruf in ("a", "b"):
            r, w = hasil[huruf], self.nilai_banding[huruf]
            w["nama"].configure(text=r["nama"])
            w["status"].configure(text=r["status_akhir"], fg=WARNA_STATUS.get(r["status_akhir"], TEKS))
            w["ph"].configure(text=f"{r['ph_akhir']:.2f}")
            w["matang"].configure(text=f"jam {r['jam_matang']}" if r["jam_matang"] is not None else "belum")

        selisih = hasil["selisih_jam_matang"]
        teks = ("Mode perbandingan: kedua suhu dihitung langsung." if selisih is None
                else f"Selisih waktu matang: {selisih} jam.")
        self.label_mode.configure(text=teks, fg=TEKS_LEMAH)

    # Animasi proses: ilustrasi bahan dan garis waktu per jam

    def _atur_mode_anim(self):
        # Mengatur tampilan grafik dan animasi sekaligus, sesuai ada tidaknya perbandingan
        if self._banding is not None:
            for sel in self.sel_biasa:
                sel.grid_remove()
            self.ringkas_banding.grid()
            self.grafik_biasa.pack_forget()
            self.grafik_banding.pack(fill="x", pady=(8, 0))
            self.anim_biasa.pack_forget()
            self.anim_banding.pack(fill="x")
            self.wadah_biasa.pack_forget()
            self.wadah_banding.pack(fill="both", expand=True)
        else:
            self.ringkas_banding.grid_remove()
            for sel in self.sel_biasa:
                sel.grid()
            self.grafik_banding.pack_forget()
            self.grafik_biasa.pack(fill="x", pady=(8, 0))
            self.anim_banding.pack_forget()
            self.anim_biasa.pack(fill="x")
            self.wadah_banding.pack_forget()
            self.wadah_biasa.pack(fill="both", expand=True)
            self.judul_tabel.configure(text="Riwayat per jam")

    def _bangun_jalur(self, induk, kolom):
        kotak = tk.Frame(induk, bg=PANEL)
        kotak.grid(row=0, column=kolom, sticky="nsew", padx=(0, 8) if kolom == 0 else (8, 0))
        induk.columnconfigure(kolom, weight=1)
        judul = tk.Label(kotak, text="", bg=PANEL, fg=TEKS, font=(FONT, 9, "bold"))
        judul.pack(anchor="w", padx=6)
        ilus = tk.Canvas(kotak, bg=PANEL, height=150, highlightthickness=0)
        ilus.pack(fill="x", pady=(6, 4))
        garis = tk.Canvas(kotak, bg=PANEL, height=24, highlightthickness=0)
        garis.pack(fill="x", pady=(0, 2))
        label = tk.Label(kotak, text="", bg=PANEL, fg=TEKS_LEMAH, font=(FONT, 8), anchor="w", justify="left")
        label.pack(fill="x", padx=6)
        ilus.bind("<Configure>", lambda _e: self._gambar_animasi())
        garis.bind("<Configure>", lambda _e: self._gambar_animasi())
        return {"judul": judul, "ilus": ilus, "garis": garis, "label": label}

    def _urutan_dari(self, riwayat, kunci):
        ph_awal = Tape.PH_AWAL if kunci == "singkong" else Tempe.PH_AWAL
        return [{"jam": 0, "status": "MENTAH", "ph": ph_awal}] + riwayat

    def _gambar_jalur(self, jalur, kunci, kedap, urutan, frame):
        ilus, c, lbl = jalur["ilus"], jalur["garis"], jalur["label"]
        c.delete("all")
        w, h = c.winfo_width(), int(c["height"])
        s = urutan[frame]
        total = max(urutan[-1]["jam"], 1)

        gambar_ilustrasi(ilus, ilus.winfo_width(), int(ilus["height"]),
                         kunci, s["status"], s["jam"], self.tick_anim, kedap)
        if w < 60:
            return

        kiri, kanan_x, y = 12, w - 12, h // 2

        def X(jam):
            return kiri + jam / total * (kanan_x - kiri)

        for i in range(len(urutan) - 1):
            a, b = urutan[i], urutan[i + 1]
            warna = WARNA_SEGMEN[b["status"]] if i + 1 <= frame else "#E9E6DF"
            c.create_rectangle(X(a["jam"]), y - 6, X(b["jam"]), y + 6, fill=warna, outline="")
        x = X(s["jam"])
        c.create_polygon(x - 5, y - 11, x + 5, y - 11, x, y - 6, fill=TEKS, outline="")

        lbl.configure(text=(f"Jam {s['jam']} (hari ke-{hari_dari_jam(s['jam'])}) dari {total} jam · "
                            f"{LABEL_STATUS.get(s['status'], s['status'])} · pH {s['ph']:.2f}"))

    def _gambar_banding(self):
        kunci = self._kunci_banding
        kedap = BAHAN[kunci]["kedap_udara"]
        urutan_a = self._urutan_dari(self._banding["a"]["riwayat"], kunci)
        urutan_b = self._urutan_dari(self._banding["b"]["riwayat"], kunci)
        # Kedua jalur memakai langkah waktu yang sama supaya bisa dibandingkan jam per jam
        self.frame_anim = min(self.frame_anim, len(urutan_a) - 1, len(urutan_b) - 1)
        self._gambar_jalur(self.jalur_a, kunci, kedap, urutan_a, self.frame_anim)
        self._gambar_jalur(self.jalur_b, kunci, kedap, urutan_b, self.frame_anim)

    def _urutan_anim(self):
        if self._banding is not None:
            return self._urutan_dari(self._banding["a"]["riwayat"], self._kunci_banding)
        if not self.mesin or not self.mesin.riwayat:
            return []
        ph_awal = Tape.PH_AWAL if self.kunci_bahan == "singkong" else Tempe.PH_AWAL
        return [{"jam": 0, "status": "MENTAH", "ph": ph_awal}] + self.mesin.riwayat

    def _gambar_animasi(self):
        if self._banding is not None:
            self._gambar_banding()
            return
        kunci = self.var_bahan.get()
        info = BAHAN[kunci]
        ilus = self.kanvas_ilustrasi
        c = self.kanvas_anim
        c.delete("all")
        w, h = c.winfo_width(), int(c["height"])

        urutan = self._urutan_anim()
        if not urutan:
            # Belum disimulasikan: tampilkan kondisi awal bahan yang sedang dipilih
            gambar_ilustrasi(ilus, ilus.winfo_width(), int(ilus["height"]),
                             kunci, "MENTAH", 0, self.tick_anim, info["kedap_udara"])
            if w >= 60:
                c.create_rectangle(12, h // 2 - 6, w - 12, h // 2 + 6, fill="#E9E6DF", outline="")
            self.label_anim.configure(text=f"{info['label']} belum disimulasikan. Tekan Simulasi untuk mulai.")
            return

        self.frame_anim = min(self.frame_anim, len(urutan) - 1)
        s = urutan[self.frame_anim]
        total = max(urutan[-1]["jam"], 1)

        gambar_ilustrasi(
            ilus, ilus.winfo_width(), int(ilus["height"]),
            self.kunci_bahan, s["status"], s["jam"], self.tick_anim,
            BAHAN[self.kunci_bahan]["kedap_udara"],
        )

        if w < 60:
            return

        kiri, kanan_x, y = 12, w - 12, h // 2

        def X(jam):
            return kiri + jam / total * (kanan_x - kiri)

        for i in range(len(urutan) - 1):
            a, b = urutan[i], urutan[i + 1]
            warna = WARNA_SEGMEN[b["status"]] if i + 1 <= self.frame_anim else "#E9E6DF"
            c.create_rectangle(X(a["jam"]), y - 6, X(b["jam"]), y + 6, fill=warna, outline="")

        x = X(s["jam"])
        c.create_polygon(x - 5, y - 11, x + 5, y - 11, x, y - 6, fill=TEKS, outline="")

        self.label_anim.configure(
            text=(f"Jam {s['jam']} (hari ke-{hari_dari_jam(s['jam'])}) dari {total} jam · "
                  f"{LABEL_STATUS.get(s['status'], s['status'])} · pH {s['ph']:.2f}")
        )

    def _mulai_anim_dari_awal(self):
        # Dipanggil otomatis saat Simulasi ditekan: animasi jalan dari jam 0 sampai jam terakhir
        self._hentikan_animasi()
        self.frame_anim = 0
        self.tick_anim = 0
        self.anim_berjalan = True
        self._loop_anim()

    def _pastikan_anim_jalan(self):
        if not self.anim_berjalan:
            self.anim_berjalan = True
            self._loop_anim()

    def _loop_anim(self):
        self._id_anim = None
        if not self.anim_berjalan:
            return
        urutan = self._urutan_anim()
        if not urutan:
            self.anim_berjalan = False
            return
        last = len(urutan) - 1
        self.tick_anim += 1
        if self.realtime_aktif:
            self.frame_anim = last
        elif self.frame_anim < last:
            # Lompat sesuai "Tabel tiap (jam)", supaya label riwayat dan animasi sejalan
            self.frame_anim = min(self.frame_anim + max(1, self.interval_tabel), last)

        self._gambar_animasi()

        selesai = (not self.realtime_aktif) and self.frame_anim >= last
        if selesai:
            # Sudah sampai akhir: berhenti di kondisi akhir
            self.anim_berjalan = False
            return
        self._id_anim = self.after(INTERVAL_ANIM_MS, self._loop_anim)

    def _hentikan_animasi(self):
        if self._id_anim is not None:
            self.after_cancel(self._id_anim)
            self._id_anim = None
        self.anim_berjalan = False

    # Simpan dan tutup

    def _sinkron_tabel(self, sumber, tujuan, gulir, first, last):
        gulir.set(first, last)
        if tujuan.yview()[0] != float(first):
            tujuan.yview_moveto(float(first))

    def _isi_tabel_banding(self):
        self.cap_tabel_a.configure(text=self._banding["a"]["nama"])
        self.cap_tabel_b.configure(text=self._banding["b"]["nama"])
        self.tabel_a.delete(*self.tabel_a.get_children())
        self.tabel_b.delete(*self.tabel_b.get_children())
        a = self._banding["a"]["mesin"].riwayat
        b = self._banding["b"]["mesin"].riwayat
        n = min(len(a), len(b))
        for i in range(n):
            ra, rb = a[i], b[i]
            # Sama seperti tabel biasa: baris tiap N jam, plus baris terakhir
            if ra["jam"] % self.interval_tabel != 0 and i != n - 1:
                continue
            hari = f"hari {hari_dari_jam(ra['jam'])}"
            self.tabel_a.insert("", "end", values=(ra["jam"], hari, ra["status"], f"{ra['ph']:.2f}"),
                                tags=(ra["status"],))
            self.tabel_b.insert("", "end", values=(rb["jam"], hari, rb["status"], f"{rb['ph']:.2f}"),
                                tags=(rb["status"],))

    def _simpan_banding(self):
        folder = filedialog.askdirectory(parent=self, title="Pilih folder untuk menyimpan hasil perbandingan")
        if not folder:
            return
        hasil_nama = BAHAN[self._kunci_banding]["hasil"].lower()
        tersimpan, gagal = [], []
        for huruf in ("a", "b"):
            mesin = self._banding[huruf]["mesin"]
            # Contoh nama file: banding_tape_30c.csv dan banding_tape_35c.csv
            nama_dasar = f"banding_{hasil_nama}_{mesin.suhu_lingkungan:g}c".replace(".", "_")
            try:
                file = simpan_semua(mesin, folder=folder, nama_dasar=nama_dasar)
                tersimpan.extend(file.values())
            except EksporGagalError as e:
                gagal.append(str(e))
                tersimpan.extend(e.file_tersimpan.values())
        if gagal:
            messagebox.showerror(
                "Sebagian gagal disimpan",
                "\n".join(gagal) + "\n\nFile yang berhasil:\n" + ("\n".join(tersimpan) or "Tidak ada."),
                parent=self,
            )
        else:
            messagebox.showinfo("Hasil tersimpan", "\n".join(tersimpan), parent=self)

    def simpan(self):
        if self._banding is not None:
            self._simpan_banding()
            return
        if not self.mesin:
            return
        folder = filedialog.askdirectory(parent=self, title="Pilih folder untuk menyimpan hasil")
        if not folder:
            return
        nama_dasar = BAHAN[self.kunci_bahan]["hasil"].lower()
        try:
            file = simpan_semua(self.mesin, folder=folder, nama_dasar=nama_dasar)
            messagebox.showinfo("Hasil tersimpan", "\n".join(file.values()), parent=self)
        except EksporGagalError as e:
            tersimpan = "\n".join(e.file_tersimpan.values()) or "Tidak ada."
            messagebox.showerror("Sebagian gagal disimpan", f"{e}\n\nFile yang berhasil:\n{tersimpan}", parent=self)

    def _tutup(self):
        if self.realtime_aktif and not messagebox.askyesno(
            "Realtime masih berjalan",
            "Menutup aplikasi akan menghentikan realtime dan hasilnya hilang kalau belum disimpan. Tutup?",
            parent=self,
        ):
            return
        self._batal_cuaca()
        self._hentikan_animasi()
        self.destroy()


def format_sisa(detik):
    detik = int(detik + 0.999)
    jam, sisa = divmod(detik, 3600)
    menit, dtk = divmod(sisa, 60)
    return f"{jam}:{menit:02d}:{dtk:02d}" if jam else f"{menit:02d}:{dtk:02d}"


if __name__ == "__main__":
    AplikasiFermentasi().mainloop()
