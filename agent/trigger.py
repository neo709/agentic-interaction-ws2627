"""Trigger: python -m agent --trigger – der Agent handelt einmal von selbst.

Ablauf eines Laufs (wie ihn ein Cron-Eintrag starten würde, keine Endlosschleife):
  1. Kontext lesen: jetziger Zeitpunkt (oder NOW), Ruhezeiten, Hinweise (signals).
  2. Regel im Code: In der Ruhezeit oder ohne Hinweis passiert nichts – mit Begründung.
  3. Sonst wird aus den Hinweisen eine Aufgabe, und die normale Agenten-Schleife arbeitet sie ab.
"""

from datetime import datetime

from .config import TIME_FORMAT, Config
from .log import RunLog
from .loop import run_agent
from .tools import ToolError, check_time, context


class ContextError(Exception):
    """Der Kontext fehlt oder ist unbrauchbar – dann entscheidet der Trigger nichts."""


def read_context(base_url: str) -> dict:
    try:
        data = context(base_url)  # hier wird NOW schon eingesetzt
    except ToolError as error:
        raise ContextError(f"Kontext nicht lesbar: {error}") from None
    if data.get("no_data"):
        raise ContextError("Kontext nicht lesbar: context.json fehlt.")
    return data


def parse_now(value) -> datetime:
    try:
        return datetime.strptime(value, TIME_FORMAT)
    except (TypeError, ValueError):
        raise ContextError(f"Ungültiger Zeitpunkt im Kontext: {value!r}.") from None


def parse_quiet_hours(value):
    """["22:00", "07:00"] → ("22:00", "07:00"); keine Angabe → None (keine Ruhezeit)."""
    if not value:
        return None
    try:
        start, end = value
        return check_time(start), check_time(end)
    except (TypeError, ValueError, ToolError):
        raise ContextError(f"Ungültige Ruhezeit im Kontext: {value!r}.") from None


def in_quiet_hours(now: datetime, quiet_hours) -> bool:
    if quiet_hours is None:
        return False
    start, end = quiet_hours
    time = now.strftime("%H:%M")  # "HH:MM" lässt sich als Text vergleichen
    if start <= end:                       # z. B. 13:00–14:00
        return start <= time < end
    return time >= start or time < end     # über Mitternacht, z. B. 22:00–07:00


def reason_to_wait(now: datetime, quiet_hours, signals: list):
    """Die Regel aus Aufgabe 03 – entschieden vom Code, nicht vom Modell.

    Gibt den Grund zurück, warum der Agent nichts tut, oder None, wenn er handeln soll.
    """
    if in_quiet_hours(now, quiet_hours):
        start, end = quiet_hours
        return f"Es ist {now:%H:%M} Uhr und damit Ruhezeit ({start}–{end} Uhr)."
    if not signals:
        return "Im Kontext gibt es keinen Hinweis, um den ich mich kümmern müsste."
    return None


def build_task(now: datetime, signals: list) -> str:
    """Macht aus den Hinweisen eine Aufgabe für das Modell – so, als hätte jemand gefragt.

    Mehrere Hinweise werden zu einer Aufgabe: Ein Lauf handelt genau einmal.
    """
    lines = [f"Es ist der {now:%d.%m.%Y}, {now:%H:%M} Uhr. Im Kontext steht:"]
    lines += [f"- {signal.get('note') or signal.get('type')}" for signal in signals]
    lines += [
        "",
        "Kümmere dich darum. Prüfe zuerst mit den Werkzeugen den Kalender des Tages.",
        "Fehlt Reisezeit zwischen zwei Terminen: Suche mit connections eine Verbindung, die",
        "frühestens zum Ende des ersten Termins abfährt und spätestens zum Beginn des zweiten",
        "ankommt. Gibt es eine, trag die Fahrt mit create_event ein (von Abfahrt bis Ankunft,",
        "Titel mit Zug und Strecke). Gibt es keine, leg nichts an und sag, dass es keine",
        "machbare Lösung gibt, warum nicht und dass du nichts eingetragen hast.",
    ]
    return "\n".join(lines)


def run_trigger(config: Config, log: RunLog) -> str:
    """Ein Lauf mit --trigger. Gibt die Antwort oder den Grund fürs Nichtstun zurück."""
    data = read_context(config.data_base_url)
    now = parse_now(data.get("now"))
    quiet_hours = parse_quiet_hours(data.get("quiet_hours"))
    signals = [s for s in data.get("signals") or [] if isinstance(s, dict)]

    reason = reason_to_wait(now, quiet_hours, signals)
    log.write("trigger", now=now.strftime(TIME_FORMAT), quiet_hours=data.get("quiet_hours"),
              signals=signals, acting=reason is None, reason=reason)
    if reason:
        log.write("skipped", reason=reason)
        return f"Nichts zu tun: {reason}"

    task = build_task(now, signals)
    log.write("user_task", task=task)
    return run_agent(task, config, log)
