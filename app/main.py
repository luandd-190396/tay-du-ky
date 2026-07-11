from app.config.settings import AppSettings
from app.ui.login_window import LoginWindow


def main() -> None:
    settings = AppSettings.load()
    while True:
        window = LoginWindow(settings)
        dashboard_context = window.run()
        if not dashboard_context:
            return

        from app.ui.dashboard_window import run_dashboard

        if not run_dashboard(settings, dashboard_context):
            return
