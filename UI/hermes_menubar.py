import rumps, threading, time
from datetime import datetime

class HermesApp(rumps.App):
    def __init__(self):
        super().__init__("🌙 Hermes")
        self.menu = ["Run Harvest Now", "Run Morning Brief Now", None, "Open Vault"]
        self.running = False

    @rumps.clicked("Run Harvest Now")
    def manual_harvest(self, _):
        if not self.running:
            threading.Thread(target=self.run_harvest).start()

    @rumps.clicked("Open Vault")
    def open_vault(self, _):
        import subprocess
        subprocess.run(["open", "/Users/you/HermesVault"])

    @rumps.timer(60)   # checks every minute
    def scheduler(self, _):
        now = datetime.now()
        if now.hour == 22 and now.minute == 0 and not self.running:
            threading.Thread(target=self.run_harvest).start()
        if now.hour == 6 and now.minute == 30 and not self.running:
            threading.Thread(target=self.run_morning_brief).start()

    def run_harvest(self):
        self.running = True
        self.title = "🌙 Hermes: starting…"
        from reddit_harvest import run_nightly_harvest   # refactor to accept a progress callback
        def on_progress(done, total):
            self.title = f"🌙 Hermes: {done}/{total}"
        run_nightly_harvest(progress_cb=on_progress)
        self.title = "🌙 Hermes ✅"
        rumps.notification("Hermes", "Nightly harvest complete", "Ready for morning synthesis")
        self.running = False

    def run_morning_brief(self):
        self.running = True
        self.title = "🌙 Hermes: synthesizing…"
        from note_writer import run_morning_synthesis
        run_morning_synthesis()
        self.title = "🌙 Hermes"
        rumps.notification("Hermes", "Morning brief ready", "Check 01_Daily/ in Obsidian")
        self.running = False

if __name__ == "__main__":
    HermesApp().run()