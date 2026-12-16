"""Jawne polecenia scen SmartRoom. Czas oznacza długość, nigdy odroczony start."""
import re
from .calculator import integer
from .light_commands import request_text

TOPIC = "smartroom/workshop/led_controller/scene"
SLEEP_SECONDS = 1800
SCENES = {
    "ognisko": "fire", "ogniska": "fire", "kominek": "fireplace", "zar": "embers",
    "swiece": "candle", "swieczke": "candle", "zorze": "aurora", "zorze polarna": "aurora",
    "ocean": "ocean", "las": "forest", "chmury": "clouds", "gwiazdy": "stars",
    "lawe": "lava", "oddychanie": "breath", "tecze": "rainbow", "teczowe swiatlo": "rainbow",
    "wschod slonca": "sunrise", "zachod slonca": "sunset", "tryb snu": "sleep",
    "swiatlo nocne": "night_light", "tryb nocny": "night_light", "lampke nocna":"night_light",
    "swiatlo do czytania": "reading", "tryb czytania": "reading", "czytanie": "reading",
    "swiatlo do pracy": "focus", "tryb pracy":"focus", "swiatlo ksiezyca": "moonlight",
    "skaner": "scanner", "fale": "wave", "meteor": "meteor", "gradient": "gradient",
    "pomodoro": "pomodoro", "odliczanie": "countdown", "zmiane kolorow": "color_cycle",
    "stale swiatlo": "solid", "iskry": "sparkle", "cykl efektow": "playlist",
    "komete": "comet", "reaktor lukowy": "arc_reactor", "brame reaktora": "reactor_gate",
    "start zbroi": "suit_boot", "ladowanie repulsora": "repulsor_charge",
    "lagodne wygaszanie":"soft_off", "lagodne rozjasnianie":"soft_on",
    "powiadomienie":"notification", "test kolorow":"sequence", "test rgb":"sequence",
}
TARGETS = {"na lozku":"bed", "przy lozku":"bed", "pod lozkiem":"bed",
           "na polce":"shelf", "na szafce":"shelf", "na obu paskach":"both",
           "na obydwu paskach":"both", "wszedzie":"both", "na obu":"both",
           "na polce i na lozku":"both", "na lozku i na polce":"both",
           "na pasku przy lozku":"bed", "na pasku na polce":"shelf"}
RGB = [[0,"FF0000",100],[3,"FF0000",100],[4,"00FF00",100],[7,"00FF00",100],
       [8,"0000FF",100],[11,"0000FF",100],[12,"FFFFFF",100],[15,"FFFFFF",100]]


def duration(phrase):
    for suffix in (" przez pol godziny", " na pol godziny", " przez pol godzine"):
        if phrase.endswith(suffix):
            return phrase[:-len(suffix)].rstrip(","), 1800
    unit = re.search(r" (sekund(?:e|y|a)?|minut(?:e|y|a)?|godzin(?:e|y|a)?)$", phrase)
    if not unit:
        return phrase, None
    scale = {"s":1, "m":60, "g":3600}[unit[1][0]]
    words = phrase[:unit.start()].split()
    for size in (3, 2, 1):
        if len(words) <= size:
            continue
        try:
            n = integer([{"jedna":"jeden","dwie":"dwa"}.get(w,w) for w in words[-size:]])
        except ValueError:
            continue
        prefix = " ".join(words[:-size])
        return re.sub(r" (?:przez|na|w ciagu)$", "", prefix).rstrip(","), n*scale
    if words and words[-1] in ("na","przez") and unit[1].endswith("e"):
        return " ".join(words[:-1]).rstrip(","), scale
    return phrase, None


def parse_scene(text):
    phrase = request_text(text)
    target = seconds = None
    for _ in range(2):
        if seconds is None:
            phrase, seconds = duration(phrase)
        if target is None:
            for suffix in sorted(TARGETS, key=len, reverse=True):
                if phrase.endswith(" " + suffix):
                    target = TARGETS[suffix]
                    phrase = phrase[:-(len(suffix)+1)].rstrip(",")
                    break
    if phrase in {"dobranoc", "dobra noc", "ide spac", "czas spac", "dobranoc ewa", "dobranoc, ewa"}:
        effect = "sleep"
    else:
        hit = re.fullmatch(r"(?:wlacz|uruchom|ustaw|zapal)(?: mi)? (?:efekt |scene )?(.+)", phrase)
        if not hit or hit[1] not in SCENES:
            return None
        # Keep legacy playlist switches for bare commands such as „włącz kometę”.
        if hit[1] in {"komete", "tecze", "oddychanie"} and not target and not seconds and "scene " not in phrase:
            return None
        effect = SCENES[hit[1]]
    if seconds is not None and not 1 <= seconds <= 86400:
        return {"error": "Podaj czas od jednej sekundy do doby."}
    both = effect in ("sleep","sunset","soft_off","sequence")
    scene = {"target": target or ("both" if both else "bed"), "effect": effect}
    if effect == "sequence":
        if seconds is not None:
            return {"error":"Test kolorów trwa piętnaście sekund."}
        scene.update(keyframes=RGB, brightness=20, on_finish="restore")
    elif seconds is not None:
        scene["duration_s"] = seconds
    elif effect in ("sleep","sunset","sunrise"):
        scene["duration_s"] = SLEEP_SECONDS if effect == "sleep" else 1800
    return {"action": "scene", "scene": scene}
