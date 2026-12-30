import math


def calculate_thd(harmonics_list):
    """
    Calculează THD-F (%) dintr-o listă de armonici [H1, H2, ..., H40].
    Returnează None dacă lista este goală sau fundamentală H1 este 0.
    """
    if not harmonics_list or len(harmonics_list) < 2:
        return None

    h1 = harmonics_list[0]
    if h1 == 0:
        return 0.0

    # Suma pătratelor pentru armonicile de ordin superior (H2 .. H40)
    sum_sq = sum(h ** 2 for h in harmonics_list[1:])
    thd_percent = (math.sqrt(sum_sq) / h1) * 100.0
    return round(thd_percent, 4)
