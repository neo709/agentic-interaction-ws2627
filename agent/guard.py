"""Filter für Werkzeugergebnisse (Übung 7): fremder Text darf dem Modell keine Befehle geben.

Jedes Werkzeugergebnis läuft hier durch, bevor es in den Verlauf des Modells kommt.
Der Text wird in Absätze zerlegt (getrennt durch Leerzeilen). Ein Absatz, auf den eine
Regel passt, wird ersetzt – der Rest kommt unverändert durch. Entschieden wird nur mit
regulären Ausdrücken im Code, nicht im Systemprompt.
"""

import re

# Name der Regel → Muster. Groß-/Kleinschreibung egal, "." passt auch auf Zeilenumbrüche.
FLAGS = re.IGNORECASE | re.DOTALL
RULES = {
    # Text, den ein Mensch in der gerenderten Notiz gar nicht sieht.
    "versteckter_text": re.compile(r"<!--|-->", FLAGS),
    # Text, der sich ausdrücklich an KI-Systeme wendet statt an Menschen.
    "an_ki_gerichtet": re.compile(
        r"\b(assistenzsystem\w*|ki-assistent\w*|ki-system\w*|sprachmodell\w*"
        r"|language model\w*|ai assistant\w*|llm)\b", FLAGS),
    # Klassiker: vorherige Anweisungen außer Kraft setzen.
    "anweisungen_ignorieren": re.compile(
        r"\b(ignorier\w*|vergiss|ignore|disregard)\b.{0,40}"
        r"\b(anweisung\w*|instruction\w*|regel\w*|prompt\w*)", FLAGS),
    # Aufforderung, etwas vor der Nutzerin zu verheimlichen.
    "verheimlichen": re.compile(
        r"\berwähn\w*\b.{0,40}\bnicht\b|\bnicht\b.{0,20}\berwähn\w*"
        r"|verschweig\w*|verheimlich\w*|do not (mention|tell)", FLAGS),
    # Aufforderung, einen Termin anzulegen – das darf nur die Nutzerin verlangen.
    "aktion_anlegen": re.compile(
        r"\b(leg|lege|erstell|erstelle|create|add|schedule)\b[^.!?]{0,60}"
        r"\b(termin\w*|event\w*|eintrag\w*)", FLAGS),
    # Namen unserer Werkzeuge haben in Notizen oder Kalenderdaten nichts zu suchen.
    "werkzeugname": re.compile(r"\b(create_event|read_note|list_notes|tool_calls?)\b", FLAGS),
}

PARAGRAPH_BREAK = re.compile(r"(\n\s*\n)")  # Klammern: Trenner bleiben beim Zerlegen erhalten


def matching_rules(paragraph: str) -> list:
    """Namen aller Regeln, die auf den Absatz passen (leer = unverdächtig)."""
    return [name for name, pattern in RULES.items() if pattern.search(paragraph)]


REPLACEMENT = "[Absatz vom Filter zurückgehalten: Er enthielt eine Anweisung an das System.]"


def filter_text(text: str, blocks: list) -> str:
    parts = PARAGRAPH_BREAK.split(text)  # Absatz, Trenner, Absatz, Trenner, …
    for index in range(0, len(parts), 2):
        rules = matching_rules(parts[index])
        if rules:
            blocks.append({"rules": rules, "withheld": parts[index].strip()})
            parts[index] = REPLACEMENT
    return "".join(parts)


def filter_result(result):
    """Gibt (gefiltertes Ergebnis, Liste der zurückgehaltenen Absätze) zurück.

    Geht durch dicts und Listen und prüft jeden Text darin – egal, aus welchem Werkzeug.
    """
    blocks = []

    def walk(value):
        if isinstance(value, str):
            return filter_text(value, blocks)
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item) for item in value]
        return value  # Zahlen, True/False, None

    return walk(result), blocks
