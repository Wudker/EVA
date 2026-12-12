"""Jedna pomyłka w długim słowie. Tylko w ustalonym miejscu frazy."""
import re


def near(word, expected):
    """Jeden brak, nadmiar, podmiana lub zamiana miejscami dwóch sąsiadów."""
    if word == expected:
        return True
    if not word.isalpha() or abs(len(word) - len(expected)) > 1:
        return False
    if len(word) > len(expected):
        word, expected = expected, word
    i = next((i for i, (x, y) in enumerate(zip(word, expected)) if x != y), len(word))
    if len(word) != len(expected):
        return word[i:] == expected[i+1:]
    return (word[i+1:] == expected[i+1:] or
            (word[i:i+2][::-1] == expected[i:i+2] and word[i+2:] == expected[i+2:]))


def light_words(text):
    """Nie dopasowuj czasowników, negacji, liczb, lokalizacji ani samodzielnego „świata”."""
    if not re.match(r"^(?:zgas|zapal|wlacz|wylacz|zaswiec|ustaw jasnosc|sprawdz stan|podaj stan)\b", text):
        return text

    def fix(pair):
        group, noun = pair.groups()
        if not near(group, "wszystkie"):
            return pair[0]
        if noun.startswith("swi") and near(noun, "swiatla"):
            return "wszystkie swiatla"
        if noun in ("led", "ledy", "oswietlenie", "paski"):
            return "wszystkie " + noun
        return pair[0]

    return re.sub(r"\b(wsz[a-z]{4,8}) ([a-z]+)\b", fix, text)


def calendar_words(text):
    """Wywołuj tylko w parserze pytań o odczyt, po wyodrębnieniu dnia."""
    match = re.fullmatch(r"(co mam?|co jest|jakie mam plany) w (?:moim )?(kal[a-z]+)", text)
    if match and near(match[2], "kalendarzu"):
        subject = "co mam" if match[1] == "co ma" else match[1]
        return subject + " w kalendarzu"
    match = re.fullmatch(r"((?:sprawdz|pokaz|odczytaj|przeczytaj)(?: mi)? (?:moj )?)?(kal[a-z]+)", text)
    if match and near(match[2], "kalendarz"):
        return (match[1] or "") + "kalendarz"
    return text
