"""Publiczny GitHub Wudkera. Jedyny transport to anonimowy GET do api.github.com."""
from __future__ import annotations

import http.client
import json
import re
import time
from urllib.parse import urlencode

from .light_commands import request_text

OWNER = "Wudker"
HOST = "api.github.com"
REPO_NAME = re.compile(r"(?!\.{1,2}$)[A-Za-z0-9_.-]{1,100}\Z")
COMMIT = re.compile(r"\b(?:[ck]om{1,2}it\w*|[ck]om{1,2}icie)\b")
CONTEXT = re.compile(r"\b(?:github\w*|repo(?:zytori\w*)?|pull request\w*)\b")
MODIFY = re.compile(r"\b(?:wrzuc\w*|wypchn\w*|push\w*|(?:za)?pusz\w*|(?:za)?push\w*|"
                    r"(?:za)?[ck]om{1,2}ituj\w*|opublikuj|zrob|stworz|utworz|dodaj|dodawaj|dopis\w*|"
                    r"usun\w*|skasuj|zmien|edytuj|zamknij|otworz|scal|zmerguj|wyslij|zapisz)\b")
# Po usunięciu słów pytania wszystkie pozostałe słowa muszą wskazać jedno repo.
FILLER = set("""
    a co czym czego byl byla bylo jest dotyczyl dotyczy dotyczyla dotyczylo dotyczyly mowi mowil
    ostatni ostatniego ostatnim ostatnia ostatnio ostatnie ostatniej najnowszy najnowszego najnowszym
    najnowsza najnowsze najnowszych najnowszej zmiany zmiana zmian zmianie zmianach zmienilo zmienilem
    zrobilem nowego sie zrobiono wprowadzono jaki jaka jakie jak tytul opis opisu opisem opisie
    tresc tresci wedlug trescia przeczytaj przeczytac odczytaj odczytac podaj pokaz powiedz powiedziec
    sprawdz sprawdzic stresc streszczenie podsumuj podsumowanie opowiedz mi prosze doslownie zacytuj
    na w we z ze o u do dla i moim moj moje moich mojego mojej calym wszystkich koncie konta
    projekt projektu projekcie projektach projektow repozytorium repozytoriach repozytoriow repozytoria
    repo github githubie githubu githubem githubowi githuba githubowy githubowego githubowym to ten tym
    czy polsku po tam napisales napisalem napisal robilem autor krotko prosilbym slowami wlasnymi
    informacje temat przetlumacz wyjasnij skrocie ostatnich
""".split())
ALIASES = {"eva": ("ewa", "ewy", "ewie", "evy"), "smartroom": ("smallrum", "smartrum", "smartroomie"),
           "solarbank": ("solarbanka", "solarbanku"), "weatherstation": ("pogodynka", "pogodynce"),
           "hotdog": ("hotdoga", "hotdogu")}


class GitHubError(Exception):
    pass


def read_json(path):
    connection = http.client.HTTPSConnection(HOST, timeout=5)
    try:
        connection.request("GET", path, headers={"Accept": "application/vnd.github+json",
                                                "User-Agent": "EWA-commit-reader"})
        response = connection.getresponse()
        if response.status in (403, 429):
            if (response.status == 429 or response.getheader("X-RateLimit-Remaining") == "0"
                    or response.getheader("Retry-After")):
                raise GitHubError("GitHub chwilowo ograniczył liczbę odczytów. Spróbuj później.")
            raise GitHubError("GitHub odmówił publicznego odczytu.")
        if response.status == 409:
            raise GitHubError("To repozytorium nie ma jeszcze commitów.")
        if response.status == 404:
            raise GitHubError("Nie widzę tego repozytorium w publicznych danych GitHuba.")
        if response.status != 200:
            raise GitHubError(f"GitHub zwrócił błąd HTTP {response.status}.")
        data = response.read(1_048_577)
        if len(data) > 1_048_576:
            raise GitHubError("Odpowiedź GitHuba jest za duża.")
        return json.loads(data)
    finally:
        connection.close()


def repo_key(name):
    return re.sub("[^a-z0-9]", "", name.lower())


def github_request(text):
    words = request_text(text)
    words = re.sub(r"\bgit\s+(?:hub|hab)", "github", words)
    commit = COMMIT.search(words)
    git_command = re.search(r"\bgit (?:push|commit|merge|rebase)\b", words)
    if not commit and not git_command and not CONTEXT.search(words):
        return None
    if re.match(r"^(?:co to (?:jest|sa)|czym (?:jest|sa)|jak (?:dziala|zrobic|utworzyc))\b", words):
        return None
    if git_command or MODIFY.search(words) or re.search(r"\bnie (?:dodawaj|zapisuj|wrzucaj|wysylaj)\b", words):
        return {"reply": "Mam dostęp do GitHuba tylko do odczytu. Mogę przeczytać opis ostatniego commita."}
    if not commit and re.search(r"\b(?:repozytoria|repozytoriow|projekty|projektow)\b", words) and re.search(
            r"\b(?:wymien|lista|liste|pokaz|jakie|podaj|przeczytaj)\b", words):
        return {"list": True}
    if not commit and not re.search(r"\b(?:zmienilo|zmienilem|zmiany|nowego)\b", words):
        return {"reply": "Mogę sprawdzić ostatni commit. Powiedz na przykład „O czym był ostatni commit w SmartRoom?”"}
    # Nie zamieniaj nieznanej nazwy na zapytanie o całe konto.
    if "://" in words or re.search(r"(?<![\w.-])(?!wudker/)[\w.-]+/", words):
        return {"reply": "Czytam publiczne projekty konta Wudker. Podaj nazwę repozytorium."}
    rest = COMMIT.sub(" ", words)
    rest = re.sub(r"\bwudker/|\b(?:koncie|konta|githubie|github) wudker\b", " ", rest)
    marker = re.search(r"\b(?:w|dla|z) (?:repozytorium|repo|projekcie|projektu)\s+", rest)
    if marker and rest[marker.end():].strip():
        rest = rest[marker.end():]
    mine = (re.search(r"\bmoj(?:ego|im)? (?:ostatni\w* |najnowsz\w* )?" + COMMIT.pattern, words)
            or re.search(r"\b(?:zmienilem|zrobilem|napisalem)\b", words))
    words_left = re.findall(r"[a-z0-9_.-]+", rest)
    terms = [word.strip(".") for word in words_left if word.strip(".-") and word.strip(".") not in FILLER]
    return {"target": " ".join(terms),
            "mine": bool(mine),
            "verbatim": bool(re.search(r"\b(?:przeczyta\w*|odczyta\w*|zacytuj|doslownie|podaj (?:tytul|opis))\b", words))}


class GitHubReader:
    def __init__(self, *, fetch=read_json, summarize=None, clock=time.monotonic):
        self.fetch = fetch
        self.summarize = summarize
        self.clock = clock
        self.names = []
        self.names_until = 0.0
        self.last_summary = None

    def repositories(self):
        if self.clock() < self.names_until:
            return self.names
        result, page = [], 1
        while True:
            rows = self.fetch(f"/users/{OWNER}/repos?type=owner&sort=full_name&per_page=100&page={page}")
            if not isinstance(rows, list):
                raise ValueError("lista repozytoriów")
            for row in rows:
                if (row["owner"]["login"].casefold() == OWNER.casefold() and row["private"] is False
                        and REPO_NAME.fullmatch(row["name"])):
                    result.append(row["name"])
            if len(rows) < 100:
                break
            page += 1
        self.names, self.names_until = result, self.clock() + 300
        return result

    def read_commit(self, target, mine):
        if not target:
            params = urlencode({"q": f"user:{OWNER} author:{OWNER}", "sort": "committer-date",
                                "order": "desc", "per_page": 1})
            search = self.fetch("/search/commits?" + params)
            if search.get("incomplete_results") is not False:
                raise GitHubError("GitHub nie zakończył wyszukiwania. Podaj nazwę repozytorium albo spróbuj za chwilę.")
            if not search["items"]:
                raise GitHubError("Nie znalazłam Twojego commita w publicznych repozytoriach konta Wudker.")
            row = search["items"][0]
            repo = row["repository"]
            if (repo["owner"]["login"].casefold() != OWNER.casefold() or repo["private"] is not False
                    or not REPO_NAME.fullmatch(repo["name"])):
                raise ValueError("repozytorium spoza konta")
            return repo["name"], row

        names = self.repositories()
        target_key = repo_key(target)
        exact = [name for name in names if name.casefold() == target.casefold()]
        matches = exact or [name for name in names if target_key in (repo_key(name), *ALIASES.get(repo_key(name), ()))]
        if len(matches) != 1:
            if matches:
                raise GitHubError("Do tej nazwy pasuje kilka repozytoriów: " + ", ".join(matches) + ". Powtórz pytanie z pełną nazwą repozytorium.")
            raise GitHubError(f"Nie rozpoznałam publicznego repozytorium „{target}” na koncie {OWNER}.")
        name = matches[0]
        params = {"per_page": 1}
        if mine:
            params["author"] = OWNER
        rows = self.fetch(f"/repos/{OWNER}/{name}/commits?" + urlencode(params))
        if not rows:
            raise GitHubError(f"W {name} nie znalazłam pasującego commita.")
        return name, rows[0]

    def answer(self, request):
        result = {"source": "github", "type": "answer"}
        if "reply" in request:
            return {**result, "text": request["reply"]}
        try:
            if request.get("list"):
                names = self.repositories()
                if not names:
                    return {**result, "text": f"Nie widzę publicznych repozytoriów konta {OWNER}."}
                shown = ", ".join(names[:8])
                extra = f" i jeszcze {len(names) - 8}" if len(names) > 8 else ""
                return {**result, "text": f"Publiczne repozytoria {OWNER}: " + ", ".join(names) + ".",
                        "speech_text": f"Publiczne repozytoria konta {OWNER}: {shown}{extra}."}
            name, row = self.read_commit(request["target"], request["mine"])
            sha, raw = row["sha"], row["commit"]["message"]
            if not re.fullmatch(r"[a-fA-F0-9]{40,64}", sha) or not isinstance(raw, str):
                raise ValueError("format commita")
            # Podpisy i adresy współautorów nie należą do opisu, który ma trafić na głośnik.
            lines = [line.strip() for line in raw.splitlines()
                     if not re.match(r"(?:signed-off-by|co-authored-by|reviewed-by):", line.strip(), re.I)]
            description = " ".join(" ".join(lines).split())
            if not description:
                return {**result, "text": f"Ostatni commit w {name} ma pusty opis."}
            excerpt = description if len(description) <= 480 else description[:477].rsplit(" ", 1)[0] + "…"
            answer = f"Ostatni commit w {name}. Opis autora: {excerpt}"
            if not request["verbatim"] and self.summarize:
                if self.last_summary and self.last_summary[0] == sha:
                    summary = self.last_summary[1]
                else:
                    summary = self.summarize(description[:1800])
                if summary:
                    self.last_summary = (sha, summary)
                    answer = f"Ostatni commit w {name}. {summary}"
            return {**result, "text": answer, "repository": OWNER + "/" + name, "sha": sha}
        except GitHubError as exc:
            return {**result, "available": False, "text": str(exc)}
        except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError, AttributeError, IndexError):
            return {**result, "available": False,
                    "text": "Nie udało się odczytać opisu z GitHuba. Sprawdź połączenie Pi 5 lub spróbuj ponownie."}
