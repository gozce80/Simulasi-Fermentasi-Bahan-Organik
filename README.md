# Simulasi Fermentasi Bahan Organik

Simulasi berbasis OOP (Python) untuk proses fermentasi dua bahan organik di dalam mesin inkubator:

- **Singkong → Tape** (fermentasi anaerob, butuh wadah kedap udara)
- **Kedelai → Tempe** (fermentasi aerob, butuh udara)

Setiap jam simulasi, bahan mengalami reaksi biologis yang mengubah pH dan statusnya. Parameter simulasi mengacu pada paper (lihat komentar di `config.py`).

---

## Struktur Proyek

```
.
├── config.py                  # Konstanta simulasi (laju, batas suhu, waktu matang/busuk)
├── main.py                    # Skenario demo tape & tempe, lalu ekspor hasil
├── gui.py                     # Antarmuka grafis (Tkinter)
├── komponen_ui.py             # Komponen UI kustom (kartu, tombol bulat)
├── ilustrasi.py               # Gambar ilustrasi bahan pada GUI
├── cuaca.py                   # Ambil suhu dari nama kota atau lokasi IP
├── exporter.py                # Ekspor hasil ke CSV, JSON, dan TXT
├── validasi.py                # Validasi tipe dan nilai input
├── exceptions.py              # Exception khusus proyek
├── models/
│   ├── bahan_organik.py       # Class abstract BahanOrganik
│   ├── singkong.py            # Turunan: fermentasi tape
│   ├── kedelai.py             # Turunan: fermentasi tempe
│   └── mesin_inkubator.py     # Mesin yang menjalankan simulasi
├── tests/
│   ├── test_bahan_organik.py
│   └── test_mesin_inkubator.py
└── hasil/                     # Output ekspor (dibuat oleh main.py)
```

---

## Cara Menjalankan

Kebutuhan: **Python 3.10+**. Simulasi inti dan test tidak memerlukan library tambahan. GUI memakai Tkinter, dan fitur cuaca memerlukan koneksi internet.

Semua perintah dijalankan dari **folder root proyek**.

### Simulasi lewat terminal

```bash
python main.py
```

Program menjalankan dua skenario (tape dan tempe), mencetak laporan per interval, lalu menyimpan hasilnya ke folder `hasil/`.

### Antarmuka grafis

Pilih **Dari cuaca kota**, atur **Perbarui suhu setiap** (1–1440 menit,
nilai awal 15 menit), lalu klik **Ambil suhu** atau gunakan lokasi IP.
Setelah pengambilan pertama berhasil, aplikasi meminta suhu pada koordinat
yang sama setiap interval waktu nyata. Mengedit interval mengatur ulang timer.
Jadwal tetap berjalan selama mode cuaca aktif, termasuk setelah Realtime
selesai. Ganti kota, pilih **Isi manual**, atau tutup aplikasi untuk menghentikannya.

Realtime yang dimulai dengan cuaca memakai suhu terakhir yang berhasil
diambil untuk langkah jam berikutnya. Jika pembaruan gagal, suhu sebelumnya
tetap dipakai dan aplikasi mencoba lagi pada interval berikutnya.
Simulasi instan dan perbandingan memakai suhu saat dijalankan.

```bash
python gui.py
```

### Unit test

```bash
python -m unittest discover -s tests -v
```

---

## Konfigurasi (`config.py`)

### Tape (singkong)

| Konstanta | Nilai | Fungsi |
|---|---|---|
| `GLUKOSA_AWAL_PER_KG` | 178.0 | Glukosa awal per kg singkong |
| `LAJU_GLUKOSA_PER_KG_JAM` | 1.63 | Glukosa yang dikonsumsi per kg per jam |
| `YIELD_ETANOL` | 0.27 | Rasio glukosa terpakai yang menjadi etanol |
| `PH_AWAL` | 5.0 | pH awal |
| `LAJU_PH_PER_JAM` | 0.02 | Penurunan pH per jam |
| `BUSUK_SETELAH_JAM` | 120 | Jam ketika tape pasti menjadi busuk |
| `SUHU_MIN` / `SUHU_MAKS` | 20.0 / 45.4 | Rentang suhu fermentasi |

### Tempe (kedelai)

| Konstanta | Nilai | Fungsi |
|---|---|---|
| `MATANG_JAM` | 32 | Jam ketika tempe menjadi matang |
| `BUSUK_SETELAH_JAM` | 100 | Jam ketika tempe pasti menjadi busuk |
| `PH_AWAL` | 6.3 | pH awal |
| `LAJU_PH_PER_JAM` | 0.01 | Kenaikan pH per jam |
| `SUHU_MIN` / `SUHU_MAKS` | 12.0 / 42.0 | Rentang suhu fermentasi |

### Batas input mesin

| Konstanta | Nilai | Fungsi |
|---|---|---|
| `SUHU_INKUBATOR_MIN` | 0.0 | Batas bawah suhu lingkungan yang diterima mesin |
| `SUHU_INKUBATOR_MAKS` | 100.0 | Batas atas suhu lingkungan yang diterima mesin |

---

## Aturan Perubahan Status

Status yang valid: `MENTAH`, `FERMENTASI`, `MATANG`, `BUSUK`. Status awal selalu `MENTAH` dan hanya terlihat sebelum simulasi berjalan.

### Singkong (tape)

Setiap jam, aturan dicek berurutan:

1. Jika **tidak kedap udara** → `BUSUK` seketika.
2. Jika suhu **di atas `SUHU_MAKS`** → `BUSUK` seketika.
3. Jika suhu **di bawah `SUHU_MIN`** → tidak ada reaksi, status tidak berubah.
4. Glukosa dikonsumsi, etanol bertambah, pH turun.
5. Jika jam ≥ `BUSUK_SETELAH_JAM` → `BUSUK`.
6. Jika glukosa habis → `MATANG`.
7. Selain itu → `FERMENTASI`.

Dengan config saat ini, glukosa habis di jam 110 dan tape menjadi busuk di jam 120, sehingga jendela `MATANG` hanya 10 jam.

### Tempe (kedelai)

Setiap jam, aturan dicek berurutan:

1. Jika **kedap udara** → `BUSUK` seketika.
2. Jika suhu **di atas `SUHU_MAKS`** → `BUSUK` seketika.
3. Jika suhu **di bawah `SUHU_MIN`** → tidak ada reaksi, status tidak berubah.
4. pH naik.
5. Jika jam ≥ `BUSUK_SETELAH_JAM` → `BUSUK`.
6. Jika jam ≥ `MATANG_JAM` → `MATANG`.
7. Selain itu → `FERMENTASI`.

Ringkasan urutan pada kondisi normal:

| | Singkong (tape) | Kedelai (tempe) |
|---|---|---|
| Kondisi benar | Kedap udara | Tidak kedap udara |
| Jam 0 | MENTAH | MENTAH |
| Fermentasi | jam 1–109 | jam 1–31 |
| Matang | jam 110–119 | jam 32–99 |
| Busuk | jam 120 ke atas | jam 100 ke atas |

Waktu matang dan busuk tidak bergantung pada berat bahan, karena konstanta dihitung per kg.

---

## Desain Class

| Class | Peran | Method penting |
|---|---|---|
| `BahanOrganik` *(abstract)* | Induk semua bahan, menyimpan berat, jam, status, dan pH | `tambah_jam_simulasi()`, `reaksi_biologis()` *(abstract)*, `get_ph()`, `status` |
| `Singkong` | Fermentasi tape | `reaksi_biologis()`, `get_kadar_etanol()` |
| `Kedelai` | Fermentasi tempe | `reaksi_biologis()` |
| `MesinInkubator` | Menjalankan simulasi dan menyimpan log serta riwayat | `jalankan_simulasi()`, `cetak_laporan()`, `status_akhir()`, `log`, `riwayat` |

Relasi:

- `Singkong` dan `Kedelai` **mewarisi** `BahanOrganik`.
- `MesinInkubator` **menampung** satu objek `BahanOrganik` (komposisi).
- Konstanta diambil dari `config.py`, sehingga mengubah config langsung mengubah perilaku simulasi.

---

## Validasi Input

| Input | Aturan | Sumber |
|---|---|---|
| `berat_awal` | Angka, lebih dari 0 | `BahanOrganik` |
| `suhu_lingkungan` | Angka, 0–100 °C | `MesinInkubator` |
| `kedap_udara` | `True` atau `False` | `MesinInkubator` |
| `jam`, `interval_cetak` | Bilangan bulat, lebih dari 0 | `validasi.py` |

Input yang tidak valid memunculkan `InputTidakValidError`, yang juga merupakan turunan `ValueError`.

---

## Ekspor Hasil

`exporter.py` menyimpan riwayat simulasi ke tiga format sekaligus:

- `.csv` untuk dibuka di spreadsheet
- `.json` untuk diolah program lain
- `.txt` untuk dibaca manusia

Jika salah satu format gagal disimpan, program melempar `EksporGagalError` yang menyertakan daftar file yang sudah berhasil tersimpan.

---

## Konsep OOP yang Diterapkan

| Konsep | Penerapan |
|---|---|
| **Abstraksi** | `BahanOrganik` memiliki method abstract `reaksi_biologis()` |
| **Pewarisan** | `Singkong` dan `Kedelai` mewarisi `BahanOrganik` |
| **Polimorfisme** | `MesinInkubator` memanggil `tambah_jam_simulasi()` yang sama untuk semua bahan, tetapi reaksinya berbeda |
| **Enkapsulasi** | Atribut privat (`__bahan`, `__log`, `__riwayat`) dan property yang mengembalikan salinan |
| **Komposisi** | `MesinInkubator` menyimpan objek `BahanOrganik` |

---

## Contoh Penggunaan

```python
from models.mesin_inkubator import MesinInkubator
from models.singkong import Singkong

mesin = MesinInkubator(suhu_lingkungan=31.0, kedap_udara=True, bahan=Singkong(berat_awal=1.0))
mesin.jalankan_simulasi(jam=115, interval_cetak=12)
print(mesin.status_akhir())  # MATANG
```

---

## Catatan Pengujian

Test yang ada saat ini memeriksa:

- Inisialisasi dan validasi input pada `BahanOrganik`
- Status awal `MENTAH`
- Tape tanpa kedap udara menjadi `BUSUK`
- Tempe tanpa kedap udara tetap `FERMENTASI`

Test untuk status `MATANG` pada tape dan tempe belum ada. Test tape memakai jam 115 agar berada di antara jam glukosa habis (110) dan jam busuk (120). Jika config diubah, sesuaikan jam tersebut.
