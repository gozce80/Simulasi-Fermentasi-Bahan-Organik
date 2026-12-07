from config import Tape
from models.bahan_organik import BahanOrganik


class Singkong(BahanOrganik):
    def __init__(self, berat_awal: float):
        super().__init__(berat_awal)
        self.__kadar_etanol: float = 0.0
        self.__glukosa: float = berat_awal * Tape.GLUKOSA_AWAL_PER_KG  
        self._ph = Tape.PH_AWAL                                          

    def reaksi_biologis(self, suhu: float, kedap_udara: bool) -> None:
        if self._status == "BUSUK":
            return

        if not kedap_udara:
            self._status = "BUSUK"
            return

        laju = Tape.LAJU_GLUKOSA_PER_KG_JAM * self._berat_awal          
        glukosa_terpakai = min(laju, self.__glukosa)
        self.__glukosa -= glukosa_terpakai
        self.__kadar_etanol += glukosa_terpakai * Tape.YIELD_ETANOL      

        self._ph -= Tape.LAJU_PH_PER_JAM                                 

        if self._waktu_jam >= Tape.BUSUK_SETELAH_JAM:
            self._status = "BUSUK"
        elif self.__glukosa == 0:
            self._status = "MATANG"
        else:
            self._status = "FERMENTASI"

    def get_kadar_etanol(self) -> float:
        return self.__kadar_etanol