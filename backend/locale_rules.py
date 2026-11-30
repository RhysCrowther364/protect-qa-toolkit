from __future__ import annotations

import regex
from typing import Dict, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# 1. Unicode Subscript & Superscript Normalization (H₂O -> H2O, cm³ -> cm3, 10⁻⁵ -> 10-5)
# ---------------------------------------------------------------------------
_SUB_SUPER_TABLE = str.maketrans({
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
    "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
    "⁺": "+", "⁻": "-", "₊": "+", "₋": "-",
})


def normalize_super_sub(text: str) -> str:
    return text.translate(_SUB_SUPER_TABLE)


# ---------------------------------------------------------------------------
# 2. Safe Number Normalization (Decimal comma/dot, thousands, leading zero .5 <-> 0.5)
# ---------------------------------------------------------------------------
def normalize_number_safe(token: str) -> str:
    """
    Normalize European & English number formats safely without stripping significant trailing zeros:
      1,250.50 == 1.250,50 == 1 250,50 == 1'250.50 -> '1250.50'
      .5 == 0.5 == 0,5 -> '0.5'
    """
    s = normalize_super_sub(token)
    s = s.replace("\u00a0", "").replace("\u202f", "").replace(" ", "").replace("'", "")
    if s.startswith(".") or s.startswith(","):
        s = "0" + s

    if "." in s and "," in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) != 3:
            s = s.replace(",", ".")
        elif all(len(p) == 3 for p in parts[1:]):
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 2 and all(len(p) == 3 for p in parts[1:]):
            s = s.replace(".", "")
    return s


# ---------------------------------------------------------------------------
# 3. English & European Ordinals (1st, 2nd, 3rd -> 1., 1er, 1re, 1º, erste, premier...)
# ---------------------------------------------------------------------------
RE_EN_ORDINAL = regex.compile(r"^(\d+)(?:st|nd|rd|th)$", regex.IGNORECASE)

ORDINAL_WORDS: Dict[str, Set[str]] = {
    "1": {"first", "erste", "ersten", "erster", "erstes", "erstem", "premier", "première", "premiers", "premières", "primero", "primera", "primer", "primo", "prima", "primeiro", "primeira", "eerste", "pierwszy", "pierwsza", "pierwsze"},
    "2": {"second", "zweite", "zweiten", "zweiter", "zweites", "zweitem", "deuxième", "second", "seconde", "segundo", "segunda", "secondo", "seconda", "tweede", "drugi", "druga", "drugie"},
    "3": {"third", "dritte", "dritten", "dritter", "drittes", "drittem", "troisième", "tercero", "tercera", "tercer", "terzo", "terza", "terceiro", "terceira", "derde", "trzeci", "trzecia", "trzecie"},
    "4": {"fourth", "vierte", "vierten", "vierter", "viertes", "quatrième", "cuarto", "cuarta", "quarto", "quarta", "vierde", "czwarty", "czwarta"},
    "5": {"fifth", "fünfte", "fünften", "fünfter", "fünftes", "cinquième", "quinto", "quinta", "vijfde", "piąty", "piąta"},
    "6": {"sixth", "sechste", "sechsten", "sixième", "sexto", "sexta", "sesto", "sesta", "zesde", "szósty"},
    "7": {"seventh", "siebte", "siebten", "septième", "séptimo", "séptima", "settimo", "settima", "zevende", "siódmy"},
    "8": {"eighth", "achte", "achten", "huitième", "octavo", "octava", "ottavo", "ottava", "achtste", "ósmy"},
    "9": {"ninth", "neunte", "neunten", "neuvième", "noveno", "novena", "nono", "nona", "negende", "dziewiąty"},
    "10": {"tenth", "zehnte", "zehnten", "dixième", "décimo", "décima", "decimo", "decima", "tiende", "dziesiąty"},
}


def is_ordinal_matched(token: str, target_text: str) -> bool:
    """Return True if an English ordinal like '1st'/'2nd'/'3rd' has a valid European ordinal in target."""
    m = RE_EN_ORDINAL.match(token.strip())
    if not m:
        return False
    num = m.group(1)
    t_norm = normalize_super_sub(target_text)
    # Match numeric European ordinals: 1., 1er, 1re, 1ère, 1e, 1º, 1ª, 1.º, 1.ª, 1°, 1-й
    pat = regex.compile(
        rf"(?<!\d){regex.escape(num)}(?:\.|er|re|ère|e|º|ª|\.º|\.ª|°|st|nd|rd|th)(?!\p{{L}})",
        regex.IGNORECASE,
    )
    if pat.search(t_norm):
        return True
    # Match spelled-out ordinals (1–10)
    words = ORDINAL_WORDS.get(num)
    if words:
        t_low = t_norm.lower()
        for w in words:
            if regex.search(rf"(?<!\p{{L}}){regex.escape(w)}(?!\p{{L}})", t_low):
                return True
    return False


# ---------------------------------------------------------------------------
# 4. Spelled-Out Small Numbers (0–12) Across Major European Languages
# ---------------------------------------------------------------------------
SMALL_NUMBER_WORDS: Dict[str, Set[str]] = {
    "0": {"zero", "null", "zéro", "cero", "nul", "zero"},
    "1": {"one", "eins", "ein", "eine", "einen", "einem", "einer", "un", "une", "uno", "una", "um", "uma", "een", "jeden", "jedna", "jedno"},
    "2": {"two", "zwei", "deux", "dos", "due", "dois", "duas", "twee", "dwa", "dwie"},
    "3": {"three", "drei", "trois", "tres", "tre", "três", "drie", "trzy"},
    "4": {"four", "vier", "quatre", "cuatro", "quattro", "quatro", "cztery"},
    "5": {"five", "fünf", "cinq", "cinco", "cinque", "vijf", "pięć"},
    "6": {"six", "sechs", "seis", "sei", "zes", "sześć"},
    "7": {"seven", "sieben", "sept", "siete", "sette", "sete", "zeven", "siedem"},
    "8": {"eight", "acht", "huit", "ocho", "otto", "oito", "osiem"},
    "9": {"nine", "neun", "neuf", "nueve", "nove", "negen", "dziewięć"},
    "10": {"ten", "zehn", "dix", "diez", "dieci", "dez", "tien", "dziesięć"},
    "11": {"eleven", "elf", "onze", "once", "undici", "jedenaście"},
    "12": {"twelve", "zwölf", "douze", "doce", "dodici", "doze", "twaalf", "dwanaście"},
}


def is_small_number_spelled_in_text(num_str: str, text: str) -> bool:
    """Safe check: only for integers 0–12 (also matches ordinals 1–10)."""
    words = SMALL_NUMBER_WORDS.get(num_str)
    ord_words = ORDINAL_WORDS.get(num_str, set())
    all_w = (words or set()) | ord_words
    if not all_w:
        return False
    t_low = text.lower()
    for w in all_w:
        if regex.search(rf"(?<!\p{{L}}){regex.escape(w)}(?!\p{{L}})", t_low):
            return True
    return False


# ---------------------------------------------------------------------------
# 5. Range Words vs. Dashes (10–20 <-> 10 bis 20 / 10 à 20 / 10 a 20 / 10 do 20)
# ---------------------------------------------------------------------------
RE_RANGE_SPLIT = regex.compile(r"^(\d+(?:[.,]\d+)?)\s*[-–—~]\s*(\d+(?:[.,]\d+)?)$")
RANGE_CONNECTOR_PAT = r"(?:[-–—~]|to|bis|à|a|do|tot|till|fino\s+a|hasta|jusqu'à)"


def range_present_in_target(src_range: str, target_text: str) -> bool:
    """
    Check if a numeric range like '10-20' or '10.5–20.5' appears in target using
    either a dash OR a localized range word ('10 bis 20', '10,5 à 20,5', '10 a 20').
    Endpoints MUST match exactly after decimal normalization (never masks wrong numbers).
    """
    m = RE_RANGE_SPLIT.match(src_range.strip())
    if not m:
        return False
    n1 = normalize_number_safe(m.group(1))
    n2 = normalize_number_safe(m.group(2))

    # Build regex matching either '.' or ',' decimal form for both endpoints
    p1 = regex.escape(n1).replace(r"\.", r"[.,]")
    p2 = regex.escape(n2).replace(r"\.", r"[.,]")
    pat = regex.compile(
        rf"(?<!\d){p1}\s*{RANGE_CONNECTOR_PAT}\s*{p2}(?!\d)",
        regex.IGNORECASE,
    )
    return bool(pat.search(normalize_super_sub(target_text)))


# ---------------------------------------------------------------------------
# 6. Visually Identical / Equivalent Symbols & Units
# ---------------------------------------------------------------------------
SYMBOL_EQUIVS: Dict[str, List[str]] = {
    "µ": ["µ", "μ", "u"],        # micro sign U+00B5 <-> Greek mu U+03BC
    "μ": ["μ", "µ"],
    "°C": ["°C", "℃", "ºC", "° C", "Grad C"],
    "℃": ["℃", "°C", "ºC", "° C", "Grad C"],
    "ºC": ["ºC", "°C", "℃", "° C"],
    "°F": ["°F", "℉", "ºF", "° F"],
    "℉": ["℉", "°F", "ºF", "° F"],
    "≥": ["≥", ">=", "≧"],
    "≤": ["≤", "<=", "≦"],
    "±": ["±", "+/-", "+/-"],
    "×": ["×", "x", "X", "*"],
    "＞": ["＞", ">"],
    "＜": ["＜", "<"],
    "＃": ["＃", "#"],
}


def symbol_present_in_target(sym: str, target_text: str) -> bool:
    equivs = SYMBOL_EQUIVS.get(sym)
    if not equivs:
        return sym in target_text
    for eq in equivs:
        if eq == "u" and sym == "µ":
            # Only allow ASCII 'u' for micro when followed by a unit letter (um, uL, ug, uM, us)
            if regex.search(r"\bu(?:m|l|L|g|M|s|mol|A|V|W|F)\b", target_text):
                return True
            continue
        if eq in ("x", "X", "*") and sym == "×":
            # Only allow 'x' for multiplication when adjacent to digits (e.g., 10 x 20, 10x)
            if regex.search(r"\d\s*[xX\*]\s*\d|\d\s*[xX]\b", target_text):
                return True
            continue
        if eq in target_text:
            return True
    return False


# ---------------------------------------------------------------------------
# 7. Standard European Acronym Localizations, Plurals, Hyphenation & Roman Numerals
# ---------------------------------------------------------------------------
EU_ACRONYM_EQUIVS: Dict[str, Set[str]] = {
    "DNA": {"DNA", "ADN", "DNS"},
    "RNA": {"RNA", "ARN", "RNS"},
    "mRNA": {"mRNA", "ARNm"},
    "siRNA": {"siRNA", "ARNsi", "ARNip"},
    "cDNA": {"cDNA", "ADNc"},
    "dsDNA": {"dsDNA", "ADNdb", "ADNbc"},
    "AI": {"AI", "KI", "IA"},
    "EU": {"EU", "UE"},
    "WHO": {"WHO", "OMS"},
    "UN": {"UN", "ONU", "VN"},
    "IT": {"IT", "TI"},
    "HPLC": {"HPLC", "CLHP"},
    "MS": {"MS", "SM"},
    "NMR": {"NMR", "RMN"},
    "CT": {"CT", "TDM", "TC"},
    "MRI": {"MRI", "IRM", "MRT", "RM"},
    "LED": {"LED", "DEL"},
    "AIDS": {"AIDS", "SIDA"},
    "GDP": {"GDP", "BIP", "PIB", "PKB"},
    "CEO": {"CEO", "PDG"},
    "R&D": {"R&D", "F&E", "R&S", "I+D"},
    "RPM": {"RPM", "U/min", "tr/min", "giri/min", "r.p.m."},
}

ROMAN_TO_ARABIC: Dict[str, str] = {
    "II": "2", "III": "3", "IV": "4", "VI": "6", "VII": "7",
    "VIII": "8", "IX": "9", "XI": "11", "XII": "12",
}


def has_eu_acronym_equivalent(token: str, target_text: str) -> bool:
    """
    Check if an ALL-CAPS or CamelCase acronym has a standard European equivalent,
    a singular/hyphenated form (e.g. LEDs -> LED / LED-Anzeige), or Roman-to-Arabic match.
    """
    tok = token.strip()
    # 1. Exact or German/European hyphenated compound (e.g., LED -> LED-Anzeige)
    if regex.search(rf"(?<!\p{{L}}){regex.escape(tok)}(?!\p{{L}})", target_text):
        return True

    # 2. Pluralized English acronym (e.g., LEDs -> LED, PCBs -> PCB, APIs -> API)
    if len(tok) >= 3 and tok.endswith("s") and tok[:-1].isupper():
        base = tok[:-1]
        if regex.search(rf"(?<!\p{{L}}){regex.escape(base)}(?!\p{{L}})", target_text):
            return True
        if has_eu_acronym_equivalent(base, target_text):
            return True

    # 3. Standard European acronym localization map
    alts = EU_ACRONYM_EQUIVS.get(tok) or EU_ACRONYM_EQUIVS.get(tok.upper())
    if alts:
        for alt in alts:
            if regex.search(rf"(?<!\p{{L}}){regex.escape(alt)}(?!\p{{L}})", target_text, regex.IGNORECASE):
                return True

    # 4. Roman numeral converted to Arabic numeral in target (e.g., Formula II -> Formel 2)
    arabic = ROMAN_TO_ARABIC.get(tok)
    if arabic and regex.search(rf"(?<!\d){arabic}(?!\d)", target_text):
        return True

    return False
