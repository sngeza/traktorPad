"""Keeping the Mac awake while a deck plays, and the login item's agent.

    python3 -m unittest discover tests
"""

import shutil
import subprocess
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import keepawake  # noqa: E402
import loginitem  # noqa: E402


class FakeHub:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = {"decks": {}}
        self.online = False

    def bridges(self):
        return {"main": self.online}

    def deck(self, playing, loaded=True, deck="1"):
        self.state["decks"][deck] = {"loaded": loaded, "playing": playing}


class FakeHolder:
    def __init__(self):
        self.held = False
        self.calls = []

    def hold(self, on):
        self.held = on
        self.calls.append(on)


def watcher(mode="auto", grace=60):
    hub, holder = FakeHub(), FakeHolder()
    return hub, holder, keepawake.KeepAwake(hub, mode=mode, grace=grace, holder=holder,
                                            log=lambda *_: None)


class Rule(unittest.TestCase):
    def test_traktor_away_never_holds(self):
        hub, holder, w = watcher()
        self.assertFalse(w.update(0))
        self.assertEqual(holder.calls, [])

    def test_traktor_started_but_nothing_playing_does_not_hold(self):
        hub, holder, w = watcher()
        hub.online = True
        self.assertFalse(w.update(0))           # bridge up, no state yet
        hub.deck(playing=False)
        self.assertFalse(w.update(1))           # a track loaded, not playing
        self.assertEqual(holder.calls, [])

    def test_holds_while_playing_then_releases_after_the_grace(self):
        hub, holder, w = watcher(grace=60)
        hub.online = True
        hub.deck(playing=True)
        self.assertTrue(w.update(0))
        self.assertTrue(w.update(30))
        hub.deck(playing=False)
        self.assertTrue(w.update(31))
        self.assertTrue(w.update(89))           # 59 s after the last play
        self.assertFalse(w.update(91))
        self.assertEqual(holder.calls, [True, False])

    def test_any_deck_counts(self):
        hub, holder, w = watcher()
        hub.online = True
        hub.deck(playing=False, deck="1")
        hub.deck(playing=True, deck="2")
        self.assertTrue(w.update(0))

    def test_an_unloaded_deck_does_not_count(self):
        hub, holder, w = watcher()
        hub.online = True
        hub.deck(playing=True, loaded=False)
        self.assertFalse(w.update(0))

    def test_bridge_lost_mid_set_keeps_the_grace(self):
        hub, holder, w = watcher(grace=60)
        hub.online = True
        hub.deck(playing=True)
        w.update(0)
        hub.online = False                      # Traktor quit or crashed
        self.assertTrue(w.update(10))
        self.assertFalse(w.update(61))

    def test_play_again_within_the_grace_does_not_flicker(self):
        hub, holder, w = watcher(grace=60)
        hub.online = True
        hub.deck(playing=True)
        w.update(0)
        hub.deck(playing=False)
        w.update(20)
        hub.deck(playing=True)
        w.update(40)
        hub.deck(playing=False)
        self.assertTrue(w.update(99))           # 59 s after the second stop
        self.assertEqual(holder.calls, [True])

    def test_a_dead_caffeinate_is_replaced(self):
        hub, holder, w = watcher()
        hub.online = True
        hub.deck(playing=True)
        w.update(0)
        holder.held = False                     # someone killed it
        self.assertTrue(w.update(1))
        self.assertEqual(holder.calls, [True, True])

    def test_modes(self):
        hub, holder, w = watcher(mode="always")
        self.assertTrue(w.update(0))
        hub, holder, w = watcher(mode="off")
        hub.online = True
        hub.deck(playing=True)
        self.assertFalse(w.update(0))
        with self.assertRaises(ValueError):
            watcher(mode="sometimes")

    def test_stop_releases(self):
        hub, holder, w = watcher()
        hub.online = True
        hub.deck(playing=True)
        w.update(0)
        w.stop()
        self.assertEqual(holder.calls, [True, False])


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("caffeinate"), "macOS only")
class RealCaffeinate(unittest.TestCase):
    def test_holds_and_releases_a_display_assertion(self):
        holder = keepawake.Caffeinate()
        try:
            holder.hold(True)
            self.assertTrue(holder.held)
            pid = str(holder.process.pid)
            for _ in range(20):                 # caffeinate takes a moment to assert
                out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True,
                                     text=True).stdout
                if any(pid in line and "PreventUserIdleDisplaySleep" in line
                       for line in out.splitlines()):
                    break
                threading.Event().wait(0.1)
            else:
                self.fail("no display assertion from caffeinate pid %s" % pid)
        finally:
            holder.hold(False)
        self.assertFalse(holder.held)


class LoginItem(unittest.TestCase):
    def test_agent_runs_start_sh_with_the_terminal_python_first_on_path(self):
        agent = loginitem.agent_plist(["--led-brightness", "0.1"], "/opt/homebrew/bin/python3")
        self.assertEqual(agent["ProgramArguments"],
                         ["/bin/sh", str(ROOT / "start.sh"), "--led-brightness", "0.1"])
        self.assertTrue(agent["EnvironmentVariables"]["PATH"].startswith("/opt/homebrew/bin:"))
        self.assertTrue(agent["RunAtLoad"])
        self.assertTrue(agent["KeepAlive"])

    def test_no_duplicate_path_entries(self):
        agent = loginitem.agent_plist([], "/usr/bin/python3")
        self.assertEqual(agent["EnvironmentVariables"]["PATH"], "/usr/bin:/bin:/usr/sbin:/sbin")


if __name__ == "__main__":
    unittest.main()
