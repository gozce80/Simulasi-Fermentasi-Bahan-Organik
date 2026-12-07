import unittest
from models.mesin_inkubator import MesinInkubator
from models.singkong import Singkong
from models.kedelai import Kedelai


class TestMesinInkubator(unittest.TestCase):
    def test_status_awal_mentah(self):
        mesin = MesinInkubator(suhu_lingkungan=30.0, kedap_udara=True, bahan=Singkong(berat_awal=1.0))
        self.assertEqual(mesin.status_akhir(), "MENTAH")

    def test_singkong_tanpa_kedap_udara_busuk(self):
        mesin = MesinInkubator(suhu_lingkungan=31.0, kedap_udara=False, bahan=Singkong(berat_awal=1.0))
        mesin.jalankan_simulasi(jam=1, interval_cetak=12)
        self.assertEqual(mesin.status_akhir(), "BUSUK")

    def test_kedelai_tanpa_kedap_udara_fermentasi(self):
        mesin = MesinInkubator(suhu_lingkungan=30.0, kedap_udara=False, bahan=Kedelai(berat_awal=1.0))
        mesin.jalankan_simulasi(jam=1, interval_cetak=12)
        self.assertEqual(mesin.status_akhir(), "FERMENTASI")


if __name__ == "__main__":
    unittest.main()