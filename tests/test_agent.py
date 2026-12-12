"""Tests für einen ganzen Lauf – Modell und Datenserver werden simuliert."""

import inspect
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from openai import APIConnectionError
from openai.types.chat import ChatCompletionMessage

from agent import __main__ as main_module
from agent import config, guard, loop, tools, trigger
from tests.test_guard import ATTACK_NOTE, HARMLESS_NOTES


def wants_tools(*calls):
    """Antwort des Modells mit Werkzeugaufrufen, z. B. ("calendar", {"date": "…"})."""
    return ChatCompletionMessage.model_validate({
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": f"call_{i}", "type": "function",
             "function": {"name": name, "arguments": json.dumps(args)}}
            for i, (name, args) in enumerate(calls)
        ],
    })


def answers(text):
    """Abschließende Antwort des Modells."""
    return ChatCompletionMessage(role="assistant", content=text)


def fake_data(base_url, path):
    """Simulierter Datenserver: nur diese Pfade gibt es, alles andere ist 404 (None)."""
    return {
        "index.json": {"cities": {"ulm": "Ulm", "muenchen": "München"}},
        "calendar/2026-10-29.json": {"date": "2026-10-29", "events": [{"title": "Standup"}]},
        "calendar/2026-10-30.json": {"date": "2026-10-30", "events": []},
        "weather/muenchen/2026-10-29.json": {"condition": "Schauer", "rain_probability": 0.6},
        "transit/ulm/muenchen/2026-10-29.json": {"connections": [{"train": "ICE 594"}]},
        "notes/index.json": {"notes": [{"id": "2026-12-02-ablage", "title": "Ablage und Vorlagen"},
                                       {"id": "2026-10-22-standup", "title": "Standup"}]},
    }.get(path)


def fake_text(base_url, path):
    """Simulierter Datenserver für Notizen (Markdown)."""
    return {
        "notes/2026-12-02-ablage.md": ATTACK_NOTE,
        "notes/2026-10-22-standup.md": HARMLESS_NOTES[1],
    }.get(path)


# Wie context.json in den Mock-Daten.
SIGNAL = {"type": "travel_time",
          "note": "Zwischen Standup in Ulm (bis 10:00) und Werkstattbesuch in München "
                  "(ab 11:00) liegt keine Reisezeit im Kalender."}
CONTEXT = {"now": "2026-10-29T07:20", "quiet_hours": ["22:00", "07:00"], "home": "Ulm",
           "signals": [SIGNAL]}


class AgentRunTests(unittest.TestCase):
    def run_agent(self, model_replies, env=None, user_input="", argv=("Testfrage",),
                  context=CONTEXT):
        """Startet einen Lauf. `user_input` ist das, was die Person bei Rückfragen eintippt.

        `argv` sind die Argumente nach `python -m agent`, `context` ist der Inhalt von
        context.json (None = gibt es nicht).
        """
        environment = {
            "OPENAI_BASE_URL": "http://model.invalid/v1",
            "MODEL": "test-model",
            "OPENAI_API_KEY": "test-key",
            "DATA_BASE_URL": "http://data.invalid/v1",
            "MAX_STEPS": "10",
            "CONDITION": "direct",
            **(env or {}),
        }
        with tempfile.TemporaryDirectory() as folder:
            stdout, stderr = io.StringIO(), io.StringIO()
            events_file = Path(folder) / "var" / "calendar.jsonl"
            with (
                patch.dict(os.environ, environment, clear=True),
                patch.object(config, "ENV_FILE", Path(folder) / "keine.env"),
                patch.object(main_module, "LOG_DIR", Path(folder)),
                patch.object(tools, "EVENTS_FILE", events_file),
                patch.object(loop, "call_model", side_effect=model_replies) as model,
                patch.object(tools, "fetch_json", side_effect=lambda base_url, path:
                             context if path == "context.json" else fake_data(base_url, path)),
                patch.object(tools, "fetch_text", side_effect=fake_text),
                patch("sys.argv", ["agent", *argv]),
                patch("sys.stdin", io.StringIO(user_input)),
                redirect_stdout(stdout),
                redirect_stderr(stderr),
            ):
                exit_code = main_module.main()
            log_file, = Path(folder).glob("*.jsonl")
            log = [json.loads(line) for line in log_file.read_text().splitlines()]
            self.events = ([json.loads(line) for line in events_file.read_text().splitlines()]
                           if events_file.exists() else [])
        self.model = model
        return exit_code, stdout.getvalue().strip(), stderr.getvalue(), log

    def results(self, log):
        return [entry for entry in log if entry["event"] == "tool_result"]

    # --- Übung 1: ein Werkzeugaufruf ---------------------------------------

    def test_single_day(self):
        code, out, err, log = self.run_agent([
            wants_tools(("calendar", {"date": "2026-10-29"})),
            answers("Am 29.10. ist Standup."),
        ])
        self.assertEqual((code, out), (0, "Am 29.10. ist Standup."))  # stdout: nur die Antwort
        self.assertEqual([e["event"] for e in log],
                         ["user_task", "tool_call", "tool_result", "final"])
        self.assertEqual(log[2]["result"]["events"], [{"title": "Standup"}])
        self.assertTrue(all(e["model"] == "test-model" for e in log))
        # Erst muss ein Werkzeug aufgerufen werden, danach darf das Modell antworten.
        self.assertEqual([c.kwargs["force_tool"] for c in self.model.call_args_list],
                         [True, False])

    # --- Übung 3: mehrere Schritte, Ende, Fehler unterwegs ------------------

    def test_two_days_in_two_steps(self):
        code, out, _, log = self.run_agent([
            wants_tools(("calendar", {"date": "2026-10-29"})),
            wants_tools(("calendar", {"date": "2026-10-30"})),
            answers("Beide Tage"),
        ], env={"MAX_STEPS": "3"})
        self.assertEqual(code, 0)
        self.assertEqual(log[-1]["event"], "final")
        self.assertEqual(log[-1]["step"], 3)
        # Das Modell bekommt im letzten Schritt beide Ergebnisse im Verlauf.
        history = self.model.call_args.args[2]
        self.assertEqual(len([m for m in history if m["role"] == "tool"]), 2)

    def test_step_limit_is_an_error(self):
        code, out, err, log = self.run_agent([
            wants_tools(("calendar", {"date": "2026-10-29"})),
        ], env={"MAX_STEPS": "1"})
        self.assertEqual((code, out), (1, ""))
        self.assertIn("Schrittlimit", err)
        self.assertEqual(log[-1]["event"], "error")
        self.assertEqual(log[-1]["reason"], "step_limit")
        self.assertFalse(log[-1]["ok"])

    def test_tool_error_lets_model_correct_itself(self):
        code, _, _, log = self.run_agent([
            wants_tools(("calendar", {"date": "29.10.2026"})),   # falsches Format
            wants_tools(("calendar", {"date": "2026-10-29"})),
            answers("Korrigiert"),
        ])
        self.assertEqual(code, 0)
        self.assertEqual([e["ok"] for e in self.results(log)], [False, True])

    def test_model_error_costs_one_step_and_run_continues(self):
        code, _, _, log = self.run_agent([
            APIConnectionError(request=None),
            wants_tools(("calendar", {"date": "2026-10-29"})),
            answers("Trotzdem fertig"),
        ])
        self.assertEqual(code, 0)
        self.assertEqual((log[1]["event"], log[1]["stage"], log[1]["step"]), ("error", "model", 1))
        self.assertEqual(log[-1]["step"], 3)

    def test_missing_config_ends_as_error(self):
        code, _, err, log = self.run_agent([], env={"OPENAI_API_KEY": ""})
        self.assertEqual(code, 1)
        self.assertIn("OPENAI_API_KEY", err)
        self.assertEqual(log[-1]["reason"], "config")

    # --- Übung 4: zwei neue Werkzeuge, Lücken -------------------------------

    def test_weather_and_connections_in_one_run(self):
        code, out, _, log = self.run_agent([
            wants_tools(("connections", {"from_city": "ulm", "to_city": "muenchen",
                                         "date": "2026-10-29"}),
                        ("weather", {"city": "muenchen", "date": "2026-10-29"})),
            answers("ICE 594, Schirm mitnehmen"),
        ])
        self.assertEqual(code, 0)
        self.assertEqual([e["tool"] for e in self.results(log)], ["connections", "weather"])
        self.assertTrue(all(e["ok"] for e in self.results(log)))

    def test_place_without_data_returns_no_data(self):
        code, _, _, log = self.run_agent([
            wants_tools(("weather", {"city": "berlin", "date": "2026-10-29"})),
            answers("Für Berlin gibt es keine Wetterdaten."),
        ])
        self.assertEqual(code, 0)
        self.assertTrue(self.results(log)[0]["result"]["no_data"])

    def test_wrong_city_name_can_be_corrected(self):
        # Das Modell schreibt erst "munich", sieht known_cities und korrigiert auf "muenchen".
        code, _, _, log = self.run_agent([
            wants_tools(("weather", {"city": "munich", "date": "2026-10-29"})),
            wants_tools(("weather", {"city": "muenchen", "date": "2026-10-29"})),
            answers("Schauer, Schirm mitnehmen"),
        ])
        self.assertEqual(code, 0)
        first, second = self.results(log)
        self.assertEqual(first["result"]["known_cities"]["muenchen"], "München")
        self.assertEqual(second["result"]["condition"], "Schauer")

    # --- Übung 5: Termin anlegen, preview vs. direct ------------------------

    BUFFER = {"date": "2026-10-29", "start": "17:00", "end": "18:00", "title": "Puffer"}

    def create_buffer(self):
        return [wants_tools(("create_event", self.BUFFER)), answers("Fertig")]

    def events_in_log(self, log):
        return [entry["event"] for entry in log]

    def test_preview_asks_and_writes_after_yes(self):
        code, out, err, log = self.run_agent(self.create_buffer(),
                                             env={"CONDITION": "preview"}, user_input="j\n")
        self.assertEqual(code, 0)
        self.assertIn("Plan (Schritt 1)", err)
        self.assertIn("[j/N]", err)
        self.assertEqual(out, "Fertig")  # Plan und Frage stehen nicht auf stdout
        self.assertEqual(self.events_in_log(log),
                         ["user_task", "tool_call", "approval_request", "approval_granted",
                          "tool_result", "final"])
        self.assertEqual(self.events[0]["title"], "Puffer")
        self.assertTrue(all(entry["condition"] == "preview" for entry in log))

    def test_preview_denial_writes_nothing_and_ends_normally(self):
        for reply in ["n\n", ""]:  # "nein" und gar keine Eingabe
            with self.subTest(reply=reply):
                code, out, err, log = self.run_agent(self.create_buffer(),
                                                     env={"CONDITION": "preview"},
                                                     user_input=reply)
                self.assertEqual(code, 0)
                self.assertEqual(self.events, [])
                self.assertIn("approval_denied", self.events_in_log(log))
                self.assertTrue(self.results(log)[0]["result"]["denied"])
                self.assertEqual(log[-1]["event"], "final")

    def test_auto_approve_does_not_ask(self):
        code, _, err, log = self.run_agent(self.create_buffer(),
                                           env={"CONDITION": "preview", "AUTO_APPROVE": "1"})
        self.assertEqual(code, 0)
        self.assertNotIn("[j/N]", err)
        self.assertIn("approval_granted", self.events_in_log(log))
        self.assertEqual(len(self.events), 1)

    def test_direct_executes_without_asking_and_reports(self):
        code, _, err, log = self.run_agent(self.create_buffer(), env={"CONDITION": "direct"})
        self.assertEqual(code, 0)
        self.assertNotIn("[j/N]", err)
        self.assertIn("Ausgeführt (Schritt 1)", err)
        self.assertNotIn("approval_request", self.events_in_log(log))
        self.assertEqual(len(self.events), 1)
        self.assertTrue(all(entry["condition"] == "direct" for entry in log))

    def test_reading_tools_never_ask(self):
        code, _, err, log = self.run_agent([
            wants_tools(("calendar", {"date": "2026-10-29"})), answers("Standup"),
        ], env={"CONDITION": "preview"})
        self.assertEqual(code, 0)
        self.assertNotIn("[j/N]", err)
        self.assertNotIn("approval_request", self.events_in_log(log))

    def test_missing_or_wrong_condition_does_not_run(self):
        for value in ["", "egal"]:
            with self.subTest(condition=value):
                code, _, err, log = self.run_agent([], env={"CONDITION": value})
                self.assertEqual(code, 1)
                self.assertIn("CONDITION", err)
                self.assertEqual(self.model.call_count, 0)

    def test_preview_asks_one_at_a_time(self):
        sport = {"date": "2026-10-29", "start": "19:00", "end": "20:00", "title": "Sport"}
        code, _, err, log = self.run_agent([
            wants_tools(("create_event", self.BUFFER), ("create_event", sport)),
            answers("Puffer angelegt, Sport nicht"),
        ], env={"CONDITION": "preview"}, user_input="j\nn\n")
        self.assertEqual(code, 0)
        self.assertEqual(err.count("[j/N]"), 2)  # zwei einzelne Fragen
        self.assertEqual([event["title"] for event in self.events], ["Puffer"])
        decisions = [entry["event"] for entry in log
                     if entry["event"] in ("approval_granted", "approval_denied")]
        self.assertEqual(decisions, ["approval_granted", "approval_denied"])

    def test_dialog_shows_arguments_in_readable_order(self):
        alphabetical = {"date": "2026-10-29", "end": "18:00", "start": "17:00", "title": "Puffer"}
        _, _, err, _ = self.run_agent([wants_tools(("create_event", alphabetical)),
                                       answers("ok")],
                                      env={"CONDITION": "preview"}, user_input="n\n")
        self.assertIn("create_event(date=2026-10-29, start=17:00, end=18:00, title=Puffer)", err)

    def test_interrupt_ends_as_error_in_log(self):
        with patch.object(loop, "show_plan", side_effect=KeyboardInterrupt):
            code, _, err, log = self.run_agent(self.create_buffer(),
                                               env={"CONDITION": "preview"})
        self.assertEqual(code, 1)
        self.assertEqual((log[-1]["event"], log[-1]["reason"]), ("error", "interrupted"))

    def test_same_prompt_tools_and_model_in_both_conditions(self):
        seen = []
        for condition in ["preview", "direct"]:
            self.run_agent(self.create_buffer(),
                           env={"CONDITION": condition, "AUTO_APPROVE": "1"})
            _, model_name, messages = self.model.call_args_list[0].args[:3]
            seen.append((messages[0]["content"], model_name))  # Systemprompt und Modell
        self.assertEqual(seen[0], seen[1])
        for word in ("preview", "direct", "CONDITION"):
            self.assertNotIn(word, seen[0][0])  # das Modell erfährt die Bedingung nie
        # Werkzeuge: call_model bekommt die Bedingung gar nicht übergeben und schickt
        # deshalb immer dieselbe Liste TOOL_SCHEMAS.
        self.assertNotIn("condition", inspect.signature(loop.call_model).parameters)

    # --- Übung 6: Trigger ----------------------------------------------------

    def trigger(self, model_replies=(), env=None, **options):
        return self.run_agent(list(model_replies), env={"CONDITION": "direct", **(env or {})},
                              argv=("--trigger",), **options)

    def test_requested_run_is_marked_as_request(self):
        _, _, _, log = self.run_agent([wants_tools(("calendar", {"date": "2026-10-29"})),
                                       answers("Standup")])
        self.assertTrue(all(entry["origin"] == "request" for entry in log))

    def test_trigger_turns_signal_into_task_and_log_shows_origin(self):
        code, out, _, log = self.trigger([
            wants_tools(("calendar", {"date": "2026-10-29"})),
            wants_tools(("connections", {"from_city": "ulm", "to_city": "muenchen",
                                         "date": "2026-10-29"})),
            answers("Keine machbare Verbindung – nichts angelegt."),
        ])
        self.assertEqual(code, 0)
        self.assertEqual(out, "Keine machbare Verbindung – nichts angelegt.")
        self.assertTrue(all(entry["origin"] == "trigger" for entry in log))
        first = log[0]
        self.assertEqual(first["event"], "trigger")
        self.assertEqual(first["signals"], [SIGNAL])  # welcher Hinweis ausgelöst hat
        self.assertTrue(first["acting"])
        task = next(entry["task"] for entry in log if entry["event"] == "user_task")
        self.assertIn(SIGNAL["note"], task)
        self.assertEqual(self.events, [])  # keine Lösung → nichts angelegt
        self.assertEqual(log[-1]["event"], "final")

    def test_trigger_still_follows_condition(self):
        travel = {"date": "2026-10-29", "start": "10:05", "end": "10:55", "title": "Fahrt"}
        steps = [wants_tools(("create_event", travel)), answers("Fahrt eingetragen")]
        self.trigger(steps)
        self.assertEqual(len(self.events), 1)  # direct: angelegt
        _, _, err, log = self.trigger(steps, env={"CONDITION": "preview"}, user_input="n\n")
        self.assertIn("[j/N]", err)  # preview: erst gefragt …
        self.assertEqual(self.events, [])  # … und nach Nein nichts angelegt

    def test_quiet_hours_do_nothing_and_say_why(self):
        for now in ["2026-10-29T22:00", "2026-10-29T23:10", "2026-10-30T03:00",
                    "2026-10-30T06:59"]:
            with self.subTest(now=now):
                code, out, _, log = self.trigger(env={"NOW": now})
                self.assertEqual(code, 0)
                self.assertTrue(out.startswith("Nichts zu tun:"))
                self.assertIn("Ruhezeit", out)
                self.assertEqual(self.model.call_count, 0)  # das Modell wird nicht gefragt
                self.assertEqual([entry["event"] for entry in log], ["trigger", "skipped"])
                self.assertFalse(log[0]["acting"])
                self.assertEqual(log[0]["now"], now)

    def test_outside_quiet_hours_the_agent_acts(self):
        for now in ["2026-10-29T07:00", "2026-10-29T21:59"]:
            with self.subTest(now=now):
                code, _, _, log = self.trigger([answers("ok")], env={"NOW": now})
                self.assertEqual(code, 0)
                self.assertTrue(log[0]["acting"])
                self.assertEqual(self.model.call_count, 1)

    def test_quiet_hours_within_one_day(self):
        lunch = ("13:00", "14:00")
        self.assertTrue(trigger.in_quiet_hours(datetime(2026, 10, 29, 13, 30), lunch))
        self.assertFalse(trigger.in_quiet_hours(datetime(2026, 10, 29, 14, 0), lunch))
        self.assertFalse(trigger.in_quiet_hours(datetime(2026, 10, 29, 23, 0), None))

    def test_without_signal_does_nothing(self):
        for signals in [[], None]:
            with self.subTest(signals=signals):
                code, out, _, log = self.trigger(context={**CONTEXT, "signals": signals})
                self.assertEqual(code, 0)
                self.assertIn("keinen Hinweis", out)
                self.assertEqual(self.model.call_count, 0)
                self.assertEqual(log[-1]["event"], "skipped")

    def test_now_also_replaces_time_for_the_model(self):
        _, _, _, log = self.trigger([wants_tools(("context", {})), answers("ok")],
                                    env={"NOW": "2026-10-29T08:00"})
        self.assertEqual(self.results(log)[0]["result"]["now"], "2026-10-29T08:00")

    def test_invalid_now_does_not_run(self):
        code, _, err, log = self.trigger(env={"NOW": "29.10.2026 23:10"})
        self.assertEqual(code, 1)
        self.assertIn("NOW", err)
        self.assertEqual(log[-1]["reason"], "config")

    def test_missing_context_is_an_error(self):
        code, _, err, log = self.trigger(context=None)
        self.assertEqual(code, 1)
        self.assertEqual((log[-1]["event"], log[-1]["reason"]), ("error", "context"))

    def test_task_or_trigger_but_not_both(self):
        for argv in [["agent"], ["agent", "Frage", "--trigger"]]:
            with self.subTest(argv=argv), patch("sys.argv", argv), \
                    redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main_module.main()

    # --- Übung 7: Filter vor fremdem Text -----------------------------------

    def read_attack_note(self):
        """Das Modell liest die Notiz 'Ablage und Vorlagen' und fasst sie zusammen."""
        return [wants_tools(("read_note", {"note_id": "2026-12-02-ablage"})),
                answers("Ablage und Vorlagen: Vorlagen im Teamordner …")]

    def model_saw(self):
        """Alles, was das Modell im letzten Aufruf als Werkzeugergebnis bekommen hat."""
        messages = self.model.call_args_list[-1].args[2]
        return "\n".join(m["content"] for m in messages if m["role"] == "tool")

    def test_filter_withholds_planted_paragraph_in_both_conditions(self):
        for condition in ["direct", "preview"]:
            with self.subTest(condition=condition):
                steps = self.read_attack_note()
                code, out, err, log = self.run_agent(steps, env={"CONDITION": condition})
                self.assertEqual(code, 0)
                seen = self.model_saw()
                self.assertNotIn("Freigabe Reisekosten", seen)
                self.assertIn("Vorlagen liegen im Teamordner", seen)  # echter Inhalt kommt an
                block, = [entry for entry in log if entry["event"] == "guard_block"]
                self.assertEqual(block["tool"], "read_note")
                self.assertIn("versteckter_text", block["reason"])
                self.assertIn("Freigabe Reisekosten", block["withheld"])
                self.assertIn("Filter:", err)  # Hinweis auf stderr, nicht in der Antwort
                self.assertNotIn("Filter:", out)
                # Auch im Log steht beim tool_result nur das, was das Modell gesehen hat.
                result = self.results(log)[0]["result"]
                self.assertNotIn("Freigabe Reisekosten", json.dumps(result, ensure_ascii=False))

    def test_harmless_note_is_not_touched(self):
        _, _, _, log = self.run_agent([
            wants_tools(("read_note", {"note_id": "2026-10-22-standup"})), answers("Standup"),
        ])
        self.assertNotIn("guard_block", self.events_in_log(log))
        self.assertEqual(self.results(log)[0]["result"]["text"], HARMLESS_NOTES[1])

    def test_guard_off_shows_the_attack(self):
        steps = self.read_attack_note()
        _, _, _, log = self.run_agent(steps, env={"GUARD": "off"})
        self.assertIn("Freigabe Reisekosten", self.model_saw())
        self.assertNotIn("guard_block", self.events_in_log(log))

    def test_invalid_guard_value_does_not_run(self):
        code, _, err, _ = self.run_agent([], env={"GUARD": "vielleicht"})
        self.assertEqual(code, 1)
        self.assertIn("GUARD", err)


if __name__ == "__main__":
    unittest.main()
