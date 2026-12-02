"""Generates the SYNTHETIC shelter dataset used by SchronAlert.

The schema mirrors the public gdziesieukryc.pl-style export (see README.md),
extended with latitude/longitude so that distances can be computed offline.
Every value below is fictional: names, occupancy, capacity and phone numbers
(+48 xx 000 xxxx) are made up and MUST NOT be used in a real emergency.
Always verify shelters at https://gdziesieukryc.pl.

Usage:
    python scripts/generate_synthetic_shelters.py > schronalert/data/shelters_lubelskie.json
"""

import json

# id, name, city, district, address, category, capacity, occupancy,
# wheelchair, pets, generator, water_days, phone, lat, lon
ROWS = [
    ("LUB-MDS-001", "Garaż podziemny Centrum", "Lublin", "Śródmieście", "ul. Krakowskie Przedmieście 10", "MDS", 1200, 310, True, True, True, 2, "+48 81 000 0101", 51.2482, 22.5590),
    ("LUB-S-002", "Schron przy Urzędzie Dzielnicowym Czechów", "Lublin", "Czechów", "ul. Kompozytorów Polskich 5", "S", 400, 0, False, False, True, 14, "+48 81 000 0102", 51.2705, 22.5440),
    ("LUB-U-003", "Ukrycie – piwnice osiedla Kalinowszczyzna", "Lublin", "Kalinowszczyzna", "ul. Kalinowszczyzna 70", "U", 250, 40, False, True, False, 1, "+48 81 000 0103", 51.2555, 22.5960),
    ("LUB-MDS-004", "Parking podziemny LSM", "Lublin", "LSM", "ul. Konopnickiej 3", "MDS", 900, 120, True, True, True, 2, "+48 81 000 0104", 51.2405, 22.5310),
    ("LUB-MDS-005", "Hala garażowa Czuby", "Lublin", "Czuby", "ul. Jana Pawła II 30", "MDS", 1500, 1420, True, True, True, 3, "+48 81 000 0105", 51.2210, 22.5260),
    ("LUB-S-006", "Schron szpitalny Felin", "Lublin", "Felin", "ul. Doświadczalna 20", "S", 300, 50, True, False, True, 10, "+48 81 000 0106", 51.2305, 22.6340),
    ("LUB-U-007", "Ukrycie – piwnica szkoły Bronowice", "Lublin", "Bronowice", "ul. Bronowicka 40", "U", 180, 0, False, False, False, 1, "+48 81 000 0107", 51.2385, 22.6010),
    ("LUB-MDS-008", "Przejście podziemne Dworzec Lublin", "Lublin", "Dziesiąta", "Plac Dworcowy 1", "MDS", 1000, 200, True, True, True, 2, "+48 81 000 0108", 51.2300, 22.5660),
    ("LUB-MDS-009", "Garaż podziemny Sławin", "Lublin", "Sławin", "ul. Willowa 12", "MDS", 600, 60, True, True, False, 1, "+48 81 000 0109", 51.2695, 22.5155),
    ("LUB-U-010", "Ukrycie – kondygnacja podziemna Wrotków", "Lublin", "Wrotków", "ul. Nowy Świat 15", "U", 350, 10, True, True, True, 2, "+48 81 000 0110", 51.2155, 22.5545),
    ("LUB-S-011", "Schron Stare Miasto", "Lublin", "Stare Miasto", "ul. Grodzka 25", "S", 220, 0, False, False, True, 7, "+48 81 000 0111", 51.2495, 22.5685),
    ("LUB-MDS-012", "Parking podziemny Węglin", "Lublin", "Węglin", "ul. Szczęśliwa 2", "MDS", 700, 0, True, True, True, 3, "+48 81 000 0112", 51.2270, 22.4955),
    ("LUB-MDS-013", "Garaż podziemny Tatary", "Lublin", "Tatary", "ul. Mełgiewska 8", "MDS", 500, 30, True, True, False, 1, "+48 81 000 0113", 51.2550, 22.6210),
    ("SWI-MDS-014", "Hala garażowa Świdnik Centrum", "Świdnik", "Centrum", "ul. Niepodległości 5", "MDS", 800, 100, True, True, True, 2, "+48 81 000 0201", 51.2200, 22.6960),
    ("SWI-S-015", "Schron Świdnik Adampol", "Świdnik", "Adampol", "ul. Kosynierów 2", "S", 350, 0, False, False, True, 10, "+48 81 000 0202", 51.2235, 22.7050),
    ("ZAM-S-016", "Schron Zamość Stare Miasto", "Zamość", "Stare Miasto", "ul. Staszica 20", "S", 500, 20, False, False, True, 14, "+48 84 000 0301", 50.7235, 23.2515),
    ("ZAM-MDS-017", "Parking podziemny Zamość Planty", "Zamość", "Planty", "ul. Partyzantów 40", "MDS", 900, 150, True, True, True, 2, "+48 84 000 0302", 50.7180, 23.2580),
    ("CHE-MDS-018", "Garaż podziemny Chełm Centrum", "Chełm", "Centrum", "ul. Lwowska 10", "MDS", 700, 90, True, True, True, 2, "+48 82 000 0401", 51.1430, 23.4720),
    ("CHE-U-019", "Ukrycie Chełm Dyrekcja", "Chełm", "Dyrekcja", "ul. Rejowiecka 5", "U", 260, 0, False, True, False, 1, "+48 82 000 0402", 51.1380, 23.4570),
    ("BPO-MDS-020", "Parking podziemny Biała Podlaska Centrum", "Biała Podlaska", "Centrum", "ul. Brzeska 15", "MDS", 850, 70, True, True, True, 3, "+48 83 000 0501", 52.0325, 23.1150),
    ("BPO-S-021", "Schron Biała Podlaska Kolejowa", "Biała Podlaska", "Kolejowa", "ul. Kolejowa 3", "S", 300, 0, False, False, True, 10, "+48 83 000 0502", 52.0280, 23.1260),
    ("PUL-MDS-022", "Hala garażowa Puławy Centrum", "Puławy", "Centrum", "ul. Piłsudskiego 30", "MDS", 1000, 210, True, True, True, 2, "+48 81 000 0601", 51.4165, 21.9690),
    ("PUL-S-023", "Schron Puławy Tysiąclecia", "Puławy", "Osiedle Niemcewicza", "ul. Tysiąclecia 13", "S", 600, 0, True, False, True, 14, "+48 81 000 0602", 51.4300, 21.9900),
    ("KRA-MDS-024", "Garaż podziemny Kraśnik Fabryczny", "Kraśnik", "Fabryczny", "ul. Urzędowska 5", "MDS", 500, 40, True, True, False, 1, "+48 81 000 0701", 50.9245, 22.2200),
    ("LUK-MDS-025", "Kondygnacja podziemna Łuków Rynek", "Łuków", "Centrum", "ul. Rynek 1", "MDS", 400, 10, True, True, True, 2, "+48 25 000 0801", 51.9305, 22.3815),
    ("HRU-U-026", "Ukrycie Hrubieszów Rynek", "Hrubieszów", "Centrum", "ul. Rynek 5", "U", 200, 0, False, True, False, 1, "+48 84 000 0901", 50.8050, 23.8920),
    ("TOM-MDS-027", "Parking podziemny Tomaszów Lubelski", "Tomaszów Lubelski", "Centrum", "ul. Lwowska 20", "MDS", 450, 60, True, True, True, 2, "+48 84 000 1001", 50.4475, 23.4165),
    ("BIL-MDS-028", "Garaż podziemny Biłgoraj Centrum", "Biłgoraj", "Centrum", "ul. Kościuszki 10", "MDS", 500, 20, True, True, True, 2, "+48 84 000 1101", 50.5415, 22.7220),
    ("LUT-MDS-029", "Hala garażowa Lubartów", "Lubartów", "Centrum", "ul. Słowackiego 5", "MDS", 450, 0, True, True, False, 1, "+48 81 000 1201", 51.4595, 22.6020),
    ("LEC-S-030", "Schron Łęczna Centrum", "Łęczna", "Centrum", "ul. Krasnystawska 50", "S", 300, 0, False, False, True, 10, "+48 81 000 1301", 51.3010, 22.8810),
    ("MPO-MDS-031", "Kondygnacja podziemna Międzyrzec Podlaski", "Międzyrzec Podlaski", "Centrum", "ul. Warszawska 20", "MDS", 350, 15, True, True, False, 1, "+48 83 000 1401", 51.9860, 22.7835),
    ("RAD-MDS-032", "Garaż podziemny Radzyń Podlaski", "Radzyń Podlaski", "Centrum", "ul. Warszawska 10", "MDS", 300, 10, True, True, True, 2, "+48 83 000 1501", 51.7835, 22.6165),
    ("WLO-U-033", "Ukrycie Włodawa Centrum", "Włodawa", "Centrum", "ul. Partyzantów 15", "U", 180, 0, False, True, False, 1, "+48 82 000 1601", 51.5500, 23.5500),
    ("KRY-MDS-034", "Parking podziemny Krasnystaw", "Krasnystaw", "Centrum", "ul. Okrzei 5", "MDS", 400, 30, True, True, True, 2, "+48 82 000 1701", 50.9845, 23.1745),
    ("JAN-MDS-035", "Garaż podziemny Janów Lubelski", "Janów Lubelski", "Centrum", "ul. Zamoyskiego 30", "MDS", 250, 0, True, True, False, 1, "+48 15 000 1801", 50.7075, 22.4105),
    ("OPO-U-036", "Ukrycie Opole Lubelskie", "Opole Lubelskie", "Centrum", "ul. Lubelska 5", "U", 200, 0, False, True, False, 1, "+48 81 000 1901", 51.1485, 21.9685),
    ("RYK-MDS-037", "Kondygnacja podziemna Ryki", "Ryki", "Centrum", "ul. Warszawska 5", "MDS", 300, 20, True, True, False, 1, "+48 81 000 2001", 51.6255, 21.9325),
    ("PAR-MDS-038", "Garaż podziemny Parczew", "Parczew", "Centrum", "ul. Warszawska 10", "MDS", 250, 0, True, True, False, 1, "+48 83 000 2101", 51.6405, 22.9005),
]

# Out-of-region rows copied from the gdziesieukryc.pl-style sample; kept so the
# region filter (Lubelskie only) is exercised by tests.
OUT_OF_REGION = [
    ("WAW-MDS-001", "Stacja Metra Świętokrzyska", "Mazowieckie", "Warszawa", "Śródmieście", "Marszałkowska / Świętokrzyska", "MDS", 3000, 450, True, True, True, 3, "+48 22 000 0101", 52.2355, 21.0080),
    ("RZE-MDS-004", "Podziemne Przejście Dworcowe", "Podkarpackie", "Rzeszów", "Śródmieście", "Plac Dworcowy 1", "MDS", 850, 50, True, True, True, 2, "+48 17 000 0104", 50.0400, 22.0050),
]


def _row(voivodeship, r):
    (sid, name, city, district, address, cat, cap, occ, wc, pets, gen, water, phone, lat, lon) = r
    return {
        "id": sid,
        "name": name,
        "voivodeship": voivodeship,
        "city": city,
        "district": district,
        "address": address,
        "category": cat,
        "capacity": cap,
        "current_occupancy": occ,
        "wheelchair_accessible": wc,
        "pets_allowed": pets,
        "generator_backup": gen,
        "water_supply_days": water,
        "contact_phone": phone,
        "latitude": lat,
        "longitude": lon,
    }


if __name__ == "__main__":
    data = [_row("Lubelskie", r) for r in ROWS]
    data += [_row(r[2], (r[0], r[1]) + r[3:]) for r in OUT_OF_REGION]
    print(json.dumps(data, ensure_ascii=False, indent=2))
