from config import Tempe
from models.bahan_organik import BahanOrganik


class Kedelai(BahanOrganik):
    def __init__(self, berat_awal: float):
        super().__init__(berat_awal)
        self._ph = Tempe.PH_AWAL                                         

    def reaksi_biologis(self, suhu: float, kedap_udara: bool) -> None:
        if self._status == "BUSUK":
            return

        if kedap_udara:
            self._status = "BUSUK"
            return

        self._ph += Tempe.LAJU_PH_PER_JAM                                

        if self._waktu_jam >= Tempe.BUSUK_SETELAH_JAM:                   
            self._status = "BUSUK"
        elif self._waktu_jam >= Tempe.MATANG_JAM:                        
            self._status = "MATANG"
        else:
            self._status = "FERMENTASI"