"""Full-field grammars. No implication about test identity, clinical benefit or significance."""
import re
import unicodedata

ROLE = "masked_role"
DIRECTION = "grip_strength.direction"
COMPARATOR = "comparator.kind"
ACTIVITY = "distance_at_six_minutes.activity"
FIELDS = {ROLE, DIRECTION, COMPARATOR, ACTIVITY}

# Explicit roles only. Allocation concealment alone does not establish masking.
_MASKED = {
    "en": (r"(?:the )?(?:outcome )?(?:assessors|evaluators)", r"(?:the )?participants",
           r"(?: (?:were|are))? (?:masked|blinded)"),
    "ru": (r"оценщики исходов", r"участники", r"(?: были)? ослеплены"),
    "de": (r"(?:die )?(?:endpunktprüfer|ergebnisbewerter)", r"(?:die )?teilnehmer",
           r"(?: (?:waren|sind))? (?:verblindet|maskiert)"),
    "es": (r"(?:los )?evaluadores de resultados", r"(?:los )?participantes",
           r"(?: fueron)? (?:cegados|enmascarados)"),
}
_COMPARISONS = {
    "en": (r"(?:versus|vs\.?|compared (?:with|to))", "placebo", "usual care"),
    "ru": (r"(?:против|в сравнении с|по сравнению с)", "плацебо", "обычного лечения"),
    "de": (r"(?:gegen|vs\.?|verglichen mit)", "placebo", "übliche versorgung"),
    "es": (r"(?:frente a|vs\.?|en comparación con)", "placebo", "atención habitual"),
}
# Slots are tied to both the measure and the predicate. Never search for a directional word alone.
_GRIP = {
    "en": (r"(?:hand)?grip strength", r"(?:increased|rose)", r"(?:decreased|fell)"),
    "ru": (r"сила (?:хвата|сжатия кисти)", r"(?:выросла|увеличилась)", r"(?:снизилась|уменьшилась)"),
    "de": (r"(?:die )?(?:hand)?griffkraft", r"(?:stieg|nahm zu)", r"(?:sank|nahm ab)"),
    "es": (r"(?:la )?fuerza de (?:agarre|prensión)", "aumentó", "disminuyó"),
}
_NOMINAL = {
    "en": (r"an increase in (?:hand)?grip strength was observed",
           r"a decrease in (?:hand)?grip strength was observed"),
    "ru": (r"отмечен рост силы хвата", r"отмечено снижение силы хвата"),
    "de": (r"ein anstieg der (?:hand)?griffkraft wurde beobachtet",
           r"ein rückgang der (?:hand)?griffkraft wurde beobachtet"),
    "es": (r"se observó un aumento (?:de|de la) fuerza de (?:agarre|prensión)",
           r"se observó una disminución (?:de|de la) fuerza de (?:agarre|prensión)"),
}
_DISTANCE = {
    "en": (r"(?:6|six)[- ]minute (?:walk|walking) distance", r"(?:6|six)[- ]minute cycling distance"),
    "ru": (r"дистанция ходьбы за (?:6|шесть) (?:мин|минут)",
           r"дистанция (?:езды )?на велосипеде за (?:6|шесть) (?:мин|минут)"),
    "de": (r"gehstrecke in (?:6|sechs) (?:min|minuten)", r"radstrecke in (?:6|sechs) (?:min|minuten)"),
    "es": (r"distancia (?:a pie|caminada) en (?:6|seis) (?:min|minutos)",
           r"distancia en bicicleta en (?:6|seis) (?:min|minutos)"),
}


def activity_candidates(raw):
    """S3 is a literal activity label, independently of time, distance or polarity."""
    text = unicodedata.normalize("NFC", raw).lower()
    labels = {"walking": r"walk|walked|walking|ходьбы|пешком|gehstrecke|zu fuß|caminada|a pie|andando",
              "cycling": r"cycling|cycled|велосипеде|radstrecke|bicicleta"}
    return sorted(k for k, pattern in labels.items() if re.search(r"\b(?:" + pattern + r")\b", text))


def match(field, text):
    """Return canonical projection and grammar name, or abstain on any extra clause."""
    if field == ROLE:
        for lang, (assessors, participants, predicate) in _MASKED.items():
            for value, role in (("assessors", assessors), ("participants", participants)):
                if re.fullmatch(role + predicate, text) or (
                        lang == "ru" and re.fullmatch(r"(?:были )?ослеплены " + role, text)):
                    return value, "mask." + lang
    elif field == COMPARATOR:
        for lang, (prefix, placebo, usual) in _COMPARISONS.items():
            for value, label in (("placebo", placebo), ("usual_care", usual)):
                if re.fullmatch(prefix + " " + label, text):
                    return value, "comparator." + lang
        if text == "контрольная группа получала плацебо":
            return "placebo", "control_arm.ru"
    elif field == DIRECTION:
        for lang, (measure, up, down) in _GRIP.items():
            for i, predicate in enumerate((up, down)):
                if (re.fullmatch(measure + " " + predicate, text) or
                        (lang == "es" and re.fullmatch(predicate + " " + measure, text)) or
                        re.fullmatch(_NOMINAL[lang][i], text)):
                    return ("increase", "decrease")[i], "grip." + lang
    elif field == ACTIVITY:
        for lang, forms in _DISTANCE.items():
            for i, pattern in enumerate(forms):
                if re.fullmatch(pattern, text):
                    return ("walking", "cycling")[i], "distance_6min." + lang
        m = re.fullmatch(r"distance (walked|cycled) in (?:6|six) minutes", text)
        if m:
            return ("walking" if m[1] == "walked" else "cycling"), "distance_6min.passive.en"
    return None
