import tkinter as tk
import unittest
from unittest.mock import patch

from gui import AplikasiFermentasi, CuacaGagalError


class TestIntervalCuaca(unittest.TestCase):
    def setUp(self):
        try:
            a = self.app = AplikasiFermentasi()
        except tk.TclError as exc:
            if "display" in str(exc):
                self.skipTest(str(exc))
            raise
        a.withdraw()
        self.addCleanup(a.destroy)
        a._pilih_mode_suhu("cuaca")
        a.var_kota.set("Bandung")
        lokasi = {"nama": "Bandung", "negara": "ID"}
        for nama, nilai in [("cari_lokasi", lokasi), ("deteksi_lokasi_ip", lokasi), ("suhu_di", 25)]:
            mock = patch("gui." + nama, return_value=nilai)
            setattr(self, nama, mock.start())
            self.addCleanup(mock.stop)
        self.after_asli = a.after
        timer = patch.object(a, "after", return_value="after#999999")
        self.timer = timer.start()
        self.addCleanup(timer.stop)

    def selesai(self):
        self.app._thread_cuaca.join(2)
        self.app._cek_cuaca()

    def test_interval_realtime(self):
        a = self.app
        a.ambil_cuaca_kota()
        self.selesai()
        self.timer.assert_called_with(900000, a._ulang_cuaca)
        a.var_menit.set("0")
        self.assertIsNone(a._id_cuaca)
        a.var_menit.set("2")
        self.timer.assert_called_with(120000, a._ulang_cuaca)
        a.mulai_atau_hentikan_realtime()
        self.suhu_di.return_value = 27
        a._ulang_cuaca()
        self.selesai()
        self.assertEqual(a.mesin.suhu_lingkungan, 27)
        self.cari_lokasi.assert_called_once()
        self.suhu_di.side_effect = CuacaGagalError("Hilang koneksi")
        a._ulang_cuaca()
        self.selesai()
        self.assertEqual(a._baca_suhu(), 27)
        self.timer.assert_called_with(120000, a._ulang_cuaca)
        a._pilih_mode_suhu("manual")
        self.assertIsNone(a._id_cuaca)

    def test_ip_dan_ganti_kota(self):
        a = self.app
        a.ambil_cuaca_ip()
        self.selesai()
        a._ulang_cuaca()
        self.selesai()
        self.deteksi_lokasi_ip.assert_called_once()
        self.assertEqual(self.suhu_di.call_count, 2)
        a._ulang_cuaca()
        a.var_kota.set("Jakarta")
        self.selesai()
        self.assertIsNone(a._cuaca)
        self.assertIsNone(a._id_cuaca)

    def test_timer_tkinter(self):
        a = self.app
        self.suhu_di.side_effect = [25, 26]
        tunggu = tk.BooleanVar(master=a)

        def percepat(ms, callback, *args):
            if callback == a._ulang_cuaca:
                if self.suhu_di.call_count == 2:
                    tunggu.set(True)
                ms = 20
            return self.after_asli(ms, callback, *args)

        self.timer.side_effect = percepat
        a.ambil_cuaca_kota()
        batas = self.after_asli(3000, tunggu.set, True)
        a.wait_variable(tunggu)
        a.after_cancel(batas)
        self.assertEqual(a._baca_suhu(), 26)
        a._pilih_mode_suhu("manual")
        self.assertIsNone(a._id_cuaca)
        tunggu.set(False)
        self.after_asli(60, tunggu.set, True)
        a.wait_variable(tunggu)
        self.assertEqual(self.suhu_di.call_count, 2)
