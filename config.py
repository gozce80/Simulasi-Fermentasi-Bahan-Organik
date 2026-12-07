class Tape:
    GLUKOSA_AWAL_PER_KG = 190.0          # Nandiyanto 2018: pati 27,7% x sakarifikasi 80% x konversi 84% = 246; 190 dipakai sebagai batas bawah
    LAJU_GLUKOSA_PER_KG_JAM = 2.1        # Arnata 2013: konsumsi gula 66-83% pada 72 jam
    YIELD_ETANOL = 0.27                  # Arnata 2013: efisiensi 52,94% x teoretis 0,511 g/g
    PH_AWAL = 5.0                        # Arnata 2013; Isitua 2018
    LAJU_PH_PER_JAM = 0.02               # Arnata 2013: pH 5,0 ke 3,55 dalam 72 jam
    BUSUK_SETELAH_JAM = 120              # Kustyawati 2017 mencatat kematian sel pada 120 jam


class Tempe:
    MATANG_JAM = 32                      # Dwiatmaka 2022: matang jam 31-32 pada 27±0,5 °C dengan sirkulasi udara
    BUSUK_SETELAH_JAM = 100              # Dwiatmaka 2022: busuk mulai jam 100 pada kondisi yang sama
    PH_AWAL = 6.3                        # Handoyo & Morita 2006: pH kontrol kedelai 6,30
    LAJU_PH_PER_JAM = 0.01               # Handoyo & Morita 2006: dari 6,3 ke 7,0 dalam 72 jam 