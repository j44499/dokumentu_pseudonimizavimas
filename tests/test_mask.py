import re
import time

from maskcore import mask
from maskcore.mask import _key, apply, as_sent, kept

EVERY = re.compile(r"\w+")
LABEL = re.compile(r"\[([A-ZĄČĘĖĮŠŲŪŽ]+) ([a-z0-9]{3})\]")


def masked(t, skip=(), typed=None, mapping=None):
    """Masks every word except `skip`; `typed` gives a word its type (default KITA).
    Placeholders are renumbered by first appearance, so tests do not depend on random IDs."""
    typed = typed or {}
    sp = [(m.start(), m.end(), typed.get(m[0], "KITA")) for m in EVERY.finditer(t) if m[0] not in skip]
    out = as_sent(apply([t], [sp], mapping)[0][0])
    seen = {}
    return LABEL.sub(lambda m: f"[{m[1]} {seen.setdefault(m[0], len(seen) + 1)}]", out)


def test_keys_ignore_name_endings():
    assert _key("Petraitis") == _key("Petraičiui") and _key("Ona") == _key("Onos")
    assert _key("Jonaitis") != _key("Jonaitienė")


def test_labels_are_typed_random_and_lowercase():
    segs, mapping = apply(["Rašo Jonas Petraitis"], [[(5, 10, "ASMUO"), (11, 20, "ASMUO")]])
    (label,) = set(mapping.values())
    assert LABEL.fullmatch(label) and label.startswith("[ASMUO ") and segs[0][1] == ["Jonas Petraitis", label]
    assert not re.search(r"[A-Z0-9]{4}", label[7:])  # cannot be read as an upload ID


def test_full_name_is_one_placeholder_and_lone_surname_links_to_it():
    t = "Jonas Petraitis rašė. Petraičiui atsakė Ona."
    typed = dict.fromkeys(["Jonas", "Petraitis", "Petraičiui", "Ona"], "ASMUO")
    assert masked(t, {"rašė", "atsakė"}, typed) == "[ASMUO 1] rašė. [ASMUO 1] atsakė [ASMUO 2]."


def test_ambiguous_first_name_gets_its_own_placeholder():
    t = "Jonas Petraitis ir Jonas Kazlauskas. Jonas paskambino."
    typed = dict.fromkeys(["Jonas", "Petraitis", "Kazlauskas"], "ASMUO")
    assert masked(t, {"ir", "paskambino"}, typed) == "[ASMUO 1] ir [ASMUO 2]. [ASMUO 3] paskambino."


def test_mapping_is_kept_and_extended():
    _, m1 = apply(["Jonas Petraitis"], [[(0, 5, "ASMUO"), (6, 15, "ASMUO")]])
    segs, m2 = apply(["Ona ir Jonas Petraitis"], [[(0, 3, "ASMUO"), (7, 12, "ASMUO"), (13, 22, "ASMUO")]], m1)
    assert m2.items() >= m1.items() and len(m2) == 2
    assert segs[0][-1][1] == list(m1.values())[0]


def test_units():
    assert masked("tel. +370 612 34567, jonas@firma.lt", {"tel"}, {"370": "KODAS", "612": "KODAS", "34567": "KODAS"}) == \
        "tel. [KODAS 1], [KITA 2]"
    t = "Ąžuolyno g. 5, 10101 Vilnius, tel. 861234567"
    typed = {"Ąžuolyno": "ADRESAS", "g": "ADRESAS", "5": "ADRESAS", "10101": "KODAS", "Vilnius": "VIETA", "861234567": "KODAS"}
    assert masked(t, {"tel"}, typed) == "[ADRESAS 1], tel. [KODAS 2]"  # the phone is not part of the address


def test_keep_list_and_laws():
    t = "Vykdytojui ir Užsakovas. Šalys pagal LR elektroninių ryšių įstatymo nuostatas, Valstybinei duomenų apsaugos inspekcijai"
    assert masked(t) == t.replace("nuostatas", "[KITA 1]")


def test_law_names_with_capitals_and_common_words():
    t = "pagal LR Elektroninių ryšių įstatymo 69 straipsnio 2 dalį, Sutartį ar Užsakymą"
    assert masked(t, {"pagal", "straipsnio", "dalį"}) == t
    assert masked("Jonas, Civilinio kodekso", {"Civilinio", "kodekso"}) == "[KITA 1], Civilinio kodekso"


def test_short_numbers_only_in_safe_places():
    t = "5.3. Delspinigiai 0,02 % ir 21%. Ūgis 1.63 m, 69 str."
    assert masked(t, {"Delspinigiai", "Ūgis", "m", "str"}) == t
    assert masked("namas 5, butas 12, kodas 123", {"namas", "butas", "kodas"}) == "namas [KITA 1], butas [KITA 2], kodas [KITA 3]"


def test_numbers_before_units_stay_visible():
    t = "per 30 dienų, 10 (dešimt) darbo dienų, 12 mėn., 30 vnt., 5 kartus, suma 1 846,20 EUR ir 25 €"
    assert masked(t, {"dienų", "dešimt", "darbo", "mėn", "vnt", "kartus", "suma", "EUR"}) == t
    assert masked("tel. 8 612 34567, butas 12, g. 5 Vilnius", {"tel", "butas", "g"}) == "tel. [KODAS 1], butas [KITA 2], g. [KITA 3]"
    assert masked("butas 12 yra šviesus", {"butas", "yra", "šviesus"}) == "butas [KITA 1] yra šviesus"
    assert masked("15 žmonių, 3 asmenų, 2 kg", {"žmonių", "asmenų", "kg"}) == "15 žmonių, 3 asmenų, 2 kg"


def test_public_bodies_from_register_stay_visible():
    t = "Byla Vilniaus apygardos teisme, skundas Teisingumo ministerijai ir Vilniaus miesto savivaldybės administracijai."
    out = masked(t, {"Byla", "skundas"})
    assert "Vilniaus apygardos teisme" in out and "Teisingumo ministerijai" in out
    assert masked("Čekiškės seniūnija išdavė pažymą", {"išdavė", "pažymą"}).startswith("[KITA 1] išdavė")


def test_kept_leaves_other_spans():
    assert kept("Jonas 2026.12.02", [(0, 5, "ASMUO")]) == [(0, 5, "ASMUO")]


def test_keep_lists_are_fast_on_long_text():
    t = "Jonas Petraitis kreipėsi į Vilniaus apygardos teismą. " * 2000
    sp = [(*m.span(), "KITA") for m in EVERY.finditer(t)]
    start = time.time()
    kept(t, sp)
    assert time.time() - start < 2


def test_address_with_lt_postcode_and_quoted_company():
    t = "Liepų g. 5-1, LT-10101 Vilnius"
    typed = {"Liepų": "ADRESAS", "g": "ADRESAS", "5": "ADRESAS", "1": "ADRESAS", "LT": "KODAS", "10101": "KODAS", "Vilnius": "VIETA"}
    assert masked(t, typed=typed) == "[ADRESAS 1]"
    t = "UAB „Debesų tiltas“, kodas"
    assert masked(t, {"kodas"}, dict.fromkeys(["UAB", "Debesų", "tiltas"], "ORGANIZACIJA")) == "UAB „[ORGANIZACIJA 1]“, kodas"  # the legal form stays visible


def test_page_markers_are_never_masked():
    t = "[page 1]\nTekstas"
    assert mask.kept(t, [(0, 8, "KODAS"), (1, 5, "KODAS"), (9, 16, "ASMUO")]) == [(9, 16, "ASMUO")]


def test_a_phone_number_is_one_unit_in_any_format_and_found_even_if_missed():
    texts = ["Tel. (0 5) 211 43 87, faks. (0 5) 2114388.", "Skambinkite 8 5 2114387 arba +370 612 34567."]
    spans = [[(6, 7, "KODAS"), (9, 20, "KODAS")], []]  # the model split one number and missed the rest
    out, mapping = mask.apply(texts, spans)
    sent = [mask.as_sent(s) for s in out]
    first = re.findall(r"\[KODAS \w+\]", sent[0])
    assert len(first) == 2 and first[0] != first[1]  # phone and fax
    assert sent[0].startswith("Tel. [KODAS") and sent[0].endswith("].")
    assert sent[1] == f"Skambinkite {first[0]} arba {sent[1].split(' arba ')[1][:-1]}." and "612" not in sent[1]


def test_company_and_code_wording_does_not_split_one_entity():
    texts = ["UAB „Žalias kalnas“, kodas 123 456 789", "UAB, ŽALIAS KALNAS, kodas 123456789"]
    spans = [[(5, 18, "ORGANIZACIJA"), (27, 38, "KODAS")], [(5, 18, "ORGANIZACIJA"), (26, 35, "KODAS")]]
    out, _ = mask.apply(texts, spans)
    a, b = (re.findall(r"\[\w+ \w+\]", mask.as_sent(s)) for s in out)
    assert a == b


def test_one_name_called_a_person_and_a_company_shares_a_placeholder():
    t = "Įmonė: MĖLYNA, UAB. Skelbiama: Mėlyna."
    out, _ = mask.apply([t], [[(7, 13, "ORGANIZACIJA"), (31, 37, "ASMUO")]])
    labels = re.findall(r"\[\w+ \w+\]", mask.as_sent(out[0]))
    assert len(labels) == 2 and labels[0] == labels[1]


def test_form_labels_and_legal_forms_stay_visible():
    t = "Gatvė, namo nr.: Taikos pr. 12. A. s. LT20. UAB"
    spans = [(0, 5, "VIETA"), (7, 11, "VIETA"), (32, 33, "ASMUO"), (44, 47, "ASMUO")]
    assert mask.kept(t, spans) == [(32, 33, "ASMUO")]  # "A. s." could be initials: stays hidden



def test_second_pass_hides_every_place_of_a_hidden_name():
    t = "Įmonė: MĖLYNA, UAB. Skelbiama: Mėlyna. Mėlynos filialas. mėlyna spalva. Rasa Kalvaitė, Rasa Kalvaitei"
    p = t.index("Rasa")
    out, _ = mask.apply([t], [[(7, 13, "ORGANIZACIJA"), (p, p + 13, "ASMUO")]])
    sent = mask.as_sent(out[0])
    org, person = re.findall(r"\[\w+ \w+\]", sent)[0], re.findall(r"\[ASMUO \w+\]", sent)[0]
    assert sent == (f"Įmonė: {org}, UAB. Skelbiama: {org}. {org} filialas. mėlyna spalva. "  # lowercase: a word
                    f"{person}, {person}")


def test_second_pass_leaves_keep_words_and_short_names():
    out, _ = mask.apply(["Vykdytojas A. Vykdytojas ir A"], [[(0, 10, "ASMUO"), (11, 12, "ASMUO")]])
    assert mask.as_sent(out[0]).endswith("Vykdytojas ir A")


def test_mail_formatting_is_read_as_spaces_with_the_same_positions():
    t = "> _Labas rytas,_ *Svarbu:* jonas_petraitis@x.lt <+370%20612%2034567> 5*3 __"
    r = mask.readable(t)
    assert len(r) == len(t) and "_" not in r.replace("jonas_petraitis", "") and "*" not in r.replace("5*3", "")
    assert "jonas_petraitis" in r and "5*3" in r and "+370   612   34567" in r


def test_phone_in_a_link_shares_the_placeholder():
    out, _ = mask.apply(["Tel. +370 612 34567 <+370%20612%2034567>"], [[]])
    sent = mask.as_sent(out[0])
    a, b = re.findall(r"\[KODAS \w+\]", sent)
    assert a == b and sent == f"Tel. {a} <{a}>"


def test_masked_text_keeps_the_original_characters():
    t = "_Rašo Rasa Kalvaitė._"
    out, _ = mask.apply([t], [[(6, 19, "ASMUO")]])
    assert "".join(x if isinstance(x, str) else x[0] for x in out[0]) == t


def test_second_pass_completes_a_partly_hidden_name():
    mapping = {"ORGANIZACIJA|debes tilt": "[ORGANIZACIJA bbb]"}
    segs = ["Fwd: Re: ", ["DEBESŲ", "[ORGANIZACIJA ccc]"], " TILTO SĄSKAITA"]
    assert mask.fill(segs, mapping) == ["Fwd: Re: ", ["DEBESŲ TILTO", "[ORGANIZACIJA bbb]"], " SĄSKAITA"]
    code = ["Re: ", ["DEBESŲ", "[KODAS ccc]"], " TILTO"]  # a part hidden as a code is left alone
    assert mask.fill(code, mapping) == code
    wider = ["Re: ", ["DEBESŲ TILTO SĄSKAITA", "[ORGANIZACIJA ccc]"]]  # already hidden, and more
    assert mask.fill(wider, mapping) == wider


def test_dates_never_reach_the_address_rule():
    # The address rule read "laikas 2025-06-16" as street "laikas", house 2026, flat 11.
    import re
    from maskcore.boxes.mask import main as maskworker
    seen = []
    rule = maskworker.without_dates(lambda t, found: seen.append(t) or set())
    for t in ["laikas 2025-06-16 10:48", "Nuo 2024-06-28", "inspekcijos 2026 -11-19", "iki 19.11.2026"]:
        rule(t, set())
        assert len(seen[-1]) == len(t) and not re.search(r"\d{4}", seen[-1]), seen[-1]
    rule("Gedimino pr. 11-19", set())
    assert seen[-1] == "Gedimino pr. 11-19"  # a real address is untouched


def test_words_inside_dates_are_not_masked():
    from maskcore.boxes.mask import main as maskworker
    t = "atliko 2026-08-07, kodas 38501011234, Nr. VDI-1958-2026"
    w = lambda s: (t.index(s), t.index(s) + len(s))
    kept = maskworker.not_in_dates(t, {w("2026-08"), w("38501011234"), w("1958")})
    assert kept == {w("38501011234"), w("1958")}


# -- dates that identify a person (type DATA) ---------------------------------
def dsent(*texts, persons=()):
    """as_sent of each text; persons: names to give the model's ASMUO span."""
    spans = [[(t.index(p), t.index(p) + len(p), "ASMUO") for p in persons if p in t] for t in texts]
    out, _ = mask.apply(list(texts), spans)
    return [re.sub(r"\[(\w+) \w{3}\]", r"[\1]", mask.as_sent(o)) for o in out]


def test_birth_word_hides_only_the_date():
    assert dsent("Jonas Jonaitis, gim. 1985-01-09, gyv. Kaune", persons=["Jonas Jonaitis"]) == \
        ["[ASMUO], gim. [DATA], gyv. Kaune"]
    assert dsent("gimusi 1990 m. kovo 3 d. Vilniuje")[0] == "gimusi [DATA] Vilniuje"
    assert dsent("gimęs Vilniuje 09.01.1985")[0] == "gimęs Vilniuje [DATA]"
    assert dsent("Jis gimė 1985 01 09.")[0] == "Jis gimė [DATA]."
    assert dsent("gim. 1985 m.")[0] == "gim. [DATA] m."                    # the year alone
    assert dsent("Petras, g. 1985-01-09")[0] == "Petras, g. [DATA]"
    assert dsent("Gedimino g. 5, 2025-03-14 nutarimas")[0] == "Gedimino g. 5, 2025-03-14 nutarimas"


def test_birth_label_in_a_table_or_next_line():
    assert dsent("Gimimo data\t1985.01.09\tKaunas")[0] == "Gimimo data\t[DATA]\tKaunas"
    assert dsent("Gimimo data:\n09.01.1985")[0] == "Gimimo data:\n[DATA]"
    assert dsent("Gimimo data\n\n\n\nAtskiras tekstas 1985-01-09")[0].endswith("1985-01-09")  # too far


def test_date_before_a_birth_word():
    assert dsent("1985-01-09 gimęs")[0] == "[DATA] gimęs"
    assert dsent("1985 m. gimusi")[0] == "[DATA] m. gimusi"


def test_date_right_after_a_name_only_with_comma_or_bracket_and_a_plausible_age():
    assert dsent("Jonas Jonaitis, 1985-01-09, kreipėsi", persons=["Jonas Jonaitis"])[0] == "[ASMUO], [DATA], kreipėsi"
    assert dsent("Jonas Jonaitis (1985-01-09)", persons=["Jonas Jonaitis"])[0] == "[ASMUO] ([DATA])"
    assert dsent("Jonas Jonaitis 2025-03-14 kreipėsi", persons=["Jonas Jonaitis"])[0] == "[ASMUO] 2025-03-14 kreipėsi"
    assert dsent("Jonas Jonaitis, 2020-01-01", persons=["Jonas Jonaitis"])[0] == "[ASMUO], 2020-01-01"  # age under 14


def test_dates_that_are_not_real_or_not_19xx_20xx_stay():
    assert dsent("gim. 1985-13-45")[0] == "gim. 1985-13-45"
    assert dsent("gim. 1785-01-09")[0] == "gim. 1785-01-09"
    assert dsent("gim. 2999-01-09")[0] == "gim. 2999-01-09"  # in the future


def test_a_birth_date_is_hidden_everywhere_in_the_channel_with_one_placeholder():
    out, mapping = mask.apply(["Ona, gim. 1985-01-09.", "Sutartis 1985.01.09 ir 1985 m. sausio 9 d.", "2025-03-14"],
                              [[], [], []])
    sent = [mask.as_sent(o) for o in out]
    ph = re.findall(r"\[DATA \w{3}\]", sent[0])[0]
    assert sent[1] == f"Sutartis {ph} ir {ph}" and sent[2] == "2025-03-14"


def test_a_date_does_not_join_a_code_next_to_it():
    t = "gim. 1985-01-09 38501091234"
    out, _ = mask.apply([t], [[(16, 27, "KODAS")]])
    assert re.sub(r"(\w+) \w{3}\]", r"\1]", mask.as_sent(out[0])) == "gim. [DATA] [KODAS]"


def test_birth_dates_carry_across_masking_runs():
    # Found earlier: a later upload hides the same date. Found later: earlier uploads are filled in.
    out1, m1 = mask.apply(["Ona, gim. 1985-01-09."], [[]])
    ph = re.findall(r"\[DATA \w{3}\]", mask.as_sent(out1[0]))[0]
    out2, m2 = mask.apply(["Sutartis 1985.01.09"], [[]], m1)
    assert mask.as_sent(out2[0]) == f"Sutartis {ph}"
    old = ["Data 1990-03-03 ir 2025-03-14"]
    _, m3 = mask.apply(["gimusi 1990 m. kovo 3 d."], [[]], m2)
    filled = mask.fill_dates(old, m3)
    ph2 = [l for e, l in m3.items() if e == "DATA|1990-03-03"][0]
    assert mask.as_sent(filled) == f"Data {ph2} ir 2025-03-14"


def test_keep_words_never_open_an_email_address():
    import re as _re
    t = "Rašykite direktorius@salmas.lt arba Direktorius Jonas."
    d = t.index("Direktorius J")
    spans = [(m.start(), m.end(), "KODAS") for m in _re.finditer(r"\w+", t)][1:4] + [(d, d + 11, "KITA")]
    assert [t[a:b] for a, b, _ in spans] == ["direktorius", "salmas", "lt", "Direktorius"]  # word by word, as the model
    out = [t[a:b] for a, b, _ in kept(t, spans)]
    assert out == ["direktorius", "salmas", "lt"]  # the address stays whole; the role word alone is kept visible


def test_abbreviations_are_kept_only_as_written():
    import re as _re
    t = "Kreipėmės į VDI ir VERT, o klinika Vertė ir įmonė Vdi atsisakė."
    spans = [(m.start(), m.end(), "ORGANIZACIJA") for m in _re.finditer(r"\w+", t)]
    left = [t[a:b] for a, b, _ in kept(t, spans)]
    assert "VDI" not in left and "VERT" not in left  # the bodies stay visible
    assert "Vertė" in left and "Vdi" in left  # a company named like an abbreviation stays hidden (2026-12-17)
