import contextlib
import io
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from tkinter import filedialog, messagebox, ttk

from config import Tape, Tempe
from cuaca import ambil_suhu_dari_ip, ambil_suhu_kota
from exceptions import CuacaGagalError, EksporGagalError, InputTidakValidError
from exporter import simpan_semua
from komponen_ui import Kartu, TombolBulat
from models.kedelai import Kedelai
from models.mesin_inkubator import SUHU_MAKS, SUHU_MIN, MesinInkubator
from models.singkong import Singkong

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
        self.geometry("1040x820")
        self.minsize(900, 800)
        self.configure(bg=BG)

        self.mesin: MesinInkubator | None = None
        self.kunci_bahan = "singkong"
        self.suhu_dipakai = 0.0
        self.jam_target = 0

        self.realtime_aktif = False
        self._id_tik: str | None = None
        self._batas_waktu = 0.0

        # Suhu dari API disimpan terpisah supaya angka di input manual tidak tertimpa.
        self.suhu_cuaca: float | None = None
        self._hasil_cuaca = None
        self._thread_cuaca: threading.Thread | None = None

        self.var_bahan = tk.StringVar(value="singkong")
        self.var_berat = tk.StringVar(value="0.3")
        self.var_suhu = tk.StringVar(value="30")
        self.var_jam = tk.StringVar(value="48")
        self.var_interval = tk.StringVar(value="1")
        self.interval_tabel = 1
        self.var_mode_suhu = tk.StringVar(value="manual")
        self.var_kota = tk.StringVar()

        self._atur_gaya_tabel()
        self._bangun_header()

        isi = tk.Frame(self, bg=BG)
        isi.pack(fill="both", expand=True, padx=24, pady=(0, 24))
        isi.columnconfigure(1, weight=1)
        isi.rowconfigure(0, weight=1)
        self._bangun_form(isi)
        self._bangun_hasil(isi)

        self._pilih_bahan("singkong")
        self._pilih_mode_suhu("manual")
        self._perbarui_tombol_jalan()
        self._gambar_grafik()

        self.var_kota.trace_add("write", lambda *_: self._kota_berubah())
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
        kartu = self._kartu(induk, padx=20, pady=20)
        kartu.grid(row=0, column=0, sticky="ns", padx=(0, 16))
        form = kartu.isi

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
            "Tampilkan baris tiap N jam. Isi 1 untuk semua jam.",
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

        self.tombol_simpan = self._tombol_lembut(form, "Simpan hasil (CSV, JSON, TXT)", self.simpan)
        self.tombol_simpan.pack(fill="x")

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

        # Kedua kotak berbagi satu label pesan di bawah slot.
        pesan = self._label_pesan(induk)
        self.field_suhu = Field(kotak_suhu, entry_suhu, pesan, f"Rentang {SUHU_MIN:g}–{SUHU_MAKS:g} °C.")
        self.field_kota = Field(
            kotak_kota, entry_kota, pesan,
            "Ketik nama kota lalu tekan Ambil suhu, atau pakai lokasi perangkat. Butuh internet.",
        )

    def _bangun_hasil(self, induk):
        kanan = tk.Frame(induk, bg=BG)
        kanan.grid(row=0, column=1, sticky="nsew")
        kanan.columnconfigure(0, weight=1)
        kanan.rowconfigure(2, weight=1)

        ringkas = self._kartu(kanan, padx=6, pady=6)
        ringkas.grid(row=0, column=0, sticky="ew")
        self.nilai = {}
        for i, (kunci, judul) in enumerate([("status", "Status"), ("ph", "pH"), ("jam", "Jam")]):
            sel = tk.Frame(ringkas.isi, bg=PANEL)
            sel.grid(row=0, column=i, sticky="w", padx=14, pady=(8, 8))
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

        grafik = self._kartu(kanan, padx=10, pady=10)
        grafik.grid(row=1, column=0, sticky="ew", pady=16)
        self.judul_grafik = tk.Label(grafik.isi, text="pH per jam", bg=PANEL, fg=TEKS, font=(FONT, 10, "bold"))
        self.judul_grafik.pack(anchor="w", padx=6)
        self.kanvas = tk.Canvas(grafik.isi, bg=PANEL, height=190, highlightthickness=0)
        self.kanvas.pack(fill="x", pady=(4, 0))
        self.kanvas.bind("<Configure>", lambda _e: self._gambar_grafik())

        tabel = self._kartu(kanan, padx=10, pady=10)
        tabel.grid(row=2, column=0, sticky="nsew")
        tk.Label(tabel.isi, text="Riwayat per jam", bg=PANEL, fg=TEKS, font=(FONT, 10, "bold")).pack(anchor="w", padx=6, pady=(0, 6))
        wadah = tk.Frame(tabel.isi, bg=PANEL)
        wadah.pack(fill="both", expand=True)

        kolom = [("jam", "JAM", 70), ("status", "STATUS", 140), ("ph", "pH", 90)]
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

    def _pilih_mode_suhu(self, mode):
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
            self._tandai(self.field_kota, sukses=self.suhu_cuaca is not None)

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
        # Kota diganti setelah suhu diambil: suhu lama tidak berlaku lagi.
        if self.suhu_cuaca is not None:
            self.suhu_cuaca = None
            self.field_kota.bantuan = "Kota berubah. Tekan Ambil suhu lagi."
            self._tandai(self.field_kota)

    def ambil_cuaca_kota(self):
        kota = self.var_kota.get().strip()
        if not kota:
            self._tandai(self.field_kota, "Isi nama kota dulu, misalnya Bandung.")
            return
        # Hasil disamakan dengan versi IP: (suhu, label lokasi, kota baru atau None).
        self._ambil_cuaca(lambda: (*ambil_suhu_kota(kota), None), f"Mencari suhu di {kota}…")

    def ambil_cuaca_ip(self):
        self._ambil_cuaca(ambil_suhu_dari_ip, "Mendeteksi lokasi perangkat dari IP…")

    def _ambil_cuaca(self, fungsi, pesan_tunggu):
        if self._thread_cuaca and self._thread_cuaca.is_alive():
            return
        self.tombol_ambil.atur(teks="Mengambil…", aktif=False)
        self.tombol_ip.configure(state="disabled")
        self.field_kota.pesan.configure(text=pesan_tunggu, fg=TEKS_LEMAH)

        def kerja():
            try:
                self._hasil_cuaca = (fungsi(), None)
            except CuacaGagalError as e:
                self._hasil_cuaca = (None, str(e))
            except Exception:
                # Thread tidak boleh berakhir tanpa hasil, nanti _cek_cuaca menunggu selamanya.
                self._hasil_cuaca = (None, "Gagal mengambil data cuaca. Coba lagi.")

        # Request jaringan di thread supaya jendela tidak membeku. Widget tkinter
        # hanya boleh disentuh dari thread utama, jadi hasilnya dibaca lewat polling after().
        self._hasil_cuaca = None
        self._thread_cuaca = threading.Thread(target=kerja, daemon=True)
        self._thread_cuaca.start()
        self.after(100, self._cek_cuaca)

    def _cek_cuaca(self):
        if self._thread_cuaca.is_alive():
            self.after(100, self._cek_cuaca)
            return

        self.tombol_ambil.atur(teks="Ambil suhu", aktif=True)
        self.tombol_ip.configure(state="normal")
        hasil, error = self._hasil_cuaca
        if error:
            self.suhu_cuaca = None
            self._tandai(self.field_kota, error)
            return

        suhu, lokasi, kota_baru = hasil
        sumber = "saat ini (Open-Meteo)"
        if kota_baru is not None:
            # Isi kolom kota dulu: _kota_berubah mengosongkan suhu lama, baru suhu baru disimpan.
            self.var_kota.set(kota_baru)
            sumber = "saat ini, lokasi diperkirakan dari IP (Open-Meteo)"
        self.suhu_cuaca = suhu
        self.field_kota.bantuan = f"{lokasi}: {suhu:g} °C {sumber}."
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
                self.field_suhu, float, lambda s: SUHU_MIN <= s <= SUHU_MAKS,
                f"Isi angka {SUHU_MIN:g}–{SUHU_MAKS:g}.",
            )
        if self.suhu_cuaca is None:
            self._tandai(self.field_kota, "Ambil suhu dari kota dulu, atau pilih Isi manual.")
            return None
        if not SUHU_MIN <= self.suhu_cuaca <= SUHU_MAKS:
            self._tandai(
                self.field_kota,
                f"Suhu {self.suhu_cuaca:g} °C di luar rentang inkubator {SUHU_MIN:g}–{SUHU_MAKS:g} °C.",
            )
            return None
        return self.suhu_cuaca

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
        self.suhu_dipakai = suhu
        self.jam_target = jam
        self.interval_tabel = interval
        return True

    def _majukan(self, jam):
        # Model mencetak laporan ke konsol; di GUI cukup tabel, jadi output ditahan.
        with contextlib.redirect_stdout(io.StringIO()):
            self.mesin.jalankan_simulasi(jam=jam, interval_cetak=1)

    # Mode simulasi: semua jam dihitung sekaligus

    def jalankan_simulasi(self):
        if self.realtime_aktif or not self._siapkan_mesin():
            return
        self._majukan(self.jam_target)
        self._tampilkan_hasil()
        self.label_mode.configure(
            text=f"Mode simulasi: {self.jam_target} jam dihitung langsung, hasil di atas adalah kondisi akhir.",
            fg=TEKS_LEMAH,
        )

    # Mode realtime: maju satu jam setiap DETIK_PER_JAM detik

    def mulai_atau_hentikan_realtime(self):
        if self.realtime_aktif:
            jam = self.mesin.bahan.waktu_jam
            self._akhiri_realtime(f"Realtime dihentikan di jam {jam} dari {self.jam_target}.")
            return
        if not self._siapkan_mesin():
            return
        self.realtime_aktif = True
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
            nilai = (r["jam"], r["status"], f"{r['ph']:.2f}")
            self.tabel.insert("", "end", values=nilai, tags=(r["status"],))
        baris = self.tabel.get_children()
        if self.realtime_aktif and baris:
            self.tabel.see(baris[-1])

        nama = BAHAN[self.kunci_bahan]["label"]
        self.judul_grafik.configure(text=f"pH per jam · {nama} · {self.suhu_dipakai:g} °C")
        self._gambar_grafik()

    def _gambar_grafik(self):
        c = self.kanvas
        c.delete("all")
        lebar, tinggi = c.winfo_width(), int(c["height"])
        if lebar < 50:
            return

        riwayat = self.mesin.riwayat if self.mesin else []
        if not riwayat:
            if self.realtime_aktif:
                teks = "Menunggu update jam pertama. Titik grafik muncul satu per jam."
            else:
                teks = "Belum ada hasil. Isi form di kiri, lalu pilih Simulasi atau Realtime."
            c.create_text(lebar / 2, tinggi / 2, fill=TEKS_LEMAH, font=(FONT, 10), text=teks)
            return

        jam = [r["jam"] for r in riwayat]
        ph = [r["ph"] for r in riwayat]
        ph_awal = Tape.PH_AWAL if self.kunci_bahan == "singkong" else Tempe.PH_AWAL

        kiri, kanan, atas, bawah = 44, lebar - 16, 12, tinggi - 28
        y_min = min(ph + [ph_awal]) - 0.2
        y_maks = max(ph + [7.0]) + 0.2
        # Sumbu jam selalu sampai target, jadi di mode realtime garis tumbuh dari kiri ke kanan.
        x_maks = max(self.jam_target, jam[-1], 1)

        def sx(x):
            return kiri + x / x_maks * (kanan - kiri)

        def sy(y):
            return bawah - (y - y_min) / (y_maks - y_min) * (bawah - atas)

        for i in range(5):
            nilai_y = y_min + (y_maks - y_min) * i / 4
            c.create_line(kiri, sy(nilai_y), kanan, sy(nilai_y), fill="#EEEBE4")
            c.create_text(kiri - 8, sy(nilai_y), text=f"{nilai_y:.1f}", anchor="e", fill=TEKS_LEMAH, font=(FONT, 8))
            nilai_x = round(x_maks * i / 4)
            c.create_text(sx(nilai_x), bawah + 14, text=f"{nilai_x} j", fill=TEKS_LEMAH, font=(FONT, 8))

        titik = [(sx(0), sy(ph_awal))] + [(sx(j), sy(p)) for j, p in zip(jam, ph)]
        c.create_line(*[v for t in titik for v in t], fill=AKSEN, width=2)
        # Titik per jam hanya saat masih jarang, supaya tiap update realtime terlihat.
        if len(titik) <= 60:
            for x, y in titik[1:]:
                c.create_oval(x - 3, y - 3, x + 3, y + 3, fill=AKSEN, outline=PANEL)

    # Simpan dan tutup

    def simpan(self):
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
        self.destroy()


def format_sisa(detik):
    detik = int(detik + 0.999)
    jam, sisa = divmod(detik, 3600)
    menit, dtk = divmod(sisa, 60)
    return f"{jam}:{menit:02d}:{dtk:02d}" if jam else f"{menit:02d}:{dtk:02d}"


if __name__ == "__main__":
    AplikasiFermentasi().mainloop()