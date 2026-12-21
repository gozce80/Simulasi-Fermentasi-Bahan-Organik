"""Ambil suhu udara saat ini dari Open-Meteo (gratis, tanpa API key)."""
import json
import urllib.error
import urllib.parse
import urllib.request

from exceptions import CuacaGagalError

URL_GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
URL_CUACA = "https://api.open-meteo.com/v1/forecast"
# Dua layanan lokasi-dari-IP tanpa API key; yang kedua cadangan kalau yang pertama gagal.
URL_IP_UTAMA = "https://ipwho.is/"
URL_IP_CADANGAN = "https://ipinfo.io/json"
TIMEOUT_DETIK = 8


def _ambil_json(url: str, params: dict) -> dict:
    alamat = f"{url}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(alamat, timeout=TIMEOUT_DETIK) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise CuacaGagalError(f"Server cuaca menolak permintaan (HTTP {e.code}).") from e
    except (urllib.error.URLError, OSError) as e:
        raise CuacaGagalError("Tidak bisa terhubung ke server cuaca. Cek koneksi internet.") from e
    except json.JSONDecodeError as e:
        raise CuacaGagalError("Balasan server cuaca tidak bisa dibaca.") from e


def cari_lokasi(nama_kota: str) -> dict:
    """Kembalikan lokasi pertama yang cocok: nama, negara, latitude, longitude."""
    nama_kota = nama_kota.strip()
    if not nama_kota:
        raise CuacaGagalError("Nama kota masih kosong.")

    data = _ambil_json(URL_GEOCODING, {"name": nama_kota, "count": 1, "language": "id", "format": "json"})
    hasil = data.get("results") or []
    if not hasil:
        raise CuacaGagalError(f"Kota '{nama_kota}' tidak ditemukan.")

    lokasi = hasil[0]
    return {
        "nama": lokasi.get("name", nama_kota),
        "negara": lokasi.get("country", ""),
        "latitude": lokasi["latitude"],
        "longitude": lokasi["longitude"],
    }


def _lokasi_dari_ipwhois() -> dict:
    data = _ambil_json(URL_IP_UTAMA, {"fields": "success,city,country,latitude,longitude"})
    if not data.get("success") or not data.get("city"):
        raise CuacaGagalError("Layanan lokasi IP tidak mengenali alamat ini.")
    return {
        "nama": data["city"],
        "negara": data.get("country", ""),
        "latitude": float(data["latitude"]),
        "longitude": float(data["longitude"]),
    }


def _lokasi_dari_ipinfo() -> dict:
    data = _ambil_json(URL_IP_CADANGAN, {})
    try:
        lat, lon = (float(x) for x in data["loc"].split(","))
        kota = data["city"]
    except (KeyError, ValueError, AttributeError) as e:
        raise CuacaGagalError("Layanan lokasi IP tidak mengenali alamat ini.") from e
    return {"nama": kota, "negara": data.get("country", ""), "latitude": lat, "longitude": lon}


def deteksi_lokasi_ip() -> dict:
    """Perkirakan lokasi perangkat dari alamat IP publiknya (tingkat kota, bisa meleset)."""
    try:
        return _lokasi_dari_ipwhois()
    except CuacaGagalError:
        try:
            return _lokasi_dari_ipinfo()
        except CuacaGagalError as e:
            raise CuacaGagalError("Lokasi perangkat tidak bisa dideteksi. Ketik nama kota manual.") from e


def suhu_di(lokasi: dict) -> float:
    data = _ambil_json(URL_CUACA, {
        "latitude": lokasi["latitude"],
        "longitude": lokasi["longitude"],
        "current": "temperature_2m",
    })
    try:
        return float(data["current"]["temperature_2m"])
    except (KeyError, TypeError, ValueError) as e:
        raise CuacaGagalError("Data suhu tidak ada di balasan server cuaca.") from e


def label_lokasi(lokasi: dict) -> str:
    return f"{lokasi['nama']}, {lokasi['negara']}" if lokasi["negara"] else lokasi["nama"]


def ambil_suhu_kota(nama_kota: str) -> tuple[float, str]:
    """Kembalikan (suhu °C saat ini, label lokasi) untuk kota yang diminta."""
    lokasi = cari_lokasi(nama_kota)
    return suhu_di(lokasi), label_lokasi(lokasi)


def ambil_suhu_dari_ip() -> tuple[float, str, str]:
    """Kembalikan (suhu °C saat ini, label lokasi, nama kota) dari lokasi IP perangkat."""
    lokasi = deteksi_lokasi_ip()
    return suhu_di(lokasi), label_lokasi(lokasi), lokasi["nama"]
