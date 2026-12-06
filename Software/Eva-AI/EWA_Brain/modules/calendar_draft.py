"""Wyciąga tytuł i termin z polecenia bez zapisywania wydarzenia."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from .calculator import integer, TEENS, TENS, UNITS
from .memory_manager import normal

ACTION = re.compile(r"\b(?:dodaj|dodac|zapisz|zapisac|wpisz|wpisac|zaplanuj|zaplanowac|"
                    r"zanotuj|zanotowac|umiesc|umiescic|wrzuc|zarezerwuj|zarezerwowac|dopisz|dopisac|"
                    r"dodala|wpisala|zapisala|zaplanowala|zanotowala|dopisala|zarezerwowala|ustaw|utworz)\b")
CALENDAR = re.compile(r"\b(?:kalendarz\w*|wydarzeni\w*)\b")
RELATIVE = {"dzis": 0, "dzisiaj": 0, "jutro": 1, "pojutrze": 2}
WEEKDAYS = ("poniedzialek", "wtorek", "srode", "czwartek", "piatek", "sobote", "niedziele")
MONTHS = ("stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia",
          "wrzesnia", "pazdziernika", "listopada", "grudnia")
DAY = re.compile(r"\b(?:(?:na|w|we)\s+)?(?:najblizsz[ya]\s+)?(?P<value>" + "|".join((*RELATIVE, *WEEKDAYS)) +
                 r"|za (?:tydzien|(?:\d+|[a-z]+) (?:dni|tygodnie))"
                 r"|\d{1,2} (?:" + "|".join(MONTHS) + r")(?: \d{4})?"
                 r"|\d{4}-\d{2}-\d{2}|\d{1,2}\.(?:0?[1-9]|1[0-2])(?:\.\d{4})?)\b")
HINT = "Podaj proszę tytuł, dzień i godzinę, na przykład „zaplanuj trening jutro o 10 rano”."
FOLD = str.maketrans("ĄĆĘŁŃÓŚŹŻąćęłńóśźżABCDEFGHIJKLMNOPQRSTUVWXYZ",
                     "acelnoszzacelnoszzabcdefghijklmnopqrstuvwxyz")
NUMBER = (r"(?:\d+|" + "|".join(TENS) + r")(?:\s+(?:" + "|".join(UNITS) + r"))?"
          r"|(?:" + "|".join((*TEENS, *UNITS, "dwie", "jedna", "jednej")) + r")")
QUANTITY = r"(?:poltorej|pol|\d+[.,]5|(?:" + NUMBER + r")(?: i pol)?)"
HOUR_UNIT = r"(?:godzin(?:y|a|e)?|godz\.?)"
MINUTE_UNIT = r"(?:minut(?:y|e|a)?|min\.?)"
HOUR_COUNT = rf"(?:(?P<hours>{QUANTITY})\s+{HOUR_UNIT}|(?P<one_hour>godzine|godzina))"
MINUTE_COUNT = rf"(?P<minutes>{QUANTITY})\s+{MINUTE_UNIT}"
DURATION = re.compile(r"\b(?:(?:trwajac\w*|trwa(?:c)?|potrwa|na|przez)\s+)?"
                      rf"(?P<value>{HOUR_COUNT}(?:\s+(?:i\s+)?{MINUTE_COUNT}|(?P<half> i pol))?"
                      rf"|(?P<only_minutes>{QUANTITY})\s+{MINUTE_UNIT}|kwadrans)\b")
CLOCK_WORDS = r"(?:rano|wieczorem|po poludniu|w nocy)"
DAY_END = "konca dnia"
TITLE_CUE = r"(?:pod tytulem|o nazwie|ona z nazwie|ona z jej)"
# Tylko przy rzeczowniku „wydarzenie” i pełnym terminie uznajemy zniekształcony początek za polecenie.
EVENT_FRAGMENT = re.compile(r"^(?:(?:dwa domy|dobry|yyy+|prosze)\s+)?wydarzenie\b")
END_PREFIX = r"(?:do konca dnia\s*,?\s*czyli\s+(?:do\s+)?|(?:do|dogodzi)\s+)(?:godziny\s+)?"
FIELD_QUESTIONS = {"title": "Jak nazwać wydarzenie?", "start": "O której ma się zacząć wydarzenie?",
                   "day": "Na jaki dzień je zaplanować?", "end": "Do której ma trwać wydarzenie?",
                   "duration": "Jak długo ma trwać wydarzenie?"}


class MissingField(ValueError):
    def __init__(self, field, fields):
        super().__init__(FIELD_QUESTIONS[field])
        self.field = field
        self.fields = fields


SCAFFOLD = re.compile(r"\b(?:do (?:mojego )?kalendarza|w (?:moim )?kalendarzu|"
                      r"(?:mi )?(?:to|go|je)(?=\s+(?:do|w)\s+(?:(?:mojego|moim) )?kalendarz)|"
                      rf"(?:nowe? )?wydarzenie|{TITLE_CUE}|"
                      r"(?:ktore |ktory |ktora )?(?:zacz[yn]\w*|rozpocz\w*|startuj\w*)"
                      r"(?: sie)?(?=\s*[,;.]?\s*(?:o|od)\b)|"
                      r"(?:czy )?(?:moglabys|mozesz)|prosze(?: cie)?|dla mnie)\b")
DURATION_CUE = re.compile(r"\b(?:trw\w*|potrwa|przez|kwadrans|min(?:ut\w*)?|godz(?:in(?:y|e|a)?)?)\b")
BOUND_CUE = re.compile(r"\bdo\s+(?!(?:mojego\s+)?kalendarza\b)(?=(?:godziny\s+)?(?:\d|\w+ej\b))")
DATE_CUE = re.compile(r"\b(?:jutr\w*|dzis\w*|pojutrze|tydzien|dnia|pazdziernika|grudnia|stycznia)\b")
CONNECTORS = re.compile(r"^(?:(?:mi|prosze|to|ze|mam|na|w|we)\b[\s,]*)+", re.I)


def key(text):
    return normal(text).replace("ł", "l")


def inferred_command(text):
    """Przyjmij skrót z rzeczownikiem, dniem i godziną. Pytanie lub zaprzeczenie ma osobną obsługę."""
    words = key(text)
    lead = EVENT_FRAGMENT.match(words)
    if (lead and DAY.search(words) and re.search(r"\b(?:o|od) (?:godzin(?:ie|y) |\d|\w+ej\b)", words)
            and not re.search(r"\b(?:nie|anuluj|usun|odwolaj|czy|kiedy|pomin|przenies)\b", words)
            and "?" not in text):
        return "Dodaj wydarzenie " + text[lead.end():].lstrip()
    return text


def wants_event(text):
    words = key(text)
    action = ACTION.search(words)
    if not action or re.search(r"\b(?:nie|gdyby|gdybym|jak)\b", words[:action.start()]):
        return False
    if action.group().endswith("la") and not re.search(r"\b(?:chcialbym|chcialabym|prosze|zebys|bys)\b", words[:action.start()]):
        return False
    if CALENDAR.search(words):
        return True
    if action.group() in {"ustaw", "utworz"}:
        return False
    lead = re.sub(r"^(?:(?:ewa|eva|prosze|czy|mozesz|moglabys)[, ]+)+", "", words)
    return bool(ACTION.match(lead) and DAY.search(words)
                and not re.search(r"\b(?:github\w*|repo\w*|[ck]om{1,2}it\w*|fakt|pamieci)\b", words))


def day_value(text, today):
    value = key(text)
    if value in RELATIVE:
        return today + timedelta(days=RELATIVE[value])
    if value in WEEKDAYS:
        return today + timedelta(days=(WEEKDAYS.index(value) - today.weekday()) % 7)
    if value == "za tydzien":
        return today + timedelta(weeks=1)
    if value.startswith("za "):
        _, count, unit = value.split()
        return today + timedelta(days=numeric(count) * (7 if unit == "tygodnie" else 1))
    if " " in value:
        parts = value.split()
        return date(int(parts[2]) if len(parts) == 3 else today.year, MONTHS.index(parts[1]) + 1, int(parts[0]))
    if "." in value:
        parts = [int(n) for n in value.split(".")]
        return date(parts[2] if len(parts) == 3 else today.year, parts[1], parts[0])
    return date.fromisoformat(value)


def numeric(text):
    words = key(text).split()
    if words and words[0] in {"dwie", "jedna", "jednej"}:
        words[0] = "dwa" if words[0] == "dwie" else "jeden"
    return integer(words)


def quantity(value):
    if value in {"pol", "poltorej"}:
        return 0.5 if value == "pol" else 1.5
    if re.fullmatch(r"\d+[,.]5", value):
        return float(value.replace(",", "."))
    return numeric(value.removesuffix(" i pol")) + (0.5 if value.endswith(" i pol") else 0)


def duration_value(value):
    if not value:
        return 60
    match = DURATION.fullmatch(key(value))
    if not match:
        raise ValueError("Podaj proszę czas trwania w godzinach lub minutach.")
    if match["value"] == "kwadrans":
        return 15
    hours = quantity(match["hours"]) if match["hours"] else int(bool(match["one_hour"]))
    minutes = quantity(match["minutes"] or match["only_minutes"] or "zero")
    total = 60 * hours + minutes + (30 if match["half"] else 0)
    if total <= 0 or int(total) != total:
        raise ValueError("Podaj dodatni czas trwania w pełnych minutach.")
    return int(total)


def clock_pattern(hours):
    hour = "|".join(sorted((key(h) for h in hours), key=len, reverse=True))
    numeric_or_word = rf"(?:{hour}|{NUMBER})"
    return (rf"(?:(?P<special>polnocy|polnoc|poludnie|poludnia)|(?P<half_clock>wpol do |w pol do |pol do )?(?P<h>{numeric_or_word})(?:(?:[:.](?P<m>\d+))|"
            rf"(?:\s+(?P<spoken>{NUMBER})))?(?:\s+(?P<part>{CLOCK_WORDS}))?)")


def clock_value(match, hours):
    if match["special"]:
        return time(0 if match["special"].startswith("polnoc") else 12)
    by_name = {key(word): index for index, word in enumerate(hours)}
    h = by_name.get(match["h"])
    if h is None:
        h = numeric(match["h"])
    m = int(match["m"]) if match["m"] is not None else numeric(match["spoken"] or "zero")
    part = match["part"]
    if part in {"po poludniu", "wieczorem"} and 1 <= h < 12:
        h += 12
    if h == 12 and part == "w nocy":
        h = 0
    if match["half_clock"]:
        if m or not 0 <= h <= 23:
            raise ValueError("Niejednoznaczna godzina")
        return time((h - 1) % 24, 30)
    return time(h, m)


def local_stamp(day, clock, zone):
    stamp = datetime.combine(day, clock, tzinfo=zone)
    if stamp.utcoffset() != stamp.replace(fold=1).utcoffset():
        raise ValueError("Ta godzina wypada w czasie zmiany zegara. Podaj inną godzinę.")
    return stamp


def interval(day, start, end_clock, duration, zone, day_end=False):
    begin = local_stamp(day, start, zone)
    if day_end or end_clock is not None:
        if end_clock == start and not day_end:
            raise ValueError("Początek i koniec są o tej samej godzinie. Podaj czas trwania.")
        end_day = day + timedelta(days=int(day_end or end_clock < start))
        end = local_stamp(end_day, time.min if day_end else end_clock, zone)
        if duration and end.timestamp() - begin.timestamp() != 60 * duration_value(duration):
            raise ValueError("Czas trwania i godzina końca są różne. Który termin mam przyjąć?")
    else:
        end = datetime.fromtimestamp(begin.timestamp() + 60 * duration_value(duration), zone)
    return begin, end


def one(matches):
    if len(matches) > 1:
        raise ValueError("Usłyszałam kilka terminów. Podaj proszę jeden.")
    return matches[0] if matches else None


def event_parts(text, now, hours, extract=None):
    original = " ".join(text.split())
    plain = original.translate(FOLD)
    clock = clock_pattern(hours)
    if re.search(r"\b(?:codziennie|cyklicznie|co (?:dzien|tydzien|miesiac))\b", plain):
        raise ValueError("Mogę dodać pojedyncze wydarzenie. Podaj dzień jednego terminu.")
    if re.search(r"(?<!\w)-\s*\d+(?:[.,]\d+)?\s*(?:godz|min)", plain):
        raise ValueError("Podaj dodatni czas trwania.")
    prefix = (rf"\b(?:(?P<end_pre>{END_PREFIX})|(?P<pre>o|od|okolo)\s+(?:godzin(?:ie|y)\s+)?|"
              r"w\s+(?=poludnie\b)|(?=\d{1,2}:|wpol do |w pol do |pol do ))")
    clocks = list(re.finditer(prefix + rf"(?P<clock>{clock})" + r"\b(?![:.]\d)", plain))
    midnight = one([m for m in re.finditer(r"\bdo konca dnia\b", plain)
                    if not any(c.start() == m.start() for c in clocks)])
    durations = [m for m in DURATION.finditer(plain)
                 if not any(c.start() <= m.start("value") < c.end() for c in clocks)]
    duration = one(durations)
    day = one([m for m in DAY.finditer(plain) if not any(
        item.start() <= m.start("value") < item.end() for item in (*clocks, *durations))])
    start = one([m for m in clocks if not m["end_pre"]])
    end = one([m for m in clocks if m["end_pre"]])
    if midnight and (end or re.match(r"\s*,?\s*czyli\b", plain[midnight.end():])):
        raise ValueError("Podaj proszę jedną godzinę końca wydarzenia.")
    fields = {"day": day["value"] if day else "", "start": "", "end": DAY_END if midnight else "",
              "duration": duration["value"] if duration else ""}
    for field, match in (("start", start), ("end", end)):
        if match:
            fields[field] = match["clock"]
    spans = [m.span() for m in [day, *clocks, midnight, duration] if m]
    # „okazji piwo” w logu następowało bezpośrednio po terminie, w miejscu „o nazwie”.
    for _, stop in tuple(spans):
        marker = re.match(r"\s+(?:okazji|okazje)\s+(?=\w)", plain[stop:])
        if marker:
            spans.append((stop, stop + marker.end()))
    uncertain_start = False
    if start:
        # Gdy nazwa jest wyraźnie oznaczona, pojedynczy wtręt między początkiem a
        # długością („od 22 ręce dwie godziny”) nie musi trafić do nazwy wydarzenia.
        bounds = [m for m in (end, duration) if m and m.start() >= start.end()]
        if bounds:
            bound = min(bounds, key=lambda match: match.start())
            gap = plain[start.end():bound.start()].strip(" ,.")
            name_outside = re.search(TITLE_CUE, plain[:start.start()] + " " + plain[bound.end():])
            named_after = re.match(r"\s+(?:okazji|okazje)\s+", plain[bound.end():])
            if gap and (name_outside or named_after) and not DAY.search(gap):
                fillers = {"az", "a", "i", "i az", "a trwa", "potrwa", "trwa", "yyy", "ee", "hmm"}
                if bound is duration:
                    fillers.add("rece")
                uncertain_start = gap not in fillers
                spans.append((start.end(), bound.start()))
    clipped = re.search(r"\btrwajac\w*\s*[.,!?]*$", plain)
    if clipped and not duration:
        spans.append(clipped.span())
    spans.extend(m.span() for pattern in (ACTION, SCAFFOLD) for m in pattern.finditer(plain))
    wake = re.match(r"^(?:ewa|eva)[, ]+", plain)
    if wake:
        spans.append(wake.span())
    chars = list(original)
    for a, b in spans:
        chars[a:b] = " " * (b - a)
    title = " ".join("".join(chars).strip(' .,!?:;„”"').split())
    prefix = CONNECTORS.match(title.translate(FOLD))
    if prefix:
        title = title[prefix.end():].strip()
    title = title.strip(' .,!?:;„”"')
    remaining = title.translate(FOLD)
    need_model = (key(title) not in key(original)
                  or DURATION_CUE.search(remaining) or BOUND_CUE.search(remaining)
                  or DATE_CUE.search(remaining) or re.search(r"\b(?:za kwadrans|wpol do|za (?:piec|dziesiec|pietnascie))\b", remaining)
                  or re.search(r"\b(?:chce|chcial\w*|bedzie|odby\w*|nazw\w*|jako|zeby|ktore|start|koniec)\b", remaining))
    if need_model:
        if not extract:
            raise ValueError(HINT)
        choice = extract(original)
        if not choice or set(choice) != {"title", "day", "start", "end", "duration"}:
            raise ValueError(HINT)
        # Model wybiera wyłącznie fragmenty wypowiedzi. Terminy znalezione jednoznacznie mają pierwszeństwo.
        if any(not isinstance(v, str) or (v and key(v) not in key(original)) for v in choice.values()):
            raise ValueError(HINT)
        title = choice["title"].strip()
        if not title:
            raise ValueError(HINT)
        # Przywróć pisownię oryginału, nawet gdy model zwrócił małe litery.
        source_index = plain.find(title.translate(FOLD))
        if source_index < 0:
            raise ValueError(HINT)
        title = original[source_index:source_index + len(title)]
        for field in fields:
            fields[field] = fields[field] or key(choice[field])
        if (DURATION_CUE.search(remaining) and not fields["duration"]
                or BOUND_CUE.search(remaining) and not fields["end"]):
            raise ValueError("Powtórz proszę czas trwania albo godzinę końca wydarzenia.")
    if uncertain_start:
        fields["start"] = ""
    if clipped and not fields["duration"]:
        fields["duration_requested"] = True
    return resolve_fields(dict(fields, title=title), now, hours)


def resolve_fields(fields, now, hours):
    required = ["day", "start", "title"]
    if fields.get("duration_requested") and not fields["end"]:
        required.append("duration")
    for field in required:
        if not fields[field]:
            if fields["day"]:
                try:
                    fields["day"] = day_value(fields["day"], now.date()).isoformat()
                except (ValueError, OverflowError):
                    raise ValueError(HINT) from None
            raise MissingField(field, fields)
    title = fields["title"]
    clock = clock_pattern(hours)
    if len(title) > 160:
        raise ValueError(HINT)
    date_match = DAY.fullmatch(fields["day"])
    first = re.fullmatch(clock, fields["start"])
    day_end = fields["end"] == DAY_END
    last = re.fullmatch(clock, fields["end"]) if fields["end"] and not day_end else None
    dur = DURATION.fullmatch(fields["duration"]) if fields["duration"] else None
    if not date_match or not first or (fields["end"] and not day_end and not last) or (fields["duration"] and not dur):
        raise ValueError(HINT)
    try:
        event_day = day_value(date_match["value"], now.date())
        return (title, *interval(event_day, clock_value(first, hours), clock_value(last, hours) if last else None,
                                 dur["value"] if dur else "", now.tzinfo, day_end))
    except (ValueError, OverflowError, OSError) as exc:
        if isinstance(exc, ValueError) and str(exc).startswith(("Ta godzina", "Początek", "Czas trwania", "Podaj")):
            raise
        raise ValueError("Data lub godzina jest niepoprawna. " + HINT) from None
